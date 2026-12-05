# -*- coding: utf-8 -*-
"""验证：合并阶段无条件走 CPU，其他环节仍跟随设置。

用户要求（2026-10-03）：「最后合成的时候完全用 CPU，不要用 GPU」。
本脚本把这个要求锁成可回归的断言：

1. 无论设置里的「合并编码」选 off/auto/on，合并阶段（force_cpu=True）
   必须返回 CPU libx264 —— 即使本机有可用 NVENC。
2. 叠加 / 烧字幕等**非合并**环节仍按设置走（单路全片，内存压力小），
   设为 auto/on 时应拿到 GPU 参数。
3. 配置默认值与 _venc_args 的缺省值必须一致（都是 off），
   否则老配置缺该键时会悄悄用上 GPU。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import config, video  # noqa: E402

OK = 0
NG = 0


def check(cond, name, detail=""):
    global OK, NG
    if cond:
        OK += 1
        print("  PASS %s" % name)
    else:
        NG += 1
        print("  FAIL %s %s" % (name, detail))


def main():
    # 沙箱/无 GPU 环境下 _has_nvenc() 可能为 False。合并阶段必须
    # **不依赖** NVENC 探测结果，所以即便探测不到也应返回 CPU —— 成立。
    print("【1】合并阶段强制 CPU（force_cpu=True）")
    for mode in ("off", "auto", "on"):
        args, desc = video._venc_args({"hwaccel": mode},
                                      log=lambda *a: None, force_cpu=True)
        check("libx264" in args and "h264_nvenc" not in args,
              "设置=%s 时合并阶段用 CPU" % mode, "-> %s" % desc)
        check(desc == "CPU libx264",
              "设置=%s 时描述为 CPU" % mode, "-> %s" % desc)

    print("\n【2】即使 NVENC 可用，合并阶段也不许用 GPU")
    old = video._NVENC_OK[0]
    try:
        video._NVENC_OK[0] = True          # 强制伪装成有独显
        args, desc = video._venc_args({"hwaccel": "on"},
                                      log=lambda *a: None, force_cpu=True)
        check("h264_nvenc" not in args,
              "有独显 + 设置强制GPU，合并阶段仍用 CPU", "-> %s" % desc)
        # 反证：不带 force_cpu 时确实会走 GPU —— 证明这个测试有效，
        # 而不是「反正本来就用 CPU 所以通过」
        args2, desc2 = video._venc_args({"hwaccel": "on"},
                                        log=lambda *a: None)
        check("h264_nvenc" in args2,
              "对照组：非合并环节确实会用 GPU（证明断言有意义）",
              "-> %s" % desc2)
    finally:
        video._NVENC_OK[0] = old

    print("\n【3】默认值一致性")
    dflt = config.DEFAULTS.get("hwaccel")
    check(dflt == "off", "config 默认 hwaccel 为 off", "-> %r" % dflt)
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "core", "video.py"),
        encoding="utf-8").read()
    check('get("hwaccel", "off")' in src,
          "_venc_args 缺省值也是 off（与 config 一致）")

    print("\n【4】分批粒度")
    # 2026-10-03：粒度从 4 进一步降到 3，因为批内多带了一路「边界转场头」
    # （XFADE_HEAD）。虽然那一路只有 t_dur≈0.6 秒、缓存量可忽略，但等效路数
    # 仍是 3 + 一点，3 比 4 更保守、峰值内存更低。
    # 绝不能调大：实测 14 路串行 xfade 在真实现场素材上吃掉 25GB 内存，
    # 把系统可用内存压到 1MB 而整机假死。
    check(video.X_CHUNK == 3,
          "X_CHUNK=3（14 路串行 xfade 会吃掉 25GB 内存）",
          "-> %r" % video.X_CHUNK)

    print("\n【5】流复制：上层汇合必须零重编码")
    src2 = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "core", "video.py"),
        encoding="utf-8").read()
    check("def _concat_copy" in src2, "存在 _concat_copy（流复制汇合）")
    i = src2.index("def _concat_copy")
    body = src2[i:src2.index("def _xfade_batch")]
    check('"-c", "copy"' in body, "_concat_copy 使用 -c copy")
    # 判据用「是否构造了滤镜图」而不是全文搜 xfade：
    # 函数上方的文档字符串会解释为什么这里**不能**用 xfade，
    # 按行过滤 docstring 不可靠（只有首尾行以 \"\"\" 开头），
    # 而 -filter_complex 才是「有没有重滤镜/重新编码」的决定性证据。
    code_only = body.split('"""')[2] if body.count('"""') >= 4 else body
    check("-filter_complex" not in code_only,
          "_concat_copy 内不构造任何滤镜图（零滤镜纯拼接）")
    check("-vf" not in code_only, "_concat_copy 内无 -vf（画面不重编码）")
    check("_probe_sig" in src2, "有参数一致性探测（不一致时退回重编码）")
    check(video.XFADE_HEAD is True, "批边界转场由 head 片段补齐")
    check("head=heads[bi]" in src2 and "tail_shave=shaves[bi]" in src2,
          "head 与 tail_shave 都在批编码时传入（时长守恒的前提）")

    print("\n通过 %d 项，失败 %d 项" % (OK, NG))
    return 0 if NG == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
