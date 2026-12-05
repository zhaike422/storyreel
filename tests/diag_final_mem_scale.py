# -*- coding: utf-8 -*-
"""诊断：14 路串行 xfade 的内存是否随时长线性增长 —— 决定性实验。

上一轮实测（每路 8 秒）内存随路数线性暴涨：
    2 路 1.8 GB → 6 路 6.8 GB → 10 路 11.9 GB → 14 路 17.2 GB

关键质疑：现场每路约 77 秒（14 批 × 77s ≈ 1059 秒成片），我这里只有 8 秒。
**如果内存只随路数涨 → 现场约 17 GB，32 GB 机器扛得住，不是死机原因。**
**如果内存还随时长涨 → 现场 77/8 ≈ 9.6 倍，即 165 GB，必然爆内存 → 这就是真凶。**

xfade 的工作原理决定了答案：xfade 是「双输入滑窗」滤镜，
它必须为**整条链的每一级**同时保留缓冲，且链式嵌套时上游输出要整段喂给下游。
但更关键的是：xfade 输出是「无限流」，下游每一级都要缓存自己那一段的时间基。

所以本实验固定路数 14，只变时长：8 / 20 / 40 / 77 / 120 秒，
看内存是「恒定」还是「随时长线性增长」。

同时对照：把 77 秒的真实批次文件直接喂进去（最贴近现场）。
"""
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FFMPEG = os.path.join(ROOT, "ffmpeg.exe")
WORK = os.path.join(HERE, "_diag_final")
PARTS_DIR = r"C:\Users\75123\Desktop\纪录片\木匠\_tmp_seg"

sys.path.insert(0, HERE)
from diag_final_join import (avail_mem_mb, proc_peak_mb,  # noqa: E402
                             build_fc, make_synth)


def run(label, parts, venc, n, each_sec, cap=600):
    fc, vmap, amap = build_fc(n, each_sec)
    fcfile = os.path.join(WORK, "dur.fc.txt")
    out = os.path.join(WORK, "dur_out.mp4")
    with open(fcfile, "w", encoding="utf-8") as f:
        f.write(fc)
    if os.path.exists(out):
        os.remove(out)
    cmd = [FFMPEG, "-y"]
    for p in parts:
        cmd += ["-i", p]
    cmd += ["-filter_complex_script", fcfile,
            "-map", "[%s]" % vmap, "-map", "[%s]" % amap]
    cmd += venc + ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                   "-ar", "48000", "-ac", "2", out]
    errlog = os.path.join(WORK, "dur_err.log")
    errf = open(errlog, "wb")
    t0 = time.time()
    p = subprocess.Popen(cmd, stdout=errf, stderr=subprocess.STDOUT)
    peak, low_avail, low_load = 0, 10 ** 9, 0
    while p.poll() is None and (time.time() - t0) < cap:
        m = proc_peak_mb(p.pid)
        if m > peak:
            peak = m
        av, ld = avail_mem_mb()
        low_avail = min(low_avail, av)
        low_load = max(low_load, ld)
        time.sleep(0.3)
    rc = p.poll()
    el = time.time() - t0
    if rc is None:
        p.kill()
        p.wait()
    errf.close()
    ok = os.path.exists(out) and os.path.getsize(out) > 100000
    total_sec = each_sec * n
    print("  %-10s 路数 %2d 每路 %3d 秒(总 %4d 秒) | 返回码 %s 用时 %5.1fs | "
          "峰值内存 %6d MB | 可用内存最低 %6d MB | 占用率峰 %3d%% | %s"
          % (label, n, each_sec, total_sec, rc, el, peak, low_avail, low_load,
             "OK %.0f MB" % (os.path.getsize(out) / 1024 / 1024) if ok else "失败"))
    if not ok:
        with open(errlog, "rb") as f:
            lines = f.read().decode("utf-8", "ignore").strip().splitlines()
        for ln in lines[-3:]:
            print("        " + ln)
    return dict(peak=peak, low_avail=low_avail, low_load=low_load, ok=ok)


def real_parts_sorted():
    if not os.path.isdir(PARTS_DIR):
        return []
    return sorted(os.path.join(PARTS_DIR, f)
                  for f in os.listdir(PARTS_DIR)
                  if f.startswith("_xfpart0_") and f.endswith(".mp4"))


def main():
    os.makedirs(WORK, exist_ok=True)
    gpu = ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr",
           "-cq", "21", "-b:v", "0"]

    print("=" * 108)
    print("决定性实验：固定 14 路，只变单路时长，看内存是否随时长增长")
    print("=" * 108)
    av, ld = avail_mem_mb()
    print("起始：可用内存 %d MB，内存占用率 %d%%\n" % (av, ld))

    print("【A】GPU nvenc，14 路，时长递增")
    res = {}
    for sec in (8, 20, 40, 77, 120):
        parts = make_synth(14, sec)
        res[sec] = run("GPU", parts, gpu, 14, sec)
        if res[sec]["low_avail"] < 4000:
            print("        !! 可用内存已不足 4GB，再加时长很可能触发现场死机，停止")
            break

    print("\n【B】内存随时长的增长关系（固定 14 路）")
    pts = [(s, r["peak"]) for s, r in res.items() if r["ok"]]
    if len(pts) >= 2:
        base_s, base_m = pts[0]
        for s, m in pts[1:]:
            print("  时长 %3d→%3d 秒（×%.1f），内存 %6d→%6d MB（×%.2f）"
                  % (base_s, s, s / base_s, base_m, m,
                     m / base_m if base_m else 0))
        ratios = [(m / base_m) / (s / base_s) for s, m in pts[1:]]
        avg = sum(ratios) / len(ratios)
        print("  归一化比值（内存倍数 / 时长倍数）平均 = %.3f" % avg)
        if avg < 0.35:
            print("  → 内存主要随【路数】增长，几乎不随时长增长（斜率极低）")
        else:
            print("  → 内存【随时长显著增长】！按时长线性外推：")
            for target in (77, 200, 500, 1059):
                print("       总时长 %4d 秒 → 预计 %7.0f MB" % (target, base_m * target / base_s))

    rp = real_parts_sorted()
    if rp:
        print("\n【C】真实现场批次文件直接复现（最贴近死机现场）")
        print("  现场批次 %d 个" % len(rp))
        for p in rp[:1]:
            print("  单批体积 %.1f MB" % (os.path.getsize(p) / 1024 / 1024))
        r = run("真实批次", rp, gpu, len(rp), 77)
        if r["low_avail"] < 3000:
            print("  → 可用内存不足 3GB，这就是现场整机失去响应的直接原因")


if __name__ == "__main__":
    sys.exit(main())
