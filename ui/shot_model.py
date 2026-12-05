# -*- coding: utf-8 -*-
"""镜头表数据模型。"""
from PySide6.QtCore import QAbstractTableModel, Qt
from PySide6.QtGui import QColor

GREEN = QColor("#16a34a")
GRAY = QColor("#94a3b8")


class ShotModel(QAbstractTableModel):
    def __init__(self, shots=None):
        super().__init__()
        self.shots = shots or []

    def set_shots(self, shots):
        self.beginResetModel()
        self.shots = shots
        self.endResetModel()

    @property
    def headers(self):
        return ["#", "配音文本", "画面提示词"]

    def rowCount(self, parent=None):
        return len(self.shots)

    def columnCount(self, parent=None):
        return len(self.headers)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headers[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        s = self.shots[index.row()]
        col = index.column()

        if role == Qt.DisplayRole:
            if col == 0:
                return index.row() + 1
            if col == 1:
                return s.text
            if col == 2:
                return s.prompt

        if role == Qt.TextAlignmentRole and col == 0:
            return Qt.AlignCenter

        return None

    def refresh_row(self, i):
        if 0 <= i < len(self.shots):
            self.dataChanged.emit(self.index(i, 0),
                                  self.index(i, self.columnCount() - 1))

    def refresh_all(self):
        if self.shots:
            self.dataChanged.emit(self.index(0, 0),
                                  self.index(len(self.shots) - 1,
                                             self.columnCount() - 1))
