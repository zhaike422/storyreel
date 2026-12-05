# -*- coding: utf-8 -*-
"""诊断：为什么合并 224 镜会把系统拖到「鼠标偶尔动一下」的程度。

系统日志无蓝屏/无断电/无非正常关机 → 不是内核崩溃，而是用户态资源耗尽。
本脚本按嫌疑排序，量化各嫌疑项。
"""
import glob
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import video  # noqa: E402


def show(title):
    print()
    print("=" * 66)
    print(title)
    print("=" * 66)


def probe_input_count():
    """分批合并的关键：递归第二层的输入数与滤镜图规模。"""
    show("嫌疑1：递归合并的输入规模（滤镜图与内存）")
    segs = sorted(glob.glob(
        "C:/Users/75123/Desktop/纪录片/木匠/project_20261003_105935/segments/*.mp4"))
    n = len(segs)
    print("  镜头总数 n =", n, " X_CHUNK =", video.X_CHUNK)
    import math
    first = math.ceil(n / video.X_CHUNK)
    print("  第一层产生分批文件数 =", first)
    # 第二层：把 first 个分批件再合并
    if first > video.X_CHUNK:
        print("  第二层：%d 个分批件合并 -> 又是 %d 批 ..." % (first, math.ceil(first / video.X_CHUNK)))
        lvl2 = math.ceil(first / video.X_CHUNK)
        print("  第二层产生 =", lvl2)
        if lvl2 > video.X_CHUNK:
            print("  第三层：%d 个 -> %d" % (lvl2, math.ceil(lvl2 / video.X_CHUNK)))
    fc = os.path.join("C:/Users/75123/Desktop/纪录片/木匠/_tmp_seg/_main1.mp4.fc.txt")
    if os.path.exists(fc):
        sz = os.path.getsize(fc)
        txt = open(fc, encoding="utf-8", errors="ignore").read()
        print("  实际 _main1 滤镜图文件: %d 字节 / %d 个分号分隔滤镜" % (sz, txt.count(";") + 1))
        print("  滤镜图前 300 字符:", txt[:300].replace("\n", " "))
        # 统计 xfade / adelay / amix 数量
        for key in ("xfade", "adelay", "amix", "atrim", "scale="):
            print("    %-8s 出现 %d 次" % (key, txt.count(key)))
    else:
        print("  未找到滤镜图文件")


def probe_mem():
    """每个分批件的解码内存占用。"""
    show("嫌疑2：解码内存（xfade 需要同时持有多路解码帧）")
    segs = sorted(glob.glob(
        "C:/Users/75123/Desktop/纪录片/木匠/project_20261003_105935/segments/*.mp4"))
    if not segs:
        print("  无片段")
        return
    p = subprocess.run([video.get_ffmpeg_exe(), "-i", segs[0]],
                       capture_output=True)
    t = p.stderr.decode("utf-8", "ignore")
    for line in t.splitlines():
        if "Stream #" in line:
            print("  ", line.strip()[:110])
    w, h, fps = 1920, 1080, 25
    frame = w * h * 1.5           # yuv420p
    print("  单帧 yuv420p 1080p = %.1f MB" % (frame / 1024 / 1024))
    for k in (2, 4, 8, 16, 32):
        print("    %2d 路并行解码缓存 ≈ %6.1f GB" % (k, k * frame * 25 / 1024 ** 3))
    print("  注：ffmpeg 的 xfade/acrossfade 会为每路输入维护解码帧队列，")
    print("      16 路 × 25fps 时若队列不收敛，内存可达数十 GB。")


def probe_parts_size():
    show("嫌疑3：磁盘写入速率（14 个分批件 + 全片重编码）")
    d = "C:/Users/75123/Desktop/纪录片/木匠/_tmp_seg"
    if not os.path.isdir(d):
        print("  目录不存在")
        return
    tot = 0
    rows = []
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f)
        if os.path.isfile(p):
            s = os.path.getsize(p)
            tot += s
            rows.append((f, s, os.path.getmtime(p)))
    for f, s, m in rows:
        import time
        print("  %-28s %7.1f MB  %s" % (f, s / 1024 / 1024,
                                       time.strftime("%H:%M:%S", time.localtime(m))))
    print("  合计 = %.0f MB" % (tot / 1024 / 1024))


def probe_gpu():
    show("嫌疑4：GPU 状态（驱动重置会表现为整机卡顿）")
    try:
        p = subprocess.run(["nvidia-smi",
                            "--query-gpu=name,memory.used,memory.total,"
                            "utilization.gpu,temperature.gpu",
                            "--format=csv"],
                           capture_output=True, timeout=30)
        print(p.stdout.decode("utf-8", "ignore").strip())
    except Exception as e:
        print("  nvidia-smi 不可用:", e)
    print("  _has_nvenc() =", video._has_nvenc())


def probe_tdr():
    show("嫌疑5：TDR（GPU 超时重置）事件")
    try:
        p = subprocess.run(
            ["wevtutil", "qe", "System",
             "/q:*[System[Provider[@Name='Display'] or Provider[@Name='nvlddmkm']]]",
             "/c:8", "/rd:true", "/f:text"],
            capture_output=True, timeout=60)
        t = p.stdout.decode("utf-8", "ignore")
        if "Event ID" not in t:
            print("  无 Display / nvlddmkm 事件（GPU 驱动未报告错误）")
        else:
            print(t[:1200])
    except Exception as e:
        print("  查询失败:", e)


if __name__ == "__main__":
    probe_input_count()
    probe_mem()
    probe_parts_size()
    probe_gpu()
    probe_tdr()
