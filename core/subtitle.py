# -*- coding: utf-8 -*-
"""
字幕辅助：简 / 繁转换与字体选择。

- 简体：微软雅黑 Microsoft YaHei（系统 msyh.ttc）
- 繁体：微軟正黑體 Microsoft JhengHei（系统 msjh.ttc）
简繁转换用 OpenCC（s2t）；若环境缺少 OpenCC 则原样返回，不影响出片。
"""
import os

# 简体 / 繁体 -> libass 字体名（Windows 系统自带）
FONT_NAME = {
    "simplified": "Microsoft YaHei",
    "traditional": "Microsoft JhengHei",
}

SCRIPT_LABELS = [("简体中文", "simplified"), ("繁体中文", "traditional")]

_converter = None
_converter_failed = False


def _get_converter():
    global _converter, _converter_failed
    if _converter is None and not _converter_failed:
        try:
            from opencc import OpenCC
            _converter = OpenCC("s2t")
        except Exception:
            _converter_failed = True
    return _converter


def to_script(text, script):
    """按目标字库转换字幕文本；繁体走 s2t，英文及其它字符原样保留。"""
    if script == "traditional":
        c = _get_converter()
        if c is not None:
            try:
                return c.convert(text)
            except Exception:
                return text
    return text


def font_name(script):
    return FONT_NAME.get(script, "Microsoft YaHei")


def font_file(script):
    """返回该字库对应的系统字体文件路径（不存在则 None）。"""
    windir = os.environ.get("WINDIR", r"C:\Windows")
    names = {
        "simplified": ("msyh.ttc", "msyh.ttf"),
        "traditional": ("msjh.ttc", "msjh.ttf"),
    }
    for f in names.get(script, ()):
        p = os.path.join(windir, "Fonts", f)
        if os.path.exists(p):
            return p
    return None
