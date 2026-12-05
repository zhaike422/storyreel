# -*- coding: utf-8 -*-
"""取证：死机时段（今天 18:5x-19:3x）的系统事件，区分蓝屏/断电/驱动崩溃/资源耗尽。"""
import os
import re
import subprocess
import sys

LOGS = ["System", "Application"]


def dump(log):
    print("=" * 70)
    print("==== %s ====" % log)
    try:
        p = subprocess.run(
            ["wevtutil", "qe", log, "/q:*[System[(Level=1) or (Level=2)]]",
             "/c:40", "/rd:true", "/f:text"],
            capture_output=True, timeout=90)
    except Exception as e:
        print("  导出失败:", e)
        return
    t = p.stdout.decode("utf-8", errors="ignore")
    blocks = re.split(r"\[Event \d+:", t)[1:]
    shown = 0
    for b in blocks:
        eid = re.search(r"Event ID:\s*(\d+)", b)
        prov = re.search(r"Source:\s*(.+)", b)
        dt = re.search(r"Date:\s*(.+)", b)
        msg = re.search(r"\r?\n(?:Message|消息):\r?\n(.+)", b)
        if not dt:
            continue
        d = dt.group(1).strip()
        if not d.startswith("2026-10-03"):
            continue
        # 只看 18:00 之后
        if len(d) >= 19 and d[11:13] < "18":
            continue
        one = (msg.group(1).strip()[:110] if msg else "")
        one = one.replace("\n", " ")
        print("  [%s] ID=%-4s %-22s %s" % (
            d[:19], eid.group(1) if eid else "?",
            (prov.group(1).strip()[:22] if prov else "?"), one))
        shown += 1
        if shown >= 12:
            break
    if not shown:
        print("  （18:00 之后无 Error/Critical 事件）")


def dump_special():
    """单独查关键 ID：41 断电/异常关机、6008 非正常关机、1001 BugCheck 蓝屏。"""
    print("=" * 70)
    print("==== 关键事件 ID（41/6008/1001/1074）====")
    for eid in ("41", "6008", "1001", "1074"):
        try:
            p = subprocess.run(
                ["wevtutil", "qe", "System", "/q:*[System[EventID=%s]]" % eid,
                 "/c:4", "/rd:true", "/f:text"],
                capture_output=True, timeout=60)
            t = p.stdout.decode("utf-8", errors="ignore")
            blocks = re.split(r"\[Event \d+:", t)[1:]
            if not blocks:
                print("  ID=%-5s 无记录" % eid)
                continue
            for b in blocks[:2]:
                dt = re.search(r"Date:\s*(.+)", b)
                msg = re.search(r"\r?\n(?:Message|消息):\r?\n(.+)", b)
                d = dt.group(1).strip()[:19] if dt else "?"
                m = (msg.group(1).strip()[:150].replace("\n", " ") if msg else "")
                print("  ID=%-5s [%s] %s" % (eid, d, m))
        except Exception as e:
            print("  ID=%s 查询失败: %s" % (eid, e))


def dump_dumps():
    """看有没有 minidump（蓝屏转储）。"""
    d = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Minidump")
    print("=" * 70)
    print("==== 蓝屏转储 ====")
    try:
        fs = os.listdir(d)
        if not fs:
            print("  无 minidump（大概率不是蓝屏）")
        else:
            for f in sorted(fs)[-5:]:
                print("  ", f, os.path.getsize(os.path.join(d, f)), "bytes")
    except Exception as e:
        print("  无法访问 Minidump:", e)


if __name__ == "__main__":
    for lg in LOGS:
        dump(lg)
    dump_special()
    dump_dumps()
