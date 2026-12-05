# -*- coding: utf-8 -*-
"""实验：定位 224 镜合并真正的性能杀手。

现场数据：_xfpart0_* 14 个分批件在 18:54-18:57 内以每 11 秒一个的
稳定速度产出（说明 16 镜批内合并很快），但紧接着的 _main1.mp4
（14 路输入的 amix/adelay/atrim 汇流）从 18:57 一直写到 19:24，
27 分钟只写了 17.3 MB，速率仅 0.11 MB/秒 —— 比正常慢约 40 倍。

本脚本分别测量「视频 xfade 链」与「音频 amix 汇流」两条链的耗时，
定位到底哪一条吃掉了时间。
"""
import glob
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import video  # noqa: E402

SEGS = sorted(glob.glob(
    "C:/Users/75123/Desktop/纪录片/木匠/project_20261003_105935/segments/*.mp4"))
OUT = os.path.abspath("_exp_tmp")
os.makedirs(OUT, exist_ok=True)


def run(cmd, label, budget=240):
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=budget)
        el = time.time() - t0
        sz = os.path.getsize(cmd[-1]) if os.path.exists(cmd[-1]) else 0
        print("  %-34s %6.1f 秒  %7.1f MB" % (label, el, sz / 1024 / 1024))
        return el, p.stderr.decode("utf-8", "ignore")
    except subprocess.TimeoutExpired:
        el = time.time() - t0
        print("  %-34s %6.1f 秒  >>> 超时未完成（%d 秒预算）"
              % (label, el, budget))
        return el, "TIMEOUT"


