# -*- coding: utf-8 -*-
"""透明视频叠加端到端测试：造带 alpha 的 mov + 假镜头，跑 assemble_final 验证叠加生效。

不依赖 ComfyUI / 本地模型，纯 ffmpeg 合成验证。
"""
import os
import sys
import subprocess
import re
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import video

OK, FAIL = [], []


def chk(name, cond, extra=""):
    if cond:
        OK.append(name)
        print("  PASS %s %s" % (name, extra))
    else:
        FAIL.append(name)
        print("  FAIL %s %s" % (name, extra))


def _ff():
    return video.get_ffmpeg_exe()


def _silent(args, allow_fail=False):
    """跑 ffmpeg 且不污染输出：日志走 stderr 分开收，像素落文件。"""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    p = subprocess.run([_ff()] + args, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, creationflags=flags)
    if p.returncode != 0 and not allow_fail:
        raise RuntimeError(p.stderr.decode("utf-8", "ignore")[-500:])
    return p


def _run(args):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    p = subprocess.run([_ff()] + args, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, creationflags=flags)
    if p.returncode != 0:
        raise RuntimeError(p.stdout.decode("utf-8", "ignore")[-800:])
    return p.stdout.decode("utf-8", "ignore")


def make_bg(path, w=640, h=360, dur=4, color="0x203040"):
    """造一段带音轨的背景视频（真实镜头都有音轨，转场依赖音轨）。"""
    _run(["-y", "-f", "lavfi", "-i",
          "color=c=%s:s=%dx%d:d=%d:r=25" % (color, w, h, dur),
          "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
          "-shortest",
          "-c:v", "libx264", "-pix_fmt", "yuv420p",
          "-c:a", "aac", "-b:a", "128k", path])


