# -*- coding: utf-8 -*-
"""关键验证：为什么「开 GPU 就死机，CPU 就没事」。

已确认：
  - 卡是 RTX 3070 Ti，**总显存仅 8192 MiB**，当前已被占 996 MiB
  - GPU 进程里有 **After Effects 2024 (AfterFX.exe)**、dwm.exe（桌面合成器）、
    WorkBuddy.exe、Edge WebView、aDrive 等一票常驻
  - 用户线索：CPU 编码跑 20 多分钟没事；启用 h264_nvenc 后开始死机

核心假设：**NVENC 编码会话与这些常驻程序抢那 8GB 显存**。
  - NVENC 会为 1080p 编码开一大块编码缓冲区（实测 1920x1080 常见数十~数百 MB）
  - 显存不够时，WDDM 会触发「显存分页」，把 GPU 页面换出到系统内存
  - 桌面合成器 dwm.exe 因此拿不到显存 → 画面停更 → 表现为「鼠标偶尔动一下」
  - 同时 xfade/overlay 滤镜要维护大量解码帧缓存，CPU 内存也一起吃紧

本脚本量化：NVENC 编码 1080p 时实际占多少显存（用 nvidia-smi 前后对比）。
"""
import os
import re
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import video  # noqa: E402

OUT = os.path.abspath("_exp_gpu")


def smi(q):
    try:
        p = subprocess.run(["nvidia-smi", "--query-gpu=" + q,
                            "--format=csv,noheader,nounits"],
                           capture_output=True, timeout=20)
        return p.stdout.decode("utf-8", "ignore").strip()
    except Exception:
        return "?"


def watch(stop, out):
    """采样显存占用峰值。"""
    peak_used = 0
    peak_enc = 0
    while not stop[0]:
        u = smi("memory.used")
        try:
            peak_used = max(peak_used, int(u))
        except Exception:
            pass
        e = smi("utilization.encoder")
        try:
            peak_enc = max(peak_enc, int(e))
        except Exception:
            pass
        out[0], out[1] = peak_used, peak_enc
        time.sleep(0.4)


def measure(label, enc_args, seconds=12, extra_input=False):
    os.makedirs(OUT, exist_ok=True)
    main = os.path.join(OUT, "m.mp4")
    if not os.path.exists(main):
        subprocess.run(
            [video.get_ffmpeg_exe(), "-y", "-f", "lavfi", "-i",
             "testsrc=size=1920x1080:rate=25:duration=%s" % seconds,
             "-f", "lavfi", "-i", "sine=frequency=440:duration=%s" % seconds,
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", main], capture_output=True, timeout=120)
    out = os.path.join(OUT, "o_%s.mp4" % label)
    cmd = [video.get_ffmpeg_exe(), "-y", "-i", main]
    if extra_input:
        cmd += ["-stream_loop", "-1", "-i",
                "C:/Users/75123/Desktop/smoke.mov"]
    cmd += ["-t", str(seconds)]
    if extra_input:
        fc = ("[0:v][1:v]overlay=0:0:shortest=0:eof_action=pass[ov]")
        cmd += ["-filter_complex", fc, "-map", "[ov]", "-map", "0:a"]
    else:
        cmd += ["-map", "0:v", "-map", "0:a"]
    cmd += enc_args + ["-pix_fmt", "yuv420p", out]

    before = smi("memory.used")
    stop = [False]
    res = [0, 0]
    t = threading.Thread(target=watch, args=(stop, res), daemon=True)
    t.start()
    t0 = time.time()
    subprocess.run(cmd, capture_output=True, timeout=180)
    el = time.time() - t0
    time.sleep(0.6)
    stop[0] = True
    t.join(timeout=2)
    after = smi("memory.used")
    print("  %-22s 耗时 %5.1f 秒 | 显存 前 %s MiB -> 峰 %s MiB -> 后 %s MiB | 编码器峰值 %s%%"
          % (label, el, before, res[0], after, res[1]))
    return res[0]


def main():
    print("=" * 74)
    print("显存争抢量化：NVENC 编码 vs CPU 编码")
    print("=" * 74)
    total = smi("memory.total")
    used0 = smi("memory.used")
    enc_sess = smi("encoder.stats.sessionCount")
    print("  显卡总显存: %s MiB   启动前已用: %s MiB   编码器会话: %s"
          % (total, used0, enc_sess))
    print()
    print("  常驻占显存的程序里包含 After Effects 2024、dwm.exe(桌面合成器)、")
    print("  WorkBuddy、Edge WebView、aDrive 等 —— 8GB 卡上已不宽裕。")
    print()

    cpu = ["-c:v", "libx264", "-preset", "medium", "-crf", "18"]
    gpu = ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21",
           "-b:v", "0"]

    print("【测1】CPU 编码 1080p 12 秒")
    measure("cpu", cpu)
    print("【测2】GPU(NVENC) 编码 1080p 12 秒")
    measure("gpu", gpu)
    print("【测3】GPU 编码 + ProRes4444 loop 叠加（你的真实配置）")
    if os.path.exists("C:/Users/75123/Desktop/smoke.mov"):
        measure("gpu_ov", gpu, extra_input=True)
    else:
        print("  smoke.mov 不存在，跳过")
    print()
    print("=" * 74)
    print("若 GPU 编码时显存峰值逼近总容量，桌面合成器就会拿不到显存，")
    print("表现为窗口不动、鼠标偶尔闪一下 —— 与你的描述一致。")
    print("=" * 74)


if __name__ == "__main__":
    import shutil
    try:
        main()
    finally:
        shutil.rmtree(OUT, ignore_errors=True)
