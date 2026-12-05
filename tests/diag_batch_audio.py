# -*- coding: utf-8 -*-
"""诊断：分批 xfade（X_CHUNK=3）在**批边界**上是否把音频摆错位置 / 重复。

设计要点（上一版诊断脚本的两个错误，这里都修掉了）：
  1. 先把每一帧的主频归属**全部收集完**，再统一做区间压缩。
     旧版边收集边压缩，且区间合并条件用上一段的 start 比较，
     导致每镜只打印一个时间点而不是区间。
  2. 判据用「该频率的 Goertzel 幅度 > 全局门限」，
     门限由**全场**的噪声底决定，不随时间漂移。

跑两个场景，把「分批逻辑」和「trim 逻辑」的变量隔离开：
  A) trim 全 None、每镜 4.0 秒纯音  -> 只测分批 + head + tail_shave
  B) 现场结构：2.8 秒语音 + 1.2 秒静音，trim = 语音 + 0.45 -> 测真实链路

规模：320x240 / 9 镜 / 每镜 4 秒 / 3 批。绝不接近 1080p 224 镜。
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from core import video

FF = video.get_ffmpeg_exe()
SR = 48000
W, H, FPS = 320, 240, 25

N = 9
DUR = 4.0
T = 0.3
SPEECH = 2.8
F0 = 300.0
FSTEP = 200.0


def freq_of(i):
    return F0 + FSTEP * i


def make_tone(path, f, speech, total):
    """造一个测试片段：纯色画面 + 「前 speech 秒是 f Hz 正弦、后面静音」。"""
    if speech >= total - 0.01:
        # 整段都有音
        fc = ("color=c=blue:s=%dx%d:r=%d:d=%.3f[v];"
              "aevalsrc=0.5*sin(2*PI*%.1f*t):s=%d:d=%.3f[a]"
              % (W, H, FPS, total, f, SR, total))
    else:
        # 前 speech 秒有音，其余静音：用 concat 拼，避免 amix 归一化
        fc = ("color=c=blue:s=%dx%d:r=%d:d=%.3f[v];"
              "aevalsrc=0.5*sin(2*PI*%.1f*t):s=%d:d=%.3f[a0];"
              "aevalsrc=0.0:s=%d:d=%.3f[a1];"
              "[a0][a1]concat=n=2:v=0:a=1[a]"
              % (W, H, FPS, total, f, SR, speech, SR, total - speech))
    cmd = [FF, "-y", "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
           "-pix_fmt", "yuv420p", "-r", str(FPS),
           "-c:a", "aac", "-b:a", "128k", "-ar", str(SR), "-ac", "1", path]
    video._run(cmd)


def decode_mono(path):
    p = subprocess.run([FF, "-v", "error", "-i", path, "-map", "0:a:0",
                        "-f", "s16le", "-ac", "1", "-ar", str(SR), "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "ignore"))
    return np.frombuffer(p.stdout, dtype=np.int16).astype(np.float64) / 32768.0


def goertzel(x, f, sr=SR):
    """单频幅度（单次计算，用于长窗）。"""
    w = np.hanning(len(x))
    n = len(x)
    k = int(round(f * n / sr))
    if k < 1 or k >= n // 2:
        return 0.0
    coeff = 2.0 * np.cos(2.0 * np.pi * k / n)
    s1 = s2 = 0.0
    for s in w * x:                      # 纯 Python 只在短窗上用
        s0 = s + coeff * s1 - s2
        s2, s1 = s1, s0
    return abs(complex(s1 - s2 * np.exp(-2j * np.pi * k / n))) * 2.0 / n


def track(sig, freqs, win=0.20, hop=0.05):
    """逐窗返回 (时刻, 最强频率索引, 该频率幅度)。"""
    wn = int(win * SR)
    hn = int(hop * SR)
    rows = []
    for st in range(0, max(1, len(sig) - wn + 1), hn):
        seg = sig[st:st + wn]
        if len(seg) < wn:
            break
        mags = np.array([goertzel(seg, f) for f in freqs])
        k = int(np.argmax(mags))
        rows.append((st / SR, k, float(mags[k]), mags))
    return rows


def compress(rows, freqs):
    """把逐窗结果压成 [(起, 止, 镜号)] 区间。

    ⚠️ 门限必须**按每个频率各自的最大值**归一化，不能用全局峰值。
    上一版用全局门限（peak*0.12），而 peak 恰好是全局最高的那一档，
    结果 8 个镜全被滤掉 —— 测量工具自己有毛病，会把结论带歪。
    """
    per = [max(r[3][k] for r in rows) for k in range(len(freqs))]
    out = []
    for t, _k, _mag, mags in rows:
        act = [k for k in range(len(freqs)) if mags[k] >= per[k] * 0.25]
        if not act:
            continue
        # 归属取该窗里最强的那个；并存情况单独统计
        k = max(act, key=lambda x: mags[x])
        if out and out[-1][2] == k and t - out[-1][1] < 0.26:
            out[-1] = (out[-1][0], t, k)
        else:
            out.append((t, t, k))
    return out, per


def analytic_timeline(effs, has_head_batches):
    """按 _xfade_batch 的 cum 递推，算出每镜在**全局**的音频起点。

    effs[i] = 裁剪后第 i 镜的有效时长；t = 转场；head 批的第 0 路是
    上一镜末 t 秒，起点与第 1 路同为 0（offset = eff[0] - t = 0）。
    """
    t = T
    n_batches = (len(effs) + video.X_CHUNK - 1) // video.X_CHUNK
    starts = list(range(0, len(effs), video.X_CHUNK))
    # 每批的 total（= cum 终值）
    batch_total = []
    for bi, s in enumerate(starts):
        eff = list(effs[s:s + video.X_CHUNK])
        if bi > 0:
            eff = [t] + eff
        cum = eff[0]
        for e in eff[1:]:
            cum += e - t
        batch_total.append(cum)

    pos = {}
    gbase = 0.0
    for bi, s in enumerate(starts):
        eff = list(effs[s:s + video.X_CHUNK])
        first = s
        if bi > 0:
            eff = [t] + eff
            first = s - 1        # head 路的「所属镜」
        p = 0.0
        for j, e in enumerate(eff):
            idx = first + j
            if idx in pos:
                continue
            pos[idx] = gbase + p
            p += e - t
        gbase += batch_total[bi]
    return pos, sum(batch_total), n_batches


def run(tag, speech, trim_list):
    tmp = tempfile.mkdtemp(prefix="diagba_%s_" % tag)
    segs = []
    for i in range(N):
        p = os.path.join(tmp, "seg%02d.mp4" % i)
        make_tone(p, freq_of(i), speech, DUR)
        segs.append(p)

    durs = [DUR] * N
    out = os.path.join(tmp, "merged.mp4")
    video._xfade_concat(segs, durs, "fade", T, out, {}, log=lambda *a: None,
                        trim=trim_list)

    real_total = video.get_duration(out)
    sig = decode_mono(out)
    freqs = [freq_of(i) for i in range(N)]
    rows = track(sig, freqs)
    if not rows:
        print("  %s: 没有采到任何音频" % tag)
        return
    iv, per = compress(rows, freqs)

    effs = [trim_list[i] if trim_list[i] else DUR for i in range(N)]
    pos, theo_total, n_batches = analytic_timeline(effs, True)

    print("")
    print("=" * 74)
    print("场景 %s：%d 镜 / %d 批 / t=%.2f" % (tag, N, n_batches, T))
    print("  各镜频带峰值：%s"
          % " ".join("%.3f" % v for v in per))
    print("  实际总时长 %.3f 秒，理论 %.3f 秒，差 %+.3f 秒"
          % (real_total, theo_total, real_total - theo_total))
    print("  各镜有声区间（实测） vs 理论起点：")
    for i in range(N):
        segs_of_i = [(a, b) for a, b, k in iv if k == i]
        if not segs_of_i:
            print("    第%d镜: <没测到>" % (i + 1))
            continue
        a = segs_of_i[0][0]
        b = segs_of_i[-1][1]
        d = a - pos[i]
        flag = "" if abs(d) < 0.20 else "   <== 偏差 %+.2f 秒" % d
        print("    第%d镜: 实测 %6.2f ~ %6.2f（%.2f 秒）  理论起点 %6.2f  "
              "差 %+5.2f%s" % (i + 1, a, b, b - a, pos[i], d, flag))

    # ---- 核心判据：逐窗看「同时有哪几个镜在响」 ----
    print("  逐 0.05 秒归属表（只列有 2 个及以上镜同时在响的窗口 = "
          "真·叠加）：")
    both = []
    for t, _k, _m, mags in rows:
        act = [k for k in range(N) if mags[k] >= per[k] * 0.25]
        if len(act) >= 2:
            both.append((t, act))
    if both:
        # 合并成区间打印
        runs = []
        for t, act in both:
            key = tuple(sorted(act))
            if runs and runs[-1][2] == key and t - runs[-1][1] < 0.11:
                runs[-1] = (runs[-1][0], t, key)
            else:
                runs.append((t, t, key))
        for a, b, key in runs:
            names = "+".join("第%d镜" % (k + 1) for k in key)
            print("    %6.2f ~ %6.2f 秒：%s 同时在响（%.2f 秒）"
                  % (a, b, names, b - a + 0.05))
    else:
        print("    <全程没有任何两镜同时在响>")

    # 接缝逐个核对
    print("  接缝核对：")
    for i in range(1, N):
        bd = pos[i]
        near = [r for r in rows if abs(r[0] - bd) <= 0.30]
        if not near:
            continue
        seq = []
        for t, k, _m, _mg in near:
            if not seq or seq[-1][1] != k:
                seq.append((t, k))
        txt = " -> ".join("%.2f:第%d镜" % (t, k + 1) for t, k in seq)
        print("    接缝%d 理论 %.2f 秒 | %s" % (i, bd, txt))

    # 精确重复检测：整镜音频出现几段
    for i in range(N):
        ss = [(a, b) for a, b, k in iv if k == i]
        if len(ss) > 1:
            print("  !! 第%d镜音频被切成 %d 段：%s"
                  % (i + 1, len(ss), ["%.2f~%.2f" % s for s in ss]))
    for f in os.listdir(tmp):
        os.remove(os.path.join(tmp, f))
    os.rmdir(tmp)


if __name__ == "__main__":
    print("X_CHUNK =", video.X_CHUNK, " XFADE_HEAD =", video.XFADE_HEAD)
    run("A 无trim", DUR, [None] * N)
    keep = 0.45
    run("B 现场结构", SPEECH, [SPEECH + keep] * N)
