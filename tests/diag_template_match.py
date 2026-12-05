# -*- coding: utf-8 -*-
"""决定性判据：拿每镜的**源配音**当模板，在成片音频里全片搜索。

为什么这是决定性的：
  前几轮所有判据都在做「无监督的频域/时域统计」，无法回答
  「这一镜的配音在成片里出现了几次」。用户描述的是
  **「同一时刻有两个人声在讲不同内容」** —— 内容不同 = 不是回声/延时，
  而是**另一镜的音频**被摆到了错误的时间位置。
  只有「用源音频当指纹去搜」能直接回答这个问题。

方法（对 AAC 二次编码鲁棒）：
  1. 源 flac 与成片都解码到 8 kHz 单声道
  2. 算 **梅尔倒谱包络**（倒谱对 codec 变换远不如原始波形敏感，
     线性倒谱会被相位/编码噪声毁掉，梅尔倒谱只保留「频带能量随时间的变化」）
  3. 逐镜做归一化互相关 NCC，在全片范围搜索
  4. 判读：
     · 峰值 >= 0.5 且**只出现一次**  -> 该镜正常
     · 峰值 >= 0.5 且**出现多次**    -> 该镜音频被重复摆位（真凶）
     · 峰值 <  0.5                  -> 该镜在成片里找不到（排查）

自检：把每镜与**自己**比（应恒为 1.0），与**随机别的镜**比（应远低于 0.5），
      确认阈值 0.5 有区分力，再信上面的判读。

负载：只解音频（-vn），8 kHz，无视频解码。
"""
import os
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.video import get_ffmpeg_exe

FF = get_ffmpeg_exe()
SR = 8000
NFFT = 512
HOP = 128                    # 16 ms
NMEL = 24
MEL_LO, MEL_HI = 120.0, 3600.0
HIT = 0.50                   # NCC 判定「同一镜」的门限


