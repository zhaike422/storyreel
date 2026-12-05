# -*- coding: utf-8 -*-
"""回归：合并阶段两段配音不得叠加（2026-10-04）。

**背景（真实故障）**：成片里「已经有一条音轨，却还夹着另一条配音」。
用户明确指出另一个声音**也是配音**，因此不是底噪、不是编码伪影、
也不是两条音轨被同时映射（成片实测只有一条 aac 音轨）。

**根因**：音频链是 `adelay` 显式摆位 + `amix=inputs=N:normalize=0`。
`normalize=0` 的语义是**相加**，而转场时相邻两段在时间上本就重叠 t 秒，
求和等于两段配音同时满音量播放，能量凭空 +6 dB。224 镜就有 223 处。

**实测证据**（两段各 2 秒正弦、t=0.6、纯人声区取 0.2~1.0s、
接缝重叠区取 1.45~1.95s）：

    修复前(硬求和)   纯A区 -20.7 dB | 接缝重叠区 -17.7 dB  <- 高 3 dB，叠加
    修复后(互补淡化) 纯A区 -20.7 dB | 接缝重叠区 -22.8 dB  <- 低 2.1 dB，互补

**修复**：保留 adelay 显式摆位（它是音画同步的关键，不能动），
在每段挂互补的 afade —— 末 t 秒淡出、次 t 秒淡入，幅度互补，
重叠区功率恒定。afade 挂在 adelay **之前**，st 用段内 0 基坐标。

**规模约束**：320x240、每镜 2 秒、最多 3 镜。绝不复现 1080p/224 镜负载
（那正是死机根因）。本脚本只验证音频能量关系，不比对波形。

用法：在源码目录下 python tests/test_audio_seam_no_double.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import video  # noqa: E402

OK = 0
NG = 0


def check(cond, name, detail=""):
    global OK, NG
    if cond:
        OK += 1
        print("  PASS %s" % name)
    else:
        NG += 1
        print("  FAIL %s  %s" % (name, detail))


def make_clip(path, freq, dur=2.0, size="320x240", fps=25):
    """造一段带音轨、画面与音调都随序号变化的测试片段。"""
    video._run([video.get_ffmpeg_exe(), "-y",
                "-f", "lavfi", "-i",
                "testsrc2=size=%s:rate=%d:duration=%.3f" % (size, fps, dur),
                "-f", "lavfi", "-i",
                "sine=frequency=%d:duration=%.3f" % (freq, dur),
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
                "-pix_fmt", "yuv420p", "-g", "12",
                "-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-ac", "2",
                path])


def mean_volume(path, ss, dur):
    r = subprocess.run(
        [video.get_ffmpeg_exe(), "-hide_banner", "-nostats",
         "-ss", "%.3f" % ss, "-t", "%.3f" % dur, "-i", path,
         "-af", "volumedetect", "-f", "null", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    text = r.stdout.decode("utf-8", "ignore")
    m = re.search(r"mean_volume:\s*(-?[\d.]+|-\w+)\s*dB", text)
    return float(m.group(1)) if m else None


def wav_duration(path):
    r = subprocess.run([video.get_ffmpeg_exe(), "-hide_banner", "-i", path],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    text = r.stdout.decode("utf-8", "ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not m:
        return None
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


def build_audio_only(paths, durs, t, fixed):
    """复现 _xfade_batch 的音频链路。fixed=True 时加互补 afade。"""
    n = len(paths)
    eff = list(durs)
    pos = [0.0] * n
    for i in range(1, n):
        pos[i] = pos[i - 1] + eff[i - 1] - t
    total = sum(eff) - (n - 1) * t
    fc = []
    for i, p in enumerate(paths):
        fc.append("[%d:a]aresample=48000,asetpts=PTS-STARTPTS[a%d]" % (i, i))
    labels = []
    for i in range(n):
        cur = "a%d" % i
        chain = []
        if fixed:
            if i > 0:
                chain.append("afade=t=in:st=0:d=%.3f" % t)
            if i < n - 1:
                chain.append("afade=t=out:st=%.3f:d=%.3f" % (eff[i] - t, t))
        if chain:
            fc.append("[%s]%s[f%d]" % (cur, ",".join(chain), i))
            cur = "f%d" % i
        d = int(round(max(0.0, pos[i]) * 1000))
        if d > 0:
            # 与生产代码保持一致：all=1 把延迟应用到所有声道。
            # 绝不能写 adelay=%d|0 —— 那是「左声道延迟、右声道不延迟」，
            # 立体声输入时右声道会全部堆到批起点（2026-10-04 事故）。
            fc.append("[%s]adelay=%d:all=1[ap%d]" % (cur, d, i))
            labels.append("ap%d" % i)
        else:
            labels.append(cur)
    fc.append("%s amix=inputs=%d:duration=longest:normalize=0,"
              "alimiter=limit=0.95,atrim=0:%.3f[aout]"
              % ("".join("[%s]" % x for x in labels), n, total))
    out = os.path.splitext(paths[0])[0] + ("_fixed.wav" if fixed else "_raw.wav")
    video._run([video.get_ffmpeg_exe(), "-y"]
               + sum([["-i", p] for p in paths], [])
               + ["-filter_complex", ";".join(fc), "-map", "[aout]",
                  "-ar", "48000", "-ac", "1", out])
    return out


def main():
    tmp = tempfile.mkdtemp(prefix="seam_audio_")
    try:
        dur = 2.0
        t = 0.6
        paths = []
        for i in range(3):
            p = os.path.join(tmp, "seg%d.mp4" % i)
            make_clip(p, 300 + i * 250, dur)
            paths.append(p)

        raw = build_audio_only(paths, [dur] * 3, t, fixed=False)
        fixed = build_audio_only(paths, [dur] * 3, t, fixed=True)

        # 纯人声区取第 0 段中段；接缝重叠区取 0/1 接缝（0.6 秒转场）
        pure = mean_volume(fixed, 0.30, 0.60)
        seam_raw = mean_volume(raw, dur - t + 0.05, t - 0.10)
        seam_fix = mean_volume(fixed, dur - t + 0.05, t - 0.10)

        check(pure is not None, "能测出纯人声区平均音量", "pure=%s" % pure)
        check(seam_raw is not None and seam_fix is not None,
              "能测出接缝重叠区平均音量",
              "raw=%s fix=%s" % (seam_raw, seam_fix))

        # 【1】核心断言：修复后接缝不得比纯人声区更响（即不得叠加）
        if pure is not None and seam_fix is not None:
            check(seam_fix <= pure + 0.5,
                  "修复后接缝重叠区不高于纯人声区（无叠加）",
                  "seam=%.1f pure=%.1f" % (seam_fix, pure))
        # 【2】反证：旧逻辑（normalize=0 硬求和）确实会叠加
        if pure is not None and seam_raw is not None:
            check(seam_raw > pure + 1.0,
                  "反证：旧硬求和逻辑在接缝处确实叠加（高 1dB 以上）",
                  "raw=%.1f pure=%.1f" % (seam_raw, pure))
        # 【3】叠加幅度应在 6 dB 上下，不应离谱
        if pure is not None and seam_raw is not None and seam_fix is not None:
            boost = seam_raw - pure
            check(3.0 <= boost <= 9.0,
                  "旧逻辑叠加幅度落在 3~9 dB（两路等幅相加的理论值 6 dB）",
                  "boost=%.1f" % boost)
        # 【4】修复后接缝相对纯人声的落差应在 0~5 dB（互补淡化会略降）
        if pure is not None and seam_fix is not None:
            drop = pure - seam_fix
            check(0.0 <= drop <= 5.0,
                  "修复后接缝较纯人声小幅下沉（互补淡化，0~5 dB）",
                  "drop=%.1f" % drop)

        # 【5】总时长必须一致 —— 加 afade 不能改变音画对齐
        d_raw = wav_duration(raw)
        d_fix = wav_duration(fixed)
        check(d_raw is not None and abs(d_raw - d_fix) < 0.001,
              "加 afade 前后总时长一致（音画对齐未被破坏）",
              "raw=%s fix=%s" % (d_raw, d_fix))
        expect = sum([dur] * 3) - 2 * t
        check(d_fix is not None and abs(d_fix - expect) < 0.05,
              "总时长等于 sum(eff) - (n-1)*t",
              "expect=%.3f got=%s" % (expect, d_fix))

        # ---- 静态断言：源码里不许再出现无淡化的裸 amix 求和 ----
        src = open(video.__file__, encoding="utf-8").read()
        check("afade=t=in" in src, "源码含 afade 淡入（首段之外每段都要）")
        check("afade=t=out" in src, "源码含 afade 淡出（末段之前每段都要）")
        # afade 必须挂在 adelay 之前（st 用段内 0 基坐标）
        m_af = re.search(r"fade_chain\.append\(\"afade=t=in", src)
        m_ad = src.find("adelay=%d:all=1")
        check(m_af is not None and m_ad > m_af.start(),
              "afade 逻辑在 adelay 之前（st 用段内坐标而非最终时间轴）")
        # adelay 必须对所有声道统一延迟；|0 会把右声道钉在批起点。
        # 注意：video.py 修复注释里保留了 "adelay=%d|0" 字样做警示，
        # 必须查代码形态（带 [ap 输出标签），不能查裸字符串。
        check("adelay=%d|0[ap" not in src,
              "源码无 adelay=%d|0（那是分声道延迟，右声道会被钉在批起点）")
        check("adelay=%d:all=1" in src,
              "adelay 用 all=1 对所有声道统一延迟")
        # 淡入起点必须是 0 而不是 pos
        check('afade=t=in:st=0:d=' in src,
              "淡入起点是段内 0（写成 pos 会整体错位）")
        # 末段不淡出：条件里必须有 i < n - 1
        check(re.search(r"if i < n - 1:\s*\n\s*fade_chain", src) is not None,
              "末段不做淡出（否则结尾凭空渐弱）")
        check(re.search(r"if i > 0:\s*\n\s*fade_chain", src) is not None,
              "首段不做淡入（否则开头凭空渐强）")
        # ---- 削波防护：alimiter 必须 level=disabled ----
        # 真实配音实测峰值 -2.7 dB，两路求和 = +1.6 dB，超出满刻度。
        # 成片实测 Peak +1.59 dB，与该数学完全吻合。
        # alimiter 默认 level=true（自动电平）会把限幅后的信号重新拉回满幅，
        # 等于抵消限幅 —— 必须显式关掉，否则叠加照样削波。
        check("level=disabled" in src,
              "alimiter 显式 level=disabled（默认自动电平会抵消限幅）")
        check(src.count("level=disabled") >= 2,
              "合并与 BGM 两处限幅都关掉了自动电平",
              "count=%d" % src.count("level=disabled"))

        # ---- 削波实测：用接近真实配音的电平跑完整链路 ----
        # 两个坑：
        # ① 不能用「全片峰值」当判据。正弦素材只有 0.3 秒重叠区，
        #    整片峰值仍由单段决定（旧版 -15.2 dB），看不出叠加带来的 +6 dB。
        #    必须只在**接缝重叠区**取峰值，那才是叠加发生的地方。
        # ② 不能用 `sine=...` + `volume=0.73` 造素材 —— 实测 volume 对
        #    lavfi 正弦不起作用（0 dB 也只有 -21 dB）。要用 aevalsrc 直接
        #    指定幅度：0.73*sin -> -2.733 dB，与真实 segments/*.mp4 的
        #    -2.727 dB 几乎完全一致，才能复现真实削波条件。
        loud = []
        for i, freq in enumerate((300, 600)):
            p = os.path.join(tmp, "loud%d.wav" % i)
            video._run([video.get_ffmpeg_exe(), "-y",
                        "-f", "lavfi", "-i",
                        "aevalsrc=0.73*sin(2*PI*%d*t):s=48000:d=%.3f" % (freq, dur),
                        "-c:a", "pcm_s16le", p])
            loud.append(p)

        def peak_in_seam(fc, out):
            """只测接缝重叠区的峰值 —— 叠加只发生在这里。"""
            video._run([video.get_ffmpeg_exe(), "-y", "-i", loud[0], "-i", loud[1],
                        "-filter_complex", fc, "-map", "[aout]",
                        "-ar", "48000", "-ac", "2",
                        "-c:a", "aac", "-b:a", "192k", out])
            seam_ss = dur - t + 0.02          # 重叠区起点
            r = subprocess.run(
                [video.get_ffmpeg_exe(), "-hide_banner", "-nostats",
                 "-ss", "%.3f" % seam_ss, "-t", "%.3f" % (t - 0.04), "-i", out,
                 "-af", "astats", "-f", "null", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            text = r.stdout.decode("utf-8", "ignore")
            cands = re.findall(r"Peak level dB:\s*(-?[\d.]+|-inf)", text)
            if not cands or cands[-1] == "-inf":
                return None
            return float(cands[-1])

        dur2 = dur
        delay_ms = int(round((dur2 - t) * 1000))
        fc_old = (
            "[0:a]aresample=48000,asetpts=PTS-STARTPTS[a0];"
            "[1:a]aresample=48000,asetpts=PTS-STARTPTS[ar1];"
            "[ar1]adelay=%d|0[ap1];"
            "[a0][ap1]amix=inputs=2:duration=longest:normalize=0,"
            "alimiter=limit=0.95,atrim=0:%.3f[aout]"
            % (delay_ms, dur2 + dur2 - t))
        fc_new = (
            "[0:a]aresample=48000,asetpts=PTS-STARTPTS,"
            "afade=t=out:st=%.3f:d=%.3f[f0];"
            "[1:a]aresample=48000,asetpts=PTS-STARTPTS,"
            "afade=t=in:st=0:d=%.3f,adelay=%d|0[ap1];"
            "[f0][ap1]amix=inputs=2:duration=longest:normalize=0,"
            "alimiter=limit=0.95:level=disabled:latency=1,atrim=0:%.3f[aout]"
            % (dur2 - t, t, t, delay_ms, dur2 + dur2 - t))

        pk_old = peak_in_seam(fc_old, os.path.join(tmp, "old.mp4"))
        pk_new = peak_in_seam(fc_new, os.path.join(tmp, "new.mp4"))
        check(pk_old is not None and pk_new is not None,
              "能测出两版接缝区峰值", "old=%s new=%s" % (pk_old, pk_new))
        # 【6】旧逻辑在真实电平下接缝逼近/突破满刻度（反证）
        # 实测：真实配音片段峰值 -2.73 dB，两路求和理论 +1.6 dB；
        # 真实成片（224 镜、08:41 那版）实测 Peak **+1.59 dB**，数学吻合。
        # 本测试用 PCM 源（未经 AAC 的衰减），接缝峰值 -0.38 dB，
        # 已到满刻度边缘。判据取「超过 -1.0 dB 即视为危险」。
        if pk_old is not None:
            check(pk_old > -1.0,
                  "反证：旧逻辑接缝区峰值逼近满刻度（>-1 dB 即危险）",
                  "old=%.3f dB" % pk_old)
        # 【7】修复后接缝必须留出足量余量（不削波）
        if pk_new is not None:
            check(pk_new <= -1.0,
                  "修复后接缝峰值留出余量（<=-1 dB，绝不削波）",
                  "new=%.3f dB" % pk_new)
        # 【8】且应明显低于旧版
        if pk_old is not None and pk_new is not None:
            check(pk_new < pk_old - 0.2,
                  "修复后接缝峰值显著低于旧版",
                  "old=%.3f new=%.3f" % (pk_old, pk_new))

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n通过 %d 项，失败 %d 项" % (OK, NG))
    return 0 if NG == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
