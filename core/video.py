# -*- coding: utf-8 -*-
"""
视频模块：
  - 单镜 Ken Burns 合成（缓推/缓拉 + 句末留白）
  - SRT 字幕时间轴生成
  - 总拼接：无转场(concat) / 有转场(xfade + acrossfade)
  - 背景音乐混音
  - 硬字幕烧录（同时保留独立 .srt）
"""
import os
import re
import sys
import math
import time
import shutil
import subprocess

import imageio_ffmpeg

from . import subtitle
from .constants import MAX_TAIL_SILENCE


class VideoError(Exception):
    pass


# ----------------------------------------------------------------------
# ffmpeg
# ----------------------------------------------------------------------
def get_ffmpeg_exe():
    if getattr(sys, "frozen", False):
        for name in ("ffmpeg.exe", "ffmpeg"):
            p = os.path.join(sys._MEIPASS, name)
            if os.path.exists(p):
                return p
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(cmd, timeout=3600):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL,   # 防止 ffmpeg 等待输入挂死
                              creationflags=flags, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise VideoError("ffmpeg 超时（%d 秒未结束），已中止。最后命令：%s"
                         % (timeout, " ".join(str(x) for x in cmd[:6])))
    out = proc.stdout.decode("utf-8", errors="ignore")
    if proc.returncode != 0:
        raise VideoError("ffmpeg 失败(exit=%s):\n%s"
                         % (proc.returncode, "\n".join(out.splitlines()[-25:])))
    return out


# ----------------------------------------------------------------------
# 硬件编码（GPU 加速）
# ----------------------------------------------------------------------
# 合并 224 镜时 CPU(libx264 -preset medium) 要跑十几分钟；RTX 30 系用
# h264_nvenc 通常快 5~10 倍。scale/zoompan 等滤镜仍在 CPU 上跑，
# 但编码这一步占大头，收益明显。
_NVENC_OK = [None]      # None=未检测, True/False=检测结果


