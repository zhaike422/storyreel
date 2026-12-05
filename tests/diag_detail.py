# -*- coding: utf-8 -*-
"""诊断：为什么"提示词又不够详细了"。

疑点：上一轮为修"整批失败"把本地批量 10→6，但纲要质量/详细度没重新校验。
本次用用户真实配的风格前缀 + 较长文章，分别测：
  A 批 6（当前实现）
  B 批 10（对比）
并打印纲要长度与每条字数，判断详细度损失来自哪一环。
"""
import os
import re
import subprocess
import sys
import time
import json

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import llm  # noqa: E402

# 用户真实风格前缀（截取）
CFG = os.path.expandvars(r"%APPDATA%\纪录片自动生成器\config.json")
STYLE = json.load(open(CFG, encoding="utf-8")).get("style", "")

ART = (
    "光绪二十六年，江南米价一日三涨。苏州城外的枫桥镇上，老掌柜周德昌站在自家米铺门前，望着空荡荡的街面叹气。"
    "铺子的黑漆招牌上写着「恒丰米行」，门框上贴着一副对联。他转身回到柜台后，翻开账册，提笔记下当日的市价。"
    "柜上的算盘珠子被磨得发亮，那是他爹传下来的物件。窗外传来一阵急促的脚步声，几个婆子提着布袋挤进铺子。"
    "她们围着柜台七嘴八舌，有人攥着仅剩的几枚铜钱，有人干脆拿出陪嫁的银镯子要换米。"
    "周德昌摇头，指了指墙上挂的木牌，那上面用朱漆写着「今日米尽」。婆子们不肯走，有人蹲在门槛上抹眼泪。"
    "他想起了三十年前，也是这样的年景，他爹也是这样摇头。那天夜里，他独自把最后一斗米分给了街坊。"
    "二更天，铺子里只剩一盏油灯。他坐在账桌前，把当票一张张理整齐，压在镇纸下面。"
    "天亮时，他背起包袱，锁上铺门，把钥匙交给了隔壁的王铁匠，只说了句「替我看着」。"
)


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


def main():
    proc = None
    if not wait_ready(timeout=1):
        print("启动本地模型…")
        proc = subprocess.Popen(
            ["cmd", "/c", r"C:\AI\bonsai-mtp\最终版.cmd"],
            cwd=r"C:\AI\bonsai-mtp",
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not wait_ready():
            print("模型未就绪")
            return 1
    print("模型已就绪")

    shots = [s for s in re.split(r"(?<=[。！？!?])", ART) if s.strip()]
    print("解说词 %d 句，风格前缀 %d 字\n" % (len(shots), len(STYLE)))

    conn = {"base_url": "http://127.0.0.1:8080/v1", "key": "", "model": "local"}

    print("=" * 72)
    print("生成纲要…")
    t0 = time.time()
    vision = llm.analyze_article(ART, STYLE, conn, log=lambda m: print("  ", m))
    print("纲要 %d 字，耗时 %.0f 秒" % (len(vision), time.time() - t0))
    print("-" * 72)
    print(vision)
    print("=" * 72)

    for label, batch in (("A 批6（当前）", 6), ("B 批10（对比）", 10)):
        print("\n" + "=" * 72)
        print("变体", label, "｜ 镜头数", len(shots))
        logs = []
        t0 = time.time()
        res, _ = llm.generate_prompts(
            ART, shots, STYLE, conn, vision_text=vision, batch=batch,
            log=lambda m: (logs.append(m), print("  ", m)), max_workers=1)
        dt = time.time() - t0
        got = [i for i, p in enumerate(res) if p]
        lens = [len(p or "") for p in res]
        retry = [m for m in logs if "整批重试" in m or "未返回" in m]
        print("-" * 72)
        print("命中 %d/%d ｜ 字数 %s" % (len(got), len(shots), lens))
        print("均值 %.0f ｜ 最短 %d ｜ 最长 %d ｜ 耗时 %.0f 秒"
              % (sum(lens) / max(1, len(lens)), min(lens), max(lens), dt))
        print("重试/缺号日志 %d 条：%s" % (len(retry), retry[:6]))
        print("-" * 72)
        for i, p in enumerate(res[:4]):
            print("镜头%d（%d字）: %s\n" % (i + 1, len(p or ""), p))

    if proc:
        proc.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