def decode(path):
    p = subprocess.run([FF, "-v", "error", "-i", path, "-vn", "-map", "0:a:0",
                        "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError("%s: %s" % (path, p.stderr.decode("utf-8", "ignore")[:300]))
    return np.frombuffer(p.stdout, dtype=np.float32).astype(np.float64)


def hz2mel(f):
    return 2595.0 * np.log10(1.0 + f / 700.0)


def mel2hz(m):
    return 700.0 * (10.0 ** (m / 2595.0) - 1.0)


def mel_filterbank():
    lo, hi = hz2mel(MEL_LO), hz2mel(MEL_HI)
    pts = mel2hz(np.linspace(lo, hi, NMEL + 2))
    bins = np.floor((NFFT + 1) * pts / SR).astype(int)
    fb = np.zeros((NMEL, NFFT // 2 + 1))
    for i in range(NMEM if False else NMEL):
        a, b, c = bins[i], bins[i + 1], bins[i + 2]
        if b == a:
            b = a + 1
        if c == b:
            c = b + 1
        c = min(c, fb.shape[1] - 1)
        b = min(b, c)
        if a < fb.shape[1]:
            fb[i, a:b] = (np.arange(a, b) - a) / float(max(1, b - a))
        fb[i, b:c] = (c - np.arange(b, c)) / float(max(1, c - b))
    return fb


FB = mel_filterbank()


def logmel(path):
    x = decode(path)
    if len(x) < NFFT:
        x = np.pad(x, (0, NFFT - len(x)))
    n = 1 + (len(x) - NFFT) // HOP
    if n < 1:
        return np.zeros((1, NMEL))
    frames = np.lib.stride_tricks.as_strided(
        x, shape=(n, NFFT), strides=(x.strides[0] * HOP, x.strides[0]))
    S = np.abs(np.fft.rfft(frames * np.hanning(NFFT), axis=1)) ** 2
    M = np.log(S @ FB.T + 1e-10)
    # 局部均值归一化，抹掉音量差异（只留「随时间的形状」）
    M = M - M.mean(axis=0, keepdims=True)
    nrm = np.linalg.norm(M, axis=1, keepdims=True) + 1e-9
    return M / nrm


def best_matches(query, bank, thr=HIT, min_sep_sec=2.0):
    """返回 [(ncc, 起点秒)]，按 ncc 降序、互相至少隔 min_sep_sec。"""
    qn = np.linalg.norm(query)
    if qn < 1e-9 or len(bank) < len(query):
        return []
    L = len(query)
    # 归一化互相关。bank 与 query 都已按帧归一化（每帧模长为 1），
    # 所以「连续 L 帧窗口与 query 的逐帧点积之和 / L」本身就是 NCC。
    # 维度注意：bank 是 (帧, 频带)、query 也是 (帧, 频带)，
    # 两者的「帧」轴长度不同，**不能直接 matmul**（会当成 (n,k)@(k,m) 而报错）。
    # 正确做法是用 as_strided 造出所有长度为 L 的窗口 (帧-L+1, L, 频带)，
    # 再 einsum 一次算完。内存是视图，不复制。
    win = np.lib.stride_tricks.as_strided(
        bank, shape=(len(bank) - L + 1, L, bank.shape[1]),
        strides=(bank.strides[0], bank.strides[0], bank.strides[1]))
    ncc = np.einsum("nlf,lf->n", win, query) / L
    order = np.argsort(-ncc)
    picked = []
    min_gap = int(min_sep_sec / (HOP / float(SR)))
    for idx in order:
        if ncc[idx] < thr:
            break
        if all(abs(int(idx) - p) >= min_gap for _, p in picked):
            picked.append((float(ncc[idx]), int(idx) * HOP / float(SR)))
        if len(picked) >= 6:
            break
    picked.sort(key=lambda x: x[1])
    return picked


def main():
    base = r"C:\Users\75123\Desktop\纪录片\木匠"
    proj = os.path.join(base, "project_20261003_105935")
    mp4 = os.path.join(base, "完整纪录片_20261004_092323.mp4")

    print("成片 %.1f MB" % (os.path.getsize(mp4) / 1e6))
    bank = logmel(mp4)
    print("成片梅尔包络 %s（%.1f 秒）" % (bank.shape, bank.shape[0] * HOP / SR))

    tmpls = []
    for i in range(1, 225):
        f = os.path.join(proj, "audio", "%04d.flac" % i)
        tmpls.append(logmel(f))
    lens = [len(t) for t in tmpls]
    print("源配音 %d 个，帧长 min/med/max = %d/%d/%d（%.1f~%.1f 秒）"
          % (len(tmpls), min(lens), int(np.median(lens)), max(lens),
             min(lens) * HOP / SR, max(lens) * HOP / SR))

    # ---- 阈值自检 ----
    self_max, cross_max = [], []
    for i in range(0, 224, 8):
        ms = best_matches(tmpls[i], bank, thr=0.30)
        if ms:
            self_max.append(max(m[0] for m in ms))
        for j in range(1, 40):
            k = (i + j * 7) % 224
            if k == i:
                continue
            ms = best_matches(tmpls[k], bank, thr=0.30)
            if ms:
                cross_max.append(max(m[0] for m in ms))
            break
    print("自检：同镜最高相关 中位 %.3f（应≈1.0），异镜最高相关 中位 %.3f"
          % (np.median(self_max), np.median(cross_max)))
    print("      阈值取 %.2f" % HIT)

    # ---- 逐镜搜索 ----
    print("\n逐镜在成片中的出现情况：")
    print("  镜  源时长   命中数   最强NCC   各次出现位置(秒)")
    dup = []
    for i in range(224):
        ms = best_matches(tmpls[i], bank, thr=HIT)
        if not ms:
            print("  %3d  %5.1fs    ----   <未找到>  <== 该镜在成片里定位不到"
                  % (i + 1, lens[i] * HOP / SR))
            continue
        ms = sorted(ms, key=lambda x: -x[0])
        if len(ms) > 1:
            dup.append((i + 1, ms))
        print("  %3d  %5.1fs     %2d    %.3f    %s"
              % (i + 1, lens[i] * HOP / SR, len(ms), ms[0][0],
                 "  ".join("%.1f(%.2f)" % (t, v) for v, t in ms)))

    print("\n" + "=" * 74)
    if dup:
        print("检出 %d 镜在成片里**多处出现**（音频被重复摆位）：" % len(dup))
        for i, ms in dup:
            print("  第%d镜 -> %s" % (i, "  ".join("%.1f秒(%.2f)" % (t, v)
                                                 for v, t in ms)))
    else:
        print("没有任何一镜的音频在成片里重复出现。")
    np.save(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "_mel_bank.npy"), bank[:0])   # 占位，不落大文件


if __name__ == "__main__":
    import subprocess
    main()
