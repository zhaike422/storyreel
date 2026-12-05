# -*- coding: utf-8 -*-
"""验证两个新线索：
1. flac 头部静音是否 ~0.4 秒（若是，-0.37 表观提前全解释，同步其实没问题）
2. 镜 58/106/118/163（全是批首镜 3n+1！）的次强峰在哪——若落在别的镜窗口，
   就是「内容重复」= 用户听到的叠音真凶
"""
import os
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.video import get_ffmpeg_exe

FF = get_ffmpeg_exe()
SR = 4000
NFFT = 512
HOP = 160
DECIM = 2
MIN_GAP_S = 1.5
RATIO = 1.15

BASE = r"C:\Users\75123\Desktop\纪录片\木匠"
PROJ = os.path.join(BASE, "project_20261003_105935")
MP4 = os.path.join(BASE, "完整纪录片_20261004_124517.mp4")
ASS = os.path.join(BASE, "完整纪录片_20261004_124517.ass")


def dec(path):
    p = subprocess.run([FF, "-v", "error", "-i", path, "-vn", "-map", "0:a:0",
                        "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "ignore")[:300])
    return np.frombuffer(p.stdout, dtype=np.float32).astype(np.float64)


def spec(x):
    if len(x) < NFFT:
        x = np.pad(x, (0, NFFT - len(x)))
    n = 1 + (len(x) - NFFT) // HOP
    fr = np.lib.stride_tricks.as_strided(
        x, shape=(n, NFFT), strides=(x.strides[0] * HOP, x.strides[0]))
    S = np.log(np.abs(np.fft.rfft(fr * np.hanning(NFFT), axis=1)) + 1e-8)
    S -= S.mean(axis=1, keepdims=True)
    S = S[:, ::DECIM]
    S /= (np.abs(S).max() + 1e-9)
    return S


def zncc(bank, query, block=2048):
    L = len(query)
    n = len(bank) - L + 1
    if n <= 0:
        return None
    q = query.reshape(-1)
    q = q / (np.linalg.norm(q) + 1e-12)
    out = np.empty(n, dtype=np.float64)
    for s0 in range(0, n, block):
        s1 = min(n, s0 + block)
        m = s1 - s0
        w = np.lib.stride_tricks.as_strided(
            bank[s0:s1], shape=(m, L, bank.shape[1]),
            strides=(bank.strides[0], bank.strides[0], bank.strides[1]))
        flat = np.ascontiguousarray(w).reshape(m, -1)
        out[s0:s1] = (flat @ q) / np.maximum(np.linalg.norm(flat, axis=1), 1e-12)
    return out


def head_silence(path, db_down=35.0):
    """flac 从头到首个有声采样的秒数（按峰值 -35dB 门限）。"""
    x = dec(path)
    if len(x) == 0:
        return 0.0, 0.0
    peak = np.abs(x).max()
    if peak <= 0:
        return float(len(x)) / SR, 0.0
    th = peak * (10.0 ** (-db_down / 20.0))
    idx = np.argmax(np.abs(x) > th)
    if np.abs(x[idx]) <= th:
        return float(len(x)) / SR, float(len(x)) / SR
    return idx / float(SR), len(x) / float(SR)


def tail_silence(path, db_down=35.0):
    x = dec(path)
    peak = np.abs(x).max()
    if peak <= 0:
        return 0.0
    th = peak * (10.0 ** (-db_down / 20.0))
    rev = np.abs(x)[::-1]
    idx = np.argmax(rev > th)
    if rev[idx] <= th:
        return float(len(x)) / SR
    return idx / float(SR)


def ass_subs(path):
    out = []
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line.startswith("Dialogue:"):
                continue
            c = line.split(":", 1)[1].split(",")
            out.append((_t(c[-9]), _t(c[-8]), c[-1]))
    out.sort()
    return out


def _t(s):
    h, m, sec = s.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec.replace(",", "."))


def main():
    print("=" * 64)
    print("[1] flac 头部/尾部静音测量（前 10 镜 + 4 个嫌疑镜）")
    print("=" * 64)
    print("  镜   头部静音   尾部静音   flac 总长")
    for i in list(range(1, 11)) + [58, 106, 118, 163]:
        p = os.path.join(PROJ, "audio", "%04d.flac" % i)
        hs, total = head_silence(p)
        ts = tail_silence(p)
        print("  %3d   %7.3f    %7.3f    %7.3f" % (i, hs, ts, total))

    print()
    print("=" * 64)
    print("[2] 4 个嫌疑镜的次强峰定位（次强峰落在哪个镜的字幕窗口？）")
    print("=" * 64)
    bank = spec(dec(MP4))
    subs = ass_subs(ASS)
    min_gap = int(MIN_GAP_S / (HOP / float(SR)))

    for num in (58, 106, 118, 163):
        q = spec(dec(os.path.join(PROJ, "audio", "%04d.flac" % num)))
        c = zncc(bank, q)
        if c is None:
            print("  镜 %d: 模板比成片长" % num)
            continue
        # 取前 4 个独立峰
        order = np.argsort(-c)
        picked = []
        for idx in order:
            if all(abs(int(idx) - p) >= min_gap for p in picked):
                picked.append(int(idx))
            if len(picked) >= 4:
                break
        print("\n  镜 %d（批首镜，字幕起点 %.2f 秒）:"
              % (num, subs[num - 1][0]))
        for rank, idx in enumerate(picked):
            pos = idx * HOP / SR
            # 落在哪个镜的字幕窗口
            owner = None
            for j, (st, en, txt) in enumerate(subs):
                if st - 0.5 <= pos <= en + 0.5:
                    owner = (j + 1, st, en, txt)
                    break
            ov = ("镜%d [%.2f-%.2f] %s" % (owner[0], owner[1], owner[2],
                                           owner[3][:10]) if owner else "无字幕窗口")
            print("    峰%d 相关 %.3f @ %8.2f 秒 -> %s"
                  % (rank + 1, float(c[idx]), pos, ov))


if __name__ == "__main__":
    main()
