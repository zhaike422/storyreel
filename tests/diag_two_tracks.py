# -*- coding: utf-8 -*-
"""为什么成片有「两个轨道的声音」—— L/R 声道分叉取证。

用户反馈：最终成片能同时听到两路声音（两个轨道）。
成片 ffprobe 已确认只有 1 条音频流（stereo），所以问题只可能是
**左右声道内容分叉**。

头号嫌疑：core/video.py _xfade_batch 里的
    fc.append("[%s]adelay=%d|0[ap%d]" % (cur, delay_ms, i))
ffmpeg adelay 的 delays 参数是「每声道一个毫秒数，用 | 分隔」：
    adelay=5000|0  ==  声道0(L) 延迟 5000ms，声道1(R) 延迟 0ms
若片段是 stereo（实测 0005.mp4 就是 48000Hz stereo），则批内所有
需要摆位的镜头（第 2/3 镜）在右声道全被堆到批起点 t=0，
左声道才是正确位置 —— 听感正是「另有一条配音轨」。

取证三步（纯音频、4 kHz，安全）：
  [A] 合成信号实测 adelay=1000|0 的真实语义（不靠文档记忆）
  [B] 成片 L/R 分开解码：全片相关系数 + 每批起点附近 R/L 能量比
  [C] 决定性判据：批内第 2/3 镜的 flac 分别对 L、R 做 ZNCC 定位。
      预期（若坐实）：L 峰 ≈ 该镜字幕起点；R 峰 ≈ 批首镜字幕起点。
"""
import os
import subprocess
import sys

import numpy as np

sys.path.insert(0, r"F:/自编写小程序/纪录片自动生成器/源码")
from core.video import get_ffmpeg_exe

FF = get_ffmpeg_exe()
BASE = r"C:/Users/75123/Desktop/纪录片/木匠"
PROJ = os.path.join(BASE, "project_20261003_105935")
FILM = os.path.join(BASE, "完整纪录片_20261004_124517.mp4")
ASS = os.path.join(BASE, "完整纪录片_20261004_124517.ass")

SR = 4000
NFFT = 512
HOP = 160
DECIM = 2
X_CHUNK = 3          # 与 core.video.X_CHUNK 一致


def dec(path, pan=None, ar=None):
    """解码为 mono float64。pan='c0'/'c1' 时先抽取指定声道再降采样。"""
    ar = ar or SR
    cmd = [FF, "-v", "error", "-i", path, "-vn", "-map", "0:a:0"]
    if pan:
        cmd += ["-af", "pan=mono|c0=%s" % pan]
    cmd += ["-f", "f32le", "-ac", "1", "-ar", str(ar), "-"]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "ignore")[:300])
    return np.frombuffer(p.stdout, dtype=np.float32).astype(np.float64)


def spec(x):
    if isinstance(x, str):
        x = dec(x)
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
            bank[s0:s1],
            shape=(m, L, bank.shape[1]),
            strides=(bank.strides[0], bank.strides[0], bank.strides[1]))
        flat = np.ascontiguousarray(w).reshape(m, -1)
        out[s0:s1] = (flat @ q) / np.maximum(np.linalg.norm(flat, axis=1), 1e-12)
    return out


def ass_starts(path):
    out = []
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line.startswith("Dialogue:"):
                continue
            c = line.split(":", 1)[1].split(",")
            h, m, s = c[-9].strip().split(":")
            out.append(int(h) * 3600 + int(m) * 60 + float(s.replace(",", ".")))
    out.sort()
    return out


def part_a():
    print("[A] 合成信号实测 adelay=1000|0 语义")
    import tempfile
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "src.wav")
    dst = os.path.join(tmp, "dst.wav")
    # 2 声道：L=440Hz、R=880Hz，各 0.3 秒突发，都在 t=0
    subprocess.run([FF, "-y", "-v", "error",
                    "-f", "lavfi",
                    "-i", "aevalsrc=0.6*sin(2*PI*440*t)|0.6*sin(2*PI*880*t):d=2:s=48000",
                    "-ac", "2", src], check=True)
    subprocess.run([FF, "-y", "-v", "error", "-i", src,
                    "-af", "adelay=1000|0", dst], check=True)
    for tag, pan, freq in [("L(c0)", "c0", 440), ("R(c1)", "c1", 880)]:
        x = dec(dst, pan=pan, ar=48000)
        env = np.abs(x)
        thr = env.max() * 0.1
        idx = np.argmax(env > thr)
        # 频率复核：确认抽的是哪个声道
        seg = x[idx:idx + 4800]
        sp = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
        dom = np.fft.rfftfreq(len(seg), 1 / 48000.0)[np.argmax(sp)]
        print("    %s 突发起点 = %.3f 秒（主频 %.0f Hz）" % (tag, idx / 48000.0, dom))
    print("    （若 L=1.000 秒、R=0.000 秒 => adelay=ms|0 就是分声道延迟，嫌疑坐实）")


