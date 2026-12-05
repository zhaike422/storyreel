# -*- coding: utf-8 -*-
"""实测 smoke.mov 叠加的真实代价（ProRes 4444 / 12bit / 4:4:4 / 1.65GB）。

现场事实已确认：上次卡死时 `_main_ov.mp4` 不存在，叠加**根本没开始**，
所以 smoke.mov 不是上次的直接死因。但配置里 overlay_enabled=True +
overlay_loop_mode=loop，叠加是合并后的**下一步**，必然被执行。

本脚本用真实素材量测，判定它到底有多贵。
"""
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import video  # noqa: E402

SMOKE = "C:/Users/75123/Desktop/smoke.mov"
OUT = os.path.abspath("_exp_ov")
os.makedirs(OUT, exist_ok=True)


def make_main(seconds, label):
    """造一段主片用于叠加测试。"""
    p = os.path.join(OUT, label)
    if not os.path.exists(p):
        subprocess.run(
            [video.get_ffmpeg_exe(), "-y", "-f", "lavfi", "-i",
             "testsrc=size=1920x1080:rate=25:duration=%s" % seconds,
             "-f", "lavfi", "-i", "sine=frequency=440:duration=%s" % seconds,
             "-c:v", "h264_nvenc", "-preset", "p5", "-cq", "21", "-b:v", "0",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
             "-shortest", p], capture_output=True, timeout=300)
    return p


def run_ov(main, out, seconds, label, budget):
    """按生产写法叠加（loop 模式 + stream_loop -1）。"""
    fc = ("[1:v]format=rgba,setpts=N/(30.000000*TB),setsar=1[ov];"
          "[0:v][ov]overlay=x=(W-w)/2:y=(H-h)/2:shortest=0:"
          "eof_action=pass:format=auto[outv]")
    cmd = [video.get_ffmpeg_exe(), "-y", "-i", main, "-stream_loop", "-1",
           "-i", SMOKE, "-filter_complex", fc,
           "-map", "[outv]", "-map", "0:a?",
           "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21",
           "-b:v", "0", "-pix_fmt", "yuv420p", "-r", "25",
           "-t", "%.3f" % seconds, "-c:a", "copy", out]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=budget)
        el = time.time() - t0
        sz = os.path.getsize(out) if os.path.exists(out) else 0
        err = p.stderr.decode("utf-8", "ignore")
        sp = [l for l in err.splitlines() if "speed=" in l or "frame=" in l]
        print("  %-24s %7.1f 秒  %6.1f MB  exit=%d"
              % (label, el, sz / 1024 / 1024, p.returncode))
        if sp:
            print("      %s" % sp[-1].strip()[-70:])
        if p.returncode != 0:
            print("      失败: %s" % err.strip().splitlines()[-1][:120])
        return el
    except subprocess.TimeoutExpired:
        el = time.time() - t0
        print("  %-24s %7.1f 秒  >>> 超时（预算 %d 秒）" % (label, el, budget))
        return el


def main():
    print("=" * 70)
    print("smoke.mov 叠加代价实测")
    print("=" * 70)
    print("  素材: ProRes 4444 A8 / yuva444p12le / 1920x1080 / 30fps / 35.13 秒")
    print("  体积: %.2f GB  (码率 %.0f Mbps)" % (
        os.path.getsize(SMOKE) / 1024 ** 3,
        os.path.getsize(SMOKE) * 8 / 35.13 / 1e6))
    print("  has_alpha() =", video.has_alpha(SMOKE))
    print()

    for sec, budget in ((10, 300), (35, 420)):
        main_p = make_main(sec, "main%d.mp4" % sec)
        out = os.path.join(OUT, "ov%d.mp4" % sec)
        print("【测试】%d 秒成片（%.0f 秒素材需要循环 %.1f 次）"
              % (sec, 35.13, sec / 35.13))
        t = run_ov(main_p, out, sec, "叠加 %d 秒" % sec, budget)
        if t:
            print("      => 折算 1075 秒成片需要约 %.1f 分钟"
                  % (t / sec * 1075 / 60))
        print()


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(OUT, ignore_errors=True)
