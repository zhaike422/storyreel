# -*- coding: utf-8 -*-
"""命令面板（Ctrl+K）——现代桌面应用的菜单入口。

输入关键词即可模糊检索并执行菜单里的任意命令，无需记忆菜单位置。
"""
from PySide6.QtCore import Qt, QEvent
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QLabel)


def fuzzy_score(query, text):
    """轻量模糊匹配：返回 0 表示不命中，分数越大越靠前。"""
    if not query:
        return 1
    q = query.lower()
    t = text.lower()
    pos = t.find(q)
    if pos >= 0:
        # 连续子串优先；越靠前分越高；完全相等额外加分
        return 1000 - pos * 2 + (400 if pos == 0 else 0) + len(q)
    # 顺序子序列匹配（如 "ylsp" -> "预览视频"）
    idx = 0
    hit = 0
    for ch in q:
        p = t.find(ch, idx)
        if p < 0:
            return 0
        hit += 1
        idx = p + 1
    return hit


class CommandPalette(QDialog):
    """命令面板：输入 → 回车执行。"""

    def __init__(self, commands, parent=None, on_close=None):
        """commands: [{"title": 名称, "hint": 快捷键, "run": 可调用}]"""
        super().__init__(parent)
        self.setObjectName("CommandPalette")
        self.setWindowTitle("命令面板")
        self.setModal(True)
        self.resize(560, 420)
        self.setMinimumWidth(420)
        self._commands = [c for c in commands if c.get("run")]

        v = QVBoxLayout(self)
        v.setContentsMargins(14, 14, 14, 14)
        v.setSpacing(10)

        self.input = QLineEdit()
        self.input.setObjectName("PaletteInput")
        self.input.setPlaceholderText("输入命令关键词…   ↑↓ 选择 · 回车执行 · Esc 关闭")
        self.input.textChanged.connect(self._refill)
        self.input.returnPressed.connect(self._run_current)
        self.input.installEventFilter(self)
        v.addWidget(self.input)

        self.list = QListWidget()
        self.list.setObjectName("PaletteList")
        self.list.itemClicked.connect(lambda _it: self._run_current())
        v.addWidget(self.list, 1)

        self.hint = QLabel("")
        self.hint.setObjectName("Hint")
        v.addWidget(self.hint)

        self._refill("")
        self.input.setFocus()

    # ---------- 过滤 ----------
    def _refill(self, text):
        text = (text or "").strip()
        self.list.clear()
        scored = []
        for c in self._commands:
            s = fuzzy_score(text, c["title"])
            if s > 0:
                scored.append((s, c))
        scored.sort(key=lambda x: -x[0])
        for _, c in scored:
            hint = c.get("hint") or ""
            it = QListWidgetItem(("%s        %s" % (c["title"], hint)).rstrip())
            it.setData(Qt.UserRole, c)
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)
            self.hint.setText("匹配 %d 条命令" % self.list.count())
        else:
            self.hint.setText("没有匹配的命令")

    def _move(self, delta):
        n = self.list.count()
        if not n:
            return
        r = self.list.currentRow()
        if r < 0:
            r = 0
        self.list.setCurrentRow((r + delta) % n)

    def _run_current(self):
        it = self.list.currentItem()
        if not it:
            return
        cmd = it.data(Qt.UserRole)
        self.accept()
        run = cmd.get("run")
        if run:
            run()

    # ---------- 键盘 ----------
    def eventFilter(self, obj, ev):
        if obj is self.input and ev.type() == QEvent.KeyPress:
            k = ev.key()
            if k == Qt.Key_Down:
                self._move(1); return True
            if k == Qt.Key_Up:
                self._move(-1); return True
            if k == Qt.Key_PageDown:
                self._move(8); return True
            if k == Qt.Key_PageUp:
                self._move(-8); return True
        return super().eventFilter(obj, ev)

    def showEvent(self, ev):
        super().showEvent(ev)
        p = self.parent()
        if p is not None:
            try:
                g = p.window().frameGeometry()
                self.move(g.center().x() - self.width() // 2,
                          g.top() + max(60, g.height() // 4))
            except Exception:
                pass
        self.input.setFocus()
        self.input.selectAll()
