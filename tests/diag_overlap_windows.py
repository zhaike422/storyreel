# -*- coding: utf-8 -*-
"""检查 10 个「超长无静音段」内是否两镜语音共存（真叠音）还是首尾相接。

对每个窗口：用 ass 定位覆盖的镜号，对这些镜的**纯语音模板**在窗口 ±4 秒
内做局部 ZNCC，画出每镜的「匹配区间」。若两镜匹配区间重叠 -> 真叠音；
若首尾相接（间隙≈0）-> 间隙闭合 bug；若只有一镜 -> 长句误报。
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

BASE = r"C:\Users\75123\Desktop\纪录片\木匠"
PROJ = os.path.join(BASE, "project_20261003_105935")
MP4 = os.path.join(BASE, "完整纪录片_20261004_124517.mp4")
ASS = os.path.join(BASE, "完整纪录片_20261004_124517.ass")

WINDOWS = [
    (0.25, 6.75), (33.25, 40.40), (125.00, 133.05), (167.85, 173.95),
    (197.90, 204.60), (335.05, 342.45), (507.65, 515.75), (623.40, 630.20),
    (719.75, 726.10), (939.30, 945.40),
]


def dec(path):
    p = subprocess.run([FF, "-v", "error", "-i", path, "-vn", "-map", "0:a:0",
                        "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "ignore")[:300])
    return np.frombuffer(p.stdout, dtype=np.float32).astype(np.float64)


def spec_frames(x):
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


def speech_bounds(x, db_down=35.0):
    peak = np.abs(x).max()
    th = peak * (10.0 ** (-db_down / 20.0))
    on = np.argmax(np.abs(x) > th)
    off = len(x) - np.argmax(np.abs(x)[::-1] > th)
    return on, off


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
    subs = ass_subs(ASS)
    full = dec(MP4)
    print("成片 %.1f 秒" % (len(full) / SR))
    for w0, w1 in WINDOWS:
        # 覆盖的镜：字幕窗口与 [w0-1, w1+1] 相交
        cand = [i + 1 for i, (st, en, t) in enumerate(subs)
                if st < w1 + 1.5 and en > w0 - 1.5]
        print("\n=== 窗口 [%.2f, %.2f]（长 %.2f 秒）涉及镜 %s ==="
              % (w0, w1, w1 - w0, cand[:8]))
        # 局部 bank：窗口 ±4 秒
        b0 = max(0, int((w0 - 4.0) * SR))
        b1 = min(len(full), int((w1 + 4.0) * SR))
        bank = spec_frames(full[b0:b1])
        t_off = b0 / float(SR)   # bank 第 0 帧对应的成片时间

        segs = []
        for num in cand[:8]:
            x = dec(os.path.join(PROJ, "audio", "%04d.flac" % num))
            on, off = speech_bounds(x)
            pad = int(0.05 * SR)
            voice = x[on + pad: max(on + pad, off - pad)]
            if len(voice) < SR // 2:
                continue
            q = spec_frames(voice)
            L = len(q)
            n = len(bank) - L + 1
            if n <= 0:
                continue
            qq = q.reshape(-1)
            qq = qq / (np.linalg.norm(qq) + 1e-12)
            # 局部滑窗（窗口小，不用分块）
            best, best_at, spans = 0.0, -1, []
            corr = np.empty(n)
            for s0 in range(0, n, 1024):
                s1 = min(n, s0 + 1024)
                m = s1 - s0
                wv = np.lib.stride_tricks.as_strided(
                    bank[s0:s1], shape=(m, L, bank.shape[1]),
                    strides=(bank.strides[0], bank.strides[0], bank.strides[1]))
                flat = np.ascontiguousarray(wv).reshape(m, -1)
                corr[s0:s1] = (flat @ qq) / np.maximum(
                    np.linalg.norm(flat, axis=1), 1e-12)
            # 匹配区间：corr > 0.5
            hit = corr > 0.5
            runs = []
            s = None
            for i, v in enumerate(hit):
                if v and s is None:
                    s = i
                elif not v and s is not None:
                    runs.append((s, i))
                    s = None
            if s is not None:
                runs.append((s, len(hit)))
            # 合并 <0.3 秒间隙
            mg = []
            for r in runs:
                if mg and (r[0] - mg[-1][1]) * HOP / SR < 0.3:
                    mg[-1] = (mg[-1][0], r[1])
                else:
                    mg.append(list(r))
            for s_i, e_i in mg:
                t0 = t_off + s_i * HOP / SR + 0.05
                t1 = t_off + e_i * HOP / SR
                if t1 - t0 > 0.3:
                    segs.append((num, t0, t1, float(corr.max())))
        segs.sort(key=lambda r: r[1])
        for num, t0, t1, c in segs:
            inwin = "窗口内" if t0 >= w0 - 0.5 and t1 <= w1 + 0.5 else "窗口外"
            print("    镜%3d 匹配 [%8.2f - %8.2f] 相关 %.2f  %s"
                  % (num, t0, t1, c, inwin))
        # 重叠检测
        overlaps = []
        for i in range(len(segs)):
            for j in range(i + 1, len(segs)):
                a, b = segs[i], segs[j]
                if a[0] == b[0]:
                    continue
                ov = min(a[2], b[2]) - max(a[1], b[1])
                if ov > 0.15:
                    overlaps.append((a[0], b[0], max(a[1], b[1]),
                                     min(a[2], b[2]), ov))
        if overlaps:
            print("    !!! 两镜语音重叠：")
            for a, b, t0, t1, ov in overlaps:
                print("        镜%d x 镜%d @ [%.2f - %.2f] 重叠 %.2f 秒"
                      % (a, b, t0, t1, ov))
        else:
            # 检查相邻镜间距
            gaps = []
            for i in range(len(segs) - 1):
                g = segs[i + 1][1] - segs[i][2]
                if segs[i + 1][0] != segs[i][0]:
                    gaps.append((segs[i][0], segs[i + 1][0], g))
            if gaps:
                print("    相邻镜语音间隙：" +
                      ", ".join("%d->%d: %.2fs" % g for g in gaps))


if __name__ == "__main__":
    main()
