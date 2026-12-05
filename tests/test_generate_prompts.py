# -*- coding: utf-8 -*-
"""generate_prompts 并发/增量逻辑的离线测试（mock chat，不联网）。"""
import os, re, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import llm

CALLS = {"chat": 0, "analyze": 0, "sleep": 0.12}


def _fake_chat(base_url, key, model, messages, **kw):
    user = messages[-1]["content"]
    if "【整篇解说词】" in user:
        CALLS["analyze"] += 1
        time.sleep(CALLS["sleep"])
        return "全片纲要文本。"
    CALLS["chat"] += 1
    time.sleep(CALLS["sleep"])
    part = user.split("【本批解说词")[-1]
    nums = re.findall(r"^(\d+)\|", part, re.M)
    return "\n".join("%s|画面%s" % (n, n) for n in nums)


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (("  " + detail) if detail else ""))
    return ok


def run():
    llm.chat = _fake_chat
    conn = {"base_url": "https://api.deepseek.com", "key": "k", "model": "m"}
    texts = ["第%d镜的解说词内容。" % (i + 1) for i in range(30)]
    ok = True

    # 1) 并发：全部填满且位置正确
    CALLS.update(chat=0, analyze=0)
    r, v = llm.generate_prompts("文章", texts, "", conn,
                                batch=10, max_workers=4, log=lambda m: None)
    ok &= check("并发30镜全部生成", all(x == "画面%d" % (i + 1) for i, x in enumerate(r)),
                "缺失%d条" % sum(1 for x in r if not x))
    ok &= check("通读全文仅1次", CALLS["analyze"] == 1, str(CALLS["analyze"]))

    # 2) 增量 pending：只生成指定镜
    CALLS.update(chat=0, analyze=0)
    texts8 = texts[:8]
    r2, _ = llm.generate_prompts("文章", texts8, "", conn, vision_text="已有基调",
                                 batch=10, max_workers=1, pending=[2, 5],
                                 log=lambda m: None)
    ok &= check("增量：指定镜已生成",
                r2[2] == "画面3" and r2[5] == "画面6")
    ok &= check("增量：其余镜为空", all(not r2[i] for i in range(8) if i not in (2, 5)))

    # 3) 行式输出解析：序号|内容 与 JSON 均可解析
    p = llm._parse_prompts("1|甲在雨中撑伞\n2|乙推门而入")
    ok &= check("行式解析", p == {1: "甲在雨中撑伞", 2: "乙推门而入"}, str(p))
    import json as _j
    p2 = llm._parse_prompts(_j.dumps(
        [{"index": 3, "prompt": "旧格式JSON"}], ensure_ascii=False))
    ok &= check("JSON兼容解析", p2 == {3: "旧格式JSON"}, str(p2))

    # 4) 基调缓存：传入 vision_text 时不触发 analyze
    ok &= check("传入基调则不再通读", CALLS["analyze"] == 0, str(CALLS["analyze"]))

    # 5) 提速实测：16镜4批，串行 vs 并发4
    texts16 = texts[:16]
    CALLS["sleep"] = 0.15
    t1 = time.time()
    llm.generate_prompts("文章", texts16, "", conn, vision_text="基调",
                         batch=4, max_workers=1, log=lambda m: None)
    t_serial = time.time() - t1
    t2 = time.time()
    llm.generate_prompts("文章", texts16, "", conn, vision_text="基调",
                         batch=4, max_workers=4, log=lambda m: None)
    t_par = time.time() - t2
    ok &= check("并发实际提速 %.1f 倍" % (t_serial / t_par), t_par < t_serial * 0.55,
                "串行 %.2fs → 并发 %.2fs" % (t_serial, t_par))

    print("\n" + ("ALL PASS" if ok else "HAS FAILURES"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(run())