def _has_nvenc():
    """检测 h264_nvenc 是否真的可用（驱动在、ffmpeg 编译带、GPU 能初始化）。"""
    if _NVENC_OK[0] is not None:
        return _NVENC_OK[0]
    _NVENC_OK[0] = False
    try:
        exe = get_ffmpeg_exe()
        p = subprocess.run([exe, "-hide_banner", "-encoders"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if b"h264_nvenc" not in p.stdout:
            return False
        # 真正跑一帧，验证驱动能初始化（容器有 nvenc ≠ 机器有可用 GPU）
        tmp = os.path.join(os.environ.get("TEMP", "."), "_nvenc_probe.mp4")
        try:
            _run([exe, "-y", "-f", "lavfi", "-i", "color=c=black:s=320x240:d=0.2",
                  "-c:v", "h264_nvenc", "-preset", "p5", tmp], timeout=60)
            ok = os.path.exists(tmp) and os.path.getsize(tmp) > 0
        finally:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
        _NVENC_OK[0] = bool(ok)
    except Exception:
        _NVENC_OK[0] = False
    return _NVENC_OK[0]


def _venc_args(cfg, log=print, force_cpu=False):
    """返回 (extra_args, 说明文字)。GPU 不可用时自动回落到 libx264。

    force_cpu=True 时**无条件**返回 CPU 编码参数，用于最后合成的合并阶段：
    该阶段是 n 路串行 xfade，内存代价极高（实测 14 路吃掉 25GB 把系统压到假死），
    2026-10-03 起强制走 CPU，不再受设置里的「合并编码」选项影响。
    慢十几分钟换来稳定，比整机失去响应划算。

    缺省值必须与 config.DEFAULTS["hwaccel"] 保持一致（当前都是 "off"）。
    曾经这里默认 "auto" 而配置默认 "off"，导致老配置里没有该键时会**悄悄用上 GPU**，
    与「默认走 CPU」的预期相反。任何一方改动都要同步另一方。
    """
    mode = str((cfg or {}).get("hwaccel", "off") or "off").lower()
    if force_cpu or mode == "off":
        return ["-c:v", "libx264", "-preset", "medium", "-crf", "18"], "CPU libx264"
    if mode in ("auto", "on") and _has_nvenc():
        # p5 = 质量/速度平衡；-cq 21 画质接近 libx264 crf18，体积小一半左右
        return ["-c:v", "h264_nvenc", "-preset", "p5",
                "-rc", "vbr", "-cq", "21", "-b:v", "0"], "GPU h264_nvenc"
    if mode == "on":
        log("提醒：未检测到可用的 NVIDIA 硬件编码，已回落到 CPU 编码")
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "18"], "CPU libx264"


def _encode_cmd(build, cfg, log=print, what="重编码"):
    """按 build(venc_args) 组装命令并执行；GPU 编码失败时自动回落 CPU 重跑一次。

    build 收到编码参数列表，返回完整的 ffmpeg 参数。这样每个需要重编码的
    环节（合并 / 叠加 / 烧字幕 / 裁剪拼接）都能统一享受 GPU 加速与回落兜底，
    不必各自硬编码 libx264 —— 之前只有合并走了 GPU，叠加与烧字幕仍是
    两遍全片 1080p 的 CPU 编码，是磁盘写入与 CPU 占用的峰值来源。
    """
    venc, vdesc = _venc_args(cfg, log=log)
    # 只在「本想用 GPU 却退回 CPU」时提示。默认已是 off（仅 CPU），
    # 若无条件提示「可开启 GPU 加速」，每一步都会刷一遍同样的废话。
    if not vdesc.startswith("GPU") and \
            str((cfg or {}).get("hwaccel", "off") or "off").lower() in ("auto", "on"):
        log("提示：%s 未用上 GPU，实际使用 %s 编码" % (what, vdesc))
    try:
        _run(build(venc))
    except VideoError:
        if venc[1] == "libx264":
            raise
        log("GPU 编码失败，自动回落到 CPU 重新编码「%s」" % what)
        _run(build(["-c:v", "libx264", "-preset", "medium", "-crf", "18"]))


def _canvas(cfg):
    """成片画布 (width, height, fps)，取用户设置，异常值回退 1920x1080/25。

    拼接阶段此前把 1920:1080 与 fps=25 写死，用户设竖屏/30fps 会被强行拉伸改帧率。
    """
    c = cfg or {}
    try:
        w = int(c.get("width") or 1920)
        h = int(c.get("height") or 1080)
        fps = int(c.get("fps") or 25)
    except (TypeError, ValueError):
        return 1920, 1080, 25
    return max(2, w), max(2, h), max(1, fps)


def get_duration(path):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run([get_ffmpeg_exe(), "-i", path],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          creationflags=flags)
    text = proc.stdout.decode("utf-8", errors="ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not m:
        raise VideoError("无法探测时长: %s" % path)
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


# ----------------------------------------------------------------------
# 单镜合成
# ----------------------------------------------------------------------
def make_segment(image_path, audio_path, out_path,
                 direction="in", zoom_ratio=0.10,
                 width=1920, height=1080, fps=25, tail_silence=1.0):
    duration = get_duration(audio_path)
    tail = max(0.0, float(tail_silence))
    total = duration + tail
    frames = max(2, int(math.ceil(total * fps)))
    denom = frames - 1
    z = float(zoom_ratio)
    if direction == "in":
        zexpr = "min(1.0+%.4f*on/%d,%.6f)" % (z, denom, 1.0 + z)
    elif direction == "out":
        zexpr = "%.6f-%.4f*on/%d" % (1.0 + z, z, denom)
    else:
        zexpr = "1.0"

    big_w = width * 2
    vf = ("scale=%d:-1:flags=lanczos,"
          "zoompan=z='%s':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
          ":d=%d:s=%dx%d:fps=%d,format=yuv420p"
          % (big_w, zexpr, frames, width, height, fps))

    if tail > 0:
        # ⚠️ 音频必须**同时**给上限和下限（2026-10-04 修复「别的配音混进来」）：
        # apad=pad_dur 只是「至少补这么多」，**没有上限**。而视频侧
        # zoompan:d=frames 是硬锁的（= ceil((duration+tail)*fps) 帧）。
        # 两者不同步时，mp4 容器会以音频为准撑长度，多出一段静音填充。
        # 实测 224 镜每镜都多 1.21 秒（flac 4.03s -> segment 5.24s，
        # 而 tail 只配了 0.35s），于是
        #   segment_duration = 5.24  （喂给 xfade offset，durs）
        #   audio_duration   = 4.03  （喂给 _plan_trim 裁剪）
        # 两个时长基准不一致，各镜声音就被摆到错误位置，
        # 听感上是「有别的配音混进来」。而单看每个片段都完全正常，
        # 只有合成后才暴露 —— 这也是它难以定位的原因。
        # whole_dur 给总长上限，apad 补到下限，apad 后再 atrim 兜死。
        fc = ("[0:v]%s[v];[1:a]apad=whole_dur=%.3f,apad=pad_dur=%.2f,"
              "atrim=0:%.3f[a]" % (vf, total, tail, total))
        amap = "[a]"
    else:
        # 无 tail 时同样要 atrim 到精确长度：源 flac 的容器时长可能比实际
        # 采样多出零点几秒，不裁会让每镜都攒一点余量，几十镜后音画错位。
        fc = "[0:v]%s[v];[1:a]atrim=0:%.3f[a]" % (vf, total)
        amap = "[a]"

    cmd = [get_ffmpeg_exe(), "-y", "-i", image_path, "-i", audio_path,
           "-filter_complex", fc, "-map", "[v]", "-map", amap,
           "-c:v", "libx264", "-preset", "medium", "-crf", "18",
           "-r", str(fps), "-c:a", "aac", "-b:a", "192k",
           "-ar", "48000", "-ac", "2", out_path]
    _run(cmd)
    if not os.path.exists(out_path) or os.path.getsize(out_path) < 1000:
        raise VideoError("镜头生成失败: %s" % out_path)
    return duration


# ----------------------------------------------------------------------
# 字幕 SRT
# ----------------------------------------------------------------------
def _srt_time(sec):
    if sec < 0:
        sec = 0
    ms = int(round((sec - int(sec)) * 1000))
    if ms == 1000:
        sec += 1
        ms = 0
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    return "%02d:%02d:%02d,%03d" % (h, m, s, ms)


def write_srt(entries, srt_path):
    """entries: [(start_sec, end_sec, text)]"""
    parts = []
    n = 0
    for start, end, text in entries:
        t = (text or "").strip()
        if not t:
            continue
        n += 1
        if end <= start:
            end = start + 1.0
        parts.append("%d\n%s --> %s\n%s\n" % (n, _srt_time(start), _srt_time(end), t))
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    return srt_path


def _ass_time(sec):
    if sec < 0:
        sec = 0
    cs = int(round((sec - int(sec)) * 100))
    if cs == 100:
        sec += 1
        cs = 0
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    return "%d:%02d:%02d.%02d" % (h, m, s, cs)


def write_ass(entries, ass_path, cfg, width=0, height=0):
    """entries: [(start_sec, end_sec, text)]，生成 ASS 字幕（显式声明 PlayResX/Y，边距和折行才生效）。

    width/height 不传时取 cfg 里的成片画幅：此前恒为 1920x1080，
    竖屏（1080x1920）或 720p 成片的字幕坐标系与实际画幅对不上，位置与字号都会偏。
    """
    width = int(width or 0) or int(cfg.get("width") or 1920)
    height = int(height or 0) or int(cfg.get("height") or 1080)
    script = cfg.get("subtitle_script", "simplified")
    font = subtitle.font_name(script)
    size = int(cfg.get("subtitle_size", 48) or 48)
    # 中文笔画密、同样字号观感偏小 → 按比例放大（以用户设置为基准）。
    # 此前是直接覆写成 72/56，用户在设置页调「字幕字号」完全不生效。
    if cfg.get("tts_lang", "EN") == "ZH":
        size = max(1, int(round(size * 1.5)))
    outline = int(cfg.get("subtitle_outline", 1))
    margin_v = int(cfg.get("subtitle_margin_v", 56))
    margin_lr = int(cfg.get("subtitle_margin_lr", 192))
    if margin_v < 0:
        margin_v = 0
    if margin_lr < 0:
        margin_lr = 0

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: %d\n"
        "PlayResY: %d\n"
        "ScaledBorderAndShadow: yes\n"
        "WrapStyle: 2\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,%s,%d,&H00FFFFFF,&H64000000,&H00000000,0,0,0,0,100,100,0,0,1,%d,0,2,%d,%d,%d,1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        % (width, height, font, size, outline, margin_lr, margin_lr, margin_v)
    )

    lines = [header]
    for start, end, text in entries:
        t = (text or "").strip()
        if not t:
            continue
        if end <= start:
            end = start + 1.0
        # ASS 里换行用 \N（自动折行由 libass 按 WrapStyle=2 处理）
        t = t.replace("\n", " ").replace("\r", " ")
        t = subtitle.to_script(t, script)
        lines.append("Dialogue: 0,%s,%s,Default,,0,0,0,,%s\n"
                     % (_ass_time(start), _ass_time(end), t))
    with open(ass_path, "w", encoding="utf-8-sig") as f:
        f.write("".join(lines))
    return ass_path


def subtitle_timeline(shots, transition, t_dur, cfg=None):
    """
    根据镜头净配音时长与转场，计算每条字幕在最终成片上的 (start,end,text)。
    shots: 已完成、含 audio_duration / segment_duration 的 Shot 列表。
    有转场时每个接缝重叠 t_dur 秒。
    一行 CSV 对应一条字幕（不按标点断句）；太长由 libass 自动折两行。
    字幕中不显示标点符号。
    """
    # 去掉字幕里的所有标点符号
    PUNCT_TO_REMOVE = "。！？；，、：….,!?;:"
    def _clean_text(t):
        for ch in PUNCT_TO_REMOVE:
            t = t.replace(ch, "")
        return t.strip()

    entries = []
    cursor = 0.0
    t = float(t_dur) if transition and transition != "none" else 0.0
    n = len(shots)
    for i, s in enumerate(shots):
        start = cursor
        dur = max(0.2, float(s.audio_duration))
        # 字幕只覆盖配音净时长，接缝处的留白里字幕会提前消失、下一句又还没出现，
        # 观感上是"字幕断一截"。这里补一小段尾巴（上限 0.5s）把接缝接上，
        # 补到下一句真正开始为止，绝不越界到下一句之上。
        seg = float(s.segment_duration) or float(s.audio_duration)
        if i < n - 1:
            gap = max(0.0, seg - t - dur)      # 本镜末尾的留白（扣掉转场重叠）
        else:
            gap = max(0.0, seg - dur)         # 末镜：留白就是它的收尾
        end = start + dur + min(gap, SUBTITLE_TAIL_PAD)
        text = _clean_text(s.text.strip())
        if text:
            entries.append((start, end, text))
        cursor += max(0.0, seg - t) if i < n - 1 else seg
    return entries


# ----------------------------------------------------------------------
# 总拼接
# ----------------------------------------------------------------------
def _concat(seg_paths, out_path, cfg=None, target_dur=None):
    # 需要掐掉句末多余留白时不能走流复制（-c copy 改不了时长），
    # 直接按目标时长重编码。
    if target_dur:
        w, h, _fps = _canvas(cfg)
        d = float(target_dur)
        fc = ("[0:v]trim=0:%.3f,scale=%d:%d:force_original_aspect_ratio=disable,"
              "setsar=1,fps=%d[v];[0:a]atrim=0:%.3f,asetpts=PTS-STARTPTS[a]"
              % (d, w, h, _fps, d))

        def _build(venc):
            return [get_ffmpeg_exe(), "-y", "-i", seg_paths[0],
                    "-filter_complex", fc,
                    "-map", "[v]", "-map", "[a]"] + venc + [
                   "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                   "-ar", "48000", "-ac", "2", out_path]

        _encode_cmd(_build, cfg, what="裁剪拼接")
        return
    seg_dir = os.path.dirname(os.path.abspath(seg_paths[0]))
    lst = os.path.join(seg_dir, "concat_list.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for p in seg_paths:
            name = os.path.basename(os.path.abspath(p))
            f.write("file '%s'\n" % name.replace("'", "'\\''"))
    try:
        _run([get_ffmpeg_exe(), "-y", "-f", "concat", "-safe", "0",
              "-i", lst, "-c", "copy", out_path])
        total = sum(get_duration(p) for p in seg_paths)
        final = get_duration(out_path)
        if abs(final - total) <= 2.0 and final > 0:
            return
        raise VideoError("流复制时长异常")
    except VideoError:
        w, h, _fps = _canvas(cfg)
        vf = ("scale=%d:%d:force_original_aspect_ratio=disable,setsar=1"
              % (w, h))

        def _build(venc):
            return [get_ffmpeg_exe(), "-y", "-f", "concat", "-safe", "0",
                    "-i", lst, "-vf", vf] + venc + [
                   "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                   "-ar", "48000", "-ac", "2", out_path]

        _encode_cmd(_build, cfg, what="重拼接")


# 字幕尾部最多向接缝延长多少秒（把句间留白处的字幕空档接上）
SUBTITLE_TAIL_PAD = 0.5

# 单次 xfade 合并最多吃多少个镜头。ffmpeg 命令行有 32767 字符上限（Windows
# CreateProcess），而 _xfade_concat 的滤镜图是 O(n) 增长的：n 个镜头时
# filter_complex 约 300n 字符、-i 参数约 76n 字符。n=224 时整条命令约 8.3 万字符，
# 必然触发 WinError 206「文件名或扩展名太长」。分批合并把单次规模压到常数级。
#
# ⚠️ 为什么是 3 而不是 16（2026-10-03 死机根因）：
# 串行 xfade 的内存代价随**路数**线性暴涨，与时长几乎无关。实测（1080p）：
#   2 路 1.8 GB → 6 路 6.8 GB → 10 路 11.9 GB → 14 路 17.2 GB（每路 8 秒）
#   14 路、每路 77 秒（真实现场批次文件）→ 峰值 24,958 MB
#   同机可用内存被压到 1 MB、占用率 99% → Windows 开始疯狂换页，
#   桌面合成器拿不到内存 → 表现就是「鼠标偶尔动一下、整机失去响应、只能冷启动」。
# 原因：n 路 = n-1 级嵌套 xfade，第 i 级要缓存前 i 路的累计画面。
#
# ⚠️ 为什么是 3 而不是 4（2026-10-03 流复制改造）：
# 批内除了 X_CHUNK 个镜头，还要额外带一路「上一镜最后 t_dur 秒」用来在批边界
# 上补转场（见 XFADE_HEAD），所以单条命令的等效路数是 X_CHUNK + 0.15 左右
# （补进来的那一路只有 t_dur≈0.6 秒，缓存量可忽略，不是整整一路）。
# 取 3 → 等效约 3.15 路，比曾经打算用的 4 路更保守，峰值内存更低。
#
# ⚠️ 只允许存在这一个常量。曾经同时存在「分批 16 / 汇合 4」两个不同粒度，
# 且终止条件只认小的那一个，导致「分批 16 镜 → 汇合 14 路」的假分批：
# 分批做了，汇合那一步照样 14 路串行 xfade 爆内存，
# 这是 2026-10-03 整机假死的直接成因。改粒度时务必全链路一起改。
X_CHUNK = 3

# 批边界的转场靠「上一镜最后 t_dur 秒」这一路补出来（XFADE_HEAD）。
# 这是流复制方案成立的前提：上层用 -c copy 拼接，不做任何 xfade，
# 若批与批之间没有转场，224 镜就会从 223 个转场退化到 168 个（55 处硬切）。
#
# 为什么这样补是**等价**的：xfade 在 duration 结束之后输出 100% 新流，
# 所以第 k-1 批输出的最后 t_dur 秒，内容上就等于「最后一个镜头的末 t_dur 秒」。
# 把它单独拉出来，与第 k 批首镜再做一次同样的 xfade，
# 得到的画面与原来「镜 k-1 → 镜 k」直接转场完全一致，且只多编一次。
# 依据：ffmpeg 文档对 xfade 的定义 —— offset + duration 之后为纯新输入流。
XFADE_HEAD = True



def _plan_trim(shots, max_tail, transition_dur=0.0):
    """算出每个镜头该保留多少秒（掐掉多出来的句末留白）。

    为什么需要这一步：句末留白是**生成时**就烤进 segment 文件的。老版本默认
    每镜留 1.0 秒（中文 1.2 秒），而 TTS 音频自身尾部已有约 0.34 秒静音，
    两者叠加后每句之间有 1.6~1.9 秒空白，听感上"一句一顿"。
    只改配置默认值救不了**已生成**的片段，所以合并时按 audio_duration 反算
    目标时长：只保留 max_tail 秒留白，多余部分在拼接阶段裁掉。

    max_tail 的语义是「**转场之外**额外留的缓冲」，因此必须给转场留出空间：
    acrossfade d=transition_dur 会从相邻两镜各借 transition_dur 秒做重叠，
    若裁到 audio_duration + 0，这段重叠就只能从**正在说话的声音**里借，
    几百个镜头累计会吞掉大量语音（实测 224 镜、0.6 秒转场 ≈ 134 秒）。
    所以这里至少保留 transition_dur + 一点余量。

    返回 [目标时长 or None]。None 表示该镜无需裁剪。
    """
    floor = max(0.0, float(transition_dur)) + 0.15   # 转场重叠 + 安全余量
    keep = max(float(max_tail), floor)
    plan = []
    for s in shots:
        seg = float(s.segment_duration or 0.0)
        aud = float(s.audio_duration or 0.0)
        if seg <= 0:
            plan.append(None)
            continue
        # audio_duration 缺失时（旧片段/断点续跑未回填）无从判断，保守不裁
        if aud <= 0:
            plan.append(None)
            continue
        target = aud + keep
        plan.append(target if target < seg - 0.05 else None)
    return plan


def _norm_trim(v):
    """把 trim 描述统一成 (start, end)；None/0 表示不裁。

    原本 trim 只是一个「目标结束时间」（0 到该值），流复制改造后批边界的
    头部片段需要「从中间某处开始」，所以扩展成 (start, end) 形式。
    传单个数字时按旧语义解析成 (0, 数字)，保持向后兼容。
    """
    if not v:
        return None
    if isinstance(v, (tuple, list)):
        a, b = float(v[0]), float(v[1])
        return (a, b) if b - a > 0.01 else None
    return (0.0, float(v))


def _probe_sig(path):
    """提取一个中间批次的流参数指纹，判断能否安全走 -c copy 拼接。

    concat demuxer + -c copy 要求各片段的编码器、分辨率、帧率、像素格式、
    音频采样率与声道数**完全一致**，否则拼接出的成片会花屏/音频错乱。
    合并阶段所有批次都由同一个 _xfade_batch 用同一套参数生成，理论上必然一致；
    这里做校验是**兜底**：万一某批因 GPU 回落等原因参数变了，就退回重编码。

    任何一项探测不到就返回 None，调用方按「不能 copy」处理。
    """
    exe = get_ffmpeg_exe()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        p = subprocess.run([exe, "-hide_banner", "-i", path],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           creationflags=flags, timeout=60)
    except Exception:
        return None
    text = p.stdout.decode("utf-8", errors="ignore")
    pats = (
        (r":\s*Video:\s*([A-Za-z0-9_]+)", "vcodec"),
        (r",\s*(yuv[A-Za-z0-9]+)\(", "pix_fmt"),
        (r",\s*(\d{3,5})x(\d{3,5})", "size"),
        (r",\s*([\d.]+)\s+fps", "fps"),
        (r":\s*Audio:\s*([A-Za-z0-9_]+)", "acodec"),
        (r",\s*(\d+)\s*Hz", "hz"),
        (r",\s*\d+\s*Hz,\s*([a-z0-9.()]+)\s*,", "channels"),
    )
    sig = []
    for pat, key in pats:
        m = re.search(pat, text)
        if not m:
            return None
        sig.append(key + "=" + "|".join(g for g in m.groups() if g))
    return tuple(sig)


def _count_frames(path, fps=25):
    """数一个中间批次的视频帧数。用于把汇合后的音频精确对齐到视频总长。"""
    exe = get_ffmpeg_exe()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        p = subprocess.run([exe, "-hide_banner", "-i", path,
                            "-map", "0:v:0", "-f", "null", "-"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           creationflags=flags, timeout=300)
    except Exception:
        return 0
    m = re.findall(r"frame=\s*(\d+)", p.stdout.decode("utf-8", errors="ignore"))
    return int(m[-1]) if m else 0


def _concat_copy(seg_paths, out_path, fps=None):
    """把参数一致的中间批次拼接（视频零重编码，音频重编码一次以对齐时间轴）。

    ⚠️ `fps` 必须是**可选参数**。2026-10-04 上午踩过一次：调用方所在的
    `_xfade_concat` 作用域里根本没有 `fps` 这个名字（`fps` 是
    `_xfade_batch` 里 `w, h, fps = _canvas(cfg)` 的局部变量，两个函数
    各自独立），日志写成 `_concat_copy(parts, out_path, fps)` 后，
    224 镜全部编码完成、走到最后汇合这一步直接
    `NameError: name 'fps' is not defined`，整批 27 分钟白跑。
    所以这里**不信任调用方传值**：为 None 时自己探测，
    探测失败再回落到 25。

    这是 2026-10-03 之后的最优解：原先递归的每一层汇合都要重新跑一遍
    n 路串行 xfade，总编码量 = 层数 × 成片时长（X_CHUNK 越小层数越多，
    4 时是 4 倍成片时长）。改成只在最底层做带转场编码、上层汇合只处理音频后，
    视频编码量降到 1 倍，内存峰值也只剩最底层那一批。

    ⚠️ 音频**必须重编码**，这是 2026-10-04 修「成片里混进别的配音」的真凶：
    原来这里用 concat **demuxer** + `-c copy` 纯字节流拼接，而每批是
    **独立编码**的 AAC，各自带 **1024 个采样的编码器 priming 样本**。
    demuxer 只按容器声明的时长推进时间戳，完全不识别 priming，
    每批边界因此稳定多出 1024 采样（= 0.0213 秒），**逐批线性累积**。
    最小规模实测：3 批 -> 3072 采样 = 0.0640 秒，**不多不少正好一批一个 AAC 帧**。
    现场 74 批累积 1.58 秒，叠加批内固定延迟后成片音频比视频长 **2.285 秒**。
    后果是每一镜的配音都比画面/字幕晚一点、越到后面越晚：
      第 1 镜 +0.01 秒 ... 第 100 镜 +1.11 秒 ... 第 224 镜 +2.35 秒
    （用源配音当指纹逐镜定位实测，误差随镜号线性增长）。
    听感正是用户描述的「同一时刻有两个人声在讲不同内容」——
    画面走到第 N 镜时，播的却是第 N-2、N-3 镜的语音。

    为什么不用 concat filter（曾尝试并放弃）：
    `concat=n=N:v=1:a=1` 是滤镜，输出流不能再 `-c copy`，
    ffmpeg 直接报 "Streamcopy requested for output stream fed from a
    complex filtergraph"，那样连视频都要重编码，白白丢掉流复用的收益。

    现在的做法：视频 `-c:v copy` 零成本，音频过一遍
    `atrim` + AAC 重编码 —— 重编码天然丢弃 priming 样本，
    再用 atrim 把总长钉死到「视频总帧数 / fps」，两流严格等长。
    实测 3 批：修复前 +0.053 秒 -> 修复后 -0.011 秒（不足 1/90 秒）。
    """
    n = len(seg_paths)
    if n < 2:
        _concat(seg_paths, out_path, cfg=None)
        return

    # fps 自给自足：调用方可能拿不到（作用域隔离），或传了 None。
    # 探测批次文件真实的帧率，而不是猜 —— 猜错会让 atrim 长度算错，
    # 音频又会比视频长/短一截，正是本次要修的那个病。
    if not fps or float(fps) <= 0:
        fps = _probe_fps(seg_paths[0]) or 25.0
    try:
        fps = float(fps)
    except (TypeError, ValueError):
        fps = 25.0
    if fps <= 0:
        fps = 25.0

    frames = sum(_count_frames(p, fps) for p in seg_paths)
    want = (frames / fps) if frames > 0 else 0.0
    if want <= 0:
        # 一帧都没数出来（探测被环境打断等），绝不能把音频当流复制 ——
        # 那正是 priming 累积的成因。此时退回纯流复制之外的路径：
        # 用容器声明的总时长兜底，至少不引入新的错位。
        want = sum(get_duration(p) for p in seg_paths)

    list_path = os.path.abspath(out_path) + ".concat.txt"
    tmp_dir = os.path.dirname(list_path)
    if tmp_dir:
        os.makedirs(tmp_dir, exist_ok=True)
    try:
        with open(list_path, "w", encoding="utf-8") as f:
            for p in seg_paths:
                # concat demuxer 的单引号需要转义，路径分隔符统一用正斜杠
                f.write("file '%s'\n" % p.replace("\\", "/").replace("'", "'\\''"))
        cmd = [get_ffmpeg_exe(), "-y", "-f", "concat", "-safe", "0",
               "-i", list_path,
               "-map", "0:v:0", "-c:v", "copy"]
        if want > 0:
            # atrim 钉死音频总长；重编码顺带丢掉各批的 AAC priming 样本
            cmd += ["-map", "0:a:0",
                    "-af", "atrim=0:%.6f,asetpts=PTS-STARTPTS" % want,
                    "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
        else:
            cmd += ["-c", "copy"]
        cmd += ["-movflags", "+faststart", out_path]
        _run(cmd)
    finally:
        try:
            os.remove(list_path)
        except OSError:
            pass


def _xfade_batch(seg_paths, seg_durations, transition, t_dur, out_path, cfg=None,
                 trim=None, log=print, head=None, tail_shave=0.0):
    """合并一小批镜头（调用方保证 <= X_CHUNK 个，另可带一个头部转场片段）。

    滤镜图写入脚本文件用 -filter_complex_script 传入：即使调用方忘了分批，
    也不会再因为滤镜图过长撑爆命令行。
    trim: 与 seg_paths 等长的列表，元素为目标时长或 (start, end) 或 None（不裁）。
    head: (path, start, dur) —— 在本批最前面额外插入一路「上一镜末 dur 秒」，
          与本批首镜做 xfade，用来在**批边界**上补出转场（上层是 -c copy，
          没有 xfade 可用）。传 None 表示本批不需要头部转场。
    tail_shave: >0 时把本批**最后一镜**的末尾再砍掉这么多秒，
          腾出的时间正好由下一批的 head 片段接上（否则接缝处会重复一段画面）。
    """
    seg_paths = list(seg_paths)
    seg_durations = list(seg_durations)
    trim = list(trim) if trim else None

    # ---- 头部转场片段：作为额外的第 0 路输入插到最前面 ----
    # trim 列表同步左移一格（原来的第 i 镜变成第 i+1 路），头部片段自带区间。
    # 注意原 trim 可能是 None（整片不裁），此时必须补一串 None 占位，
    # 否则 trim 比 seg_paths 短，后面按索引取会越界。
    #
    # ⚠️ 端点必须与滤镜里 %.3f 的写法**完全一致**（都先 round 到毫秒）。
    # 若这里给的是未量化的 (h_start, h_start+h_dur)，而滤镜按四舍五入后的
    # 毫秒值执行，两者会差最多 1 毫秒；首镜 offset = eff[0] - t 也就跟着偏，
    # 逐镜累积后批边界转场会错位。2026-10-04 修。
    if head:
        h_path, h_start, h_dur = head[0], float(head[1]), float(head[2])
        h_q0 = round(h_start, 3)
        h_q1 = round(h_start + h_dur, 3)
        n_orig = len(seg_paths)
        seg_paths.insert(0, h_path)
        seg_durations.insert(0, h_dur)
        trim = [(h_q0, h_q1)] + (list(trim) if trim else [None] * n_orig)

    n = len(seg_paths)
    w, h, fps = _canvas(cfg)
    t = float(t_dur)

    # 时长必须可信。ffmpeg 对不合法的 xfade offset **不报错**，
    # 会把后续输入全落在 offset 之前，静默输出「最后一帧冻结」的成片：
    # 容器时长看着正常（靠拉伸），实际画面只有开头一点点。
    # 实测 224 镜时因此产出 10.2 秒画面却标称 290 秒的坏片。
    for i, d in enumerate(seg_durations):
        if not d or d <= 0:
            raise VideoError(
                "第 %d 个镜头缺少有效时长（segment_duration=%.3f），"
                "无法计算转场位置。请重新生成该镜头或改用「无转场」合并。"
                % (i + 1, d))
    if t <= 0:
        raise VideoError("转场时长必须大于 0，当前为 %.3f" % t)

    fc = []
    # 统一成 (start, end) 列表；最后一镜还要为下一批的 head 片段让出 tail_shave 秒
    norm = [_norm_trim(trim[i]) if trim else None for i in range(n)]
    if tail_shave and tail_shave > 0 and n > 0:
        # 末镜要让出末尾 tail_shave 秒给下一批的 head 片段。
        # 坑：norm[-1] 可能是 None（该镜本来不裁），此时若直接跳过，
        # 让出的时长就丢了 —— 每多一批，成片就长 t_dur 秒（实测 3 批多 1.2 秒），
        # 而且接缝处会重复一段画面。必须用 seg_durations 兜底出一个上界。
        last = norm[-1] or (0.0, float(seg_durations[-1]))
        new_end = last[1] - float(tail_shave)
        if new_end - last[0] > 0.05:
            norm[-1] = (last[0], new_end)
    for i in range(n):
        vpre = ""
        apre = ""
        if norm[i]:
            # 视频/音频都按同一区间裁，保证音画同步
            vpre = "trim=%.3f:%.3f," % norm[i]
            apre = "atrim=%.3f:%.3f," % norm[i]
        fc.append("[%d:v]%sscale=%d:%d:force_original_aspect_ratio=disable,setsar=1,settb=AVTB,setpts=PTS-STARTPTS,fps=%d,format=yuv420p[v%d]"
                  % (i, vpre, w, h, fps, i))
        fc.append("[%d:a]%saresample=48000,asetpts=PTS-STARTPTS[a%d]" % (i, apre, i))

    # 裁剪后的实际时长用于推算 xfade offset。
    # 必须先量化到 3 位小数：**滤镜里写的是 trim=%.3f**，ffmpeg 实际执行的
    # 就是四舍五入后的毫秒值。若 eff 用未量化的浮点（如 2.3499999），
    # 与实际执行的 2.350 就差 0.1 毫秒，逐镜累积后音频摆位会与画面错开。
    def _q(v):
        return round(float(v), 3)
    eff = [(_q(norm[i][1]) - _q(norm[i][0])) if norm[i]
           else _q(seg_durations[i]) for i in range(n)]
    # head 片段的时长**按设计就等于 t_dur**（首镜的 offset = eff[0] - t = 0，
    # 正是批边界转场的位置）。但它的区间是 (h_start, h_start + h_dur) 还原出来的，
    # 浮点减法会把 0.30 变成 0.2999999999999998 —— 于是 t > eff[0] 成立，
    # 凭空报出「转场时长 0.30 秒超过最短镜头 0.30 秒」这种自相矛盾的错。
    # 2026-10-04 实测：prev_end 从 1.0 到 201.0 共 4000 个取值，
    # 其中 **2038 个**会触发（prev_end=2.35 起就出现）。
    # 所以 head 的时长直接用 h_dur，不走减法还原。
    head_len = None
    if head:
        head_len = float(head[2])
        eff[0] = head_len

    # 转场不能长于任何一镜，否则 offset 会算成负数。
    # head 不参与比较：它是人为切出来的 t_dur 长片段，本就该等于 t_dur。
    # 留 1e-6 容差，吸收浮点误差。
    real_eff = eff[1:] if head else eff
    shortest = min(real_eff) if real_eff else t
    EPS = 1e-6
    if n > 1 and t > shortest + EPS:
        raise VideoError(
            "转场时长 %.2f 秒超过最短镜头 %.2f 秒，会导致画面错位。"
            "请把转场时长调小（建议不超过 %.2f 秒）。" % (t, shortest, shortest / 2))

    # ---- 音频：按视频的 offset 显式摆位，再做互补淡入淡出后混合 ----
    # 为什么不用链式 acrossfade：它只能对齐到「前一镜末尾」，且混合过的音轨
    # 再次取末尾 t 秒时比例错乱，实测每处接缝音频比视频短 0.43 秒，
    # 16 镜就差 6.4 秒、224 镜差 90 秒 —— 表现为音画不同步。
    # 改为 adelay 把每段摆到与画面完全相同的位置，长度严格对齐。
    #
    # ⚠️ 但 amix 绝不能直接求和（2026-10-04 修复「夹杂第二层配音」）：
    # normalize=0 的语义是**相加**。转场时前后两段的音频在时间上重叠 t 秒，
    # 求和等于两段配音同时满音量播放，能量凭空 +6 dB。实测接缝处
    # mean_volume 从 -20.7 dB 跳到 -17.7 dB、max 从 -17.4 跳到 -12.5 dB，
    # 224 镜就有 223 处这种叠加，听感是「有一条音轨里还夹着另一条配音」。
    # 正确做法与 acrossfade 等价：显式摆位 + 每段在重叠窗口内做互补的
    # 淡出/淡入（幅度线性互补，重叠区功率恒定，不会叠加）。
    step_v = "v0"
    cum = eff[0]
    for j in range(1, n):
        out_v = "vx%d" % j
        offset = cum - t
        fc.append("[%s][v%d]xfade=transition=%s:duration=%.3f:offset=%.3f[%s]"
                  % (step_v, j, transition, t, offset, out_v))
        step_v = out_v
        cum += eff[j] - t
    total = cum                      # 视频轨总长，音频按它对齐

    a_labels = []
    pos = 0.0
    for i in range(n):
        if i == 0:
            pos = 0.0
        else:
            pos = pos + eff[i - 1] - t
        cur = "a%d" % i
        # 互补淡化：第 i 段若后面还有第 i+1 段，重叠窗口是「本段末 t 秒」，
        # 就在该窗口内线性淡出；若前面有第 i-1 段，重叠窗口是「本段首 t 秒」，
        # 就在该窗口内线性淡入。两段在同一窗口内一增一减、幅度互补，
        # 重叠区总功率≈恒定，既不叠加也不出现音量塌陷。
        # 首段不淡入、末段不淡出 —— 那两个窗口不存在，
        # 若强行加会让整片开头/结尾凭空出现一段渐入渐出。
        #
        # ⚠️ afade 挂在 adelay **之前**，此刻时间轴还是该段自己的 0 基，
        # 所以 st 必须用段内坐标（淡入 st=0，淡出 st=eff[i]-t），
        # 写成最终时间轴位置会整体错位。
        fade_chain = []
        if i > 0:
            fade_chain.append("afade=t=in:st=0:d=%.3f" % t)
        if i < n - 1:
            fade_chain.append("afade=t=out:st=%.3f:d=%.3f" % (eff[i] - t, t))
        if fade_chain:
            fc.append("[%s]%s[%s]" % (cur, ",".join(fade_chain), "af%d" % i))
            cur = "af%d" % i
        delay_ms = int(round(max(0.0, pos) * 1000))
        if delay_ms > 0:
            # ⚠️ 必须写 adelay=%d:all=1，绝不能写 adelay=%d|0（2026-10-04 下午
            # 「成片里有第二条声音轨」事故的根因）。adelay 的 delays 参数语义是
            # **每个声道一个毫秒数，用 | 分隔**：adelay=1500|0 的意思是
            # 「左声道延迟 1500ms、右声道延迟 0ms」，不是「延迟 1500ms」。
            # 片段音频是立体声（make_segment 恒 -ac 2），于是批内所有需要
            # 摆位的镜头（第 2/3 镜）右声道全被钉在批起点 t=0 ——
            # 听感是左耳正常、右耳每批开头 3~4 句配音同时播放。
            # 实测取证（tests/diag_two_tracks.py，对 224 镜成片）：
            #   Pearson(L,R) = 0.31（双单声道应≈1.0）；
            #   右声道 59% 时间无声，批起点 0-6 秒能量是左声道 1.59 倍；
            #   第 2/3 镜配音在右声道的 ZNCC 峰全部落在批首镜位置（应为自身位置）。
            # all=1 把同一个延迟应用到**所有**声道，与声道数无关
            # （mono/立体声/多声道全对）。ffmpeg >= 4.2 支持，随包 7.1 没问题。
            fc.append("[%s]adelay=%d:all=1[ap%d]" % (cur, delay_ms, i))
            a_labels.append("ap%d" % i)
        else:
            a_labels.append(cur)
    if n > 1:
        fc.append("%s amix=inputs=%d:duration=longest:normalize=0,"
                  "alimiter=limit=0.95:level=disabled:latency=1,"
                  "atrim=0:%.3f[aout]"
                  % ("".join("[%s]" % x for x in a_labels), n, total))
    else:
        # level=disabled 同理：默认 level=true（自动电平）会把限幅后的信号
        # 重新拉回满幅，等于抵消限幅。实测两路 -2.7 dB 配音相加 = +1.6 dB
        # （成片实测 Peak +1.59 dB，数学完全闭合），limit=0.95 根本拦不住。
        fc.append("[a0]alimiter=limit=0.95:level=disabled:latency=1[aout]")

    # ---- 音频必须**逐帧对齐**到视频（2026-10-04 修「别的配音混进来」真凶）----
    #
    # 实测（现场 224 镜成片）：视频流 1066.600 秒、音频流 1068.885 秒，
    # 音频比视频长 **2.285 秒**；用源配音当指纹逐镜定位，每镜语音在成片里
    # 的实际位置比字幕起点晚 +0.01 ~ +2.35 秒，**线性累积**
    # （第 1 镜 +0.01、第 100 镜 +1.11、第 224 镜 +2.35）。
    # 听到的效果正是「同一时刻有两个人声在讲不同内容」——
    # 画面/字幕走到第 N 镜时，播的却是第 N-2、N-3 镜的语音。
    #
    # 根因：`_concat_copy` 用 concat demuxer 逐字节流拼接，而每批是
    # **独立编码**的 AAC，各自带 **1024 个采样的编码器 priming 样本**。
    # concat demuxer 只按容器声明的时长推进时间戳，不识别 priming，
    # 于是每批边界稳定多出 1024 采样。最小规模实测：
    #   3 批 -> 3 x 1024 = 3072 采样 = 0.0640 秒，**不多不少正好一个 AAC 帧**。
    # 现场 74 批 x 0.0213 秒 = 1.58 秒，叠加批内 alimiter 的固定延迟后
    # 就是实测的 2.285 秒。
    #
    # 修法：让**每批输出**的音频采样数严格等于「视频帧数 / fps * 48000」，
    # 且音频落在视频流起始的同一时刻。priming 样本被 atrim 裁掉后，
    # 每批的音视频时长完全相等，批边界不再累积误差。
    # 不能只在汇合后修 —— 那样 74 批的 priming 已经各自插进流里了。
    frames = int(round(total * fps))
    want_s = frames / float(fps)
    # 视频侧不需要再加 asetpts：每路输入处已经做过 setpts=PTS-STARTPTS，
    # xfade 链的输出时间戳本来就是干净的。视频靠 -frames:v 锁帧数对齐。
    fc = fc[:] + ["[aout]atrim=0:%.3f,asetpts=PTS-STARTPTS[aout2]" % want_s]
    cmd_extra_frames = frames
    step_a = "aout2"

    # 滤镜图里有 200+ 个滤镜，写进文件传参，命令行只留 -i
    fc_file = os.path.abspath(out_path) + ".fc.txt"
    tmp_dir = os.path.dirname(fc_file)
    if tmp_dir:
        os.makedirs(tmp_dir, exist_ok=True)
    try:
        with open(fc_file, "w", encoding="utf-8") as f:
            f.write(";".join(fc))
        venc, vdesc = _venc_args(cfg, log=log, force_cpu=True)
        # 编码器标识由调用方 _log_batch_encoder 统一打印（含批次序号），
        # 这里不重复输出。GPU 失败的回落提示才在本层打印，因为它属于异常路径。
        cmd = [get_ffmpeg_exe(), "-y"]
        for p in seg_paths:
            cmd += ["-i", p]
        cmd += ["-filter_complex_script", fc_file,
                "-map", "[%s]" % step_v, "-map", "[%s]" % step_a]
        # -frames:v 锁死视频帧数：fps 滤镜会按 fps=25 对时长做舍入，
        # 不锁死的话每批可能多出/少掉一帧，批边界又会攒下误差。
        # 音频侧已经用 atrim 对齐到 frames/fps，两流严格等长。
        cmd += venc + ["-pix_fmt", "yuv420p",
                       "-frames:v", str(cmd_extra_frames),
                       "-c:a", "aac", "-b:a", "192k",
                       "-ar", "48000", "-ac", "2", out_path]
        try:
            _run(cmd)
        except VideoError:
            # GPU 编码在个别驱动上会中途失败，回落到 CPU 保证能出片
            if venc[1] != "libx264":
                log("  GPU 编码失败，自动回落到 CPU 重新编码本批")
                i = cmd.index("-c:v")
                j = cmd.index("-pix_fmt")
                cmd[i:j] = ["-c:v", "libx264", "-preset", "medium", "-crf", "18"]
                _run(cmd)
            else:
                raise
    finally:
        try:
            os.remove(fc_file)
        except OSError:
            pass


def _log_batch_encoder(seg_paths, out_path, cfg, log):
    """记录本批实际使用的编码器（合并阶段恒为 CPU）。

    合并阶段强制走 CPU（force_cpu=True），所以这行日志现在恒为
    "CPU libx264"——它的价值在于**证明**这一点：若哪天日志里出现了 GPU，
    说明有人把 force_cpu 改掉了，那就是死机风险回归。

    仍用 force_cpu 调 _venc_args 而不是写死字符串，是为了与 _xfade_batch
    实际使用的参数保持同源，不会出现「日志说 CPU、实际用 GPU」的错位。
    """
    try:
        _venc, vdesc = _venc_args(cfg, log=lambda *a: None, force_cpu=True)
    except Exception:
        return
    log("  本批编码器：%s（%d 镜 -> %s）"
        % (vdesc, len(seg_paths), os.path.basename(out_path)))


def _xfade_concat(seg_paths, seg_durations, transition, t_dur, out_path,
                  cfg=None, log=print, _depth=0, trim=None):
    """用 xfade 做带转场的合并；镜头多时「单层分批 + 上层流复制」。

    为什么改成单层（2026-10-03）：
    旧实现是递归分批，**每一层汇合都要重跑一遍 n 路串行 xfade**，
    总编码量 = 层数 × 成片时长。粒度从 16 降到 4 解决内存死机后，
    层数从 2 涨到 4，总编码量也跟着翻倍（224 镜、成片约 17.7 分钟：
    2 层 ≈ 2120 秒编码量，4 层 ≈ 4240 秒）。
    现在只在**最底层**做带转场编码，上层用 -c copy 拼字节流：
    总编码量 = 1 × 成片时长，内存峰值也只剩最底层那一批。

    批边界的转场靠 head（上一镜末 t_dur 秒）+ tail_shave（本批末镜让出 t_dur）
    补出来，效果与一次性 xfade 全部镜头完全等价 —— 推导见 XFADE_HEAD 注释。
    若各批参数探测下来不一致（理论上不会），自动退回旧的递归 xfade 汇合。

    trim: 与 seg_paths 等长的目标时长列表（None=不裁），只在第一层生效。
    """
    n = len(seg_paths)
    if n == 1:
        if trim and trim[0]:
            _concat([seg_paths[0]], out_path, cfg, target_dur=trim[0])
        else:
            _concat(seg_paths, out_path, cfg)
        return

    if n <= X_CHUNK:
        # 编码器标识在这里打（而不是在 _xfade_batch 内部），因为调用方才知道
        # 这是第几批。现场若再次整机失去响应，日志里必须能直接看到
        # 「哪一批 + 当时用的 CPU 还是 GPU」——这是判断 GPU 是否相关的硬证据。
        _log_batch_encoder(seg_paths, out_path, cfg, log)
        _xfade_batch(seg_paths, seg_durations, transition, t_dur, out_path, cfg,
                     trim=trim, log=log)
        return

    tmp_dir = os.path.dirname(os.path.abspath(out_path))
    if tmp_dir:
        os.makedirs(tmp_dir, exist_ok=True)
    t0_all = time.time()

    # ---- 先算出每一批的 head / tail_shave（必须先定 head 才能定上一批的 shave）----
    starts = list(range(0, n, X_CHUNK))
    nb = len(starts)
    heads = [None] * nb
    shaves = [0.0] * nb
    if XFADE_HEAD and t_dur and float(t_dur) > 0:
        for bi in range(1, nb):
            prev = starts[bi] - 1
            prev_end = (float(trim[prev]) if (trim and trim[prev])
                        else float(seg_durations[prev]))
            if prev_end - float(t_dur) > 0.05:
                heads[bi] = (seg_paths[prev], prev_end - float(t_dur),
                             float(t_dur))
            else:
                # 上一镜本身比转场还短，撑不起一次转场 —— 该接缝只能是硬切。
                # 不能硬塞：head 会把上一镜的**开头**当结尾用，画面会错位。
                log("  第 %d 镜仅 %.2f 秒，短于转场 %.2f 秒，该接缝无转场（硬切）"
                    % (prev + 1, prev_end, float(t_dur)))
        for bi in range(nb - 1):
            if heads[bi + 1] is not None:
                shaves[bi] = float(t_dur)

    parts = []
    try:
        for bi, start in enumerate(starts):
            chunk = list(seg_paths[start:start + X_CHUNK])
            chunk_durs = list(seg_durations[start:start + X_CHUNK])
            chunk_trim = list(trim[start:start + X_CHUNK]) if trim else None
            p = os.path.join(tmp_dir, "_xfpart%d_%04d.mp4" % (_depth, start))
            # 记录本批起点时间与已用时：现场死机时日志停在某批中途，
            # 靠这条时间戳能反推卡在哪一批、当时已跑了多久。
            t0 = time.time()
            log("  [%d 镜] 分批编码 %d-%d/%d（每批 %d 个%s）开始 [%s]"
                % (len(chunk), start + 1, start + len(chunk), n, len(chunk),
                   "，含边界转场头" if heads[bi] else "",
                   time.strftime("%H:%M:%S")))
            _log_batch_encoder(chunk, p, cfg, log)
            _xfade_batch(chunk, chunk_durs, transition, t_dur, p, cfg,
                         trim=chunk_trim, log=log, head=heads[bi],
                         tail_shave=shaves[bi])
            done = start + len(chunk)
            el = time.time() - t0
            eta = el / done * (n - done)
            log("  [%d 镜] 分批编码 %d-%d/%d 完成，用时 %.1f 秒，剩余约 %.0f 秒"
                % (len(chunk), start + 1, done, n, el, eta))
            parts.append(p)

        # ---- 汇合：视频 -c copy 零重编码（音频必须重编码以对齐时间轴），
        #      参数不一致才退回递归 xfade ----
        sig = _probe_sig(parts[0])
        same = bool(sig)
        if same:
            for q in parts[1:]:
                if _probe_sig(q) != sig:
                    same = False
                    break
        if same:
            part_durs = [get_duration(q) for q in parts]
            # ⚠️ 这里**不能**引用 fps：本函数（_xfade_concat）作用域里没有这个名字，
            # `fps` 是 _xfade_batch 里 `w, h, fps = _canvas(cfg)` 的局部变量。
            # 上午就是这么写的，结果 224 镜全部编码完成、走到最后汇合直接
            # NameError: name 'fps' is not defined，27 分钟全白跑。
            # fps 交给 _concat_copy 自己探测（它会读批次文件的真实帧率）。
            log("  %d 个批次参数一致，视频流复制 + 音频重编码对齐汇合"
                % nb)
            t0 = time.time()
            _concat_copy(parts, out_path)
            log("  汇合完成，用时 %.1f 秒（成片 %.1f 秒）"
                % (time.time() - t0, sum(part_durs)))
        else:
            log("  批次参数不一致或探测失败，退回递归 xfade 汇合（更慢但更保险）")
            part_durs = [get_duration(q) for q in parts]
            _xfade_concat(parts, part_durs, transition, t_dur, out_path, cfg,
                          log=log, _depth=_depth + 1)
        log("  全部 %d 镜合并完成，总用时 %.1f 秒" % (n, time.time() - t0_all))
    finally:
        # 成功与失败都清理中间产物，避免输出目录堆满 _xfpart*.mp4。
        # 只删本层自己生成的（parts 里都是本层 _depth 的文件），
        # 上层递归时也会各自清自己的那一份，不会互相误删。
        for p in parts:
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass


def _mix_bgm(main_path, bgm_path, volume, loop, out_path):
    total = get_duration(main_path)
    # 末尾必须限幅：这里是 normalize=0 的求和，主片（实测峰值 -2.7 dB）
    # 加 BGM 必然超过满刻度。alimiter 必须显式 level=disabled ——
    # 默认 level=true（自动电平）会把限幅后的信号重新拉回满幅，
    # 等于抵消限幅，主片峰值越高越明显。
    fc = ("[1:a]%svolume=%.3f,atrim=0:%.3f[bgm];"
          "[0:a][bgm]amix=inputs=2:duration=first:normalize=0,"
          "alimiter=limit=0.95:level=disabled:latency=1,atrim=0:%.3f[aout]")
    loop_filt = "aloop=loop=-1:size=2147483647," if loop else ""
    fc = fc % (loop_filt, float(volume), total, total)
    cmd = [get_ffmpeg_exe(), "-y", "-i", main_path, "-i", bgm_path,
           "-filter_complex", fc, "-map", "0:v", "-map", "[aout]",
           "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
           "-ar", "48000", "-ac", "2", out_path]
    _run(cmd)


def _esc_sub_path(p):
    return p.replace("\\", "/").replace(":", "\\:")


# ----------------------------------------------------------------------
# 透明视频叠加（带 alpha 通道的 mov / webm，循环铺满全片，可设不透明度）
# ----------------------------------------------------------------------
# 支持带 alpha 的容器/编码：qtrle(argb)、ProRes 4444、png 序列 mov、VP9/webm。
# 若素材实际无 alpha 通道，也会原样叠加（此时表现为不透明贴图，由透明度控制淡入程度）。
OVERLAY_POS = {
    "center": "x=(W-w)/2:y=(H-h)/2",
    "top-left": "x=0:y=0",
    "top-right": "x=W-w:y=0",
    "bottom-left": "x=0:y=H-h",
    "bottom-right": "x=W-w:y=H-h",
}
OVERLAY_POS_LABELS = [("center", "居中"), ("top-left", "左上角"), ("top-right", "右上角"),
                      ("bottom-left", "左下角"), ("bottom-right", "右下角")]
# 循环方式：loop=循环铺满全片 / once=只播放一次（播完消失）/ freeze=播完停在最后一帧
OVERLAY_LOOP_LABELS = [("loop", "循环铺满全片"),
                       ("once", "只播放一次（播完消失）"),
                       ("freeze", "播放一次后停在最后一帧")]


def _overlay_loop_mode(cfg):
    """读循环方式（兼容旧版布尔 overlay_loop）。"""
    mode = (cfg.get("overlay_loop_mode") or "").strip()
    if mode in ("loop", "once", "freeze"):
        return mode
    return "loop" if cfg.get("overlay_loop", True) else "once"


def _probe_fps(path):
    """探测视频帧率；探测失败返回 None（由调用方回落到主片 fps）。"""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run([get_ffmpeg_exe(), "-i", path],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              creationflags=flags)
        text = proc.stdout.decode("utf-8", errors="ignore")
        m = re.search(r"(\d+(?:\.\d+)?)\s*fps", text)
        if m:
            v = float(m.group(1))
            return v if 1.0 <= v <= 240.0 else None
    except Exception:
        pass
    return None


def _overlay_video(main_path, mov_path, cfg, out_path, log=print):
    """把带透明通道的视频叠加到主片上。

    - alpha 由 colorchannelmixer=aa=<opacity> 统一缩放；
    - 循环方式（overlay_loop_mode）：
        loop   = 短素材循环铺满全片（loop + setpts 重算时间戳）；
        once   = 只播一次，播完后叠加层消失（overlay eof_action=pass）；
        freeze = 播完后停在最后一帧（tpad=stop_mode=clone 克隆末帧到片尾）；
    - 素材通常无音轨，叠加时保持主片音轨不变（-c:a copy）。
    """
    total = get_duration(main_path)
    # 叠加层尺寸只跟 overlay_scale（相对原素材）有关，与画布 width/height 无关，
    # 所以这里不再读那两个配置项。
    opacity = max(0.0, min(1.0, float(cfg.get("overlay_opacity", 1.0))))
    scale = max(0.01, min(1.0, float(cfg.get("overlay_scale", 1.0))))
    pos = OVERLAY_POS.get(cfg.get("overlay_pos", "center"), OVERLAY_POS["center"])
    mode = _overlay_loop_mode(cfg)
    main_fps = int(cfg.get("fps", 25))

    ov_fps = _probe_fps(mov_path) or main_fps

    chain = ["[1:v]format=rgba"]
    if scale < 0.999:
        chain.append("scale=iw*%.4f:ih*%.4f:flags=lanczos" % (scale, scale))
    if opacity < 0.999:
        chain.append("colorchannelmixer=aa=%.4f" % opacity)
    if mode == "loop":
        # 时间戳从帧号重建，消除循环拼接处的时间跳变
        chain.append("setpts=N/(%.6f*TB)" % ov_fps)
    elif mode == "freeze":
        # 克隆最后一帧直到片尾（流式处理，只占一帧内存）
        chain.append("tpad=stop_mode=clone:stop_duration=%.2f" % (total + 10.0))
    chain.append("setsar=1")
    ov_chain = ",".join(chain)

    fc = ("%s[ov];[0:v][ov]overlay=%s:shortest=0:eof_action=pass"
          ":format=auto[outv]" % (ov_chain, pos))

    def _build(venc):
        cmd = [get_ffmpeg_exe(), "-y", "-i", main_path]
        if mode == "loop":
            # 解封装层无限循环：流式处理、零内存缓存。
            # 不能用 loop 滤镜——它会把整段素材解成帧缓存，35 秒 1080p 约 8GB 直接爆内存。
            cmd += ["-stream_loop", "-1"]
        cmd += ["-i", mov_path,
                "-filter_complex", fc,
                "-map", "[outv]", "-map", "0:a?"] + venc + [
               "-pix_fmt", "yuv420p", "-r", str(main_fps),
               "-t", "%.3f" % total,
               "-c:a", "copy", out_path]
        return cmd

    _encode_cmd(_build, cfg, log=log, what="叠加视频")


def has_alpha(path):
    """判断视频是否带 alpha 通道（qtrle/argb、prores4444、png、webm-vp9 等）。"""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run([get_ffmpeg_exe(), "-i", path],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              creationflags=flags)
        text = proc.stdout.decode("utf-8", errors="ignore")
    except Exception:
        return False
    m = re.search(r"Video:\s*([a-zA-Z0-9_]+)[^\n]*?,\s*([a-zA-Z0-9]+)", text)
    if not m:
        return False
    codec, pix = m.group(1).lower(), m.group(2).lower()
    # pix 形如 argb / rgba / bgra / yuva420p / ya8 / pal8（后接 (progressive) 等修饰）
    if pix.endswith("a") or pix.startswith("yuva") or pix in ("pal8",):
        return True
    return codec in ("qtrle", "prores", "png", "apng", "vp9", "webp", "ffv1")


def _free_bytes(path):
    """取路径所在磁盘的剩余空间（字节）；取不到返回 None。"""
    try:
        p = os.path.abspath(path)
        while p and not os.path.isdir(p):
            np = os.path.dirname(p)
            if np == p:
                break
            p = np
        if not p or not os.path.isdir(p):
            return None
        return shutil.disk_usage(p).free
    except Exception:
        return None


def _total_seconds(seg_paths, limit=400):
    """估算片段总时长（秒）。

    优先用 ffprobe 真实时长；探测不到时**退回文件体积估算**（按 1.1MB/秒
    折算 1080p 码率）。绝不能因为探测失败就返回 0 —— 那会让整个空间预检
    静默失效，盘满时依然跑到一半才卡死。
    """
    total = 0.0
    size_sum = 0
    ok = 0
    n = 0
    for p in seg_paths[:limit]:
        n += 1
        try:
            total += get_duration(p)
            ok += 1
        except Exception:
            try:
                size_sum += os.path.getsize(p)
            except OSError:
                pass
    if ok == 0:
        # 一个都探不到 → 只能用体积估（片段总字节 / 1080p 码率）
        if size_sum <= 0:
            return 0.0
        return size_sum / (1.1 * 1024 * 1024)
    if size_sum > 0 and ok < n:
        # 部分探测成功、部分失败：把失败那部分按体积补进来，避免低估
        total += size_sum / (1.1 * 1024 * 1024)
    return total


def _precheck_space(seg_paths, cfg, base_dir, final_path, log=print):
    """合并前估算所需磁盘空间，不足时**在开始前**报错，别等跑一半卡死。

    之前的做法是跑到一半才发现盘满：ffmpeg 写不进去、进程无响应，用户只看到
    「死机」。这里按画布分辨率与总时长粗估全片体积，并计入中间文件余量。

    经验值：1920x1080 约 1.1 MB/秒（crf18/nvenc cq21 实测 1157 秒 ≈ 800MB），
    再乘 1.6 倍余量覆盖分批中间件与字幕烧录。全片一次只需要「当前 + 下一份」
    两份并存（分步即删后），但保守起见按更宽松的系数提示。
    """
    try:
        total = _total_seconds(seg_paths)
    except Exception:
        total = 0.0
    if total <= 0:
        # 时长与体积都拿不到（片段已被移动/删除）。assemble_final 前面已校验过
        # 文件存在，这里再兜一次：给个保守下限，别在盘满时空跑。
        total = 60.0 * max(1, len(seg_paths)) * 0.5

    w, h, _fps = _canvas(cfg)
    # 每秒字节数：按像素数线性折算，1080p 基准 1.1 MB/s
    per_sec = 1.1 * 1024 * 1024 * (w * h) / (1920.0 * 1080.0)
    need = total * per_sec * 2.2          # 2.2 = 中间文件余量 + 音频 + 安全边界
    free = _free_bytes(base_dir)
    if free is None:
        free = _free_bytes(final_path)
    if free is None:
        return
    if free < need:
        raise VideoError(
            "磁盘空间不足，无法完成合并。\n"
            "  预计至少需要 %.1f GB，当前可用仅 %.1f GB。\n"
            "  成片时长约 %.0f 分钟（%dx%d）。\n"
            "  请清理磁盘，或把「输出目录」改到空间充足的非系统盘后重试。"
            % (need / 1024 ** 3, free / 1024 ** 3, total / 60.0, w, h))
    log("磁盘空间预检通过：预计需 %.1f GB，可用 %.1f GB"
        % (need / 1024 ** 3, free / 1024 ** 3))

    # 输出目录在系统盘时提醒一次：系统盘写满会连累整个系统（页面文件、启动项）
    if os.name == "nt":
        try:
            drv = os.path.splitdrive(os.path.abspath(base_dir))[0].upper()
            if drv == "C:":
                log("提醒：输出目录位于 C 盘（系统盘）。全片合并会持续大量写盘，"
                    "空间紧张或磁盘繁忙时系统可能明显卡顿，建议改用其他磁盘。")
        except Exception:
            pass


def _burn_subtitles(main_path, ass_path, cfg, out_path, log=print):
    vf = "subtitles='%s'" % _esc_sub_path(ass_path)

    def _build(venc):
        return [get_ffmpeg_exe(), "-y", "-i", main_path,
                "-vf", vf, "-map", "0:v", "-map", "0:a"] + venc + [
               "-pix_fmt", "yuv420p", "-c:a", "copy", out_path]

    _encode_cmd(_build, cfg, log=log, what="烧录硬字幕")


def assemble_final(shots, cfg, base_dir, final_path, log=print):
    """
    总装：拼接 → (BGM) → (叠加) → (字幕)。shots 为已完成镜头。
    返回成片时长。
    """
    seg_paths = [s.segment_path for s in shots]
    for p in seg_paths:
        if not os.path.exists(p):
            raise VideoError("缺少镜头文件: %s" % p)

    # 时长兜底：调用方（如「重新合并」按镜号找回片段）可能只填了 segment_path，
    # segment_duration / audio_duration 仍是 0。后续逻辑全靠这两个值：
    #   · segment_duration=0 -> xfade offset 变成负数，ffmpeg 直接报错；
    #   · audio_duration=0   -> 字幕时长全变 0.2 秒、句末留白无法收紧。
    # 与其让下游产出错片，不如在这里补齐（代价只是几次 ffprobe）。
    for s, p in zip(shots, seg_paths):
        if not s.segment_duration or s.segment_duration <= 0:
            try:
                s.segment_duration = get_duration(p)
            except Exception:
                s.segment_duration = 0.0

    # 「只用已有镜头重新合并」传入的临时目录（out_dir/_tmp_seg）可能还不存在，
    # ffmpeg 写输出会直接失败
    os.makedirs(base_dir, exist_ok=True)

    # 空间预检必须在任何 ffmpeg 启动之前，否则空间不足时用户只会看到「死机」
    _precheck_space(seg_paths, cfg, base_dir, final_path, log=log)

    transition = cfg.get("transition", "none")
    t_dur = float(cfg.get("transition_dur", 0.6))
    main1 = os.path.join(base_dir, "_main1.mp4")
    tmp_bgm = os.path.join(base_dir, "_main_bgm.mp4")
    tmp_ov = os.path.join(base_dir, "_main_ov.mp4")
    tmp_sub = os.path.join(base_dir, "_main_sub.mp4")
    temps = (main1, tmp_bgm, tmp_ov, tmp_sub)

    _final_abs = os.path.abspath(final_path)

    def _drop(path):
        """立刻删掉不再需要的中间文件（分步即删，避免多份全片同时占盘）。

        _assemble 每完成一步就调用一次，把上一步产物释放掉。此前四份 1080p
        全片（_main1/_main_bgm/_main_ov/_main_sub）一直堆到全部跑完才在 finally
        里删，224 镜约 1157 秒的成片峰值同时占 3GB 上下，磁盘写入被打满，
        界面看起来像死机。final_path 本身绝不删。
        """
        if not path or os.path.abspath(path) == _final_abs:
            return
        if path in seg_paths:
            return
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass

    try:
        return _assemble(seg_paths, shots, cfg, main1, tmp_bgm, tmp_ov, tmp_sub,
                         transition, t_dur, final_path, log, drop=_drop)
    finally:
        # 成功与失败都要兜底清理残留（分步即删之外的漏网之鱼）
        for tmp in temps:
            if os.path.exists(tmp) and \
                    os.path.abspath(tmp) != _final_abs:
                try:
                    os.remove(tmp)
                except Exception:
                    pass


def _verify_merged(path, log=print):
    """校验合并结果：视频帧数必须撑得起容器标称时长。

    ffmpeg 在 xfade offset 不合法时**不报错**，而是把最后一帧冻结拉到末尾，
    容器时长看着正常（get_duration 能读出正确的秒数），实际画面只有开头一小段。
    实测 224 镜的坏片：标称 290 秒，视频轨只有 256 帧（10.2 秒）。
    这里数一遍真实解码帧数拦住它，否则坏片会被当成成功交付。
    """
    try:
        p = subprocess.run(
            [get_ffmpeg_exe(), "-i", path, "-map", "0:v", "-c", "copy",
             "-f", "null", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        text = p.stdout.decode("utf-8", "ignore")
    except Exception as e:
        log("提醒：无法校验合并结果（%s），请手动播放确认" % e)
        return
    ms = re.findall(r"time=(\d+):(\d+):([\d.]+)", text)
    if not ms:
        return
    h, m, s = ms[-1]
    real = int(h) * 3600 + int(m) * 60 + float(s)
    total = get_duration(path)
    if real <= 0 or total <= 0:
        return
    ratio = real / total
    if ratio < 0.9:
        raise VideoError(
            "合并结果异常：画面只有 %.1f 秒，但成片标称 %.1f 秒"
            "（仅 %.0f%%）。通常是转场时长与镜头时长不匹配导致画面被冻结，"
            "请把「转场时长」调小后重试。"
            % (real, total, ratio * 100))
    # 音画同步校验：两条轨长度必须一致，否则播放到后面配音会越来越滞后
    av = _stream_duration(path, "0:a")
    if av and abs(real - av) > max(1.0, total * 0.02):
        raise VideoError(
            "合并结果音画不同步：画面 %.1f 秒、音频 %.1f 秒（相差 %.1f 秒）。"
            % (real, av, abs(real - av)))
    log("合并校验通过：画面 %.1f 秒 / 成片 %.1f 秒" % (real, total))


def _stream_duration(path, sel="0:v"):
    """取指定流的真实解码时长（秒）。取不到返回 None。"""
    try:
        p = subprocess.run(
            [get_ffmpeg_exe(), "-i", path, "-map", sel, "-c", "copy",
             "-f", "null", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        m = re.findall(r"time=(\d+):(\d+):([\d.]+)",
                       p.stdout.decode("utf-8", "ignore"))
        if not m:
            return None
        h, mm, s = m[-1]
        return int(h) * 3600 + int(mm) * 60 + float(s)
    except Exception:
        return None


def _assemble(seg_paths, shots, cfg, main1, tmp_bgm, tmp_ov, tmp_sub,
              transition, t_dur, final_path, log, drop=None):
    # 实际用于视频的转场时长。字幕必须用**同一个值**推算时间轴：
    # 视频侧可能把 t_dur 收敛成 t_use（受最短镜头限制），若字幕仍按原始
    # t_dur 递推，每个接缝就会多算 (t_dur - t_use) 秒，几十镜后字幕整体后移。
    t_eff = 0.0
    durs = [float(s.segment_duration) for s in shots]

    # 掐掉老版本留下的过多句末留白（已生成片段也能救，不必重跑 TTS/生图）
    # 与 pipeline.MAX_TAIL_SILENCE 保持一致：IndexTTS 音频自身尾部已有约 0.3 秒
    # 静音，这里只额外留一点接缝缓冲，1 秒级留白会让每句之间明显断开。
    max_tail = min(float(cfg.get("tail_silence", 0.35) or 0.0), MAX_TAIL_SILENCE)
    use_tr = bool(transition and transition != "none" and len(seg_paths) > 1)
    trim = _plan_trim(shots, max_tail, t_dur if use_tr else 0.0)
    n_trim = sum(1 for x in trim if x)
    if n_trim:
        log("检测到 %d/%d 个镜头句末留白过长，合并时自动收紧"
            % (n_trim, len(shots)))
        if use_tr:
            log("  每镜保留：配音 + %.2f 秒（转场 %.2f 秒 + 缓冲 %.2f 秒）"
                % (max(max_tail, t_dur + 0.15), t_dur, 0.15))
        else:
            log("  每镜保留：配音 + %.2f 秒" % max_tail)

    if use_tr:
        # 转场时长必须短于每个镜头，否则 xfade offset 会算成负数导致 ffmpeg 报错
        # 用裁剪后的时长来兜底（老片段可能很短）
        eff_durs = [float(trim[i]) if trim[i] else durs[i] for i in range(len(durs))]
        t_eff = min(float(t_dur), max(0.05, min(eff_durs) * 0.5)) if eff_durs else t_dur
        if t_eff < float(t_dur):
            log("转场时长已自动收敛为 %.2f 秒（受最短镜头限制）" % t_eff)
        log("使用转场：%s（%.1f秒）" % (transition, t_eff))
        _xfade_concat(seg_paths, durs, transition, t_eff, main1, cfg, log=log,
                      trim=trim)
    elif len(seg_paths) == 1:
        _concat(seg_paths, main1, cfg,
                target_dur=trim[0] if trim and trim[0] else None)
    elif n_trim:
        # 有镜头需要裁（可能只是一部分）-> 逐镜按需裁剪后无损拼接。
        # 原条件写成 `n_trim and all(trim)`，只要**有一个**镜头缺 audio_duration
        # 导致 all() 为 False，就会整段跳过裁剪，句间空档一个都没消掉。
        tmp_dir = os.path.dirname(os.path.abspath(main1))
        trimmed = []
        try:
            for i, sp in enumerate(seg_paths):
                if trim[i]:
                    tp = os.path.join(tmp_dir, "_trim%04d.mp4" % i)
                    _concat([sp], tp, cfg, target_dur=trim[i])
                    trimmed.append(tp)
                else:
                    trimmed.append(sp)
            _concat(trimmed, main1, cfg)
        finally:
            for tp in trimmed:
                try:
                    if os.path.isfile(tp) and tp not in seg_paths:
                        os.remove(tp)
                except OSError:
                    pass
    else:
        _concat(seg_paths, main1, cfg)

    _verify_merged(main1, log=log)

    # 字幕要用**裁剪后**的镜头时长推算，否则与画面对不上
    eff_shots = []
    for i, s in enumerate(shots):
        if trim and trim[i]:
            ns = type(s).from_dict(s.to_dict())
            ns.segment_duration = float(trim[i])
            eff_shots.append(ns)
        else:
            eff_shots.append(s)

    cur = main1

    # 字幕（生成 ASS；无论是否烧录都保留文件）
    ass_path = os.path.join(os.path.dirname(final_path),
                            os.path.splitext(os.path.basename(final_path))[0] + ".ass")
    if cfg.get("subtitle_enabled", True):
        entries = subtitle_timeline(eff_shots, transition, t_eff, cfg)
        write_ass(entries, ass_path, cfg)      # 画幅由 cfg 自动带入
        log("字幕 ASS 已生成: %s" % os.path.basename(ass_path))
        # 模块头部承诺"硬字幕烧录（同时保留独立 .srt）"——此前只写 ass，
        # write_srt 定义了却从未被调用，用户拿不到可单独挂载的字幕文件
        srt_path = os.path.splitext(ass_path)[0] + ".srt"
        try:
            write_srt(entries, srt_path)
            log("字幕 SRT 已生成: %s" % os.path.basename(srt_path))
        except OSError as e:
            log("提醒：独立 SRT 写出失败（不影响成片）：%s" % e)

    # BGM
    bgm = (cfg.get("bgm_path") or "").strip()
    if bgm and os.path.isfile(bgm):
        log("混入背景音乐（音量 %.0f%%）" % (float(cfg.get("bgm_volume", 0.18)) * 100))
        _mix_bgm(cur, bgm, cfg.get("bgm_volume", 0.18),
                 cfg.get("bgm_loop", True), tmp_bgm)
        prev = cur
        cur = tmp_bgm
        if drop:
            drop(prev)          # 分步即删：合并产物已进 _main_bgm，不再需要
    elif bgm:
        # 选了 BGM 但文件不在（被移动/删除/改名）→ 明确告知，不再静默跳过
        log("提醒：背景音乐文件不存在，已跳过混音：%s" % bgm)

    # 透明视频叠加（水印/角标/光效等）——放在字幕烧录之前，让字幕压在叠加层之上更清晰。
    # 若希望叠加物盖住字幕，把这段移到"烧录硬字幕"之后即可。
    ov_path = (cfg.get("overlay_path") or "").strip()
    # 兜底：只要选了素材就直接叠加，不再强制要求另外勾一次「启用叠加」。
    # 显式关闭的方式是清空选中（overlay_path 为空）；overlay_enabled 仍作为"用户主动关掉"的开关，
    # 但用户选了文件却忘勾启用时不再静默跳过。
    _ov_on = bool(cfg.get("overlay_enabled", False)) or bool(ov_path)
    if _ov_on and ov_path and os.path.isfile(ov_path):
        _mode = _overlay_loop_mode(cfg)
        _mode_label = dict(OVERLAY_LOOP_LABELS).get(_mode, _mode)
        log("叠加透明视频（不透明度 %.0f%%，%s）：%s"
            % (float(cfg.get("overlay_opacity", 1.0)) * 100, _mode_label,
               os.path.basename(ov_path)))
        if not has_alpha(ov_path):
            log("提醒：该视频未检测到 alpha 透明通道，将按不透明贴图叠加（可调低不透明度淡化）")
        _overlay_video(cur, ov_path, cfg, tmp_ov, log=log)
        prev = cur
        cur = tmp_ov
        if drop:
            drop(prev)          # 分步即删：上一层产物已进 _main_ov
    elif ov_path and not os.path.isfile(ov_path):
        log("提醒：叠加视频文件不存在，已跳过叠加：%s" % ov_path)
    elif cfg.get("overlay_enabled", False) and not ov_path:
        log("提醒：已勾选「启用叠加」但未选择视频，已跳过叠加")

    # 烧录硬字幕
    if cfg.get("subtitle_enabled", True) and os.path.exists(ass_path):
        log("烧录硬字幕...")
        _burn_subtitles(cur, ass_path, cfg, tmp_sub, log=log)
        prev = cur
        cur = tmp_sub
        if drop and prev != tmp_sub:
            drop(prev)          # 分步即删：上一层产物已进 _main_sub

    os.replace(cur, final_path)
    return get_duration(final_path)


