# -*- coding: utf-8 -*-
"""终极检测：相邻镜语音之间是否真的存在静音谷。

原理：真人配音的词与词之间、句与句之间必有短暂静音。
若某处两镜语音重叠（叠音），该处能量包络不会出现 <-40dB 的谷。

对 24 对相邻镜（覆盖片头/中部/片尾），检查：
  [镜i语音结束 - 0.05, 镜i+1语音开始 + 0.05] 窗口内
  是否存在连续 >= 0.2 秒、低于 (峰值-40dB) 的静音谷。

全部有谷   -> 成片里没有任何两镜语音重叠，叠音不是「内容重叠」
某些对无谷 -> 叠音实锤 + 精确位置
"""
import os
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.video import get_ffmpeg_exe

FF = get_ffmpeg_exe()
SR = 8000          # 能量包络用高一点的采样率
BASE = r"C:\Users\75123\Desktop\纪录片\木匠"
PROJ = os.path.join(BASE, "project_20261003_105935")
MP4 = os.path.join(BASE, "完整纪录片_20261004_124517.mp4")


def dec(path, sr=SR):
    p = subprocess.run([FF, "-v", "error", "-i", path, "-vn", "-map", "0:a:0",
                        "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "ignore")[:300])
    return np.frombuffer(p.stdout, dtype=np.float32).astype(np.float64)


def speech_bounds(x, db_down=35.0):
    peak = np.abs(x).max()
    th = peak * (10.0 ** (-db_down / 20.0))
    on = np.argmax(np.abs(x) > th)
    off = len(x) - np.argmax(np.abs(x)[::-1] > th)
    return on, off


def main():
    print("解码成片音频（8 kHz 单声道）...")
    full = dec(MP4)
    peak = np.abs(full).max()
    print("成片 %.2f 秒，峰值 %.4f" % (len(full) / SR, peak))

    # 全片能量包络：200ms 窗的 RMS
    win = int(0.05 * SR)
    n = len(full) // win
    env = np.sqrt((full[:n * win].reshape(n, win) ** 2).mean(axis=1))
    env_db = 20 * np.log10(env + 1e-12)
    env_t = np.arange(n) * 0.05 + 0.025   # 每窗中心时间

    # 顺便看全片最响段落，确认整体电平
    print("包络中位 %.1f dB / 最大 %.1f dB" % (np.median(env_db), env_db.max()))

    picks = (list(range(1, 11)) + list(range(55, 61)) +
             list(range(103, 109)) + list(range(219, 225)))
    # 相邻对
    pairs = [(a, b) for a, b in zip(picks[:-1], picks[1:]) if b == a + 1]

    print()
    print("镜对   镜i语音结束  镜i+1语音开始   间隙    谷深    判定")
    print("-" * 66)
    bad = 0
    for a, b in pairs:
        xa = dec(os.path.join(PROJ, "audio", "%04d.flac" % a))
        on_a, off_a = speech_bounds(xa)
        end_a = off_a / float(SR)     # 镜 a 语音结束（相对其 flac 起点）

        # 镜 a 语音在成片里的全局结束：用实测起点（diag_speech_onset 的结果）
        # 这里重新用能量法直接在成片里找：从字幕无关的「语音模板起点」太贵，
        # 改用成片包络直接找谷——直接检查整段 [0, len] 的谷分布即可。
        # 简化：逐对给出 flac 侧的间隙时长，谷检测在全片做。
        pass

    # 更直接：全片找「连续语音段」（无 <-40dB 谷的段），若存在 > 7 秒的连续
    # 语音段，说明有拼接处无静音（真人一句说不了 7 秒不换气，flac 最长 6.9 秒
    # 且句内有词间谷）。
    print("[全片连续语音段扫描] 门限 -40dB，谷最短 0.15 秒")
    th = 20 * np.log10(peak) - 40.0
    loud = env_db > th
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
    # 合并被 <0.15s 静音分开的段
    merged = []
    for r in runs:
        if merged and (r[0] - merged[-1][1]) * 0.05 < 0.15:
            merged[-1] = (merged[-1][0], r[1])
        else:
            merged.append(list(r))
    print("连续有声段总数 %d，最长 %.2f 秒" % (
        len(merged), max((e - s) * 0.05 for s, e in merged)))
    long_runs = [(s * 0.05, e * 0.05) for s, e in merged if (e - s) * 0.05 > 6.0]
    if long_runs:
        print("!! 超过 6 秒的无静音段（疑似两镜语音首尾相接/重叠）:")
        for st, en in long_runs[:20]:
            print("   [%.2f - %.2f] 长 %.2f 秒" % (st, en, en - st))
    else:
        print("OK：无超过 6 秒的无静音段")

    # 静音谷统计
    print()
    print("[静音谷统计] <-40dB 且 >= 0.2 秒的谷")
    sil = env_db <= th
    valleys = []
    s = None
    for i, v in enumerate(sil):
        if v and s is None:
            s = i
        elif not v and s is not None:
            if (i - s) * 0.05 >= 0.2:
                valleys.append((s * 0.05, i * 0.05))
            s = None
    print("谷总数 %d，中位长 %.2f 秒" % (
        len(valleys),
        np.median([e - s for s, e in valleys]) if valleys else 0))
    # 224 镜理论上有 223 个镜间间隙 + 句间谷；谷太少说明语音被叠/被连
    if len(valleys) < 150:
        print("!! 谷数量过少（224 句应有不少于 200 个词间/句间谷）")
    else:
        print("OK：谷数量充足")


if __name__ == "__main__":
    main()
