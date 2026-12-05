# -*- coding: utf-8 -*-
"""验证修复：用真实现场批次文件跑「X_CHUNK=4」的多层分批汇合。

修复前：分批 16 镜 → 汇合 14 路 → 峰值 24,958 MB、可用内存 1 MB、占用率 99%
修复后：全链路 4 路 → 预期每层约 4 GB，可用内存保持健康

本脚本直接调用 core/video._xfade_concat 走真实代码路径（而非自己拼命令），
所以验的是「程序真实会做的事」，不是实验室近似。
全程采样 ffmpeg 峰值内存与系统可用内存，并检查最终文件是否真的产出。
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from core import video  # noqa: E402
from diag_final_join import avail_mem_mb, proc_peak_mb  # noqa: E402

PARTS_DIR = r"C:\Users\75123\Desktop\纪录片\木匠\_tmp_seg"
WORK = os.path.join(HERE, "_diag_final")


def real_parts():
    if not os.path.isdir(PARTS_DIR):
        return []
    return sorted(os.path.join(PARTS_DIR, f)
                  for f in os.listdir(PARTS_DIR)
                  if f.startswith("_xfpart0_") and f.endswith(".mp4"))


def main():
    parts = real_parts()
    if not parts:
        print("现场批次文件不在，跳过（需 %s 下有 _xfpart0_*.mp4）" % PARTS_DIR)
        return 0
    durs = [video.get_duration(p) for p in parts]
    print("现场批次 %d 个，单批平均 %.1f 秒，总时长约 %.0f 秒"
          % (len(parts), sum(durs) / len(durs), sum(durs)))
    print("X_CHUNK = %d  → 修复后每层最多 %d 路"
          % (video.X_CHUNK, video.X_CHUNK))
    if len(parts) <= video.X_CHUNK:
        print("批次 %d <= %d，无需分批，本用例不成立" % (len(parts), video.X_CHUNK))
        return 0

    out = os.path.join(WORK, "fixed_join.mp4")
    if os.path.exists(out):
        os.remove(out)
    lines = []

    def log(msg):
        lines.append(str(msg))
        print("   " + str(msg))

    cfg = {"width": 1920, "height": 1080, "fps": 25, "transition": "fade",
           "hwaccel": "off"}      # 用 CPU 避免受 GPU 因素干扰，专测内存
    t0 = time.time()
    # 用 Popen 包装 _run 难以拦截，改为旁路采样：这里直接跑，
    # 采样靠一个后台线程轮询 ffmpeg 进程。
    import threading
    stats = {"peak": 0, "low": 10 ** 9, "load": 0, "stop": 0}

    def watch():
        while not stats["stop"]:
            # 找出当前 ffmpeg 子进程
            try:
                outp = subprocess.run(
                    ["tasklist", "/FI", "IMAGENAME eq ffmpeg.exe", "/NH", "/FO", "CSV"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                for line in outp.stdout.decode("utf-8", "ignore").splitlines():
                    if "ffmpeg.exe" not in line:
                        continue
                    parts_ = [x.strip('" ') for x in line.split('","')]
                    try:
                        pid = int(parts_[1])
                    except (IndexError, ValueError):
                        continue
                    m = proc_peak_mb(pid)
                    if m > stats["peak"]:
                        stats["peak"] = m
            except Exception:
                pass
            av, ld = avail_mem_mb()
            stats["low"] = min(stats["low"], av)
            stats["load"] = max(stats["load"], ld)
            time.sleep(0.5)

    th = threading.Thread(target=watch)
    th.daemon = True
    th.start()
    err = None
    try:
        video._xfade_concat(parts, durs, "fade", 0.6, out, cfg, log=log)
    except Exception as e:            # noqa: BLE001
        err = "%s: %s" % (type(e).__name__, e)
    finally:
        stats["stop"] = 1
        th.join(timeout=3)

    el = time.time() - t0
    print("\n--- 结果 ---")
    print("用时 %.1f 秒" % el)
    print("ffmpeg 峰值内存 %d MB" % stats["peak"])
    print("系统可用内存最低 %d MB，内存占用率峰值 %d%%" % (stats["low"], stats["load"]))
    if err:
        print("失败：%s" % err)
    ok = os.path.exists(out) and os.path.getsize(out) > 100000
    print("输出文件：%s" % ("%.1f MB" % (os.path.getsize(out) / 1024 / 1024)
                            if ok else "未生成"))
    if ok:
        d = video.get_duration(out)
        print("成片时长 %.1f 秒（应约等于各批之和 %.1f 秒）"
              % (d, sum(durs) - 0.6 * (len(parts) - 1)))
    # 与修复前对比
    print("\n--- 与修复前对比 ---")
    print("  修复前（14 路一次汇合）：峰值 24958 MB，可用内存 1 MB，占用率 99%")
    print("  修复后（%d 路多层汇合）：峰值 %d MB，可用内存 %d MB，占用率 %d%%"
          % (video.X_CHUNK, stats["peak"], stats["low"], stats["load"]))
    healthy = stats["low"] > 3000
    print("  结论：%s" % ("可用内存保持健康，不会再把系统压到假死"
                          if healthy else "仍有内存压力，需继续降低 X_CHUNK"))
    return 0 if healthy and not err else 1


if __name__ == "__main__":
    sys.exit(main())
