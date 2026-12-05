# -*- coding: utf-8 -*-
"""诊断：NVENC 编码会话反复创建/销毁，是否引发桌面卡顿。

推理链：
1. 已实测 CPU 编码占 90% CPU 却桌面流畅，GPU 编码只占 6.6% 却死机
   → 死机不是资源耗尽，而是 GPU/驱动路径的特有行为。
2. 真实工程里每次编码调用（分批合并 / 叠加 / 烧字幕 / 重编码）都是
   「起一个 ffmpeg 进程 → 新建 NVENC 会话 → 干几秒活 → 销毁会话」。
   224 镜分批合并意味着会话被反复创建销毁十几次。
   而我之前的所有编码测试都是「单次会话」，恰好测不到这个维度。
3. 已知 NVIDIA 历史上存在编码会话反复创建销毁相关的驱动异常。

因此本脚本模拟真实模式：短时间内连续创建/销毁 NVENC 会话 N 次，
全程用 DwmFlush 监测桌面帧呈现延迟，用 typeperf 监测 CPU，
并对比 CPU 编码会话的同样循环。

如果 GPU 会话抖动会拖垮桌面，应该能看到 DWM 延迟尖峰（>100ms）。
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
    subprocess.run([FFMPEG, "-y", "-f", "lavfi",
                    "-i", "testsrc2=size=1920x1080:rate=25:duration=8",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", SRC],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not os.path.exists(SRC):
        raise SystemExit("生成测试片段失败")


class DwmWatch(object):
    """后台持续采样 DWM 帧呈现延迟。"""

    def __init__(self):
        self.samples = []
        self._stop = False

    def _loop(self):
        dwm = get_dwm()
        while not self._stop:
            t0 = time.perf_counter()
            dwm.DwmFlush()
            self.samples.append((time.perf_counter() - t0) * 1000.0)

    def start(self):
        import threading
        self._th = threading.Thread(target=self._loop)
        self._th.daemon = True
        self._th.start()

    def stop(self):
        self._stop = True
        self._th.join(timeout=2.0)

    def report(self):
        s = sorted(self.samples)
        if not s:
            return "无样本"
        avg = sum(s) / len(s)
        p95 = s[int(len(s) * 0.95)]
        mx = s[-1]
        over50 = len([x for x in s if x > 50])
        over100 = len([x for x in s if x > 100])
        over500 = len([x for x in s if x > 500])
        return ("样本 %d | 平均 %6.2fms  P95 %7.2fms  最大 %8.2fms | "
                ">50ms %3d  >100ms %3d  >500ms %2d"
                % (len(s), avg, p95, mx, over50, over100, over500))


def cpu_now():
    """单次采样系统 CPU 占用（%）。

    用 Windows 原生性能计数器 typeperf，而不是自写 GetSystemTimes。
    教训：自写版本漏了 user 时间且 kernel 已含 idle，8 线程满载只测出 0.6%，
    结论完全错。typeperf 已校准：空闲 2~5%，满载趋近 100%。
    """
    out = subprocess.run(
        ["typeperf", r"\Processor(_Total)\% Processor Time", "-sc", "1"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    vals = [float(m) for m in re.findall(
        r'"([0-9]+\.?[0-9]*)"', out.stdout.decode("utf-8", "ignore"))]
    return round(vals[0], 1) if vals else -1.0


def one_session(venc, dur=4):
    """跑一次编码 = 创建并销毁一个 NVENC 会话。返回耗时秒。"""
    out = os.path.join(WORK, "sess.mp4")
    cmd = [FFMPEG, "-y", "-stream_loop", "-1", "-i", SRC,
           "-t", str(dur), "-c:v"] + venc + [out]
    t0 = time.time()
    p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return time.time() - t0, p.returncode


def main():
    make_clip()
    cpu = ["libx264", "-preset", "medium", "-crf", "18"]
    gpu = ["h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "0"]

    ROUNDS = 12
    print("=" * 96)
    print("NVENC 编码会话反复创建/销毁 —— 桌面影响对照（%d 轮）" % ROUNDS)
    print("=" * 96)
    print("模拟真实工程：每批合并 / 叠加 / 烧字幕各起一个 ffmpeg 进程，")
    print("即反复创建销毁编码会话。全程用 DwmFlush 监测桌面帧延迟。\n")

    # 基线
    w = DwmWatch()
    w.start()
    time.sleep(4)
    w.stop()
    print("【空闲基线】CPU %5.1f%%  DWM: %s" % (cpu_now(), w.report()))

    for label, venc in (("GPU 会话抖动", gpu), ("CPU 会话抖动", cpu)):
        w = DwmWatch()
        w.start()
        times, rcs = [], []
        peak = 0.0
        for _ in range(ROUNDS):
            dt, rc = one_session(venc)
            times.append(dt)
            rcs.append(rc)
            peak = max(peak, cpu_now())
        time.sleep(1.0)
        w.stop()
        avg = sum(times) / len(times)
        fail = len([x for x in rcs if x != 0])
        print("【%-10s】每会话 平均 %5.2fs  CPU峰值 %5.1f%%  失败 %d/%d  DWM: %s"
              % (label, avg, peak, fail, ROUNDS, w.report()))

    for f in ("sess.mp4",):
        fp = os.path.join(WORK, f)
        if os.path.exists(fp):
            try:
                os.remove(fp)
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