def make_alpha_mov(path, size=200, dur=2):
    """红方块居中、背景透明（alpha=0），qtrle 编码 argb。"""
    _run(["-y", "-f", "lavfi", "-i",
          "color=c=red@1.0:s=%dx%d:d=%d:r=25,format=rgba,"
          "geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':"
          "a='if(between(X,%d,%d)*between(Y,%d,%d),255,0)'"
          % (size, size, dur, size // 10, size - size // 10,
             size // 10, size - size // 10),
          "-c:v", "qtrle", "-pix_fmt", "argb", path])


def make_two_color_mov(path, size=200, half=0.8):
    """前半段品红方块、后半段绿方块的透明 mov（总长 2×half 秒），用于区分循环方式。

    loop 在 t=3.5 时映射到源 3.5%1.6=0.3s → 品红；freeze 停在末帧 → 绿；
    once 播完消失 → 背景。三者像素上可区分。
    """
    _run(["-y",
          "-f", "lavfi", "-i", "color=c=0xff00ff:s=%dx%d:d=%.2f:r=25" % (size, size, half),
          "-f", "lavfi", "-i", "color=c=0x00ff00:s=%dx%d:d=%.2f:r=25" % (size, size, half),
          "-filter_complex",
          "[0:v][1:v]concat=n=2:v=1:a=0,format=rgba,"
          "geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':"
          "a='if(between(X,%d,%d)*between(Y,%d,%d),255,0)'"
          % (size // 10, size - size // 10, size // 10, size - size // 10),
          "-c:v", "qtrle", "-pix_fmt", "argb", path])


def probe_center(path, ts):
    """抽帧取中心与角落像素，返回 (center_rgb_bytes, corner_rgb_bytes)。

    分辨率从成片实际读取（转场合并路径会强制放大到 1920x1080，
    若按固定 640x360 采样会采到画面外，误判为没有叠加物）。
    像素必须走文件而非 stdout —— ffmpeg 日志默认写 stderr，合并会污染像素数据。
    """
    # 探实际分辨率（无输出文件的探测命令 ffmpeg 必然非 0 退出，属正常）
    info = _silent(["-hide_banner", "-i", path],
                   allow_fail=True).stderr.decode("utf-8", "ignore")
    m = re.search(r"Video:[^\n]*?,\s*(\d{2,5})x(\d{2,5})", info)
    w, h = (int(m.group(1)), int(m.group(2))) if m else (640, 360)

    png = path + ".%s.png" % str(ts).replace(".", "_")
    _silent(["-y", "-loglevel", "error", "-ss", str(ts), "-i", path,
             "-frames:v", "1", png])

    def _pixel(crop, tag):
        out = png + "." + tag + ".rgb"
        _silent(["-y", "-loglevel", "error", "-i", png, "-vf",
                 "crop=%s,scale=1:1" % crop,
                 "-f", "rawvideo", "-pix_fmt", "rgb24", out])
        with open(out, "rb") as f:
            data = f.read(3)
        os.remove(out)
        return data

    side = max(20, min(80, w // 8))
    cx, cy = w // 2 - side // 2, h // 2 - side // 2
    center = _pixel("%d:%d:%d:%d" % (side, side, cx, cy), "c")
    corner = _pixel("%d:%d:4:4" % (side // 2, side // 2), "k")
    try:
        os.remove(png)
    except Exception:
        pass
    return (center, corner)


class Shot:
    def __init__(self, seg, dur):
        self.segment_path = seg
        self.segment_duration = dur
        self.audio_duration = dur
        self.text = ""


def main():
    tmp = tempfile.mkdtemp(prefix="ov_test_")
    bg = os.path.join(tmp, "bg.mp4")
    mov = os.path.join(tmp, "ov.mov")
    seg2 = os.path.join(tmp, "seg2.mp4")
    make_bg(bg, dur=4)
    make_bg(seg2, dur=4)
    make_alpha_mov(mov, size=200, dur=2)

    print("[0] 素材准备")
    chk("带 alpha 的 mov 可识别", video.has_alpha(mov) is True)
    chk("普通 mp4 不误判为 alpha", video.has_alpha(bg) is False)
    chk("mov 帧率可探测", video._probe_fps(mov) == 25.0)

    base_cfg = {
        "width": 640, "height": 360, "fps": 25,
        "transition": "none", "subtitle_enabled": False,
        "bgm_path": "",
    }

    shots = [Shot(bg, 4.0)]

    # ---- 未启用叠加：中心应是背景蓝 ----
    print("\n[1] 不启用叠加（对照组）")
    out0 = os.path.join(tmp, "no_ov.mp4")
    video.assemble_final(shots, dict(base_cfg), tmp, out0, log=lambda m: None)
    c0, k0 = probe_center(out0, 1.0)
    chk("未叠加时中心为背景色", c0[0] < 60 and c0[2] > 40,
        "center=%s" % c0.hex())

    # ---- 启用叠加 + 50% 透明 + 居中 ----
    print("\n[2] 叠加 50% 透明（居中）")
    cfg = dict(base_cfg)
    cfg.update({"overlay_enabled": True, "overlay_path": mov,
                "overlay_opacity": 0.5, "overlay_scale": 1.0,
                "overlay_pos": "center", "overlay_loop": True})
    out1 = os.path.join(tmp, "ov_center.mp4")
    video.assemble_final(shots, cfg, tmp, out1, log=lambda m: None)
    c1, k1 = probe_center(out1, 1.0)
    chk("叠加后画面时长不变", abs(video.get_duration(out1) - 4.0) < 0.3,
        "%.2fs" % video.get_duration(out1))
    chk("中心区出现叠加物（比对照更红）", c1[0] > c0[0] + 20,
        "center %s -> %s" % (c0.hex(), c1.hex()))
    chk("角落仍是背景（alpha 透明生效）",
        abs(k1[0] - k0[0]) < 12 and abs(k1[2] - k0[2]) < 12,
        "corner %s -> %s" % (k0.hex(), k1.hex()))

    # ---- 循环：3.5 秒处（已过 mov 的 2 秒长度）仍应有叠加物 ----
    print("\n[3] 循环播放（时间超过素材长度）")
    c2, _k2 = probe_center(out1, 3.5)
    chk("素材时长之后仍在播放（循环生效）", c2[0] > c0[0] + 20,
        "t=3.5s center=%s" % c2.hex())

    # ---- 不透明度 0.2 vs 0.9：后者应更红 ----
    print("\n[4] 不透明度可调")
    cfg_low = dict(cfg); cfg_low["overlay_opacity"] = 0.2
    cfg_high = dict(cfg); cfg_high["overlay_opacity"] = 0.9
    o_low = os.path.join(tmp, "ov_low.mp4")
    o_high = os.path.join(tmp, "ov_high.mp4")
    video.assemble_final(shots, cfg_low, tmp, o_low, log=lambda m: None)
    video.assemble_final(shots, cfg_high, tmp, o_high, log=lambda m: None)
    cl, _ = probe_center(o_low, 1.0)
    ch_, _ = probe_center(o_high, 1.0)
    chk("不透明度越高叠加物越明显", ch_[0] > cl[0] + 30,
        "0.2→%s  0.9→%s" % (cl.hex(), ch_.hex()))

    # ---- 位置：右下角 ----
    print("\n[5] 叠加位置可调")
    cfg_pos = dict(cfg); cfg_pos["overlay_pos"] = "bottom-right"
    cfg_pos["overlay_scale"] = 0.5
    o_pos = os.path.join(tmp, "ov_br.mp4")
    video.assemble_final(shots, cfg_pos, tmp, o_pos, log=lambda m: None)
    _c, _k = probe_center(o_pos, 1.0)   # 中心不应有明显红（已挪到右下）
    chk("改位置后中心不再有叠加物", _c[0] < c0[0] + 20,
        "center=%s" % _c.hex())

    # ---- 多镜头 + 转场，叠加仍生效 ----
    print("\n[6] 多镜头 + 转场下叠加")
    cfg2 = dict(cfg); cfg2["transition"] = "fade"
    cfg2["overlay_scale"] = 1.0          # 复位（第 5 节改过 0.5，别串味）
    cfg2["overlay_pos"] = "center"
    o_multi = os.path.join(tmp, "ov_multi.mp4")
    video.assemble_final([Shot(bg, 4.0), Shot(seg2, 4.0)], cfg2, tmp, o_multi,
                         log=lambda m: None)
    chk("两镜转场成片时长合理", 6.5 < video.get_duration(o_multi) < 8.5,
        "%.2fs" % video.get_duration(o_multi))
    c3, _ = probe_center(o_multi, 1.0)
    chk("多镜头下叠加物仍在", c3[0] > c0[0] + 20, "center=%s" % c3.hex())

    # ---- 叠加路径无效时不应崩 ----
    print("\n[7] 异常兜底")
    cfg_bad = dict(cfg); cfg_bad["overlay_path"] = os.path.join(tmp, "nope.mov")
    o_bad = os.path.join(tmp, "ov_bad.mp4")
    try:
        video.assemble_final(shots, cfg_bad, tmp, o_bad, log=lambda m: None)
        chk("叠加文件不存在时正常出片（跳过叠加）", os.path.exists(o_bad))
    except Exception as e:
        chk("叠加文件不存在时正常出片（跳过叠加）", False, str(e)[:60])

    # ---- 三种循环方式（用双色 mov 区分：前 0.8s 品红 / 后 0.8s 绿，总长 1.6s）----
    print("\n[8] 循环方式三种模式")
    two = os.path.join(tmp, "two.mov")
    make_two_color_mov(two)
    base = {"width": 640, "height": 360, "fps": 25,
            "transition": "none", "subtitle_enabled": False, "bgm_path": "",
            "overlay_enabled": True, "overlay_path": two,
            "overlay_opacity": 1.0, "overlay_scale": 1.0,
            "overlay_pos": "center"}
    _GREEN = lambda px: px[1] > 150 and px[0] < 120      # 绿方块
    _MAGENTA = lambda px: px[0] > 150 and px[2] > 150    # 品红方块
    _BG = lambda px: abs(px[0] - 0x20) < 25 and abs(px[2] - 0x3f) < 25

    cfg_loop = dict(base); cfg_loop["overlay_loop_mode"] = "loop"
    o_loop = os.path.join(tmp, "mode_loop.mp4")
    video.assemble_final(shots, cfg_loop, tmp, o_loop, log=lambda m: None)
    p_t1, _ = probe_center(o_loop, 1.0)     # 1.0%1.6=1.0 → 后半段绿
    p_t35, _ = probe_center(o_loop, 3.5)    # 3.5%1.6=0.3 → 前半段品红
    chk("loop：t=1.0 显示绿方块", _GREEN(p_t1), "center=%s" % p_t1.hex())
    chk("loop：t=3.5 回绕到品红（循环）", _MAGENTA(p_t35), "center=%s" % p_t35.hex())

    cfg_once = dict(base); cfg_once["overlay_loop_mode"] = "once"
    o_once = os.path.join(tmp, "mode_once.mp4")
    video.assemble_final(shots, cfg_once, tmp, o_once, log=lambda m: None)
    p1, _ = probe_center(o_once, 1.0)
    p2, _ = probe_center(o_once, 3.5)
    chk("once：播放中可见（t=1.0 绿）", _GREEN(p1), "center=%s" % p1.hex())
    chk("once：播完消失（t=3.5 回到背景）", _BG(p2), "center=%s" % p2.hex())

    cfg_frz = dict(base); cfg_frz["overlay_loop_mode"] = "freeze"
    o_frz = os.path.join(tmp, "mode_freeze.mp4")
    video.assemble_final(shots, cfg_frz, tmp, o_frz, log=lambda m: None)
    p1, _ = probe_center(o_frz, 1.0)
    p2, _ = probe_center(o_frz, 3.5)
    chk("freeze：播放中可见（t=1.0 绿）", _GREEN(p1), "center=%s" % p1.hex())
    chk("freeze：停在最末帧（t=3.5 仍为绿而非背景）", _GREEN(p2), "center=%s" % p2.hex())

    # ---- 用户真实素材 smoke.mov（ProRes 4444, 1920x1080, 35s 烟雾）----
    # 该素材是低 alpha 的灰色烟雾：深底上效果轻微（有亮有暗），所以断言用
    # 「整帧平均差异」（scale=1:1 即全帧均值），而不是单点亮度方向。
    print("\n[9] 真实素材 smoke.mov")
    smoke = r"C:\Users\75123\Desktop\纪录片模式\smoke.mov"
    if os.path.isfile(smoke):
        chk("smoke.mov 识别为透明素材", video.has_alpha(smoke) is True)
        chk("smoke.mov 帧率 30", abs((video._probe_fps(smoke) or 0) - 30.0) < 0.01)
        bg12 = os.path.join(tmp, "bg12.mp4")
        make_bg(bg12, w=1920, h=1080, dur=12, color="0x203040")
        ctrl = os.path.join(tmp, "ctrl12.mp4")
        video.assemble_final([Shot(bg12, 12.0)], dict(base_cfg), tmp, ctrl,
                             log=lambda m: None)

        def frame_avg(path, ts):
            out = path + ".avg.rgb"
            _silent(["-y", "-loglevel", "error", "-ss", str(ts), "-i", path,
                     "-frames:v", "1", "-vf", "scale=1:1",
                     "-f", "rawvideo", "-pix_fmt", "rgb24", out])
            with open(out, "rb") as f:
                d = f.read(3)
            os.remove(out)
            return d

        cfg_smoke = dict(base_cfg)
        cfg_smoke.update({"overlay_enabled": True, "overlay_path": smoke,
                          "overlay_opacity": 1.0, "overlay_scale": 1.0,
                          "overlay_pos": "center", "overlay_loop_mode": "loop"})
        o_smoke = os.path.join(tmp, "smoke_ov.mp4")
        video.assemble_final([Shot(bg12, 12.0)], cfg_smoke, tmp, o_smoke,
                             log=lambda m: None)

        def chdiff(a, b):
            return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))

        d10 = chdiff(frame_avg(ctrl, 10.0), frame_avg(o_smoke, 10.0))
        d1 = chdiff(frame_avg(ctrl, 1.0), frame_avg(o_smoke, 1.0))
        chk("t=10s 烟雾可见（整帧平均差明显）", d10 >= 8, "max通道差=%d" % d10)
        chk("t=1.0s 源头无烟雾（接近对照）", d1 <= 6, "max通道差=%d" % d1)
        chk("smoke 成片时长不变", abs(video.get_duration(o_smoke) - 12.0) < 0.3,
            "%.2fs" % video.get_duration(o_smoke))
    else:
        print("  SKIP 找不到 smoke.mov")

    print("\n" + "=" * 50)
    print("通过 %d 项，失败 %d 项" % (len(OK), len(FAIL)))
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
