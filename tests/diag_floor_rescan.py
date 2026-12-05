# -*- coding: utf-8 -*-
"""1) 测成片真静音底噪；2) 用底噪感知门限重扫超长有声段；
3) 用固定归一化的全片 bank 复核两个「重叠」警报点。
"""
import os
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.video import get_ffmpeg_exe

FF = get_ffmpeg_exe()
SR = 8000
BASE = r"C:\Users\75123\Desktop\纪录片\木匠"
PROJ = os.path.join(BASE, "project_20261003_105935")
MP4 = os.path.join(BASE, "完整纪录片_20261004_124517.mp4")


def dec(path):
    p = subprocess.run([FF, "-v", "error", "-i", path, "-vn", "-map", "0:a:0",
                        "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "ignore")[:300])
    return np.frombuffer(p.stdout, dtype=np.float32).astype(np.float64)


def env_db(x, win_s=0.05):
    win = int(win_s * SR)
    n = len(x) // win
    env = np.sqrt((x[:n * win].reshape(n, win) ** 2).mean(axis=1))
    return 20 * np.log10(env + 1e-12)


def main():
    full = dec(MP4)
    e = env_db(full)
    peak_db = e.max()

    # [1] 真静音底噪：镜1语音结束(3.74)~镜2语音开始(4.57) 之间
    #     取 [3.95, 4.35]；以及片尾 [1063.5, 1065.5]（末镜留白）
    def zone_db(t0, t1):
        i0, i1 = int(t0 / 0.05), int(t1 / 0.05)
        return e[i0:i1]
    z1 = zone_db(3.95, 4.35)
    z2 = zone_db(1063.5, 1065.5)
    print("[1] 底噪测量（50ms 窗 RMS）")
    print("    镜1-2 间隙 [3.95-4.35]:  中位 %.1f dB, 最大 %.1f dB"
          % (np.median(z1), z1.max()))
    print("    片尾留白 [1063.5-1065.5]: 中位 %.1f dB, 最大 %.1f dB"
          % (np.median(z2), z2.max()))
    floor_db = max(np.median(z1), np.median(z2))
    print("    => 真静音底噪约 %.1f dB（全片峰值 %.1f dB）"
          % (floor_db, peak_db))

    # [2] 底噪感知门限重扫：门限 = 底噪 + 8 dB
    th = floor_db + 8.0
    print("\n[2] 门限 %.1f dB 重扫连续有声段（谷 >= 0.15 秒断开）" % th)
    loud = e > th
    runs = []
    s = None
    for i, v in enumerate(loud):
        if v and s is None:
            s = i
        elif not v and s is not None:
            runs.append((s, i))
            s = None
    if s is not None:
        runs.append((s, len(loud)))
    merged = []
    for r in runs:
        if merged and (r[0] - merged[-1][1]) * 0.05 < 0.15:
            merged[-1] = (merged[-1][0], r[1])
        else:
            merged.append(list(r))
    longest = max((b - a) * 0.05 for a, b in merged)
    print("    有声段 %d 个，最长 %.2f 秒" % (len(merged), longest))
    longs = [(a * 0.05, b * 0.05) for a, b in merged if (b - a) * 0.05 > 6.0]
    if longs:
        print("    >6 秒段：")
        for st, en in longs[:15]:
            print("      [%.2f - %.2f] %.2f 秒" % (st, en, en - st))
    else:
        print("    OK：无 >6 秒连续有声段（之前 -40dB 门限的报警是底噪误报）")

    # [3] 复核「重叠」警报点 [35.34-36.25]：直接看包络细节 + 镜7/8 的真实位置
    print("\n[3] 警报点包络细节")
    for t0, t1, tag in ((33.0, 41.0, "镜7/8 区"), (719.5, 721.0, "镜154/5 区")):
        i0, i1 = int(t0 / 0.05), int(t1 / 0.05)
        seg = e[i0:i1]
        # 找段内所有 >=0.12s 的谷
        below = seg < th
        valleys = []
        s = None
        for i, v in enumerate(below):
            if v and s is None:
                s = i
            elif not v and s is not None:
                if (i - s) * 0.05 >= 0.12:
                    valleys.append((t0 + s * 0.05, t0 + i * 0.05))
                s = None
        if s is not None:
            valleys.append((t0 + s * 0.05, t1))
        print("    %s [%.1f-%.1f] 谷（>=0.12s，<%.0fdB）：%s"
              % (tag, t0, t1, th,
                 "; ".join("%.2f-%.2f" % v for v in valleys[:8]) or "无谷！"))


if __name__ == "__main__":
    main()
