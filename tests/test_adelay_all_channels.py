# -*- coding: utf-8 -*-
"""回归测试：批内音频摆位必须对所有声道统一延迟（adelay all=1）。

事故（2026-10-04，224 镜成片「有两个轨道的声音」）：
  _xfade_batch 写了 adelay=%d|0。ffmpeg adelay 的 delays 参数是
  「每声道一个毫秒数」，adelay=1500|0 = 左声道延迟 1500ms、右声道 0ms。
  片段是立体声（make_segment 恒 -ac 2），于是批内所有需要摆位的镜头
  （第 2/3 镜）右声道全被钉在批起点 —— 右耳每批开头 3~4 句配音同时播放。
  实测取证见 tests/diag_two_tracks.py：Pearson(L,R)=0.31，右声道 ZNCC
  峰全在批首镜位置。

本测试三层防线：
  【1】静态：源码不许再出现 adelay=%d|0，必须是 adelay=%d:all=1
  【2】动态：真实 _xfade_batch 跑 3 个不同音调片段（320x240 小规模），
       分声道解码后 L≈R（相关>0.99），每个音调在两个声道都只出现在
       自己该在的位置，批起点 [0,0.5]s 没有第 2/3 镜的堆积
  【3】反证：用旧写法 adelay=%d|0 复刻同一批片段，断言测试手段确实能
       抓到（相关系数低 / 批起点有堆积）—— 证明【2】不是空转
"""
import os
import subprocess
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import video

FF = video.get_ffmpeg_exe()
SR = 48000
CFG = {"width": 320, "height": 240, "fps": 25}   # ⚠️ 不能传 {}，会回落 1080p
DUR = 2.0
T = 0.5                    # 转场
FREQS = [440.0, 880.0, 1320.0]
EXPECT_POS = [0.0, DUR - T, 2 * (DUR - T)]
TOTAL = 3 * DUR - 2 * T    # 5.0

_results = []


def check(ok, name, detail=""):
    _results.append(ok)
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                           ("  (%s)" % detail) if detail else ""))


def make_tone_seg(path, freq):
    """320x240、2.0 秒、音调 freq 持续 1.2 秒的立体声小片段。"""
    fc = ("[1:a]apad=whole_dur=%.3f,atrim=0:%.3f,"
          "pan=stereo|c0=c0|c1=c0[a]" % (DUR, DUR))
    cmd = [FF, "-y", "-v", "error",
           "-f", "lavfi", "-i", "color=c=0x224466:s=320x240:d=%.3f:r=25" % DUR,
           "-f", "lavfi", "-i", "sine=frequency=%d:duration=1.2:sample_rate=%d"
                % (int(freq), SR),
           "-filter_complex", fc, "-map", "0:v", "-map", "[a]",
           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
           "-ar", str(SR), "-ac", "2", path]
    video._run(cmd)


