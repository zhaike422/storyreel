# -*- coding: utf-8 -*-
"""真实模型端到端验证：确认新提示词体系产出「场景优先 + 时代考据」的画面描述。

针对用户反馈的两个问题：
  问题一：人物不符时代与国籍（清初/明末中国人，束发、明代衣冠）
  问题二：每条提示词都画「一个人」，而用户要的是「跟文案对得上的场景」

用真实本地模型（llama.cpp @ 127.0.0.1:8080）跑用户原文的前几镜，逐条体检：
  - 首句是否从场景写起（不得以人物外貌开头）
  - 是否出现明代/清初的中国人发式与服饰形制词
  - 是否出现现代发型/现代服装/现代器物
  - 是否只有"一个人"而缺少场景交代
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from core import llm

OK, FAIL = [], []


def chk(name, cond, extra=""):
    (OK if cond else FAIL).append(name)
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  " + str(extra)) if extra else ""))


# 用户原文开头（1644 年大明北京，睡前历史故事）
ART = (
    "晚上好,朋友们,今晚我们要穿越回公元1644年的北京。这一年,在中国历史上有一个再普通不过的名字,"
    "名崇祯17年。可如果你真的生活在这一年的北京,你大概不会觉得它普通。因为此时的大明王朝"
    "已经走到了最后几个月。过去十几年,北方的日子一直不好过。寒冷、寒灾、欠收和饥荒反复出现。"
    "陕西等地爆发的民变越滚越大。李自成的军队早已不是一群四处逃窜的流民,而是一支能够攻城略地"
    "直接威胁北京的力量。与此同时,从1640年前后开始,严重的疫病又在北方和东部许多地方蔓延。"
    "饥荒、疾病和战争叠在一起。已经把很多地方原本还能勉强维持的生活压得喘不过气来。"
    "到了1644年春天,摆在北京普通人面前的问题,早已不是什么天下大事。"
    "你更关心的是,粮价还会不会涨?家里的米还能吃几天,生病的人为什么又病倒了?城门会不会突然关闭,"
    "还有外面的军队到底什么时候打过来?而北京城里的消息,一天比一天坏。山西那边守不住了,"
    "真定那边也出了事。从北方和西边逃进京城的人越来越多,带回来的消息一个比一个吓人。"
    "有人说李自成已经快到了。有人说,朝廷的大军马上就能把他们挡住。"
    "有人偷偷收拾细软,托关系想办法出城。也有人连逃都不知道该往哪里逃。"
)

SHOTS = [
    "晚上好,朋友们,今晚我们要穿越回公元1644年的北京。",
    "这一年,在中国历史上有一个再普通不过的名字,名崇祯17年。",
    "过去十几年,北方的日子一直不好过。寒冷、寒灾、欠收和饥荒反复出现。",
    "陕西等地爆发的民变越滚越大。李自成的军队已经能够攻城略地,直接威胁北京。",
    "到了1644年春天,摆在北京普通人面前的问题,早已不是什么天下大事。",
    "你更关心的是,粮价还会不会涨?家里的米还能吃几天?",
    "而北京城里的消息,一天比一天坏。山西那边守不住了,真定那边也出了事。",
    "从北方和西边逃进京城的人越来越多,带回来的消息一个比一个吓人。",
]

STYLE = ("新国风写实历史叙事插画，数字厚涂技法，融合中国古代风俗画与现代写实动画表现力，"
         "暖金色柔和侧逆光，弥散复古光影，胶片颗粒质感，笔触细腻肌理丰富，电影级横屏构图，"
         "历史真实感浓厚，市井烟火气强烈，人物造型写实生动、表情富有张力，服饰器物符合时代形制")

# 现代违禁词交给产品代码里的检测器统一判定（避免测试与产品两套逻辑漂移）；
# 这里只保留"正向考据词"和"场景词"这两份纯校验用的词表。
# 时代考据正向词
ERA_POS = ["网巾", "发髻", "束发", "头巾", "平定巾", "交领", "右衽", "长衫", "直裰",
           "道袍", "比甲", "罩甲", "布鞋", "草鞋", "粗棉", "粗麻", "棉袄", "明末",
           "崇祯", "明代"]
# 场景交代词
SCENE_WORDS = ["街", "巷", "城", "门", "院", "屋", "铺", "市", "墙", "田间", "路",
               "巷口", "城门", "屋顶", "檐", "院落", "胡同", "墙根", "廊", "桥", "集市"]

# 从产品代码复用检测器（单一事实来源，测试不再自己维护一份）
from core.llm import find_modern_leaks, find_person_only  # noqa: E402


def _modern_real_hits(text):
    """返回文本里真正违禁的现代词（复用产品检测器，自动豁免"严禁…"禁令表述）。"""
    return list(find_modern_leaks([text]).values())


def main():
    base = "http://127.0.0.1:8080/v1"
    conn = {"base_url": base, "key": "", "model": "local"}
    import requests
    served = False
    try:
        r = requests.get(base.rstrip("/") + "/models", timeout=8,
                         proxies={"http": None, "https": None})
        # 模型刚加载完时 /models 可能返回 200，但 /chat/completions 仍在 503 "Loading model"。
        # 真正就绪的判据是能完成一次最小推理。
        if r.status_code == 200:
            p = requests.post(base.rstrip("/") + "/chat/completions",
                              json={"model": "local", "max_tokens": 1,
                                    "messages": [{"role": "user", "content": "hi"}]},
                              timeout=120, proxies={"http": None, "https": None})
            served = (p.status_code == 200)
            if not served:
                print("   推理接口暂不可用：%s %s" % (p.status_code, p.text[:120]))
    except Exception as e:
        print("   探测失败:", e)
    chk("本地模型服务在线且可推理", served)
    if not served:
        return 1

    print("\n[1] 通读全文 → 生成纲要（检查是否含场景优先与时代考据）")
    vision = llm.analyze_article(ART, STYLE, conn)
    print("  纲要(%d字)：%s" % (len(vision), vision[:300]))
    chk("纲要有足够长度", len(vision) >= 200, "%d 字" % len(vision))
    chk("纲要锁定明代/明末", any(w in vision for w in ("明", "崇祯", "1644")), "")
    chk("纲要锁定地域北京", "北京" in vision or "北方" in vision, "")
    chk("纲要提到中国人面孔/发式", any(w in vision for w in ("发", "髻", "巾", "辫")), "")
    chk("纲要提到服饰形制", any(w in vision for w in ("交领", "右衽", "长衫", "直裰",
                                                "比甲", "罩甲", "袄", "袍")), "")
    # 注意：纲要里出现"严禁出现任何现代元素/现代发型"这类禁令是**好事**，
    # 不能按"含现代字眼"判失败——只在它真的把现代物件写进画面描述时才算错。
    _modern_real = _modern_real_hits(vision)
    chk("纲要未把现代物写进画面", not _modern_real, _modern_real or "")

    print("\n[2] 逐镜转提示词（检查场景优先 + 考据）")
    prompts, _ = llm.generate_prompts(ART, SHOTS, STYLE, conn, vision_text=vision,
                                      log=lambda m: print("   ", m))
    # 场景化判定复用产品体检器（用户实际会看到的那套结论），测试不再自己重写
    person_only = find_person_only(prompts)          # {序号(1基): 开头片段}
    modern_leak = find_modern_leaks(prompts)         # {序号(1基): 命中现代词}
    era_hit, modern_hit = 0, len(modern_leak)
    for i, p in enumerate(prompts):
        if not p:
            chk("镜头%d 有产出" % (i + 1), False)
            continue
        has_era = any(w in p for w in ERA_POS)
        starts_scene = (i + 1) not in person_only
        print("\n  ── 镜头%d（%d字）──" % (i + 1, len(p)))
        print("  " + p[:400] + ("…" if len(p) > 400 else ""))
        print("  场景化起笔=%s 考据词=%s 现代词=%s"
              % (starts_scene, has_era, modern_leak.get(i + 1, "无")))
        if has_era:
            era_hit += 1

    n = len([p for p in prompts if p])
    chk("全部镜头有产出", n == len(SHOTS), "%d/%d" % (n, len(SHOTS)))
    chk("多数镜头以场景起笔（产品体检器判定）",
        (n - len(person_only)) >= max(1, int(n * 0.6)),
        "场景起笔 %d/%d，人物起笔 %d 条" % (n - len(person_only), n, len(person_only)))
    chk("多数镜头含时代考据词", era_hit >= max(1, int(n * 0.6)), "%d/%d" % (era_hit, n))
    chk("无现代违禁词出现", modern_hit == 0, "命中 %d 镜 %s" % (modern_hit, modern_leak or ""))

    print("\n" + "=" * 46)
    print("通过 %d 项，失败 %d 项" % (len(OK), len(FAIL)))
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
