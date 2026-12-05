# -*- coding: utf-8 -*-
"""实测：克隆配音（flac）时长 与 图片+配音合成的 segment 时长 差多少。

用户疑问：「为什么克隆出来的音频文件是 4 秒，把音频和图片合成的视频是 5 秒」

假设：差值 = tail_silence（句末留白），是**设计上故意加的**，
不是 bug。但要实测确认差值来源与量级。

⚠️ 负载纪律：320x240 / 2 秒音频 / 单镜。绝不接近 1080p 224 镜。
"""
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, r'F:/自编写小程序/纪录片自动生成器/源码')
from core import video
from core.constants import MAX_TAIL_SILENCE

FF = video.get_ffmpeg_exe()
W, H, FPS = 320, 240, 25
CFG = {"width": W, "height": H, "fps": FPS}


def dur(path):
    return video.get_duration(path)


def decoded_audio_dur(path):
    """实测解码采样数 / 48000 —— 比容器声明更忠实。"""
    p = subprocess.run(
        [FF, "-hide_banner", "-i", path, "-map", "0:a:0",
         "-f", "s16le", "-ac", "1", "-ar", "48000", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return (len(p.stdout) // 2) / 48000.0


def make_dummy_image(path):
    video._run([FF, "-y", "-f", "lavfi", "-i",
                "color=c=green:s=%dx%d:d=1" % (W, H),
                "-frames:v", "1", path])


def make_audio(path, speech_dur):
    """造一段 speech_dur 秒的「配音」（400Hz 正弦），头尾各 0.3 秒静音模拟 TTS。"""
    # ⚠️ 滤镜图必须显式命名输出（[out]），否则没有输入流，-map 0:a 会报
    #    "Invalid input file index: 0"（第一版就栽在这）。
    fc = ("aevalsrc=0.0:s=48000:d=0.30[a0];"
          "aevalsrc=0.4*sin(2*PI*400*t):s=48000:d=%.3f[a1];"
          "aevalsrc=0.0:s=48000:d=0.30[a2];"
          "[a0][a1][a2]concat=n=3:v=0:a=1[out]" % (speech_dur - 0.6))
    video._run([FF, "-y", "-filter_complex", fc,
                "-map", "[out]", "-c:a", "flac", path])


def main():
    tmp = tempfile.mkdtemp(prefix="tail_")
    try:
        img = os.path.join(tmp, "i.png")
        make_dummy_image(img)
        print("MAX_TAIL_SILENCE 常量 = %.2f 秒" % MAX_TAIL_SILENCE)
        print("现场 config: tail_silence=0.0, tts_lang=ZH")
        print("  -> pipeline.py: ZH 强制 tail=max(0.0, 0.35)=0.35，"
              "再 min(0.35, 0.35)=0.35\n")

        print("%-10s %-12s %-12s %-12s %s"
              % ("配音", "flac容器", "flac解码", "segment", "差值(解码)"))
        print("-" * 66)
        for speech in (3.4, 4.0, 4.6):
            au = os.path.join(tmp, "a%.1f.flac" % speech)
            make_audio(au, speech)
            seg = os.path.join(tmp, "s%.1f.mp4" % speech)
            video.make_segment(img, au, seg, direction="in",
                               zoom_ratio=0.10, tail_silence=0.35, **CFG)
            d_au = dur(au)
            d_dec = decoded_audio_dur(au)
            d_seg = dur(seg)
            print("%-10.1f %-12.3f %-12.3f %-12.3f %+.3f"
                  % (speech, d_au, d_dec, d_seg, d_seg - d_dec))

        print("\n对照：tail=0 时两者应几乎等长")
        au = os.path.join(tmp, "a0.flac")
        make_audio(au, 4.0)
        seg = os.path.join(tmp, "s0.mp4")
        video.make_segment(img, au, seg, direction="in",
                           zoom_ratio=0.10, tail_silence=0.0, **CFG)
        print("  配音解码 %.3f  秒 / segment %.3f 秒  差 %+.3f"
              % (decoded_audio_dur(au), dur(seg), dur(seg) - decoded_audio_dur(au)))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
