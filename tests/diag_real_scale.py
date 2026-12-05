# -*- coding: utf-8 -*-
"""用真实的 14 个分批件（合计 906MB / 1066 秒）测出 _main1 汇流的真实耗时，
并与「视频链 / 音频链」分离测量，确认真正的瓶颈。

现场事实：_main1.mp4 从 18:57:03 写到 19:24:30（27 分钟）只完成 17.3MB。
"""
import glob
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import video  # noqa: E402

PARTS = sorted(glob.glob(
    "C:/Users/75123/Desktop/纪录片/木匠/_tmp_seg/_xfpart0_*.mp4"))
OUT = os.path.abspath("_exp4")
T = 0.6
os.makedirs(OUT, exist_ok=True)


def sh(cmd, label, budget):
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=budget)
        el = time.time() - t0
        out = cmd[-1]
        sz = os.path.getsize(out) if os.path.exists(out) else 0
        err = p.stderr.decode("utf-8", "ignore")
        rate = [l for l in err.splitlines() if "speed=" in l]
        print("  %-30s %7.1f 秒 %8.1f MB  %s"
              % (label, el, sz / 1024 / 1024, rate[-1].strip()[-28:] if rate else ""))
        return el
    except subprocess.TimeoutExpired:
        el = time.time() - t0
        print("  %-30s %7.1f 秒  >>> 超时（预算 %d 秒）" % (label, el, budget))
        return el


def main():
    if not PARTS:
        print("未找到分批件")
        return
    print("=" * 72)
    print("真实规模测量：%d 个分批件" % len(PARTS))
    print("=" * 72)
    tot = 0.0
    for p in PARTS:
        d = video.get_duration(p)
        tot += d
    print("合计时长 %.0f 秒（%d 个），体积 %.0f MB\n"
          % (tot, len(PARTS),
             sum(os.path.getsize(p) for p in PARTS) / 1024 / 1024))

    pre = []
    for p in PARTS:
        pre += ["-i", p]

    durs = [video.get_duration(p) for p in PARTS]

    # 1) 纯视频 xfade 链，-an，测 GPU 编码速度
    print("【1】仅视频 xfade 链（-an，GPU）")
    fcv = []
    for i in range(len(PARTS)):
        fcv.append("[%d:v]scale=1920:1080:force_original_aspect_ratio=disable,"
                   "setsar=1,settb=AVTB,setpts=PTS-STARTPTS,fps=25,"
                   "format=yuv420p[v%d]" % (i, i))
    sv, cum = "v0", durs[0]
    offs = []
    for i in range(1, len(PARTS)):
        o = max(0.0, cum - T)
        offs.append(o)
        out = "x%d" % i
        fcv.append("[%s][v%d]xfade=transition=fade:duration=%.2f:offset=%.3f[%s]"
                   % (sv, i, T, o, out))
        sv, cum = out, cum + durs[i] - T
    f1 = os.path.join(OUT, "v.fc.txt")
    open(f1, "w", encoding="utf-8").write(";".join(fcv))
    ov = os.path.join(OUT, "video.mp4")
    t_v = sh([video.get_ffmpeg_exe(), "-y"] + pre +
             ["-filter_complex_script", f1, "-map", "[%s]" % sv, "-an",
              "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr",
              "-cq", "23", "-b:v", "0", "-pix_fmt", "yuv420p", ov],
             "视频链 1066 秒成片", budget=600)

    # 2) 纯音频链（生产用的 adelay + amix）
    print("\n【2】仅音频链（生产写法：adelay + amix duration=longest）")
    fca = ["[%d:a]aresample=48000,asetpts=PTS-STARTPTS[a%d]" % (i, i)
           for i in range(len(PARTS))]
    for i in range(1, len(PARTS)):
        d = int(max(0.0, offs[i - 1]) * 1000)
        fca.append("[a%d]adelay=%d|0[ap%d]" % (i - 1, d, i))
    fca.append("[%s]amix=inputs=%d:duration=longest:normalize=0,"
               "alimiter=limit=0.95,atrim=0:%.3f[aout]"
               % ("".join("[ap%d]" % i for i in range(len(PARTS))),
                  len(PARTS), cum))
    f2 = os.path.join(OUT, "a.fc.txt")
    open(f2, "w", encoding="utf-8").write(";".join(fca))
    oa = os.path.join(OUT, "audio.m4a")
    t_a = sh([video.get_ffmpeg_exe(), "-y"] + pre +
             ["-filter_complex_script", f2, "-map", "[aout]",
              "-c:a", "aac", "-b:a", "192k", oa], "音频链 1066 秒", budget=600)

    print("\n" + "=" * 72)
    print("归因：视频链 %.1f 秒 | 音频链 %.1f 秒" % (t_v, t_a))
    print("=" * 72)


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(OUT, ignore_errors=True)
