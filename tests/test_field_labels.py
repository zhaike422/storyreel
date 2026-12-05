# -*- coding: utf-8 -*-
"""字段标签（**画面主体**： 等）自动剥除测试——2026-10-05 长安胡饼项目实测形态。"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.llm import strip_field_labels, clean_prompt

ok = fail = 0

def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS", name)
    else:
        fail += 1
        print("FAIL", name, detail)

# A 截图实拍形态：加粗标签
p1 = ("**画面主体**：朱雀大街石板路面横陈着一道长长的车辙与马蹄印迹延伸向远方，"
      "两侧绵绵青灰的坊墙向远处铺展。")
r1 = strip_field_labels(p1)
check("A1 剥掉**画面主体**标签", r1.startswith("朱雀大街"), r1[:30])
check("A2 无星号残留", "**" not in r1, r1)

# B 空字段「**文字载体**：无」整段删除
p2 = "炉膛里的炭火烧得正旺，面团贴在炉壁上微微鼓起。**文字载体**：无"
r2 = strip_field_labels(p2)
check("B1 空字段连标签带「无」一起删", "文字载体" not in r2 and "无" not in r2, r2)
check("B2 正文保留", r2.startswith("炉膛里"), r2[:20])

# C 序号标签「①场景主体：」
p3 = "①场景主体：清晨的胡饼铺子前烟火气正浓。②场景中的人物与物：摊主正把饼胚贴进炉壁。"
r3 = strip_field_labels(p3)
check("C1 序号+标签剥掉", r3.startswith("清晨的胡饼铺子") and "①" not in r3
      and "场景主体" not in r3 and "摊主" in r3, r3[:30])

# D 多标签连续
p4 = "**光线**：阴天的漫射光笼着全城。**材质与纹理**：石板路面湿润。**构图或视角**：中景。"
r4 = strip_field_labels(p4)
check("D1 连续标签全部剥掉", "**" not in r4 and "：" not in r4
      and "阴天的漫射光" in r4 and "中景" in r4, r4)

# E 无标签的散文提示词原样保留（不被误伤）
p5 = ("清晨的胡饼铺子前烟火气正浓，炉膛里炭火烧得正旺，"
      "摊主把饼胚「啪」地一声贴进炉壁，火光映在他溅了面粉的手背上。")
r5 = strip_field_labels(p5)
check("E1 无标签散文原样保留", r5 == p5, r5[:30])

# F 「文字载体：无」不带星号也删
p6 = "街市上人来人往叫卖声不断。文字载体：无。"
r6 = strip_field_labels(p6)
check("F1 裸标签空字段也删", "文字载体" not in r6 and "无" not in r6.replace("人无", ""), r6)

# G 绝不清成空串
p7 = "**画面主体**："
r7 = strip_field_labels(p7)
check("G1 标签后无内容时保留原文", len(r7) > 0, repr(r7))

# H 走完整 clean_prompt 链路
p8 = "**画面主体**：胡饼铺子的炉火正旺，面团贴上炉壁。**文字载体**：无"
r8 = clean_prompt(p8)
check("H1 完整清洗链生效", r8.startswith("胡饼铺子") and "**" not in r8
      and "文字载体" not in r8, r8[:30])

print("%d pass / %d fail" % (ok, fail))
sys.exit(1 if fail else 0)
