# -*- coding: utf-8 -*-
"""回归：分批汇合后音频流与视频流必须等长（2026-10-04）。

**背景（真实故障）**：用户精听后确认「第 1 镜的声音叠加了第 3 镜的声音」。
逐镜指纹定位（ZNCC + log 幅度谱）实测，成片里每镜语音相对字幕起点
**线性滞后**：

    第 1-24 镜 +0.13 秒 ... 第 97-120 镜 +1.11 秒 ... 第 217-224 镜 +2.30 秒

现场 224 镜成片：视频流 1066.600 秒、音频流 1068.885 秒，**音频长 2.285 秒**。
听感就是「画面走到第 N 镜时，播的却是第 N-2、N-3 镜的语音」。

**根因**：`_concat_copy` 原来用 concat **demuxer** + `-c copy` 纯字节流拼接，
而每批是**独立编码**的 AAC，各自带 **1024 个采样的编码器 priming 样本**
（= 0.0213 秒）。demuxer 只按容器声明的时长推进时间戳，**不识别 priming**，
于是每批边界稳定多出 1024 采样，**逐批线性累积**：

    最小规模实测 3 批 -> 3 x 1024 = 3072 采样 = 0.0640 秒（正好一批一个 AAC 帧）
    现场 74 批 x 0.0213 秒 = 1.58 秒，叠加批内固定延迟 = 2.285 秒

**为什么用户最先听到的是「第 1 镜叠第 3 镜」**：片头累积量最小
（第 1-24 镜仅 +0.13 秒），第 3 镜的语音刚好在第 1 镜字幕窗口尾部开始播，
两者被听到一起；越往后偏移越大，用户反而听不出「叠的是谁」。

**修复**（两层，缺一不可）：
1. `_xfade_batch`：每批输出音频用 `atrim` 钉死到「视频帧数 / fps」，
   编码命令加 `-frames:v` 锁死视频帧数 —— 批内就消除累积源。
2. `_concat_copy`：视频 `-c:v copy` 零成本，**音频单独过 `-af atrim` +
   AAC 重编码**。重编码天然丢弃 priming 样本（流复制不会），再用 atrim
   把总长钉到「总帧数 / fps」。汇合不再叠加误差。

**为什么不用 concat filter**：`concat=n=N:v=1:a=1` 是滤镜，输出流不能再
`-c copy`，ffmpeg 硬报 "Streamcopy requested for output stream fed from a
complex filtergraph"，那样连视频都要重编码，白丢流复用的收益。

**规模约束**：320x240、9 镜、3 批、成片约 24 秒。绝不复现 1080p/224 镜负载
（那正是死机根因）。判据用**实测帧数/fps** 与**实测解码采样数/48000**，
不解析 ffmpeg 文本输出里的 Duration（`Duration:` 只出现在 Input 头，
Stream 行根本不打印 —— 脚本第一版就栽在这，两个流都拿到 None）。

用法：在源码目录下 python tests/test_batch_av_alignment.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import video  # noqa: E402

FF = video.get_ffmpeg_exe()
W, H, FPS = 320, 240, 25
# ⚠️ 必须显式给尺寸。_canvas({}) 会回落到 1920x1080 —— 上一版诊断脚本传 cfg={}
#    等于在 1080p 下跑，正是「一验证就死机」的危险来源。
CFG = {"width": W, "height": H, "fps": FPS}

SPEECH, PAD = 2.8, 1.2      # 每镜 2.8 秒语音 + 1.2 秒静音
SEG = SPEECH + PAD
T = 0.6                      # 转场时长
N = 9                        # 9 镜
CHUNK = 3                    # 3 镜一批 -> 3 批
TOL = 0.05                   # 判据：|音频 - 视频| < 0.05 秒

OK = 0
NG = 0


def check(cond, name, detail=""):
    global OK, NG
    if cond:
        OK += 1
        print("  [PASS] %s %s" % (name, detail))
    else:
        NG += 1
        print("  [FAIL] %s %s" % (name, detail))
    return cond


def probe_dur(path):
    """返回 (video_dur, audio_dur, video_frames, fps)。

    两个都是**硬量**：视频帧数来自 `-f null` 的 stats，音频采样数来自
    `-f s16le -` 数字节。都不依赖文本解析。
    """
    head = subprocess.run([FF, "-hide_banner", "-i", path],
                          stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE).stderr.decode("utf-8", "ignore")
    fps = float(FPS)
    for line in head.splitlines():
        if "Video:" in line:
            m = re.search(r"(\d+(?:\.\d+)?)\s*fps", line)
            if m:
                fps = float(m.group(1))
            break

    pv = subprocess.run(
        [FF, "-hide_banner", "-i", path, "-map", "0:v:0", "-f", "null", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    fr = re.findall(r"frame=\s*(\d+)", pv.stdout.decode("utf-8", "ignore"))
    nframes = int(fr[-1]) if fr else 0

    pa = subprocess.run(
        [FF, "-hide_banner", "-i", path, "-map", "0:a:0",
         "-f", "s16le", "-ac", "1", "-ar", "48000", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    nsamp = len(pa.stdout) // 2

    return (nframes / fps, nsamp / 48000.0, nframes, fps)


def make_segments(tmp, n):
    """造 n 个 320x240 测试镜：前 2.8 秒有独特频率的正弦（当语音指纹），后 1.2 秒静音。"""
    segs = []
    for i in range(n):
        p = os.path.join(tmp, "s%02d.mp4" % i)
        fc = ("color=c=blue:s=%dx%d:r=%d:d=%.3f[v];"
              "aevalsrc=0.5*sin(2*PI*%d*t):s=48000:d=%.3f[a0];"
              "aevalsrc=0.0:s=48000:d=%.3f[a1];"
              "[a0][a1]concat=n=2:v=0:a=1[a]"
              % (W, H, FPS, SEG, 400 + 200 * i, SPEECH, PAD))
        video._run([FF, "-y", "-filter_complex", fc,
                    "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "35",
                    "-pix_fmt", "yuv420p", "-r", str(FPS),
                    "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", p])
        segs.append(p)
    return segs


def main():
    tmp = tempfile.mkdtemp(prefix="test_avsync_")
    try:
        print("生成 %d 个 %dx%d 测试镜 ..." % (N, W, H))
        segs = make_segments(tmp, N)

        # 逐批编码。trim 让每镜末段被裁掉一点、尾批不裁，
        # 以覆盖「trim 生效 / trim=None / 混合」三种 head/shave 分支。
        trim = [SPEECH + 0.45] * N
        print("分 %d 批编码（每批 %d 镜）..." % (N // CHUNK, CHUNK))
        parts = []
        for bi, s in enumerate(range(0, N, CHUNK)):
            pp = os.path.join(tmp, "p%d.mp4" % bi)
            video._xfade_batch(segs[s:s + CHUNK], [SEG] * CHUNK, "fade", T,
                               pp, dict(CFG), log=lambda *a: None,
                               trim=trim[s:s + CHUNK],
                               tail_shave=T if bi < N // CHUNK - 1 else 0.0)
            parts.append(pp)

        print("\n[1] 每批单独时音视频就应等长（批内已消除累积源）")
        part_diffs = []
        for i, p in enumerate(parts):
            vd, ad, nf, fps = probe_dur(p)
            d = ad - vd
            part_diffs.append(d)
            check(abs(d) < TOL, "批 %d 音视频等长" % i,
                  "视频 %.3f 秒(%d 帧) 音频 %.3f 秒 差 %+.3f 秒" % (vd, nf, ad, d))

        print("\n[2] 汇合后音视频仍等长（不因批数增加而累积）")
        out = os.path.join(tmp, "final.mp4")
        video._concat_copy(parts, out, FPS)
        vd, ad, nf, fps = probe_dur(out)
        diff = ad - vd
        check(abs(diff) < TOL, "汇合后音视频等长",
              "视频 %.3f 秒(%d 帧 / %.4f fps) 音频 %.3f 秒 差 %+.3f 秒"
              % (vd, nf, fps, ad, diff))

        print("\n[3] 汇合后总长 = 各批总长（拼接没有丢镜/重叠）")
        part_total = sum(probe_dur(p)[0] for p in parts)
        check(abs(vd - part_total) < 0.1, "总长守恒",
              "汇合 %.3f 秒 vs 各批合计 %.3f 秒" % (vd, part_total))

        print("\n[4] 汇合误差不随批数放大（这是本 bug 的核心判据）")
        # 修复前：每批边界多 1024 采样 = 0.0213 秒，3 批就是 +0.064 秒，
        # 且随批数线性增长。这里用「最大单批误差」做代理指标：
        # 修复后每批都已在 ±0.005 秒内，汇合结果不可能线性放大。
        worst = max(abs(d) for d in part_diffs)
        check(abs(diff) <= max(worst, TOL / 2),
              "汇合误差未放大", "最大单批 %.4f 秒 -> 汇合 %.4f 秒" % (worst, abs(diff)))

        print("\n结果：%d 通过 / %d 失败" % (OK, NG))
        return 0 if NG == 0 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