def part_b(starts):
    print("\n[B] 成片 L/R 声道全片对比")
    L = dec(FILM, pan="c0")
    R = dec(FILM, pan="c1")
    n = min(len(L), len(R))
    L, R = L[:n], R[:n]
    cc = float(np.corrcoef(L, R)[0, 1])
    print("    全片 Pearson(L,R) = %.4f（双单声道复制应≈1.0）" % cc)
    # 1 秒窗 RMS
    w = SR
    nb = n // w
    rl = 20 * np.log10(np.sqrt((L[:nb * w] ** 2).reshape(nb, w).mean(1)) + 1e-12)
    rr = 20 * np.log10(np.sqrt((R[:nb * w] ** 2).reshape(nb, w).mean(1)) + 1e-12)
    both = (rl > -45) & (rr > -45)
    print("    有声窗占比：L %.0f%%，R %.0f%%（双方都>−45dB 的窗 %.0f%%）"
          % (100 * (rl > -45).mean(), 100 * (rr > -45).mean(), 100 * both.mean()))
    # 每批起点附近 vs 批后段的 R/L 能量比
    ratios_start, ratios_late = [], []
    for k in range(0, 75):
        s0 = starts[k * X_CHUNK] if k * X_CHUNK < len(starts) else None
        if s0 is None:
            continue
        i0 = int(s0)
        i1 = min(nb, i0 + 6)
        j1 = min(nb, i0 + 13)
        if i1 <= i0 or j1 <= i1:
            continue
        r0 = 10 ** ((rr[i0:i1] - rl[i0:i1]) / 20.0)
        r1 = 10 ** ((rr[i1:j1] - rl[i1:j1]) / 20.0)
        ratios_start.append(np.median(r0))
        ratios_late.append(np.median(r1))
    if ratios_start:
        print("    批起点 0-6 秒  R/L 能量比 中位 %.2f×（>1.4× 说明右声道在叠人声）"
              % np.median(ratios_start))
        print("    批起点 8-13 秒 R/L 能量比 中位 %.2f×（右声道安静后应≈1.0）"
              % np.median(ratios_late))
    return L, R


def part_c(starts):
    print("\n[C] 决定性判据：第 2/3 镜配音 vs 左右声道 ZNCC 定位")
    bankL = spec(dec(FILM, pan="c0"))
    bankR = spec(dec(FILM, pan="c1"))
    print("    声道谱包络 %s" % (bankL.shape,))
    # 测试镜：批内第2/3镜（应受 adelay 影响）；对照：批首镜（pos=0 不延迟）
    cases = []
    for b in (0, 1, 19, 51):
        first = b * X_CHUNK + 1          # 1-indexed 批首镜
        if first + 2 <= 224:
            cases += [first, first + 1, first + 2]
    print("    批号/镜号: %s" % cases)
    print("    镜   L相关   L位置   R相关   R位置   字幕起点  批首镜起点  判定")
    for num in cases:
        f = os.path.join(PROJ, "audio", "%04d.flac" % num)
        t = spec(f)
        cL, cR = zncc(bankL, t), zncc(bankR, t)
        iL, iR = int(np.argmax(cL)), int(np.argmax(cR))
        pL, pR = iL * HOP / SR, iR * HOP / SR
        bL, bR = float(cL[iL]), float(cR[iR])
        st = starts[num - 1]
        stf = starts[(num - 1) // X_CHUNK * X_CHUNK]
        in_batch = ((num - 1) % X_CHUNK) != 0
        if not in_batch:
            verdict = "批首镜(对照)"
        else:
            hitR = abs(pR - stf) < 1.5 and bR > 0.25
            verdict = "R峰在批首!!" if hitR else "R峰正常"
        print("    %3d  %.3f  %7.2f  %.3f  %7.2f  %8.2f  %9.2f  %s"
              % (num, bL, pL, bR, pR, st, stf, verdict))


def main():
    starts = ass_starts(ASS)
    print("字幕 %d 条，成片 %.1f 秒" % (len(starts), starts[-1] if starts else 0))
    part_a()
    part_b(starts)
    part_c(starts)


if __name__ == "__main__":
    main()
