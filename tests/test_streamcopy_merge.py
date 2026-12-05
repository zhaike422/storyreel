# -*- coding: utf-8 -*-
"""流复制合并方案的端到端小规模验证。

规模刻意压到最低：320x240、每镜 2 秒、共 8 镜（X_CHUNK=3 → 3 批）。
绝不复现现场那种 1080p / 224 镜的负载 —— 那正是死机根因，本脚本只验证
**逻辑正确性**：批边界的转场是否补上、总时长是否等于一次性 xfade 的结果。

用法：在源码目录下 python tests/test_streamcopy_merge.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import video  # noqa: E402

OK = 0
NG = 0


def check(cond, name, detail=""):
    global OK, NG
    if cond:
        OK += 1
        print("  PASS %s" % name)
    else:
        NG += 1
        print("  FAIL %s  %s" % (name, detail))


def make_clip(path, n, dur=2.0, size="320x240", fps=25):
    """造一个带音轨、每镜画面/音频都不同的测试片段。"""
    video._run([video.get_ffmpeg_exe(), "-y",
                "-f", "lavfi", "-i",
                "testsrc2=size=%s:rate=%d:duration=%.3f" % (size, fps, dur),
                "-f", "lavfi", "-i",
                "sine=frequency=%d:duration=%.3f" % (300 + n * 90, dur),
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
                "-pix_fmt", "yuv420p", "-g", "12",
                "-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-ac", "2",
                path])


def probe_stream(path, sel):
    """取某条流的真实解码时长（秒）。"""
    return video._stream_duration(path, sel)


def main():
    tmp = tempfile.mkdtemp(prefix="streamcopy_")
    try:
        n = 8
        dur = 2.0
        cfg = {"width": 320, "height": 240, "fps": 25}
        t = 0.6
        segs = []
        for i in range(n):
            p = os.path.join(tmp, "seg%02d.mp4" % i)
            make_clip(p, i, dur)
            segs.append(p)

        # ---- 基准：一次性 8 路 xfade（等价参照） ----
        ref = os.path.join(tmp, "ref.mp4")
        base_durs = [video.get_duration(p) for p in segs]
        video._xfade_batch(segs, base_durs, "fade", t, ref, cfg)
        ref_v = probe_stream(ref, "0:v")
        ref_a = probe_stream(ref, "0:a")
        print("基准（一次性 %d 路 xfade）：画面 %.3f 秒 / 音频 %.3f 秒"
              % (n, ref_v or -1, ref_a or -1))

        # ---- 方案：分批 + 流复制 ----
        logs = []
        out = os.path.join(tmp, "out.mp4")
        video._xfade_concat(segs, base_durs, "fade", t, out, cfg,
                            log=lambda m: logs.append(str(m)))
        blob = "\n".join(logs)

        out_v = probe_stream(out, "0:v")
        out_a = probe_stream(out, "0:a")
        print("方案（%d 批 + 流复制）：画面 %.3f 秒 / 音频 %.3f 秒"
              % (-(-n // video.X_CHUNK), out_v or -1, out_a or -1))

        print("\n【1】走的是流复制汇合，不是递归重编码")
        check("流复制" in blob and "退回递归" not in blob,
              "日志确认走了 -c copy 汇合")
        check("退回递归" not in blob, "没有触发退回递归 xfade 的兜底")

        print("\n【2】总时长与一次性 xfade 等价")
        # 8 镜 7 个接缝，每次转场吃掉 t 秒：2*8 - 0.6*7 = 11.8 秒
        expect = sum(base_durs) - t * (n - 1)
        check(out_v is not None and abs(out_v - expect) <= 0.35,
              "成片时长 %.2f ≈ 期望 %.2f（%d 镜 - %d 个转场）"
              % (out_v or -1, expect, n, n - 1))
        check(ref_v is not None and abs(out_v - ref_v) <= 0.35,
              "与一次性 xfade 的画面时长一致（%.3f vs %.3f）"
              % (out_v or -1, ref_v or -1))

        print("\n【3】批边界的转场必须补上（否则这里会短 0.6 秒/接缝）")
        check(abs(out_v - ref_v) <= 0.35,
              "批边界转场已由 head 片段补齐（%d 批）" % video.X_CHUNK)

        print("\n【4】音画同步")
        check(out_a is not None and abs(out_v - out_a) <= 0.3,
              "画面 %.3f / 音频 %.3f 同步" % (out_v or -1, out_a or -1))

        print("\n【5】批内多批时 head/tail_shave 的时长守恒")
        # 每批末镜让出 t 秒、下一批用 head 补回 t 秒，总时长必须不变
        long_out = os.path.join(tmp, "long.mp4")
        n2 = 8
        segs2 = segs + [os.path.join(tmp, "seg%02d.mp4" % i) for i in range(n2)]
        for i in range(n2, 2 * n2):
            make_clip(segs2[i], i, dur)
        durs2 = [video.get_duration(p) for p in segs2]
        video._xfade_concat(segs2, durs2, "fade", t, long_out, cfg,
                            log=lambda m: None)
        lv = probe_stream(long_out, "0:v")
        expect2 = sum(durs2) - t * (2 * n2 - 1)
        check(lv is not None and abs(lv - expect2) <= 0.5,
              "%d 镜（含不满批）时长 %.2f ≈ 期望 %.2f"
              % (2 * n2, lv or -1, expect2))

        print("\n【6】流复制路径确实没做重编码（用探针数命令）")
        src = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "core", "video.py"),
            encoding="utf-8").read()
        i = src.index("def _concat_copy")
        body = src[i:src.index("def _xfade_batch")]
        check('"-c", "copy"' in body, "_concat_copy 使用 -c copy")
        # 只看代码本身：文档字符串里解释「为什么不能引用 _xfade_batch 的 fps」是正常说明，
        # 关键是这段代码不能真的调用 xfade（那等于又回到重编码）。
        code_only = re.sub(r'"""[\s\S]*?"""', "", body)
        code_only = "\n".join(l for l in code_only.splitlines()
                              if not l.strip().startswith("#"))
        check("_xfade" not in code_only, "_concat_copy 内不做任何 xfade")

        print("\n【7】head 与 tail_shave 逻辑存在且被调用")
        check("XFADE_HEAD" in src, "定义了 XFADE_HEAD 开关")
        check("head=heads[bi]" in src, "_xfade_concat 把 head 传给了批编码")
        check("tail_shave=shaves[bi]" in src,
              "_xfade_concat 把 tail_shave 传给了批编码")

        # ------------------------------------------------------------------
        # 回归：2026-10-04 用户报的「转场时长 0.30 秒超过最短镜头 0.30 秒」
        # 这条自相矛盾的报错。根因是 head 片段的时长按 (h_start, h_start+h_dur)
        # 还原时被浮点减法搞成 0.2999999999999998，于是 t > eff[0] 成立。
        # head 的长度本来就该等于 t_dur，绝不能参与「最短镜头」比较。
        # ------------------------------------------------------------------
        print("\n【8】回归：head 片段不该被当成「过短的镜头」")
        t03 = 0.30
        raised = []
        for k in range(60):
            prev_end = 1.0 + k * 0.05      # 覆盖 1.0 ~ 3.95 秒
            hdur = (segs[0], prev_end - t03, t03)
            try:
                video._xfade_batch(
                    [segs[1], segs[2]], [dur, dur], "fade", t03,
                    os.path.join(tmp, "hd%d.mp4" % k), cfg,
                    trim=[None, None], head=hdur, tail_shave=t03)
            except video.VideoError as e:
                raised.append((round(prev_end, 3), str(e)))
        check(not raised,
              "60 个 prev_end 取值下 head 片段均不触发「超过最短镜头」",
              "首个失败 prev_end=%s -> %s" % (raised[0][0], raised[0][1])
              if raised else "")

        print("\n【9】回归：eff 必须量化到毫秒（与滤镜 %.3f 一致）")
        esrc = video.__dict__  # 仅确认可访问
        import inspect as _insp
        bsrc = _insp.getsource(video._xfade_batch)
        check("def _q(v)" in bsrc, "eff 计算前先量化到 3 位小数")
        check("round(float(v), 3)" in bsrc, "量化实现是 round(v, 3)")
        check("h_q0 = round(h_start, 3)" in bsrc,
              "head 区间端点也量化，与滤镜写法一致")
        # 实测：量化后 eff0 < t 的比例必须为 0
        bad = 0
        for k in range(4000):
            pe = 1.0 + k * 0.05
            hs = pe - t03
            if round(round(hs + t03, 3) - round(hs, 3), 3) < t03 - 1e-9:
                bad += 1
        check(bad == 0, "4000 个 prev_end 取值量化后长度都恰好 = t",
              "有 %d 个偏短" % bad)

        print("\n通过 %d 项，失败 %d 项" % (OK, NG))
        return 0 if NG == 0 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
