# -*- coding: utf-8 -*-
"""定位 amix=inputs=14:duration=longest 是否为性能杀手（比例化对照实验）。

现场事实：14 个分批件（合计 906MB / 1066 秒）汇流成 _main1.mp4 时，
27 分钟只写了 17.3MB（0.11 MB/秒），比 16 镜批内合并（11 秒/62MB）
慢约 40 倍。两者唯一结构性差异是汇流阶段的 amix + 大跨度 adelay。

本实验按同样的**结构比例**造小规模输入，对比三种音频汇流方案：
  A. amix=inputs=N:duration=longest   （现状）
  B. amix=inputs=N:duration=first
  C. adelay 摆位后直接 concat（不用 amix）
以及单独测视频 xfade 链的耗时，用于归因。
"""
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import video  # noqa: E402

OUT = os.path.abspath("_exp2")
N = 14          # 与现场一致：14 路输入
SEG = 8.0       # 每路 8 秒（现场每路约 76 秒，按比例缩到 1/10）
T = 0.6         # 转场
os.makedirs(OUT, exist_ok=True)


def sh(cmd, label, budget=300):
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=budget)
        el = time.time() - t0
        out = cmd[-1]
        sz = os.path.getsize(out) if os.path.exists(out) else 0
        print("  %-38s %7.1f 秒  %6.1f MB" % (label, el, sz / 1024 / 1024))
        return el
    except subprocess.TimeoutExpired:
        el = time.time() - t0
        print("  %-38s %7.1f 秒  >>> 超时（预算 %d 秒）"
              % (label, el, budget))
        return el


