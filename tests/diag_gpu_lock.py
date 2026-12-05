# -*- coding: utf-8 -*-
"""调查：加入 GPU 编码后开始死机 —— 重点查显存与驱动侧证据。

用户线索：CPU 跑 20 多分钟没事（只是音画不对位），加 GPU 后开始死机。
强假设：NVENC 编码会话与 ComfyUI 出图**抢显存**（8GB 卡），
       显存不足 → 驱动重置/TDR → 整机卡死（鼠标偶尔动 = 桌面合成器抢不到显存）。
"""
import os
import re
import subprocess
import sys
import datetime

WIN = os.environ.get("SystemRoot", r"C:\Windows")


def ev(cmd, timeout=90):
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return p.stdout.decode("utf-8", "ignore")
    except Exception as e:
        return ""


def show_events():
    print("=" * 74)
    print("1) nvlddmkm / Display 驱动事件全量（近 30 天）")
    print("=" * 74)
    t = ev(["wevtutil", "qe", "System",
            "/q:*[System[Provider[@Name='nvlddmkm'] or Provider[@Name='Display']]]",
            "/c:40", "/rd:true", "/f:text"])
    blocks = re.split(r"\[Event \d+:", t)[1:]
    if not blocks:
        print("  无事件")
    for b in blocks[:12]:
        eid = re.search(r"Event ID:\s*(\d+)", b)
        dt = re.search(r"Date:\s*(.+)", b)
        lvl = re.search(r"Level:\s*(.+)", b)
        src = re.search(r"Source:\s*(.+)", b)
        d = dt.group(1).strip() if dt else "?"
        print("  [%s] ID=%-4s %-12s %-10s" % (
            d[:19], eid.group(1) if eid else "?",
            (src.group(1).strip() if src else "?")[:12],
            (lvl.group(1).strip() if lvl else "")))
    print()


def show_event153_detail():
    print("=" * 74)
    print("2) Event ID 153 是什么（nvlddmkm，历史出现 4 次）")
    print("=" * 74)
    t = ev(["wevtutil", "qe", "System",
            "/q:*[System[Provider[@Name='nvlddmkm'] and (EventID=153)]]",
            "/c:3", "/rd:true", "/f:xml"])
    if "Event ID" not in t:
        print("  取不到明细")
        return
    for m in re.finditer(r"<EventID>153</EventID>", t):
        pass
    # 提取时间与消息
    times = re.findall(r"<TimeCreated[^>]*SystemTime=\"([^\"]+)\"", t)
    descs = re.findall(r"<Data Name=\"(.*?)\">(.*?)</Data>", t)
    for i, ts in enumerate(times[:3]):
        print("  时间: %s" % ts)
        for k, v in descs[:6]:
            print("     %-24s %s" % (k, v[:110]))
        print()
    print("  说明：153 通常与 GPU 引擎调度/超时相关，需结合时间点判断。")
    print()


def show_resource():
    print("=" * 74)
    print("3) 当前 GPU 状态与容量")
    print("=" * 74)
    t = ev(["nvidia-smi",
            "--query-gpu=name,memory.total,memory.used,memory.free,"
            "utilization.gpu,utilization.memory,encoder.stats."
            "sessionCount,temperature.gpu",
            "--format=csv"], timeout=30)
    print(t.strip() or "  nvidia-smi 无输出")
    print()
    print("  当前占用 GPU 的进程：")
    t2 = ev(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
             "--format=csv"], timeout=30)
    print(t2.strip() or "    无计算进程")
    t3 = ev(["nvidia-smi", "--query-accounted-apps=pid,process_name,gpu_utilization,"
             "max_memory_usage,encode_utilization,decode_utilization",
             "--format=csv"], timeout=30)
    if t3.strip():
        print("  WDDM 记账（含编码/解码会话）：")
        for l in t3.strip().splitlines()[:8]:
            print("   ", l[:100])
    print()


def show_dump_dirs():
    print("=" * 74)
    print("4) 显卡相关转储目录（存在即说明 GPU 崩过）")
    print("=" * 74)
    for rel in (r"LiveKernelReports", r"Minidump", r"WER\ReportArchive\Kernel"):
        d = os.path.join(WIN, rel)
        n = 0
        if os.path.isdir(d):
            for root, dirs, files in os.walk(d):
                for f in files:
                    fp = os.path.join(root, f)
                    try:
                        t = datetime.datetime.fromtimestamp(os.path.getmtime(fp))
                    except Exception:
                        continue
                    print("  %-40s %s  %d bytes" % (f[:40], t.strftime("%m-%d %H:%M"),
                                                     os.path.getsize(fp)))
                    n += 1
                    if n > 6:
                        break
        if not n:
            print("  %-40s 无文件" % rel)
    print()


def show_pagefile():
    print("=" * 74)
    print("5) 页面文件 / 提交内存现状（显存不足会引发提交量暴涨）")
    print("=" * 74)
    t = ev(["wmic", "pagefile", "list", "brief"], timeout=30)
    print(t.strip() or "  需管理员权限查询")
    t = ev(["wmic", "computersystem", "get", "AutomaticManagedPagefile"],
           timeout=30)
    print("  自动管理:", t.strip() or "N/A")
    t = ev(["wmic", "os", "get", "FreePhysicalMemory,TotalVisibleMemorySize"],
           timeout=30)
    print("  内存(字节):", t.strip() or "N/A")
    print()


if __name__ == "__main__":
    show_events()
    show_event153_detail()
    show_resource()
    show_dump_dirs()
    show_pagefile()
