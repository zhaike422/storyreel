# -*- coding: utf-8 -*-
"""诊断：批量 10 镜时模型到底返回了什么导致 8/10 解析失败。

复刻 _run_batch 的真实请求（同一套 PROMPT_SYS + 纲要 + 序号输入），
直接打 HTTP 拿原始输出、finish_reason、usage，对比两种采样参数：
  A 默认（服务端 repeat_penalty 1.15 / presence 0.5）
  B 请求级关掉 presence/frequency penalty
"""
import json
import os
import subprocess
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import llm  # noqa: E402

ART = (
    "康熙年间，黄河决堤，豫东受灾，流民沿官道南下。"
    "归德府城外的官道上，尘土飞扬，逃难的人群拖家带口缓缓移动。"
    "道旁老槐树下，一名布衣少年背着包袱，回头望了一眼被水淹没的村庄。"
    "他叫陈九安，年方十六，父母皆殁于水患，只留下一枚铜锁作念想。"
    "少年摸了摸怀里的铜锁，锁身上刻着「长命百岁」四个字。"
    "晌午时分，他走到镇口一家粥棚前，掌棚的老者正给流民施粥。"
    "粥棚的木牌上写着「施粥三日」",
    "他排在队伍末尾，接过一碗稀粥，蹲在墙根慢慢喝完。"
    "老者见他面色尚可，便问是否愿意留下帮工，管一日两餐。"
    "陈九安点头应下，当夜便睡在粥棚旁的草料堆里。"
    "次日清晨，他挑水劈柴，手脚麻利，老者看在眼里，暗自点头。"
)
ART = "".join(ART)  # 上面故意断行拼接

STYLE = "写实纪录片风格"


def wait_ready(timeout=120):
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


def call(body, timeout=420):
    t0 = time.time()
    r = requests.post("http://127.0.0.1:8080/v1/chat/completions",
                      json=body, timeout=timeout,
                      proxies={"http": None, "https": None})
    dt = time.time() - t0
    if r.status_code != 200:
        return {"error": r.text[:300], "dt": dt}
    d = r.json()
    ch = d["choices"][0]
    return {"dt": round(dt, 1),
            "finish": ch.get("finish_reason"),
            "usage": d.get("usage"),
            "content": (ch["message"].get("content") or "")}


def main():
    proc = None
    if not wait_ready(timeout=1):
        print("启动本地模型…")
        proc = subprocess.Popen(
            ["cmd", "/c", r"C:\AI\bonsai-mtp\最终版.cmd"],
            cwd=r"C:\AI\bonsai-mtp",
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not wait_ready():
            print("模型未能就绪")
            return 1
    print("模型已就绪\n")

    import re
    shots = [s for s in re.split(r"(?<=[。！？!?])", ART) if s.strip()]
    shots = shots[:10]
    print("解说词 %d 句" % len(shots))
    for i, s in enumerate(shots):
        print("  %d|%s" % (i + 1, s))

    conn = {"base_url": "http://127.0.0.1:8080/v1", "key": "", "model": "qwen3.8"}
    print("\n生成全片纲要…")
    vision = llm.analyze_article(ART, STYLE, conn, log=lambda m: None)
    print("纲要（%d 字）：%s…\n" % (len(vision), vision[:80]))

    # 与 _run_batch 完全一致的输入
    numbered = "\n".join("%d|%s" % (i + 1, shots[i]) for i in range(len(shots)))
    prev_ctx = []
    user = llm._user_text(numbered, prev_ctx)
    sys_p = llm._sys_prompt(vision)

    variants = [
        ("A·默认(服务端penalty)", {}),
        ("B·关penalty", {"presence_penalty": 0.0, "frequency_penalty": 0.0}),
    ]
    for name, extra in variants:
        body = {"model": "qwen3.8", "temperature": 0.7, "max_tokens": 8192,
                "messages": [{"role": "system", "content": sys_p},
                             {"role": "user", "content": user}]}
        body.update(extra)
        body["chat_template_kwargs"] = {"enable_thinking": False}
        print("=" * 70)
        print("变体", name)
        res = call(body)
        if "error" in res:
            print("  HTTP错误:", res["error"])
            continue
        content = res["content"]
        parsed = llm._parse_prompts(content)
        got = sorted(parsed.keys())
        print("  耗时 %ss  finish=%s  usage=%s" % (res["dt"], res["finish"], res["usage"]))
        print("  解析命中 %d/%d：%s" % (len([k for k in got if 1 <= k <= 10]),
                                       10, got))
        print("  ---- 原始输出（前1800字）----")
        print(content[:1800])
        print("  ---- 原始输出（末400字）----")
        print(content[-400:] if len(content) > 1800 else "")
        print()

    if proc:
        proc.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
