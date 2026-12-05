# -*- coding: utf-8 -*-
"""决定性验证：为什么同机同素材，我的实验 90 秒跑完，实际却卡 27 分钟。

已排除：
  - 磁盘空间（C 盘剩 170G）/ 内存（31.9G 可用 24.5G）/ 蓝屏断电（无事件日志）
  - amix 音频汇流（实测 speed=22.4x，2 路与 14 路都正常）
  - 视频 xfade 链本身（实测 1066 秒成片 90.7 秒，speed=11.9x）
  - GPU 编码（_has_nvenc=True，配置 auto）

唯一未复现的差异：**生产环境与我的实验在「同一时刻」跑的东西不同**。
现场时间线显示 18:57-19:24 期间只有 _main1 在写，但同机同时还可能
有别的重负载（ComfyUI 出图 / IndexTTS / 浏览器），CPU 与磁盘被抢占。

本脚本测量：单独跑 vs 与模拟负载并发跑，差距有多大。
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
OUT = os.path.abspath("_exp5")
T = 0.6
os.makedirs(OUT, exist_ok=True)


def build_filter():
    n = len(PARTS)
    durs = [video.get_duration(p) for p in PARTS]
    fc = []
    for i in range(n):
        fc.append("[%d:v]scale=1920:1080:force_original_aspect_ratio=disable,"
                  "setsar=1,settb=AVTB,setpts=PTS-STARTPTS,fps=25,"
                  "format=yuv420p[v%d]" % (i, i))
    sv, cum = "v0", durs[0]
    for i in range(1, n):
        o = max(0.0, cum - T)
        out = "x%d" % i
        fc.append("[%s][v%d]xfade=transition=fade:duration=%.2f:offset=%.3f[%s]"
                  % (sv, i, T, o, out))
        sv, cum = out, cum + durs[i] - T
    return fc, sv, cum


def measure(tag, budget=900):
    fc, sv, total = build_filter()
    f = os.path.join(OUT, "%s.fc.txt" % tag)
    open(f, "w", encoding="utf-8").write(";".join(fc))
    out = os.path.join(OUT, "%s.mp4" % tag)
    pre = []
    for p in PARTS:
        pre += ["-i", p]
    # 用生产同款参数：-cq 21
    cmd = [video.get_ffmpeg_exe(), "-y"] + pre + [
        "-filter_complex_script", f, "-map", "[%s]" % sv, "-an",
        "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21",
        "-b:v", "0", "-pix_fmt", "yuv420p", out]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=budget)
        el = time.time() - t0
        sz = os.path.getsize(out) if os.path.exists(out) else 0
        err = p.stderr.decode("utf-8", "ignore")
        sp = [l for l in err.splitlines() if "speed=" in l]
        print("  %-22s %7.1f 秒 %8.1f MB  %s"
              % (tag, el, sz / 1024 / 1024, sp[-1].strip()[-26:] if sp else ""))
        return el
    except subprocess.TimeoutExpired:
        el = time.time() - t0
        print("  %-22s %7.1f 秒  >>> 超时（预算 %d 秒仍未完成）"
              % (tag, el, budget))
        return el


def hogs(n):
    """起 n 个吃满 CPU 的进程，模拟 ComfyUI 出图 / TTS 并发。"""
    ps = []
    for _ in range(n):
        # 注意：Popen 不支持 capture_output（那是 subprocess.run 的参数），
        # 要丢弃输出必须用 DEVNULL。
        ps.append(subprocess.Popen(
            [video.get_ffmpeg_exe(), "-y", "-f", "lavfi",
             "-i", "testsrc=size=1920x1080:rate=50", "-t", "9999",
             "-c:v", "libx264", "-preset", "veryfast",
             "-f", "null", "-"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    return ps


def main():
    print("=" * 72)
    print("决定性验证：并发负载对合并速度的影响")
    print("=" * 72)
    print()

    print("【基线】无并发，直接跑")
    base = measure("baseline")

    print("\n【并发】同时起 4 个 1080p 编码进程（模拟后台出图），再跑")
    ps = hogs(4)
    time.sleep(3)
    with_hog = measure("with_4_hogs")
    for p in ps:
        p.terminate()
    for p in ps:
        try:
            p.wait(timeout=10)
        except Exception:
            p.kill()

    print("\n" + "=" * 72)
    print("基线 %.1f 秒  |  并发 4 路时 %.1f 秒  |  慢 %.1f 倍"
          % (base, with_hog, (with_hog / base) if base else 0))
    print("=" * 72)


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(OUT, ignore_errors=True)