def build():
    ins = []
    for i in range(N):
        p = os.path.join(OUT, "i%02d.mp4" % i)
        if not os.path.exists(p):
            subprocess.run(
                [video.get_ffmpeg_exe(), "-y",
                 "-f", "lavfi", "-i",
                 "testsrc=size=1920x1080:rate=25:duration=%s" % SEG,
                 "-f", "lavfi", "-i",
                 "sine=frequency=%d:duration=%s" % (300 + i * 20, SEG),
                 "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
                 "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                 "-shortest", p],
                capture_output=True, timeout=180)
        ins.append(p)
    return ins


def offsets():
    """与生产一致的 xfade offset 递推。"""
    cum, offs = SEG, []
    for i in range(1, N):
        offs.append(max(0.0, cum - T))
        cum += SEG - T
    return offs, cum


def main():
    print("=" * 70)
    print("比例化对照实验：%d 路输入 x %.0f 秒 = %.0f 秒成片"
          % (N, SEG, N * SEG - (N - 1) * T))
    print("=" * 70)
    ins = build()
    offs, total = offsets()
    print("已备好 %d 路输入，预期成片 %.0f 秒\n" % (len(ins), total))

    common_pre = []
    for p in ins:
        common_pre += ["-i", p]

    # ---- 视频链：单独测，隔离归因 ----
    print("【A】仅视频 xfade 链（GPU 编码）—— 归因基准")
    fcv = []
    for i in range(N):
        fcv.append("[%d:v]scale=1920:1080:force_original_aspect_ratio=disable,"
                   "setsar=1,settb=AVTB,setpts=PTS-STARTPTS,fps=25,"
                   "format=yuv420p[v%d]" % (i, i))
    sv = "v0"
    for i in range(1, N):
        o = "x%d" % i
        fcv.append("[%s][v%d]xfade=transition=fade:duration=%.2f:offset=%.3f[%s]"
                   % (sv, i, T, offs[i - 1], o))
        sv = o
    f1 = os.path.join(OUT, "v.fc.txt")
    open(f1, "w", encoding="utf-8").write(";".join(fcv))
    ov = os.path.join(OUT, "video.mp4")
    sh([video.get_ffmpeg_exe(), "-y"] + common_pre +
       ["-filter_complex_script", f1, "-map", "[%s]" % sv, "-an",
        "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "23",
        "-b:v", "0", "-pix_fmt", "yuv420p", ov], "视频链 only")

    # ---- 音频链 A：amix duration=longest（现状）----
    print("\n【B】音频 amix=inputs=%d:duration=longest（现状）" % N)
    fca = ["[%d:a]aresample=48000,asetpts=PTS-STARTPTS[a%d]" % (i, i)
           for i in range(N)]
    for i in range(1, N):
        d = int(max(0.0, offs[i - 1]) * 1000)
        fca.append("[a%d]adelay=%d|0[ap%d]" % (i - 1, d, i))
    fca.append("[%s]amix=inputs=%d:duration=longest:normalize=0,"
               "alimiter=limit=0.95,atrim=0:%.3f[aout]"
               % ("".join("[ap%d]" % i for i in range(N)), N, total))
    f2 = os.path.join(OUT, "a_longest.fc.txt")
    open(f2, "w", encoding="utf-8").write(";".join(fca))
    oa = os.path.join(OUT, "a_longest.m4a")
    sh([video.get_ffmpeg_exe(), "-y"] + common_pre +
       ["-filter_complex_script", f2, "-map", "[aout]",
        "-c:a", "aac", "-b:a", "192k", oa], "amix duration=longest")

    # ---- 音频链 B：amix duration=first ----
    print("\n【C】音频 amix=inputs=%d:duration=first" % N)
    fca2 = [s for s in fca]
    fca2[-1] = ("[%s]amix=inputs=%d:duration=first:normalize=0,"
                "alimiter=limit=0.95,atrim=0:%.3f[aout]"
                % ("".join("[ap%d]" % i for i in range(N)), N, total))
    f3 = os.path.join(OUT, "a_first.fc.txt")
    open(f3, "w", encoding="utf-8").write(";".join(fca2))
    ob = os.path.join(OUT, "a_first.m4a")
    sh([video.get_ffmpeg_exe(), "-y"] + common_pre +
       ["-filter_complex_script", f3, "-map", "[aout]",
        "-c:a", "aac", "-b:a", "192k", ob], "amix duration=first")

    # ---- 音频链 C：不走 amix，adelay 后 atrim 各段再 concat ----
    print("\n【D】音频 不用 amix：逐路 adelay+atrim 后 concat")
    segs = []
    for i in range(N):
        st = 0.0 if i == 0 else offs[i - 1]
        segs.append(os.path.join(OUT, "s%02d.m4a" % i))
    # 单路：延迟到目标位置，再裁出本段区间
    fca3 = []
    for i in range(N):
        st = 0.0 if i == 0 else offs[i - 1]
        fca3.append("[%d:a]aresample=48000,asetpts=PTS-STARTPTS,"
                    "adelay=%d|0,atrim=0:%.3f,asetpts=PTS-STARTPTS[c%d]"
                    % (i, int(st * 1000), SEG, i))
    f4 = os.path.join(OUT, "a_concat.fc.txt")
    open(f4, "w", encoding="utf-8").write(";".join(fca3))
    for i, sp in enumerate(segs):
        sh([video.get_ffmpeg_exe(), "-y"] + common_pre +
           ["-filter_complex_script", f4, "-map", "[c%d]" % i,
            "-c:a", "aac", "-b:a", "192k", sp], "  逐段导出 c%d" % i,
           budget=120) if i < 2 else None
    lst = os.path.join(OUT, "cat.txt")
    with open(lst, "w", encoding="utf-8") as fh:
        for sp in segs:
            fh.write("file '%s'\n" % sp.replace("\\", "/").replace(":", "\\:"))
    oc = os.path.join(OUT, "a_concat.m4a")
    sh([video.get_ffmpeg_exe(), "-y", "-f", "concat", "-safe", "0",
        "-i", lst, "-c:a", "aac", "-b:a", "192k", oc], "concat 拼回")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(OUT, ignore_errors=True)
