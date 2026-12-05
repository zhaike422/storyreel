# -*- coding: utf-8 -*-
"""终局判据：用**纯语音段**（去掉 flac 头尾静音）做模板，测每镜语音在成片里的
真实起点，与字幕起点比对。

之前用 flac 全段做模板有个隐患：两端各 ~0.34 秒静音在去均值后是零向量，
真正锚定匹配的是语音帧。全段模板的「匹配位置」语义有歧义
（受成片间隙宽度与模板静音宽度失配影响，最大相关位置可能偏移）。
纯语音模板（首帧即语音）的匹配位置 = 语音实际起点，无歧义。

判读：
  语音起点 - (字幕起点 + 头静音) ≈ 0  → 完美同步（字幕=镜起点，语音晚头静音）
  有系统性正/负偏差或随镜号漂移     → 找到真错位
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
    return on, off  # 采样下标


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
    bank = spec_frames(dec(MP4))
    print("成片谱 %s，%.1f 秒" % (bank.shape, bank.shape[0] * HOP / SR))
    print()
    print("判读：偏差 = 语音实际起点 - (字幕起点 + 该镜头静音)")
    print("      偏差≈0 且不随镜号漂移 -> 音画同步良好")
    print()

    picks = (list(range(1, 11)) + list(range(55, 61)) +
             list(range(103, 109)) + list(range(219, 225)))
    print("  镜  头静音  语音实测   字幕起点   期望起点   偏差    相关")
    devs = []
    for num in picks:
        x = dec(os.path.join(PROJ, "audio", "%04d.flac" % num))
        on, off = speech_bounds(x)
        head_s = on / float(SR)
        # 纯语音模板：留 0.05 秒余量，避免边界帧半静音
        pad = int(0.05 * SR)
        seg = x[on + pad: max(on + pad, off - pad)]
        if len(seg) < SR // 2:
            print("  %3d  语音段太短，跳过" % num)
            continue
        q = spec_frames(seg)
        c = zncc(bank, q)
        if c is None:
            print("  %3d  模板比成片长" % num)
            continue
        at = int(np.argmax(c))
        pos = at * HOP / SR           # 模板首帧位置
        speech_at = pos + pad / SR    # 语音真实起点（模板首帧=语音+0.05s）
        st = subs[num - 1][0]
        expect = st + head_s
        dev = speech_at - expect
        devs.append((num, dev))
        print("  %3d  %6.3f  %8.2f  %9.2f  %9.2f  %+6.2f  %.3f"
              % (num, head_s, speech_at, st, expect, dev, float(c[at])))

    d = np.array([x[1] for x in devs])
    nums = np.array([x[0] for x in devs])
    print()
    print("偏差：中位 %+.3f 秒，范围 [%+.3f, %+.3f]" % (np.median(d), d.min(), d.max()))
    # 漂移检测：偏差与镜号的相关性
    if len(d) > 3:
        k = np.polyfit(nums, d, 1)[0]
        print("漂移斜率：每镜 %+.5f 秒（224 镜全程 %+.2f 秒）"
              % (k, k * 224))
        if abs(k) * 224 > 0.3:
            print("!! 存在系统性漂移 —— 字幕/画面与语音逐镜错开，真凶就是它")
        elif abs(np.median(d)) > 0.15:
            print("!! 恒定偏移 %.2f 秒 —— 全片统一错位" % np.median(d))
        else:
            print("OK：无明显漂移、无明显恒定偏移")


if __name__ == "__main__":
    main()
