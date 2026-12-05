# -*- coding: utf-8 -*-
"""最小规模验证：N 批汇合后，音频流与视频流时长是否严格相等。

⚠️ 负载纪律（用户明确要求「一验证就死机」）：
   - 分辨率**显式**钉死 320x240（不能传 cfg={}，_canvas({}) 会回落到 1920x1080）
   - 3 批 x 3 镜 x 4 秒，成片总长约 12 秒
   - 绝不使用 1080p / 224 镜那种规模

判据：ffprobe 报的 audio duration - video duration 绝对值 < 0.05 秒。
修复前（concat demuxer + -c copy 纯流复制）：3 批 -> +0.053 秒（每批一个 AAC 帧累积）。
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, r'F:/自编写小程序/纪录片自动生成器/源码')
from core import video

FF = video.get_ffmpeg_exe()
W, H, FPS = 320, 240, 25
CFG = {"width": W, "height": H, "fps": FPS}   # 必须显式给，不能用 {}
SPEECH, PAD = 2.8, 1.2
SEG = SPEECH + PAD
T = 0.6
N = 9
CHUNK = 3


def probe_dur(path):
    """返回 (video_dur, audio_dur, video_frames)。

    ⚠️ **不能靠正则解析 ffmpeg 文本输出里的 Duration** —— `Duration:` 出现在
    Input 头（那是容器总长），Stream 行里根本不打印，脚本第一版就是栽在这，
    两个流都拿到 None。

    改成两个硬量：
      视频 = 实测帧数 / fps（帧数来自 `-f null` 的 stats，fps 用文件自报值）
      音频 = 实测解码采样数 / 48000（`-f s16le -` 数字节，最忠实）
    """
    import re

    # 容器头里拿 fps（Stream 行有 "25 fps"）
    head = subprocess.run([FF, "-hide_banner", "-i", path],
                          stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE).stderr.decode("utf-8", "ignore")
    fps = 25.0
    for line in head.splitlines():
        if "Video:" in line:
            m = re.search(r"(\d+(?:\.\d+)?)\s*fps", line)
            if m:
                fps = float(m.group(1))
            break

    # 视频帧数
    pv = subprocess.run(
        [FF, "-hide_banner", "-i", path, "-map", "0:v:0", "-f", "null", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    fr = re.findall(r"frame=\s*(\d+)", pv.stdout.decode("utf-8", "ignore"))
    nframes = int(fr[-1]) if fr else 0

    # 音频解码采样数（s16le 单声道，2 字节/采样）
    pa = subprocess.run(
        [FF, "-hide_banner", "-i", path, "-map", "0:a:0",
         "-f", "s16le", "-ac", "1", "-ar", "48000", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    nsamp = len(pa.stdout) // 2

    return (nframes / fps, nsamp / 48000.0, nframes, fps)


def main():
    tmp = tempfile.mkdtemp(prefix="avsync_")
    try:
        segs = []
        for i in range(N):
            p = os.path.join(tmp, "s%02d.mp4" % i)
            fc = ("color=c=blue:s=%dx%d:r=%d:d=%.3f[v];"
                  "aevalsrc=0.5*sin(2*PI*%d*t):s=48000:d=%.3f[a0];"
                  "aevalsrc=0.0:s=48000:d=%.3f[a1];"
                  "[a0][a1]concat=n=2:v=0:a=1[a]"
                  % (W, H, FPS, SEG, 400 + 200 * i, SPEECH, PAD))
            video._run([FF, "-y", "-filter_complex", fc,
                        "-map", "[v]", "-map", "[a]",
                        "-c:v", "libx264", "-preset", "ultrafast",
                        "-crf", "35", "-pix_fmt", "yuv420p", "-r", "25",
                        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                        "-ac", "2", p])
            segs.append(p)
        print("已生成 %d 个 320x240 测试镜" % N)

        trim = [SPEECH + 0.45] * N
        parts = []
        for bi, s in enumerate(range(0, N, CHUNK)):
            pp = os.path.join(tmp, "p%d.mp4" % bi)
            video._xfade_batch(segs[s:s + CHUNK], [SEG] * CHUNK, "fade", T,
                               pp, dict(CFG), log=lambda *a: None,
                               trim=trim[s:s + CHUNK],
                               tail_shave=T if bi < 2 else 0.0)
            parts.append(pp)
        print("已生成 %d 个批次（每批 %d 镜）" % (len(parts), CHUNK))

        print("\n--- 各批单独时音视频时长差 ---")
        for i, p in enumerate(parts):
            vd, ad, nf, fps = probe_dur(p)
            print("  批%d: 视频 %.3f 秒(%d 帧) 音频 %.3f 秒  差 %+.3f 秒"
                  % (i, vd, nf, ad, ad - vd))

        out = os.path.join(tmp, "final.mp4")
        video._concat_copy(parts, out, FPS)
        vd, ad, nf, fps = probe_dur(out)
        diff = ad - vd
        print("\n--- 汇合后（%d 批）---" % len(parts))
        print("  视频 %.3f 秒（%d 帧 / %.4f）" % (vd, nf, fps))
        print("  音频 %.3f 秒" % ad)
        print("  差   %+.3f 秒" % diff)
        ok = abs(diff) < 0.05
        print("  判据 |差| < 0.05 秒 : %s" % ("PASS" if ok else "FAIL"))
        return 0 if ok else 1
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
