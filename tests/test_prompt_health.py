# -*- coding: utf-8 -*-
"""体检检测器验证：find_modern_leaks / find_person_only。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from core.llm import find_modern_leaks, find_person_only

OK, FAIL = [], []


def chk(name, cond, extra=""):
    (OK if cond else FAIL).append(name)
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  " + str(extra)) if extra else ""))


print("=== find_modern_leaks：现代元素检出（禁令表述要豁免）===")
M = [
    ("一位男子留着现代短发站在街头", True, "短发"),
    ("严禁出现现代短发、寸头与染发等元素", False, "禁令（不应报）"),
    ("他穿着西装皮鞋走在青石板路上", True, "西装"),
    ("一名士兵头戴网巾，身穿棉甲，脚穿布鞋", False, "正常明代装束"),
    ("屋内陈设电线杆与路灯", True, "电线杆"),
    ("不得出现手表钟表等现代计时器", False, "禁令（不应报）"),
    ("画面中男子穿交领右衽长衫、束发戴网巾", False, "正常"),
]
for text, want, desc in M:
    r = find_modern_leaks([text])
    chk("现代词「%s」" % desc, bool(r) == want, r or "无")

print("\n=== find_person_only：以人物起笔、缺场景交代 ===")
P = [
    # 这两条都是"先写人再写位置"＝典型人物照写法（正是用户抱怨的那种），应命中
    ("一位三十岁守城老兵站在城头哨所外，面容黢黑粗糙", True, "人物起笔(城头在人物之后)"),
    ("宣礼门外，一位三十岁的守城老兵站在城头", False, "开头有场所"),
    ("正阳门外一间粮铺门前，石阶堆着麻袋", False, "场景起笔"),
    ("一名女子坐在门槛上低头缝补衣物", True, "人物起笔（门槛只是物件）"),
    ("城南民居院墙外的清晨全景，一位老妇人蹲坐", False, "含民居"),
    ("崇祯十七年春天，宣礼门外那条土色宽街被难民流占据", False, "场景起笔"),
    ("田野全景，枯黄麦茬覆薄霜雪，三五个百姓沿田边小路行走", False, "含田野"),
    ("一名四十岁粮铺掌柜站在柜台后，面黄肌瘦", True, "人物起笔(柜台在人物之后)"),
    ("一个瘦削的孩童蹲在墙角啃干饼", True, "人物起笔"),
]
for text, want, desc in P:
    r = find_person_only([text])
    chk("场景化「%s」" % desc, bool(r) == want, "命中" if r else "不命中")

print("\n" + "=" * 46)
print("通过 %d 项，失败 %d 项" % (len(OK), len(FAIL)))
if FAIL:
    print("失败项：")
    for f in FAIL:
        print("  -", f)
sys.exit(1 if FAIL else 0)
