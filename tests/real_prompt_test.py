# -*- coding: utf-8 -*-
"""真实模型端到端测试：验证提示词详细度 + 画面中文逐字描述。

在一条命令内先启动本地模型、等就绪、再发请求（本工具会回收后台子进程，
模型无法跨命令保活，详见 skill bonis-ternary-local-deploy）。
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ART = (
    "光绪二十六年，江南米价一日三涨。"
    "苏州城外的枫桥镇上，老掌柜周德昌站在自家米铺门前，望着空荡荡的街面叹气。"
    "铺子的黑漆招牌上写着「恒丰米行」，门框上贴着一副对联。"
    "他转身回到柜台后，翻开账册，提笔记下当日的市价。"
)

STYLE = "写实纪录片风格"


def wait_ready(timeout=90):
    import requests
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            r = requests.get("http://127.0.0.1:8080/v1/models", timeout=3,
                             proxies={"http": None, "https": None})
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(2)
    return False


def main():
    proc = None
    if not wait_ready(timeout=1):
        print("启动本地模型…")
        proc = subprocess.Popen(
            ["cmd", "/c", r"C:\AI\bonsai-mtp\最终版.cmd"],
            cwd=r"C:\AI\bonsai-mtp",
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not wait_ready():
            print("FAIL 模型未能就绪")
            return 1
    print("模型已就绪\n")

    from core import llm

    conn = {"base_url": "http://127.0.0.1:8080/v1", "key": "", "model": "qwen3.8"}
    logs = []
    log = lambda m: (logs.append(m), print("  [日志]", m))

    # 分句（与 UI 的按标点切分一致）
    import re
    shots = [s for s in re.split(r"(?<=[。！？!?])", ART) if s.strip()]
    print("解说词 %d 句：%s\n" % (len(shots), shots))

    print("=== 第一步：通读全文 → 全片纲要 ===")
    vision = llm.analyze_article(ART, STYLE, conn, log=log)
    print("\n纲要（%d 字）：\n%s\n" % (len(vision), vision))

    print("=== 第二步：逐镜转提示词 ===")
    results, vision2 = llm.generate_prompts(
        ART, shots, STYLE, conn, vision_text=vision,
        batch=10, log=log, max_workers=1)

    ok = True
    print("\n" + "=" * 60)
    for i, p in enumerate(results):
        n = len(p or "")
        flag = "OK " if n >= 200 else "!! "
        if n < 200:
            ok = False
        print("%s镜头%d（%d字）\n%s\n" % (flag, i + 1, n, p))

    # 关键断言 1：详细度（下限 200 字，理想 300～400）
    lens = [len(p or "") for p in results]
    print("=" * 60)
    print("详细度：长度 %s，平均 %.0f 字" % (lens, sum(lens) / max(1, len(lens))))
    short = [i + 1 for i, n in enumerate(lens) if n < 200]
    if short:
        print("FAIL 以下镜头不足 200 字：%s" % short)
        ok = False
    if sum(lens) / max(1, len(lens)) < 280:
        print("FAIL 平均长度不足 280 字，详细度不够")
        ok = False

    # 关键断言 2：画面中文必须用「」逐字写出（本样本 2/3 句明确带文字载体）
    with_quotes = [i + 1 for i, p in enumerate(results) if "「" in (p or "")]
    print("含「」中文文字的镜头：%s" % with_quotes)
    if not with_quotes:
        print("FAIL 没有任何镜头写出画面中文——用户核心诉求未满足")
        ok = False

    # 关键断言 3：不得把解说词当字幕
    bad = [i + 1 for i, p in enumerate(results)
           if "字幕" in (p or "") or "画面中有「" in (p or "")]
    if bad:
        print("FAIL 镜头 %s 把解说词当字幕写进画面" % bad)
        ok = False

    # 关键断言 4：不得有分析话术
    meta = llm.find_meta_phrases(results)
    if meta:
        print("!! 残留分析话术：%s" % meta)
    else:
        print("无分析话术 ✓")

    # 关键断言 5：不得有动态词
    DYN = ("镜头推进", "拉近", "摇移", "推拉", "镜头移动", "缓缓", "由远及近")
    dyn = {i + 1: [w for w in DYN if w in (p or "")]
           for i, p in enumerate(results)}
    dyn = {k: v for k, v in dyn.items() if v}
    if dyn:
        print("!! 含动态词：%s" % dyn)
        ok = False
    else:
        print("无动态词 ✓")

    # 关键断言 6：不得把纲要的"设定/规范"元话术抄进画面
    leak = llm.find_vision_leaks(results)
    if leak:
        print("FAIL 纲要元话术泄漏：%s" % leak)
        ok = False
    else:
        print("无纲要元话术泄漏 ✓")

    # 关键断言 7：引号必须成对（生图会把落单引号也画出来）
    bad_q = [i + 1 for i, p in enumerate(results)
             if (p or "").count("「") != (p or "").count("」")]
    if bad_q:
        print("FAIL 引号不配对：%s" % bad_q)
        ok = False
    else:
        print("引号全成对 ✓")

    # 关键断言 8：上下文一致性——人物外貌/服饰跨镜复现，时间天气全片一致
    # 说明：模型每轮输出的措辞会变（如"长衫/棉袍"、"阴天/雾"），所以这里只做
    # 「无自相矛盾」的硬判定；跨镜复现只提示、不计失败，避免误报。
    joined = "\n".join(p or "" for p in results)
    print("跨镜一致性抽查（仅提示，不计失败）：")
    for word, label in (("花白", "人物发色"), ("长衫", "人物服饰")):
        cnt = joined.count(word)
        print("  %s「%s」出现 %d 次 %s" % (label, word, cnt, "✓" if cnt >= 2 else "!! 本轮未复现"))
    times = {w for w in ("清晨", "正午", "午后", "黄昏", "深夜") if w in joined}
    weather = {w for w in ("阴天", "晴天", "雨天", "雪", "雾", "微雨") if w in joined}
    print("  全片时间词：%s" % (times or "无"))
    print("  全片天气词：%s" % (weather or "无"))
    # 早/中/晚 混用即为自相矛盾；阴天与晴天不可共存
    _seg = lambda s: ("早" if s & {"清晨"} else "") + ("午" if s & {"正午", "午后"} else "") \
        + ("晚" if s & {"黄昏", "深夜"} else "")
    if len([x for x in _seg(times) if x]) > 1:
        print("FAIL 时间自相矛盾：%s" % times)
        ok = False
    else:
        print("  时间无自相矛盾 ✓")
    if {"阴天", "晴天"} <= weather:
        print("FAIL 天气自相矛盾：%s" % weather)
        ok = False
    else:
        print("  天气无自相矛盾 ✓")

    # 关键断言 9：中文引号内的字不能为空（空「」说明配对器吃掉了内容）
    empties = [i + 1 for i, p in enumerate(results) if "「」" in (p or "")]
    if empties:
        print("FAIL 出现空引号「」：%s" % empties)
        ok = False
    else:
        print("无空引号「」 ✓")

    # 关键断言 10：不得在画面描述里重复交代画面身份/风格（风格已由统一前缀负责）
    # 判定：开头出现「这是一张××风格的画面/照片」或句中「本图表现」类话术即为画蛇添足
    anchored = llm.find_anchor_phrases(results)
    if anchored:
        print("FAIL 以下镜头开头仍在交代画面身份/风格（与统一前缀重复）：%s" % anchored)
        ok = False
    else:
        print("无冗余的身份交代句 ✓")
    # 并且每条都应直接从主体写起
    STARTS = ("这是一张", "这是一幅", "这是", "本图")
    bad_start = [i + 1 for i, p in enumerate(results)
                 if (p or "").lstrip().startswith(STARTS)]
    if bad_start:
        print("FAIL 以下镜头首句不是从主体写起：%s" % bad_start)
        ok = False
    else:
        print("每条均直接从主体写起 ✓")

    # 关键断言 11：官方要求正向描述——不得出现「无文字 / 不要xxx」这类否定写法
    NEG = ("无文字", "无水印", "无LOGO", "无logo", "不要", "没有文字")
    neg = {i + 1: [w for w in NEG if w in (p or "")]
           for i, p in enumerate(results)}
    neg = {k: v for k, v in neg.items() if v}
    if neg:
        print("FAIL 出现否定写法（官方要求正向描述）：%s" % neg)
        ok = False
    else:
        print("无否定写法 ✓")

    # 关键断言 12：结尾不得再重复整体风格/色调/质感（统一风格前缀已负责）
    tails = llm.find_style_tails(results)
    if tails:
        print("FAIL 以下镜头结尾仍在重复整体风格/色调（与统一前缀重复）：%s" % tails)
        ok = False
    else:
        print("无冗余的结尾风格收束句 ✓")

    # 关键断言 13：点名了带中文的载体却没写出其上的中文原文（生图会把字画错）
    missing = llm.find_text_carrier_missing(results)
    if missing:
        print("FAIL 以下镜头出现带中文的载体却未写出中文原文：%s" % missing)
        ok = False
    else:
        print("所有文字载体均写出了中文原文 ✓")
    # 中文内容质量抽查：引号内应是可读中文（非空、非拼音/英文）
    import re as _re
    quoted = _re.findall(r"「([^」]*)」", "\n".join(p or "" for p in results))
    bogus = [q for q in quoted if not q.strip() or not _re.search(r"[\u4e00-\u9fff]", q)]
    print("画面中文共 %d 处：%s" % (len(quoted), quoted[:8]))
    if bogus:
        print("FAIL 存在空引号或非中文引号内容：%s" % bogus)
        ok = False
    else:
        print("引号内均为可读中文 ✓")

    if proc:
        proc.terminate()
    print("\n" + ("全部通过" if ok else "存在未达标项"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