def decode_ch(path, ch):
    """ch='c0'(左) / 'c1'(右)，解码成 mono float64 @48k。"""
    p = subprocess.run([FF, "-v", "error", "-i", path, "-vn", "-map", "0:a:0",
                        "-af", "pan=mono|c0=%s" % ch,
                        "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "ignore")[:300])
    return np.frombuffer(p.stdout, dtype=np.float32).astype(np.float64)


def band_onsets(x, freqs, win=480, hop=240, rel=0.2):
    """每个频率的 (onset 时间, 各窗幅度包络)。Goertzel 式滑窗 DFT。

    必须加 Hann 窗：矩形窗对 440Hz 纯音在 880Hz 频段的泄漏约 -23dB（≈6%），
    会把「无堆积」误判成「有堆积」。
    """
    n = 1 + (len(x) - win) // hop
    fr = np.lib.stride_tricks.as_strided(
        x, shape=(n, win), strides=(x.strides[0] * hop, x.strides[0]))
    fr = fr * np.hanning(win)
    t = np.arange(win) / SR
    out = []
    for f in freqs:
        m = np.abs(fr @ np.exp(-2j * np.pi * f * t))
        thr = m.max() * rel if m.size else 0.0
        idx = int(np.argmax(m > thr)) if m.size else 0
        out.append((idx * hop / SR, m))
    return out


def replica_graph(paths, durs, t, old_style, out_path):
    """复刻 _xfade_batch 音频链（与生产同构），old_style=True 用 adelay=ms|0。"""
    n = len(paths)
    eff = list(durs)
    pos = [0.0] * n
    for i in range(1, n):
        pos[i] = pos[i - 1] + eff[i - 1] - t
    total = sum(eff) - (n - 1) * t
    fc = []
    labels = []
    for i in range(n):
        fc.append("[%d:a]aresample=%d,asetpts=PTS-STARTPTS[a%d]" % (i, SR, i))
        cur = "a%d" % i
        chain = []
        if i > 0:
            chain.append("afade=t=in:st=0:d=%.3f" % t)
        if i < n - 1:
            chain.append("afade=t=out:st=%.3f:d=%.3f" % (eff[i] - t, t))
        if chain:
            fc.append("[%s]%s[af%d]" % (cur, ",".join(chain), i))
            cur = "af%d" % i
        d = int(round(max(0.0, pos[i]) * 1000))
        if d > 0:
            ad = "adelay=%d|0" % d if old_style else "adelay=%d:all=1" % d
            fc.append("[%s]%s[ap%d]" % (cur, ad, i))
            labels.append("ap%d" % i)
        else:
            labels.append(cur)
    frames = int(round(total * CFG["fps"]))
    fc.append("%s amix=inputs=%d:duration=longest:normalize=0,"
              "alimiter=limit=0.95:level=disabled:latency=1,"
              "atrim=0:%.3f,asetpts=PTS-STARTPTS[aout]"
              % ("".join("[%s]" % x for x in labels), n, frames / CFG["fps"]))
    cmd = [FF, "-y", "-v", "error"]
    for p in paths:
        cmd += ["-i", p]
    cmd += ["-filter_complex", ";".join(fc), "-map", "[aout]",
            "-c:a", "aac", "-b:a", "128k", "-ar", str(SR), "-ac", "2", out_path]
    video._run(cmd)


def main():
    tmp = tempfile.mkdtemp(prefix="adelay_ch_")
    segs = []
    for i, f in enumerate(FREQS):
        p = os.path.join(tmp, "seg%d.mp4" % i)
        make_tone_seg(p, f)
        segs.append(p)
    durs = [DUR] * 3

    print("【1】静态防线：源码写法")
    src = open(video.__file__, encoding="utf-8").read()
    # 注意：video.py 的修复注释里刻意保留了 "adelay=%d|0" 字样做警示，
    # 所以必须检查**代码形态**（带 [ap 输出标签），不能查裸字符串。
    check("adelay=%d|0[ap" not in src, "源码无 adelay=%d|0（分声道延迟写法）")
    check("adelay=%d:all=1" in src, "源码用 adelay=%d:all=1（全声道统一延迟）")

    print("【2】动态防线：真实 _xfade_batch（%dx%d 小规模）" %
          (CFG["width"], CFG["height"]))
    out = os.path.join(tmp, "batch.mp4")
    video._xfade_batch(segs, durs, "fade", T, out, cfg=CFG,
                       log=lambda *a: None)
    L = decode_ch(out, "c0")
    R = decode_ch(out, "c1")
    n = min(len(L), len(R))
    L, R = L[:n], R[:n]
    cc = float(np.corrcoef(L, R)[0, 1])
    check(cc > 0.99, "左右声道相关 > 0.99（内容一致，无双轨）", "corr=%.4f" % cc)
    dur = n / SR
    # AAC 解码比名义时长短 ~50ms（priming/帧对齐），生产链在汇合阶段
    # 用 atrim=frames/fps 重新锚定，批文件本身的这点差额是已知良性的。
    check(abs(dur - TOTAL) < 0.15, "输出时长 ≈ %.2f 秒（AAC priming 差额内）"
          % TOTAL, "got=%.3f" % dur)

    ok_pos = True
    detail = []
    for f, ep in zip(FREQS, EXPECT_POS):
        (onL, mL), (onR, mR) = band_onsets(L, [f])[0], band_onsets(R, [f])[0]
        good = abs(onL - ep) < 0.25 and abs(onR - ep) < 0.25
        ok_pos = ok_pos and good
        detail.append("%.0fHz: L@%.2f R@%.2f 期望%.2f" % (f, onL, onR, ep))
    check(ok_pos, "每个音调在 L/R 都只出现在自己的位置", "; ".join(detail))

    # 本 bug 的形状：第 2/3 镜被钉在批起点 —— 批起点 [0,0.5]s 内
    # 不该有 880/1320Hz 的能量
    win_n = int(0.5 * SR)
    stack = 0.0
    for f in FREQS[1:]:
        _, m = band_onsets(R, [f])[0]
        e0 = float(np.sqrt((m[: max(1, int(0.5 * SR / 240))] ** 2).mean()))
        stack = max(stack, e0 / (m.max() + 1e-12))
    check(stack < 0.05, "右声道批起点无第 2/3 镜堆积（<5% 峰值）",
          "early/max=%.3f" % stack)

    print("【3】反证：旧写法复刻（必须被抓到，证明【2】有区分力）")
    old = os.path.join(tmp, "old.mp4")
    replica_graph(segs, durs, T, old_style=True, out_path=old)
    Lo = decode_ch(old, "c0")
    Ro = decode_ch(old, "c1")
    m2 = min(len(Lo), len(Ro))
    cco = float(np.corrcoef(Lo[:m2], Ro[:m2])[0, 1])
    (onRo, mRo) = band_onsets(Ro, [FREQS[1]])[0]
    check(cco < 0.9, "旧写法 L/R 相关显著劣化（能被抓到）", "corr=%.4f" % cco)
    check(onRo < 0.25, "旧写法第 2 镜在右声道被钉在批起点",
          "880Hz R onset=%.2fs" % onRo)

    n_pass = sum(1 for x in _results if x)
    print("\n结果：%d/%d 通过" % (n_pass, len(_results)))
    return 0 if n_pass == len(_results) else 1


if __name__ == "__main__":
    sys.exit(main())
