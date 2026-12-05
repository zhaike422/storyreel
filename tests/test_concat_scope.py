# -*- coding: utf-8 -*-
"""回归：`_xfade_concat` 汇合阶段不得抛 NameError（2026-10-04 上午事故）。

**真实故障**：224 镜**全部编码完成**（27 分钟），走到最后汇合那一步直接
```
File "core\video.py", line 992, in _xfade_concat
    % (nb, fps))
NameError: name 'fps' is not defined
```
整批白跑。原因：日志里写成了 `_concat_copy(parts, out_path, fps)`，
而 `fps` 是 `_xfade_batch` 里 `w, h, fps = _canvas(cfg)` 的**局部变量**，
`_xfade_concat` 是另一个函数，作用域里根本没有这个名字。

这类错误 Python 只在**运行到那一行**才炸，而汇合是整条流水线的最后一步 ——
前面 27 分钟全跑完才暴露，代价极高。所以必须：
  ① 静态层面锁死（pyflakes 不允许出现 undefined name）
  ② 真的把 `_xfade_concat` 跑一遍，覆盖到汇合那一行

⚠️ 负载纪律：320x240 / 6 镜 / 2 批，绝不接近 1080p 224 镜。

用法：python tests/test_concat_scope.py
"""
import ast
import io
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import video  # noqa: E402

FF = video.get_ffmpeg_exe()
W, H, FPS = 320, 240, 25
CFG = {"width": W, "height": H, "fps": FPS}
OK = 0
NG = 0


def check(cond, name, detail=""):
    global OK, NG
    if cond:
        OK += 1
        print("  [PASS] %s %s" % (name, detail))
    else:
        NG += 1
        print("  [FAIL] %s %s" % (name, detail))
    return cond


def static_undefined_names(path):
    """用 pyflakes 找 undefined name。

    ⚠️ 不要自己用 ast 扫 —— 第一版写了个手写版，把 `if`/`for`/`while`
    **分支内**的赋值也当成局部变量，于是主流程未赋值时误报
    `venc`/`v`/`path` 等 29 处根本不存在的「未定义名」。
    pyflakes 的作用域分析是正确的，直接用。
    """
    exe = os.path.join(os.path.dirname(sys.executable), "python.exe")
    if not os.path.exists(exe):
        exe = sys.executable
    p = subprocess.run([exe, "-m", "pyflakes", path],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = p.stdout.decode("utf-8", "ignore")
    bad = []
    for line in out.splitlines():
        if "undefined name" in line:
            bad.append(line.strip())
    return bad


def make_seg(path, freq):
    """造一个 320x240 片段：2 秒语音 + 0.35 秒留白，与现场链路一致。"""
    seg_dur = 2.35
    fc = ("color=c=teal:s=%dx%d:r=%d:d=%.3f[v];"
          "aevalsrc=0.4*sin(2*PI*%d*t):s=48000:d=%.3f[a]"
          % (W, H, FPS, seg_dur, freq, seg_dur))
    video._run([FF, "-y", "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "35",
                "-pix_fmt", "yuv420p", "-r", str(FPS),
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", path])


def main():
    print("[1] 静态检查：不得有 undefined name（本次事故的根因）")
    for rel in ("core/video.py", "core/pipeline.py"):
        p = os.path.join(ROOT, rel.replace("/", os.sep))
        bad = static_undefined_names(p)
        check(not bad, "%s 无未定义名" % rel,
              "" if not bad else "发现 %d 处: %s" % (len(bad), "; ".join(bad[:6])))

    if NG:
        print("\n静态检查已失败，跳过运行验证（跑了也会同样炸）")
        return 1

    print("\n[2] 运行验证：真的把 _xfade_concat 跑到汇合那一行")
    tmp = tempfile.mkdtemp(prefix="scope_")
    try:
        segs = []
        for i in range(6):
            p = os.path.join(tmp, "s%d.mp4" % i)
            make_seg(p, 400 + 200 * i)
            segs.append(p)
        durs = [video.get_duration(p) for p in segs]
        out = os.path.join(tmp, "joined.mp4")
        logs = []
        # 关键：这条调用链与 assemble_final 完全一致（trim=None 即整片不裁，
        # 覆盖「各批参数一致 -> 走 _concat_copy 汇合」这条分支）
        video._xfade_concat(segs, durs, "fade", 0.6, out, dict(CFG),
                            log=lambda s: logs.append(s))
        check(os.path.exists(out) and os.path.getsize(out) > 1000,
              "_xfade_concat 汇合成功", "产物 %.1f KB" % (
                  os.path.getsize(out) / 1024.0 if os.path.exists(out) else 0))
        check(any("音频重编码对齐汇合" in s for s in logs),
              "走到了新的汇合分支", "")

        print("\n[3] 汇合后音视频等长（回归：本次修复不能被这次改动破坏）")
        head = subprocess.run([FF, "-hide_banner", "-i", out],
                              stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE).stderr.decode("utf-8", "ignore")
        fps = 25.0
        for line in head.splitlines():
            if "Video:" in line:
                import re
                m = re.search(r"(\d+(?:\.\d+)?)\s*fps", line)
                if m:
                    fps = float(m.group(1))
                break
        pv = subprocess.run(
            [FF, "-hide_banner", "-i", out, "-map", "0:v:0", "-f", "null", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        import re
        fr = re.findall(r"frame=\s*(\d+)", pv.stdout.decode("utf-8", "ignore"))
        pa = subprocess.run(
            [FF, "-hide_banner", "-i", out, "-map", "0:a:0",
             "-f", "s16le", "-ac", "1", "-ar", "48000", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        vd = (int(fr[-1]) if fr else 0) / fps
        ad = (len(pa.stdout) // 2) / 48000.0
        check(abs(ad - vd) < 0.05, "汇合后音视频等长",
              "视频 %.3f 秒 音频 %.3f 秒 差 %+.3f 秒" % (vd, ad, ad - vd))

        print("\n结果：%d 通过 / %d 失败" % (OK, NG))
        return 0 if NG == 0 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
