# -*- coding: utf-8 -*-
"""诊断：GPU(NVENC) 编码 vs CPU(libx264) 编码 —— 真实 CPU 占用与桌面延迟对照。

背景：用户报告「以前全 CPU 跑 20 多分钟没事，启用 GPU 后开始死机」。
本脚本要回答：GPU 编码期间是否把系统资源（CPU / 桌面响应）压垮。

计量方式（关键教训：前两版自写 ctypes 计量层都是坏的）
  * CPU 占用：typeperf "\Processor(_Total)\% Processor Time" —— Windows 原生性能
    计数器，真实可信。前一版自写 GetSystemTimes 公式漏了 user 时间且 kernel 已含
    idle，导致 8 线程满载只测出 0.6%，结论全部作废。
  * 桌面延迟：DwmFlush() 阻塞时长，正常 ≈16.7ms（60Hz）。数值越大 = 桌面越卡。
    用户描述「鼠标偶尔动一下」正是 DWM 帧呈现被拖垮的表现。

每例输出 dur 秒视频，并校验测量窗口内 ffmpeg 进程存活，避免「编完才测空闲」。
"""
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FFMPEG = os.path.join(ROOT, "ffmpeg.exe")
WORK = os.path.join(HERE, "_diag_dwm")
SRC = os.path.join(WORK, "src.mp4")

_dwm = None


def get_dwm():
    global _dwm
    if _dwm is None:
        import ctypes
        _dwm = ctypes.WinDLL("dwmapi")
    return _dwm


def make_clip():
    os.makedirs(WORK, exist_ok=True)
    if os.path.exists(SRC) and os.path.getsize(SRC) > 20000:
        return
    cmd = [FFMPEG, "-y", "-f", "lavfi",
           "-i", "testsrc2=size=1920x1080:rate=25:duration=12",
           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", SRC]
    p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if p.returncode != 0 or not os.path.exists(SRC):
        raise SystemExit("生成测试片段失败")


def cpu_samples(count=6, interval=1):
    """用 typeperf 取系统总 CPU 占用率（%），返回列表。"""
    out = subprocess.run(
        ["typeperf", r"\Processor(_Total)\% Processor Time",
         "-sc", str(count), "-si", str(interval)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    text = out.stdout.decode("utf-8", "ignore")
    vals = [float(m) for m in re.findall(r'"([0-9]+\.?[0-9]*)"', text)]
    return vals


def measure_dwm(seconds=8.0, proc=None):
    """统计 DwmFlush 间隔；同时校验采样点是否落在 ffmpeg 存活期内。

    返回 (样本数, 平均ms, P95ms, 最大ms, >100ms次数, 存活采样比例%)
    """
    dwm = get_dwm()
    samples = []
    alive = 0
    checks = 0
    end = time.time() + seconds
    while time.time() < end:
        checks += 1
        if proc is not None and proc.poll() is None:
            alive += 1
        t0 = time.perf_counter()
        dwm.DwmFlush()
        samples.append((time.perf_counter() - t0) * 1000.0)
    if not samples:
        return (0, 0, 0, 0, 0, 0.0)
    s = sorted(samples)
    over = len([x for x in samples if x > 100])
    ratio = round(100.0 * alive / max(checks, 1), 1)
    return (len(s), round(sum(s) / len(s), 2), round(s[int(len(s) * .95)], 2),
            round(max(s), 2), over, ratio)


def run_case(label, venc, extra_in=None, dur=1200, measure=10):
    """跑一个编码用例，边跑边测 CPU 与 DWM。"""
    out = os.path.join(WORK, "out.mp4")
    if os.path.exists(out):
        os.remove(out)
    cmd = [FFMPEG, "-y", "-stream_loop", "-1", "-i", SRC]
    if extra_in:
        cmd += extra_in
    cmd += ["-t", str(dur), "-c:v"] + venc + [out]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2.5)  # 进入稳态
    cpus = cpu_samples(count=measure, interval=1)
    n, avg, p95, mx, over, ratio = measure_dwm(float(measure), proc=p)
    p.wait()
    ok = os.path.exists(out) and os.path.getsize(out) > 100000
    return dict(label=label, cpus=cpus, avg=avg, p95=p95, mx=mx,
                over=over, ratio=ratio, ok=ok)


def row(r):
    cpus = r["cpus"]
    cavg = round(sum(cpus) / len(cpus), 1) if cpus else -1
    cmax = round(max(cpus), 1) if cpus else -1
    warn = "" if r["ratio"] >= 90 else "  <-- 仅 %.0f%% 采样点在编码中" % r["ratio"]
    if not r["ok"]:
        warn += "  <-- 输出未生成，ffmpeg 提前失败"
    print("【%-10s】CPU 平均 %5.1f%% 峰值 %5.1f%% | DWM 平均 %6.2fms  P95 %6.2fms  "
          "最大 %7.2fms  >100ms %2d 次%s"
          % (r["label"], cavg, cmax, r["avg"], r["p95"], r["mx"], r["over"], warn))


def main():
    make_clip()
    cpu = ["libx264", "-preset", "medium", "-crf", "18"]
    gpu = ["h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "0"]

    print("=" * 96)
    print("GPU vs CPU 编码对照（RTX 3070 Ti / 16 逻辑核 / 驱动 616.66）")
    print("=" * 96)
    print("CPU 计量：typeperf 原生性能计数器（已校准：空闲 2~5%）")
    print("桌面延迟：DwmFlush 间隔，正常 ≈16.7ms；每例输出 1200 秒，测量 10 秒\n")

    cpus = cpu_samples(count=4, interval=1)
    n, avg, p95, mx, over, ratio = measure_dwm(4.0)
    row(dict(label="空闲基线", cpus=cpus, avg=avg, p95=p95, mx=mx,
             over=over, ratio=100.0, ok=True))

    row(run_case("CPU libx264", cpu))
    row(run_case("GPU nvenc", gpu))

    ov = ["-i", SRC]
    row(run_case("GPU+双输入", gpu, extra_in=ov))

    cpus = cpu_samples(count=4, interval=1)
    n, avg, p95, mx, over, ratio = measure_dwm(4.0)
    row(dict(label="归位", cpus=cpus, avg=avg, p95=p95, mx=mx,
             over=over, ratio=100.0, ok=True))

    for f in ("out.mp4",):
        fp = os.path.join(WORK, f)
        if os.path.exists(fp):
            try:
                os.remove(fp)
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