def build_inputs(n, dur=2.0):
    """造 n 路等长测试输入。"""
    ins = []
    for i in range(n):
        p = os.path.join(OUT, "in%02d.mp4" % i)
        if not os.path.exists(p):
            cmd = [video.get_ffmpeg_exe(), "-y", "-f", "lavfi",
                   "-i", "testsrc=size=1920x1080:rate=25:duration=%s" % dur,
                   "-f", "lavfi", "-i",
                   "sine=frequency=%d:duration=%s" % (300 + i * 20, dur),
                   "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
                   "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                   "-shortest", p]
            subprocess.run(cmd, capture_output=True, timeout=120)
        ins.append(p)
    return ins


def main():
    n = len(SEGS)
    print("=" * 68)
    print("合并性能定位实验（%d 路输入，模拟真实规模）" % n)
    print("=" * 68)

    # 直接读现场那份滤镜图，看它到底长什么样
    fc = "C:/Users/75123/Desktop/纪录片/木匠/_tmp_seg/_main1.mp4.fc.txt"
    if os.path.exists(fc):
        txt = open(fc, encoding="utf-8", errors="ignore").read()
        print("现场滤镜图：%d 字节" % len(txt))
        # 找到音频那一段
        ai = txt.find("amix")
        if ai > 0:
            print("音频段（amix 附近 260 字符）：")
            print("  ..." + txt[max(0, ai - 120):ai + 140].replace(";", ";\n   "))
        print()

    ins = build_inputs(n, dur=2.0)
    durs = [2.0] * n
    print("已准备 %d 路 2 秒测试输入" % len(ins))
    print()

    # 实验1：现状复现 —— 走真实 _xfade_batch（xfade + amix 混音）
    print("【实验1】现状复现：xfade 视频链 + amix 音频汇流")
    o1 = os.path.join(OUT, "e1_full.mp4")
    t1, _ = run([video.get_ffmpeg_exe(), "-y", "-filter_complex_script", fc] +
                ["-i"] + [] if False else ["-version"], "")  # 占位不执行
    # 真实调用
    try:
        cmd = [video.get_ffmpeg_exe(), "-y"]
        for p in ins:
            cmd += ["-i", p]
        cmd += ["-filter_complex_script", fc,
                "-map", "[v]", "-map", "[a]"] if False else ["-f", "null", "-"]
        # 滤镜图引用了 14 个输入，我们只有 224 个，编号对不上；
        # 改为直接调用项目内部函数，让它自己生成正确的滤镜图
        t0 = time.time()
        video._xfade_batch(ins, durs, "fade", 0.6, o1,
                           {"width": 1920, "height": 1080, "fps": 25,
                            "hwaccel": "auto"}, trim=None)
        el = time.time() - t0
        sz = os.path.getsize(o1) if os.path.exists(o1) else 0
        print("  %-34s %6.1f 秒  %7.1f MB" % ("_xfade_batch(224 路, 含音频)", el,
                                              sz / 1024 / 1024))
    except Exception as e:
        print("  实验1 失败:", type(e).__name__, str(e)[:200])
    print()

    # 实验2：只做视频 xfade，音频丢弃 -> 隔离 amix 的代价
    print("【实验2】仅视频 xfade 链（音频 -an 丢弃）—— 隔离音频汇流开销")
    fc_v = []
    vdur = durs[0]
    for i in range(len(ins)):
        fc_v.append("[%d:v]scale=1920:1080:force_original_aspect_ratio=disable,"
                    "setsar=1,settb=AVTB,setpts=PTS-STARTPTS,fps=25,"
                    "format=yuv420p[v%d]" % (i, i))
    step_v, cum = "v0", vdur
    for i in range(1, len(ins)):
        off = max(0.0, cum - 0.6)
        out = "vx%d" % i
        fc_v.append("[%s][v%d]xfade=transition=fade:duration=0.6:offset=%.3f[%s]"
                    % (step_v, i, off, out))
        step_v, cum = out, cum + vdur - 0.6
    fcf = os.path.join(OUT, "video_only.fc.txt")
    open(fcf, "w", encoding="utf-8").write(";".join(fc_v))
    o2 = os.path.join(OUT, "e2_video.mp4")
    cmd = [video.get_ffmpeg_exe(), "-y"]
    for p in ins:
        cmd += ["-i", p]
    cmd += ["-filter_complex_script", fcf, "-map", "[%s]" % step_v, "-an",
            "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "23",
            "-b:v", "0", "-pix_fmt", "yuv420p", o2]
    t2, _ = run(cmd, "仅视频 xfade(224 路, GPU)")

    # 实验3：视频 + 音频分开处理（音频用 adelay 摆位，不用 amix 汇流）
    print()
    print("【实验3】音频改用 adelay 逐路摆位后 concat（避免 224 路 amix）")
    fc_a = []
    for i in range(len(ins)):
        fc_a.append("[%d:a]aresample=48000,asetpts=PTS-STARTPTS[a%d]" % (i, i))
    step_a, ac = "a0", 0.0
    for i in range(1, len(ins)):
        start = ac - 0.0
        fc_a.append("[a%d]adelay=%d|%.0f[d%d]" % (i - 1, int(start * 1000),
                                                 int(start * 1000), i))
        ac += vdur - 0.6
    fc_a.append("[%d:a]aresample=48000,asetpts=PTS-STARTPTS[alast]" % (len(ins) - 1))
    fca = os.path.join(OUT, "audio_only.fc.txt")
    open(fca, "w", encoding="utf-8").write(";".join(fc_a))
    o3 = os.path.join(OUT, "e3_audio.m4a")
    cmd = [video.get_ffmpeg_exe(), "-y"]
    for p in ins:
        cmd += ["-i", p]
    cmd += ["-filter_complex_script", fca, "-map", "[alast]",
            "-c:a", "aac", "-b:a", "192k", o3]
    t3, _ = run(cmd, "音频 adelay 摆位(224 路)")

    print()
    print("=" * 68)
    print("对比：仅视频 %.1f 秒  vs  音频摆位 %.1f 秒" % (t2, t3))
    print("=" * 68)


if __name__ == "__main__":
    try:
        main()
    finally:
        import shutil
        shutil.rmtree(OUT, ignore_errors=True)
