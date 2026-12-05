# -*- coding: utf-8 -*-
"""决定性判据：定位每镜配音在成片里的**实际时间位置**，并与字幕起点比对。

方法论前提（前三版栽在这里，必须先自证）：
  判据必须**先证明有区分力**（同镜相关 >> 异镜相关），
  否则「检出异常」全是噪声。前三版的问题是：
    · 梅尔包络逐帧归一化 -> 所有中文语音长得一样，异镜相关 0.921 > 同镜 0.884；
    · min_sep 去重 bug -> 同一位置被计成 6 次命中。
  本版用**零均值归一化互相关（ZNCC）**，并对每镜同时报告
  「最强」与「次强」（相隔 >=1.5 秒的独立峰），
  只有最强明显超过次强才认定定位可信。

特征选择：log 幅度谱 + 逐帧去均值（去掉谱包络的直流与整体音量）。
语音的频谱细节（谐波位置、共振峰）足以区分不同句子，
比纯能量包络的区分力高一个量级。

负载：只解音频（-vn）、8 kHz 单声道，不碰视频。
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
HOP = 160           # 40 ms/帧
MIN_GAP_S = 1.5      # 两个独立峰的最小间隔
RATIO = 1.15         # 唯一命中：最强 >= 次强 * RATIO
DECIM = 2            # 频带抽稀（513 -> 129），区分力由自检负责验证


def dec(path):
    p = subprocess.run([FF, "-v", "error", "-i", path, "-vn", "-map", "0:a:0",
                        "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "ignore")[:300])
    return np.frombuffer(p.stdout, dtype=np.float32).astype(np.float64)


def spec(path):
    x = dec(path)
    if len(x) < NFFT:
        x = np.pad(x, (0, NFFT - len(x)))
    n = 1 + (len(x) - NFFT) // HOP
    fr = np.lib.stride_tricks.as_strided(
        x, shape=(n, NFFT), strides=(x.strides[0] * HOP, x.strides[0]))
    S = np.log(np.abs(np.fft.rfft(fr * np.hanning(NFFT), axis=1)) + 1e-8)
    S -= S.mean(axis=1, keepdims=True)      # 去直流
    S = S[:, ::DECIM]                       # 抽稀频带，控制计算量
    S /= (np.abs(S).max() + 1e-9)           # 统一量纲
    return S


def zncc(bank, query, block=2048):
    """所有起点的 ZNCC 曲线。bank/query 均已逐帧零均值。

    ⚠️ 必须**分块**算。整段 as_strided 会造出
    (66802-L+1, L, 513) 的视图，L 中位数 279 时约 9.6e9 个元素 ——
    numpy 会直接 SIGTERM/爆内存。分块后峰值只有 block*L*513。
    """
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
        # (m, L, F) -> (m, L*F)：分块构造，内存 = m*L*F*8 字节
        w = np.lib.stride_tricks.as_strided(
            bank[s0:s1],
            shape=(m, L, bank.shape[1]),
            strides=(bank.strides[0], bank.strides[0], bank.strides[1]))
        flat = np.ascontiguousarray(w).reshape(m, -1)
        # 窗口本身已逐帧零均值，但**整段**的模长含 L 个帧的贡献，
        # 所以分母是 |q| * |window|，不能再乘 L（上一版多乘了 L，
        # 把相关压到 0.00x，看起来像没区分力）。
        out[s0:s1] = (flat @ q) / np.maximum(np.linalg.norm(flat, axis=1), 1e-12)
    return out


def two_peaks(c, min_gap):
    order = np.argsort(-c)
    picked = []
    for idx in order:
        if all(abs(int(idx) - p) >= min_gap for p in picked):
            picked.append(int(idx))
        if len(picked) >= 2:
            break
    if not picked:
        return 0.0, 0.0, 0
    best = float(c[picked[0]])
    second = float(c[picked[1]]) if len(picked) > 1 else 0.0
    return best, second, picked[0]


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
    base = r"C:\Users\75123\Desktop\纪录片\木匠"
    proj = os.path.join(base, "project_20261003_105935")
    mp4 = os.path.join(base, "完整纪录片_20261004_092323.mp4")
    min_gap = int(MIN_GAP_S / (HOP / float(SR)))

    bank = spec(mp4)
    print("成片谱包络 %s = %.1f 秒" % (bank.shape, bank.shape[0] * HOP / SR))
    tmpl = [spec(os.path.join(proj, "audio", "%04d.flac" % i))
            for i in range(1, 225)]
    print("源配音 224 个，时长 %.1f ~ %.1f 秒"
          % (min(len(t) for t in tmpl) * HOP / SR,
             max(len(t) for t in tmpl) * HOP / SR))

    rows = []
    for i, t in enumerate(tmpl):
        c = zncc(bank, t)
        if c is None:
            rows.append((i + 1, 0.0, 0.0, -1))
            continue
        b, s, at = two_peaks(c, min_gap)
        rows.append((i + 1, b, s, at))

    best = np.array([r[1] for r in rows])
    second = np.array([r[2] for r in rows])
    ok = (best > 0) & (best > second * RATIO)
    print("\n[自检] 最强相关 中位 %.3f（min %.3f / max %.3f）"
          % (np.median(best), best.min(), best.max()))
    print("       次强相关 中位 %.3f（max %.3f）" % (np.median(second), second.max()))
    print("       唯一命中率 %d/224 = %.0f%%" % (ok.sum(), 100.0 * ok.sum() / 224))
    if ok.sum() < 224 * 0.6:
        print("       !! 区分力不足，判据不可用 —— 不下结论。")
        return

    subs = ass_subs(os.path.join(base, "完整纪录片_20261004_092323.ass"))
    print("\n  镜  最强   次强  唯一  成片位置  字幕起点    误差   文本")
    devs = []
    multi = []
    for num, b, s, at in rows:
        if at < 0:
            print("  %3d  <模板比成片还长，无法定位>" % num)
            continue
        pos = at * HOP / SR
        st = subs[num - 1][0]
        d = pos - st
        mark = "是" if b > s * RATIO else "否"
        devs.append(d)
        print("  %3d %.3f %.3f   %s  %8.2f %9.2f %+6.2f  %s"
              % (num, b, s, mark, pos, st, d, subs[num - 1][2][:14]))
        if s > 0.55 and s > b * 0.85:
            multi.append(num)
    devs = np.array(devs)
    print("\n位置误差：中位 %+.2f 秒，均值 %+.2f，标准差 %.2f 秒"
          % (np.median(devs), devs.mean(), devs.std()))
    print("误差绝对值 > 0.5 秒的镜：%d 个" % int((np.abs(devs) > 0.5).sum()))
    print("次强相关也很高（疑似该镜内容在成片里出现两次）：%s"
          % (multi if multi else "无"))


if __name__ == "__main__":
    main()
