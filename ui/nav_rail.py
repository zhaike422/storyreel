# -*- coding: utf-8 -*-
"""左侧导航栏（现代 App Shell：品牌区 + 图标导航 + 底部提示）。

替代原来的顶部 QTabWidget，让主区域交给内容本身。
"""
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtWidgets import (
    QFrame, QVBoxLayout, QPushButton, QLabel)


class NavRail(QFrame):
    """垂直导航栏。

    items: [(标题, QIcon 或 None), ...]
    """

    changed = Signal(int)

    def __init__(self, items, brand="纪录片\n自动生成器", footer="Ctrl+K 命令面板",
                 parent=None):
        super().__init__(parent)
        self.setObjectName("NavRail")

        v = QVBoxLayout(self)
        v.setContentsMargins(8, 14, 8, 10)
        v.setSpacing(5)

        cap = QLabel(brand)
        cap.setObjectName("Brand")
        cap.setAlignment(Qt.AlignCenter)
        cap.setWordWrap(True)
        v.addWidget(cap)
        v.addSpacing(12)

        self._buttons = []
        for i, (title, icon) in enumerate(items):
            b = QPushButton("  " + title)
            b.setObjectName("NavButton")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            if icon is not None:
                b.setIcon(icon)
                b.setIconSize(QSize(15, 15))
            b.setMinimumHeight(40)
            b.setToolTip(title)
            b.clicked.connect(lambda _=False, idx=i: self.set_current(idx))
            v.addWidget(b)
            self._buttons.append(b)

        # 宽度随内容与 DPI 自适应：保证最长标题完整显示，不再被截断
        fm = self.fontMetrics()
        text_w = max((fm.horizontalAdvance("  " + t) for t, _ in items), default=0)
        inner = 3 + 8 + 15 + 4 + text_w + 8      # 左边框 + 左pad + 图标 + 间距 + 文字 + 右pad
        w = 16 + inner + 6                        # 栏左右边距 + 余量
        self.setFixedWidth(max(104, w))

        v.addStretch()

        tip = QLabel(footer)
        tip.setObjectName("NavFoot")
        tip.setAlignment(Qt.AlignCenter)
        tip.setWordWrap(True)
        v.addWidget(tip)

        self.set_current(0)

    def set_current(self, idx):
        if not (0 <= idx < len(self._buttons)):
            return
        for i, b in enumerate(self._buttons):
            b.setChecked(i == idx)
        self.changed.emit(idx)

    def current_index(self):
        for i, b in enumerate(self._buttons):
            if b.isChecked():
                return i
        return 0

    def set_footer(self, text):
        for w in self.findChildren(QLabel):
            if w.objectName() == "NavFoot":
                w.setText(text)
                return
