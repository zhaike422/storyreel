# -*- coding: utf-8 -*-
"""文章分镜切割。核心规则：切点必须落在标点符号上。"""
import re


class SplitError(Exception):
    pass


END_PUNCT = "。！？；….!?;"
# 「按句号」模式只认句末停顿：句号/问号/感叹号/省略号。
# 不含分号——分号语气未完，按句号切会把半句话独立成镜。
SENT_END = "。！？…!?"
# 「按句号」的最短成镜字数：累计不足 30 字时，即使撞到句号也不切
# （用户 2026-10-05 明确规则：30 字以内有句号也不切，满 30 才在句末标点处切）。
SENT_MIN_CHARS = 30
MID_PUNCT = "，、,：:~—"
CLOSING = "\"'”’）)】」』》"


def _normalize(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    text = re.sub(r"[ \u3000]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _find_punct(window):
    for i, ch in enumerate(window):
        if ch in END_PUNCT:
            return i
    for i, ch in enumerate(window):
        if ch in MID_PUNCT:
            return i
    return None


def _window_cut(chunk, min_len, max_len):
    units = []
    pos, n = 0, len(chunk)
    while pos < n:
        rest = n - pos
        if rest <= max_len:
            tail = chunk[pos:].strip()
            if tail:
                units.append(tail)
            break
        lo = pos + min_len - 1
        hi = pos + max_len
        # 窗口右界**有意**多含一个字（+1）：这样"标点恰好落在第 max_len+1 位"
        # 的段落仍能找到切点。代价是切出的段长可达 max_len+1（最多超 1 字）。
        # 曾尝试收紧为 chunk[lo:hi] 让段长严格 ≤ max_len，但那会使这类边缘段
        # 找不到标点而抛 SplitError **整篇切分中断**——报错比偶发多 1 字更糟。
        # 取舍：容错优先，宁可偶发超 1 字。
        window = chunk[lo:hi + 1]
        cut = _find_punct(window)
        if cut is None:
            snippet = chunk[pos:min(n, pos + max_len)]
            raise SplitError(
                "以下片段在 %d～%d 字之间没有任何标点，无法在标点处切割：\n\n"
                "「%s…」\n\n"
                "处理办法：① 调大「最多字数」；② 调小「最少字数」；"
                "③ 在原文该处补一个标点，然后重新切割。"
                % (min_len, max_len, snippet[:24]))
        end = lo + cut + 1
        while end < n and chunk[end] in CLOSING:
            end += 1
        piece = chunk[pos:end].strip()
        if piece:
            units.append(piece)
        pos = end
    if len(units) >= 2 and len(units[-1]) < min_len:
        units[-2] = units[-2] + units[-1]
        units.pop()
    return units


def _need_gap(a, b):
    return bool(a) and a[-1].isascii() and b[:1].isascii()


def _sentence_cut(text):
    """「按句号」：每镜不少于 30 字，满 30 字后才在句末标点处切。

    用户规则（2026-10-05）：30 字以内即使有句号也不切；30 字以上，
    按句号/感叹号/问号切。实现=贪心累计：逐句累加，累计达到
    SENT_MIN_CHARS 后，在下一个句末标点处放行成一镜。
    - 「最少/最多」设置框对本模式无效（字数规则固定为 30）；
    - 结尾不足 30 字的余句并入上一镜（保证每镜都 ≥30；全文本身
      不足 30 字时只有一个镜头，属不可避免）；
    - 连续句末标点（……、？！）视为一个终止符，闭合引号跟随句子；
    - 段落结尾也是一个放行点（无句末标点的超长文字不无限吞段）。
    """
    # 第一步：按句末标点 + 换行拆成候选片段
    pieces = []
    for para in re.split(r"\n+", text):
        para = para.strip()
        if not para:
            continue
        start, n = 0, len(para)
        i = 0
        while i < n:
            ch = para[i]
            if ch in SENT_END:
                j = i + 1
                # 连续的句末标点视为一个终止符（……、？！这类连用不拆开）
                while j < n and (para[j] in SENT_END or para[j] in CLOSING):
                    j += 1
                piece = para[start:j].strip()
                if piece:
                    pieces.append(piece)
                start = j
                i = j
            else:
                i += 1
        if start < n:
            tail = para[start:].strip()
            if tail:
                pieces.append(tail)

    # 第二步：贪心累计——不足 30 字不切，满 30 字后在句末标点处放行。
    # 放行只发生在「片段末尾」（片段=句末标点或段落结尾），
    # 切点永远落在句号类标点上，绝不会切在句子中间。
    out = []
    buf = ""
    for p in pieces:
        if buf and len(buf) >= SENT_MIN_CHARS:
            out.append(buf)
            buf = p
        else:
            buf += p
    if buf:
        if out and len(buf) < SENT_MIN_CHARS:
            out[-1] += buf      # 结尾余句不足 30 字 → 并入上一镜
        else:
            out.append(buf)
    return out


def split_article(text, mode="char", min_len=15, max_len=80):
    text = _normalize(text)
    try:
        min_len = max(1, int(min_len))
        max_len = max(min_len, int(max_len))
    except Exception:
        raise SplitError("字数设置无效，请填写正整数")

    if mode == "char":
        return _window_cut(text, min_len, max_len)

    if mode == "sentence":
        return _sentence_cut(text)

    if mode == "paragraph":
        return [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    elif mode == "line":
        return [b.strip() for b in text.split("\n") if b.strip()]
    else:
        raise SplitError("未知切割方式: %s" % mode)
