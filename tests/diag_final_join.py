# -*- coding: utf-8 -*-
"""诊断：复现「最终汇合」那一步 —— 14 路串行 xfade 的真实资源需求。

现场证据（2026-10-03 20:33~20:34）:
  · 14 个 _xfpart 批次文件全部生成完毕，每批稳定 10.7~11.7 秒
  · 20:33:23 写出 _main1.mp4.fc.txt（最终汇合的滤镜脚本）
  · 20:34:33 _main1.mp4 停在 12,491,128 字节后再无增长
  · ffprobe 报 "moov atom not found" → 文件是被强杀的残片
  → 死机发生在**最终汇合写入过程中**，不是分批阶段，也不是叠加阶段

本次现场与之前所有实验的根本差异：
  之前测的都是 1~2 路输入；这里是 **14 路输入 + 13 个串行 xfade**。

xfade 的关键特性：offset 是「相对上一级输出」的，所以链式 xfade 在同一时刻
必须**同时持有多个输入的解码上下文**。串行 xfade 越多，解码器实例越多，
每路 1080p H.264 解码上下文的参考帧缓冲是实打实的内存。

本脚本做两件事：
  1. 用真实批次文件（若还在）直接跑那条汇合命令，全程采样内存/CPU/线程。
  2. 若真实文件已不在，用等价长度的合成素材复现 14 路串行 xfade 规模。
采样用 typeperf + 每 0.3 秒读一次进程峰值内存，最后给出结论。
"""
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FFMPEG = os.path.join(ROOT, "ffmpeg.exe")
FC = r"C:\Users\75123\Desktop\纪录片\木匠\_tmp_seg\_main1.mp4.fc.txt"
PARTS = r"C:\Users\75123\Desktop\纪录片\木匠\_tmp_seg"
WORK = os.path.join(HERE, "_diag_final")


def typeperf_cpu():
    out = subprocess.run(
        ["typeperf", r"\Processor(_Total)\% Processor Time", "-sc", "1"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    v = [float(m) for m in re.findall(
        r'"([0-9]+\.?[0-9]*)"', out.stdout.decode("utf-8", "ignore"))]
    return v[0] if v else -1.0


def avail_mem_mb():
    """系统可用物理内存（MB）。"""
    import ctypes
    import ctypes.wintypes as wt

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    s = MEMORYSTATUSEX()
    s.dwLength = ctypes.sizeof(s)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
    return int(s.ullAvailPhys / 1024 / 1024), int(s.dwMemoryLoad)


def proc_peak_mb(pid):
    """取进程 PeakWorkingSet（MB）。"""
    import ctypes
    import ctypes.wintypes as wt

    PROCESS_QUERY_LIMITED = 0x1000
    h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED, False, pid)
    if not h:
        return -1
    try:
        class PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]
        c = PMC()
        c.cb = ctypes.sizeof(PMC)
        ok = ctypes.windll.psapi.GetProcessMemoryInfo(h, ctypes.byref(c),
                                                      c.cb)
        if not ok:
            return -1
        return int(c.PeakWorkingSetSize / 1024 / 1024)
    finally:
        ctypes.windll.kernel32.CloseHandle(h)


def real_parts():
    """现场批次文件是否还在。"""
    if not os.path.isdir(PARTS):
        return []
    return sorted(f for f in os.listdir(PARTS)
                  if f.startswith("_xfpart0_") and f.endswith(".mp4"))


