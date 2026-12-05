# -*- coding: utf-8 -*-
"""「按句号」切分模式测试：累计满 30 字才在句末标点处切，每镜 ≥30 字。"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.text_splitter import split_article, SENT_MIN_CHARS

ok = fail = 0

def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS", name)
    else:
        fail += 1
        print("FAIL", name, detail)

NL = chr(10) * 2

# A 短句累计：10+8=18 仍 <30，加上下一句才放行
t1 = "木匠是古老的行业。他每天清晨起床！锯木头声响个不停。这是一门手艺？没错。"
r1 = split_article(t1, mode="sentence", min_len=15, max_len=80)
print("   A:", r1)
check("A1 每镜≥30（末镜并入除外）", all(len(u) >= SENT_MIN_CHARS for u in r1[:-1]), str(r1))
check("A2 切点只在句末标点", all(u[-1] in "。！？…”’\"')" for u in r1), str(r1))

# B 两句都超 30 字 → 各自成镜；长句+短句 → 短句并入
t2 = "这是一句特别长的话里面有很多内容一直说到了三十个字以上才终于说完。第二句话也同样很长并且稳稳超过了三十个字的门槛而且内容依然完整流畅。"
r2 = split_article(t2, mode="sentence", min_len=15, max_len=80)
print("   B:", [len(u) for u in r2])
check("B1 两句都≥30各自成镜", len(r2) == 2 and all(len(u) >= SENT_MIN_CHARS for u in r2), str(r2))
t2b = "这是一句特别长的话里面有很多内容一直说到了三十个字以上才终于说完。短的。"
r2b = split_article(t2b, mode="sentence", min_len=15, max_len=80)
print("   B2:", [len(u) for u in r2b])
check("B2 结尾短句并入上一镜", len(r2b) == 1 and len(r2b[0]) >= SENT_MIN_CHARS, str(r2b))

# C 省略号/问号连用不拆
t3 = "他愣住了……半天没说话。这事就这么定了？！大家都点头同意了这个安排再也没有异议。"
r3 = split_article(t3, mode="sentence", min_len=15, max_len=80)
print("   C:", r3)
check("C1 ……不拆成两镜", not any(u in ("……", "…") for u in r3), str(r3))

# D 闭合引号跟随句子；全文不足 30 字只有一镜
t4 = "“你好。”他说话了。“好。”"
r4 = split_article(t4, mode="sentence", min_len=1, max_len=80)
print("   D:", r4)
check("D1 全文不足30字只有一镜", len(r4) == 1, str(r4))

# E 无句末标点的段落，段落结尾也是放行点（不被无限吞段）
t5 = "这一段没有任何句末标点但已经远远超过三十个字了所以到段落结尾应当放行" + NL + "下一段又有内容而且句子也不短同样超过了三十个字到段落结尾放行没有问题"
r5 = split_article(t5, mode="sentence", min_len=10, max_len=20)
print("   E:", [len(u) for u in r5])
check("E1 段落结尾可放行", len(r5) == 2 and all(len(u) >= SENT_MIN_CHARS for u in r5), str(r5))

# F 旧模式不回归
r6 = split_article("段落一内容。" + NL + "段落二内容。", mode="paragraph", min_len=1, max_len=80)
check("F1 paragraph 不回归", len(r6) == 2, str(r6))
r7 = split_article("行一内容。行二内容。" + NL + "行三内容。", mode="line", min_len=1, max_len=80)
check("F2 line 不回归", len(r7) == 2, str(r7))
r8 = split_article("这是一段很长的文字没有标点" * 3, mode="char", min_len=15, max_len=40)
check("F3 char 不回归", all(len(u) <= 41 for u in r8), str(r8))

# G 未知模式仍报错
try:
    split_article("abc", mode="bogus")
    check("G1 未知模式报错", False)
except Exception:
    check("G1 未知模式报错", True)

print("%d pass / %d fail" % (ok, fail))
sys.exit(1 if fail else 0)
