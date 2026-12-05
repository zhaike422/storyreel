# -*- coding: utf-8 -*-
"""CSV 读取（UTF-8 / GBK 自适应），自动跳过表头行。"""
import csv as csv_mod


# 表头关键词：第一行若匹配这些词则视为表头，自动跳过
_HEADER_KEYWORDS = (
    "旁白", "配音", "文本", "提示词", "画面", "台词", "解说",
    "text", "prompt", "audio", "voice", "narration", "scene",
)


def _is_header_cell(cell):
    """单个单元格是否像"表头词"。

    判定必须尽量窄：早期写法是"整行拼接后只要命中任意关键词即算表头"，
    会把正文首行「他转身看向远处的画面」里的"画面"也当成表头 → **整行镜头被静默丢弃**。
    这里改为：单元格本身（去掉尾部的 * ： 等标记与少量后缀）要正好是关键词。
    """
    c = (cell or "").strip().lower().rstrip("*：: ")
    if not c:
        return True                    # 空格不算反证
    if c in _HEADER_KEYWORDS:
        return True
    # 允许「旁白内容」「画面描述」「提示词（选填）」这类带短后缀的写法
    return any(c.startswith(kw) and len(c) <= len(kw) + 4
               for kw in _HEADER_KEYWORDS)


def _is_header_row(row):
    """整行所有非空单元格都像表头词，才算表头（只要有一个是真内容就放行）。"""
    cells = [(c or "").strip() for c in (row or [])]
    cells = [c for c in cells if c]
    if not cells:
        return False
    return all(_is_header_cell(c) for c in cells)


def read_csv_rows(path):
    rows = _read_rows(path)
    # 剔除表头行（模块承诺"自动跳过表头"，但此前从未调用过判定函数）
    if rows and _is_header_row(rows[0]):
        rows = rows[1:]
    return rows


def _read_rows(path):
    last = None
    for enc in ("utf-8-sig", "gb18030", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc, newline="") as f:
                rows = [r for r in csv_mod.reader(f)
                        if r and any(c.strip() for c in r)]
        except UnicodeDecodeError:
            continue
        last = rows
        sample = "".join((r[1] if len(r) > 1 else r[0]) for r in rows[:8])
        has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in sample)
        if enc == "utf-8-sig":
            break
        if enc in ("gb18030", "utf-8") and has_cjk:
            break
    else:
        if last:
            rows = last
        else:
            raise RuntimeError("CSV 读取失败")

    return rows