def make_synth(n, each_sec=8, size="1920x1080"):
    """造 n 段等长素材，用来复现 14 路规模。

    必须带音轨：滤镜图里每路都有 [i:a]，而 testsrc2 只出视频，
    会报 "Stream specifier ':a' ... matches no streams" 直接失败。
    这里用 sine 补一路 48kHz 立体声音轨。
    """
    os.makedirs(WORK, exist_ok=True)
    ps = []
    for i in range(n):
        p = os.path.join(WORK, "p%02d.mp4" % i)
        if not os.path.exists(p) or os.path.getsize(p) < 20000:
            subprocess.run(
                [FFMPEG, "-y",
                 "-f", "lavfi",
                 "-i", "testsrc2=size=%s:rate=25:duration=%d" % (size, each_sec),
                 "-f", "lavfi",
                 "-i", "sine=frequency=440:sample_rate=48000:duration=%d" % each_sec,
                 "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
                 "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest", p],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ps.append(p)
    return ps


def build_fc(n, each_sec=8, dur=0.6):
    """生成 n 路串行 xfade 的滤镜脚本，音频用 adelay+amix（与现场一致）。

    **踩坑记录**：第一版音频用了 acrossfade 串链，结果整条命令 EINVAL 失败
    （返回码 -22）。原因不是 n=14 太大，而是我手工验证时只给 2 路输入却引用
    14 路才有的标签 vx1/vx13 —— 标签不存在。
    教训（与本技能同源）：命令失败必须看 stderr，不要丢 DEVNULL，
    否则「0.3 秒失败」会被误读成「跑得极快」。

    音频必须复刻现场结构：现场 _main1.mp4.fc.txt 用的是
    [aN]aresample+adelay → amix=inputs=N:duration=longest:normalize=0，
    不是 acrossfade 串链。复现实验必须与现场同构，否则测出来的不是同一件事。
    """
    fc = []
    for i in range(n):
        fc.append("[%d:v]scale=1920:1080:force_original_aspect_ratio=disable,"
                  "setsar=1,settb=AVTB,setpts=PTS-STARTPTS,fps=25,"
                  "format=yuv420p[v%d]" % (i, i))
        fc.append("[%d:a]aresample=48000,asetpts=PTS-STARTPTS[a%d]" % (i, i))
    # 视频：串行 xfade 链
    cur_v = "v0"
    off = each_sec - dur
    for i in range(1, n):
        nv = "vx%d" % i
        fc.append("[%s][v%d]xfade=transition=fade:duration=%.3f:offset=%.3f[%s]"
                  % (cur_v, i, dur, off, nv))
        cur_v = nv
        off += each_sec - dur
    total = off + dur
    # 音频：adelay 显式摆位 + amix 并行汇流（与现场完全一致）
    alabels = []
    pos = 0.0
    for i in range(n):
        if i > 0:
            pos += each_sec - dur
        d = int(round(max(0.0, pos) * 1000))
        if d > 0:
            fc.append("[a%d]adelay=%d|0[ap%d]" % (i, d, i))
            alabels.append("ap%d" % i)
        else:
            alabels.append("a%d" % i)
    if n > 1:
        fc.append("%s amix=inputs=%d:duration=longest:normalize=0,"
                  "alimiter=limit=0.95,atrim=0:%.3f[aout]"
                  % ("".join("[%s]" % x for x in alabels), n, total))
    else:
        fc.append("[a0]alimiter=limit=0.95[aout]")
    return ";".join(fc), cur_v, "aout"


def run_case(label, n, venc, each_sec=8, cap=90):
    """跑一次 n 路串行 xfade 汇合，采样资源。"""
    parts = make_synth(n, each_sec)
    fc, vmap, amap = build_fc(n, each_sec)
    fcfile = os.path.join(WORK, "final.fc.txt")
    out = os.path.join(WORK, "final_out.mp4")
    with open(fcfile, "w", encoding="utf-8") as f:
        f.write(fc)
    if os.path.exists(out):
        os.remove(out)

    print("\n【%s】%d 路串行 xfade，每路 %d 秒" % (label, n, each_sec))
    t0 = time.time()
    cmd = [FFMPEG, "-y"]
    for p in parts:
        cmd += ["-i", p]
    cmd += ["-filter_complex_script", fcfile,
            "-map", "[%s]" % vmap, "-map", "[%s]" % amap]
    cmd += venc + ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                   "-ar", "48000", "-ac", "2", out]

    # 0.3 秒就失败说明命令本身有问题，务必保留 stderr 以便定位
    errlog = os.path.join(WORK, "err_%s_%d.log" % (label.replace(" ", ""), n))
    errf = open(errlog, "wb")
    p = subprocess.Popen(cmd, stdout=errf, stderr=subprocess.STDOUT)
    peak_mem, low_avail, low_load = 0, 10 ** 9, 0
    t_start = time.time()
    while p.poll() is None and (time.time() - t_start) < cap:
        m = proc_peak_mb(p.pid)
        if m > peak_mem:
            peak_mem = m
        av, ld = avail_mem_mb()
        low_avail = min(low_avail, av)
        low_load = max(low_load, ld)
        time.sleep(0.3)
    rc = p.poll()
    el = time.time() - t0
    errf.close()
    if rc is None:
        p.kill()
        p.wait()
        print("   !! 超时 %d 秒被终止（现场表现为整机失去响应）" % cap)
    print("   返回码=%s 用时=%.1f秒" % (rc, el))
    print("   ffmpeg 峰值内存 %d MB | 系统可用内存最低 %d MB | 内存占用率峰值 %d%%"
          % (peak_mem, low_avail, low_load))
    ok = os.path.exists(out) and os.path.getsize(out) > 100000
    print("   输出 %s" % ("正常 %.1f MB" % (os.path.getsize(out) / 1024 / 1024)
                          if ok else "失败/未完成"))
    if not ok:
        with open(errlog, "rb") as f:
            tail = f.read().decode("utf-8", "ignore").strip().splitlines()[-6:]
        print("   失败原因（stderr 末尾）：")
        for line in tail:
            print("      " + line)
    return dict(rc=rc, peak=peak_mem, low_avail=low_avail,
                low_load=low_load, ok=ok, el=el)


def main():
    os.makedirs(WORK, exist_ok=True)
    print("=" * 92)
    print("最终汇合阶段复现 —— %d 路串行 xfade 的资源需求" % 14)
    print("=" * 92)
    av, ld = avail_mem_mb()
    print("起始：可用内存 %d MB，内存占用率 %d%%" % (av, ld))
    rp = real_parts()
    if rp:
        print("现场批次文件仍在：%d 个" % len(rp))
    else:
        print("现场批次文件已不在，用等规模合成素材复现（每路 8 秒）")

    gpu = ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr",
           "-cq", "21", "-b:v", "0"]
    cpu = ["-c:v", "libx264", "-preset", "medium", "-crf", "18"]

    # 逐步加路数，看内存是否随 xfade 级数线性甚至超线性增长
    for n in (2, 6, 10, 14):
        run_case("GPU nvenc", n, gpu)

    run_case("CPU libx264", 14, cpu)


if __name__ == "__main__":
    sys.exit(main())
