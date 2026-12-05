# -*- coding: utf-8 -*-
"""批内音频是否真的重叠：每镜一个**窄带**频率，逐 0.1 秒看各路能量。

判据设计（吸取前几轮教训）：
  · 不用单频 Goertzel —— 频谱泄漏会造出假峰（曾把单镜区间报成三镜同响）。
  · 改用 **bandpass 窄带滤波 + 包络**：每路只取自己 ±30 Hz 的能量，
    相邻频率间隔 200 Hz，泄漏不足以跨路。
  · 门限按**该路在源片段里的实测峰值**归一化，不统一拍一个数。
  · 必须复刻现场真实参数：语音 2.8s + 静音尾巴 1.2s = segment 4.0s，
    trim = 语音 + 0.45（_plan_trim 的 keep），t=0.6，X_CHUNK=3。

规模：320x240 / 9 镜 / 每镜 4 秒 / 3 批。安全。
"""
import os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from core import video

FF = video.get_ffmpeg_exe()
SR = 16000
W, H, FPS = 320, 240, 25
N = 9
SPEECH, PAD = 2.8, 1.2
SEG = SPEECH + PAD          # 4.0
KEEP = 0.45                 # _plan_trim: transition 0.6 + 0.15
T = 0.6
F0, FSTEP, BW = 400.0, 200.0, 40.0


def freq(i):
    return F0 + FSTEP * i


def make_seg(path, f):
    """语音 f Hz 前 SPEECH 秒 + 静音 PAD 秒，画面 4.0 秒。"""
    fc = ("color=c=blue:s=%dx%d:r=%d:d=%.3f[v];"
          "aevalsrc=0.5*sin(2*PI*%.1f*t):s=%d:d=%.3f[a0];"
          "aevalsrc=0.0:s=%d:d=%.3f[a1];"
          "[a0][a1]concat=n=2:v=0:a=1[a]"
          % (W, H, FPS, SEG, f, SR, SPEECH, SR, PAD))
    video._run([FF, "-y", "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
                "-pix_fmt", "yuv420p", "-r", str(FPS),
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "1", path])


def dec(path):
    p = subprocess.run([FF, "-v", "error", "-i", path, "-vn", "-map", "0:a:0",
                        "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "ignore")[:300])
    return np.frombuffer(p.stdout, dtype=np.float32).astype(np.float64)


def band_env(x, f, bw=BW):
    """窄带能量包络：±bw/2 的带通 -> 平方 -> 20ms 滑动平均。"""
    n = int(4 * SR)                       # 4 秒 FIR，抽头便宜
    fc = ("[0:a]bandpass=f=%d:width_type=h:w=%d,asetpts=PTS-STARTPTS[b]"
          % (f, bw))
    import tempfile as tf
    with tf.NamedTemporaryFile(suffix=".wav", delete=False) as t:
        w = t.name
    try:
        video._run([FF, "-y", "-i", "-", "-filter_complex", fc,
                    "-map", "[b]", "-ar", str(SR), "-ac", "1", w],
                   )
    except Exception:
        pass
    # 直接用 numpy 做 FFT 带通（更可控，不依赖临时文件）
    X = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1.0 / SR)
    Y = np.zeros_like(X)
    sel = (freqs >= f - bw / 2) & (freqs <= f + bw / 2)
    Y[sel] = X[sel]
    y = np.fft.irfft(Y, n=len(x))
    hop = int(0.02 * SR)
    m = len(y) // hop
    return np.sqrt((y[:m * hop].reshape(m, hop) ** 2).mean(axis=1) + 1e-20)


def report(tag, seg_durs, trim_list, n=N, t=T):
    tmp = tempfile.mkdtemp(prefix="ovl_")
    segs = []
    for i in range(n):
        p = os.path.join(tmp, "s%02d.mp4" % i)
        make_seg(p, freq(i))
        segs.append(p)
    out = os.path.join(tmp, "m.mp4")
    video._xfade_concat(segs, seg_durs, "fade", t, out, {},
                        log=lambda *a: None, trim=trim_list)

    merged = dec(out)
    # 各路在**源片段**里的峰值，作为该路门限基准
    base = []
    for i in range(n):
        e = band_env(dec(segs[i]), freq(i))
        base.append(float(e.max()))
    envs = [band_env(merged, freq(i)) for i in range(n)]
    thr = [b * 0.25 for b in base]

    hop = 0.02
    m = min(len(e) for e in envs)
    print("")
    print("=" * 78)
    print("%s：%d 镜 / %d 批 / t=%.2f / 每路门限=源片段峰值的 25%%" % (tag, n, (n + 2) // 3, t))
    print("  成片 %.2f 秒，理论 %.2f 秒" % (len(merged) / SR, sum(
        (trim_list[i] if trim_list[i] else seg_durs[i]) for i in range(n)) - t * (n - 1)))
    print("")
    print("  逐 0.1 秒：各路是否在响（数字=镜号，. = 静），只列有 >=2 路在响的区间")
    runs = []
    for k in range(0, m - 4, 5):           # 每 5 帧 = 0.1 秒
        act = [i for i in range(n) if envs[i][k:k + 5].max() > thr[i]]
        if len(act) >= 2:
            runs.append((k * hop, tuple(act)))
    merged_runs = []
    for tt, key in runs:
        if merged_runs and merged_runs[-1][2] == key and tt - merged_runs[-1][1] < 0.11:
            merged_runs[-1] = (merged_runs[-1][0], tt, key)
        else:
            merged_runs.append((tt, tt, key))
    if merged_runs:
        for a, b, key in merged_runs:
            print("    %6.2f ~ %6.2f 秒  %s 同时在响  (%.2f 秒)"
                  % (a, b, "+".join("第%d镜" % (k + 1) for k in key), b - a + 0.1))
    else:
        print("    <全程没有任何两路同时在响>")

    print("")
    print("  每路有声区间（实测）vs 理论起点：")
    effs = [trim_list[i] if trim_list[i] else seg_durs[i] for i in range(n)]
    starts = list(range(0, n, video.X_CHUNK))
    # 理论位置：按 _xfade_batch 的 pos 递推 + 批起点累加
    pos = {}
    gbase = 0.0
    for bi, s in enumerate(starts):
        eff = list(effs[s:min(s + video.X_CHUNK, n)])
        first = s
        if bi > 0:
            eff = [t] + eff
            first = s - 1
        p = 0.0
        for j, e in enumerate(eff):
            idx = first + j
            if idx not in pos:
                pos[idx] = gbase + p
            p += e - t
        cum = eff[0]
        for e in eff[1:]:
            cum += e - t
        gbase += cum
    for i in range(n):
        on = np.where(envs[i] > thr[i])[0]
        if len(on) == 0:
            print("    第%d镜 <没测到>" % (i + 1))
            continue
        a, b = on[0] * hop, on[-1] * hop
        d = a - pos[i]
        flag = "" if abs(d) < 0.25 else "   <== 偏差 %+.2f 秒" % d
        print("    第%d镜 实测 %6.2f~%6.2f  理论起点 %6.2f  差 %+5.2f%s"
              % (i + 1, a, b, pos[i], d, flag))
    for f_ in os.listdir(tmp):
        os.remove(os.path.join(tmp, f_))
    os.rmdir(tmp)


if __name__ == "__main__":
    # 现场同构：语音 2.8 + 静音 1.2 -> segment 4.0，trim = 2.8+0.45 = 3.25
    report("现场参数（trim 生效）", [SEG] * N, [SPEECH + KEEP] * N)
    # 对照：完全不裁
    report("对照（trim=None）", [SEG] * N, [None] * N)
