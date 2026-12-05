# -*- coding: utf-8 -*-
"""诊断：真人配音的**静音谷**是否在成片里被填平。

为什么换判据（这是本轮方法论上最重要的一步）：
  前几轮全部栽在「频率/波形判据」上 —— 包络互相关、Goertzel 计数、
  波形互相关，结论互相矛盾。根因是判据本身：
    · 语音是非平稳信号，频谱泄漏极强，任何单频/波形判据都不可靠；
    · AAC 二次编码后波形已变，波形互相关必然失效。
  真人配音有一个**跨内容稳定、跨编码稳定**的物理特征：
  **词与词之间必有静音**（IndexTTS 输出静音比很高）。
  静音谷（低于峰值 35 dB 的连续段）只取决于「有没有另一路语音填进来」，
  完全不受编码相位/频谱泄漏影响。

判据：
  1. 解码成片音频 -> 20ms 帧 RMS 包络
  2. 找静音段（rms < 峰值 * 10^(-35/20)，且连续 >= 60 ms）
  3. 用 ASS 字幕的时间轴切分：每句字幕是一个「应该只有本句语音」的窗口
  4. 统计每个窗口内的静音总时长。**正常镜**之间差异小；
     若某处被另一路语音叠上，该窗口静音总时长会**显著变少甚至为 0**
  5. 逐窗口列出「静音秒数」，找规律（用户说每三句一次 -> 看是否 3 的倍数）

只读不解码视频（-vn），不碰 1080p 渲染，负载极低。
"""
import os
import re
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.video import get_ffmpeg_exe

FF = get_ffmpeg_exe()
SR = 16000
HOP = 0.020            # 20 ms 一帧
MIN_SIL = 0.060        # 连续 60 ms 才算一个静音谷
DB_DOWN = 35.0

ASS_RE = re.compile(
    r"Dialogue:\s*[^,]*,([^,]*),([^,]*),,([^,]*),([^,]*),([^\n]*)")


def decode_audio(path):
    """只解音频（-vn），重采样到 16 kHz 单声道 PCM。"""
    cmd = [FF, "-v", "error", "-i", path, "-vn", "-map", "0:a:0",
           "-f", "s16le", "-ac", "1", "-ar", str(SR), "-"]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "ignore")[:800])
    return np.frombuffer(p.stdout, dtype=np.int16).astype(np.float64) / 32768.0


def envelope(sig):
    n = int(SR * HOP)
    m = len(sig) // n
    if m < 1:
        return np.zeros(0)
    return np.sqrt((sig[:m * n].reshape(m, n) ** 2).mean(axis=1) + 1e-20)


def silence_mask(env, peak):
    th = peak * (10.0 ** (-DB_DOWN / 20.0))
    return env < th


def sil_segments(mask, hop=HOP, min_sil=MIN_SIL):
    """返回 [(起, 止)] 静音段（秒）。"""
    out = []
    i = 0
    m = len(mask)
    while i < m:
        if mask[i]:
            j = i
            while j < m and mask[j]:
                j += 1
            if (j - i) * hop >= min_sil:
                out.append((i * hop, j * hop))
            i = j
        else:
            i += 1
    return out


def ass_windows(ass_path):
    """解析 ASS，取每句字幕的 (start, end, text)。

    ⚠️ 不能按 ASS 规范硬套 10 字段。现场这份 ass 的 Format 行缺了 Layer，
    实际行是「Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text」
    共 9 段（见下），用 `[^,]*` 按规范数会把 Text 之前的字段全错位一格 ——
    第一版就栽在这里，解析出 0 句。
    所以改成：从右往左按逗号切，取**倒数第 9、第 8 段**当起止时间，
    最后一段是文本，其余字段一律不关心。
    """
    entries = []
    with open(ass_path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line.startswith("Dialogue:"):
                continue
            body = line.split(":", 1)[1]
            cols = body.split(",")
            if len(cols) < 4:
                continue
            st, en, txt = cols[-9], cols[-8], cols[-1]
            entries.append((_t(st), _t(en), txt.replace("\\N", " ").strip()))
    entries.sort()
    return entries


def _t(s):
    h, m, sec = s.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec.replace(",", "."))


def main(mp4, ass):
    print("成片：%s (%.1f MB)" % (os.path.basename(mp4),
                                  os.path.getsize(mp4) / 1e6))
    sig = decode_audio(mp4)
    dur = len(sig) / SR
    env = envelope(sig)
    peak = float(env.max())
    print("解码音频 %.1f 秒 / %d 帧，峰值包络 %.5f（%.1f dBFS）"
          % (dur, len(env), peak, 20 * np.log10(peak + 1e-20)))

    mask = silence_mask(env, peak)
    sils = sil_segments(mask)
    tot_sil = sum(b - a for a, b in sils)
    print("静音段 %d 个，总时长 %.1f 秒（占 %.1f%%），门限 = %.5f"
          % (len(sils), tot_sil, 100.0 * tot_sil / dur,
             peak * 10 ** (-DB_DOWN / 20.0)))

    wins = ass_windows(ass)
    print("字幕句数 %d\n" % len(wins))

    rows = []
    for st, en, txt in wins:
        a = int(st / HOP)
        b = min(len(mask), int(en / HOP))
        if b <= a:
            sil = 0.0
            act = 0.0
        else:
            sil = float((mask[a:b]).sum()) * HOP
            act = (b - a) * HOP - sil
        rows.append((st, en, en - st, sil, act, txt))

    # ---- 关键输出：每句的静音占比 ----
    print("每句字幕窗口内的静音占比（低 = 该处被另一路语音填平）：")
    print("  句  起点     时长   静音秒   静音占比  文本")
    ratios = []
    for i, (st, en, d, sil, act, txt) in enumerate(rows, 1):
        r = sil / d if d > 0 else 0.0
        ratios.append(r)
        short = txt[:18]
        print("  %3d %7.2f %6.2f %8.2f %8.1f%%  %s"
              % (i, st, d, sil, 100 * r, short))

    ratios = np.array(ratios)
    print("\n静音占比统计：中位 %.1f%%，最小 %.1f%%，最大 %.1f%%"
          % (100 * np.median(ratios), 100 * ratios.min(), 100 * ratios.max()))

    # ---- 找异常：静音占比明显低于中位的句 ----
    med = np.median(ratios)
    print("\n静音占比 < 中位 40%% 的句（疑似被叠上另一路语音）：")
    bad = [i for i, r in enumerate(ratios) if r < med * 0.4]
    if not bad:
        print("  <无>")
    for i in bad:
        st, en, d, sil, act, txt = rows[i]
        print("  第%3d句 @%7.2f 秒 静音 %.2f/%.2f (%.1f%%)  %s"
              % (i + 1, st, sil, d, 100 * ratios[i], txt[:22]))

    # ---- 看异常是否落在 3 的倍数上（用户说每三句一次）----
    if bad:
        idx = np.array(bad) + 1
        print("\n异常句序号：%s" % " ".join(str(x) for x in idx[:40]))
        print("  mod 3 分布：%s"
              % {m: int((idx % 3 == m).sum()) for m in (0, 1, 2)})
        print("  相邻异常间隔：%s"
              % " ".join(str(int(b - a)) for a, b in zip(idx, idx[1:])))


if __name__ == "__main__":
    base = r"C:\Users\75123\Desktop\纪录片\木匠"
    mp4 = os.path.join(base, "完整纪录片_20261004_092323.mp4")
    ass = os.path.join(base, "完整纪录片_20261004_092323.ass")
    main(mp4, ass)
