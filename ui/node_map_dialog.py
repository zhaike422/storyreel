# -*- coding: utf-8 -*-
"""
工作流节点映射可视化对话框。
上半部分：该工作流全部节点（id / 类型 / 标题）。
下半部分：关键角色 → 节点的映射（自动定位，可手动改），结果持久化到配置。
"""
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QComboBox, QTableWidget,
    QTableWidgetItem, QPushButton, QLabel, QGroupBox, QMessageBox)

from core import workflow_map as wm
from core.paths import workflow_path
from core.config import TTS_WF_NAME, IMG_WF_NAME

ROLES = [wm.ROLE_TTS_TEXT, wm.ROLE_IMAGE_PROMPT, wm.ROLE_LOAD_AUDIO]


class NodeMapDialog(QDialog):
    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("工作流节点映射")
        self.resize(760, 640)
        self.combos = {}
        self._build()
        self._load_workflow(0)

    def _build(self):
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("选择工作流："))
        self.wf_box = QComboBox()
        self._wf_list = self._workflow_names()
        for label, _ in self._wf_list:
            self.wf_box.addItem(label)
        self.wf_box.currentIndexChanged.connect(self._load_workflow)
        top.addWidget(self.wf_box)
        top.addStretch()
        lay.addLayout(top)

        # 节点表
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["节点 ID", "节点类型 (class_type)", "标题"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 90)
        self.table.setColumnWidth(1, 300)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.table, 2)

        # 角色映射
        box = QGroupBox("关键角色映射（默认自动识别，可手动指定）")
        form = QFormLayout(box)
        for role in ROLES:
            cb = QComboBox()
            self.combos[role] = cb
            form.addRow(wm.ROLE_LABELS[role] + "：", cb)
        lay.addWidget(box)

        btns = QHBoxLayout()
        auto_btn = QPushButton("恢复自动识别")
        auto_btn.clicked.connect(self._restore_auto)
        btns.addWidget(auto_btn)
        btns.addStretch()
        ok = QPushButton("保存映射")
        ok.setObjectName("Primary")
        ok.clicked.connect(self._save)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        btns.addWidget(ok)
        btns.addWidget(cancel)
        lay.addLayout(btns)

    def _workflow_names(self):
        """对话框里的工作流清单必须与实际使用的工作流文件一致。

        pipeline 是按 cfg["img_workflow"] 加载工作流、并按**该文件名**读取
        node_mappings 的；此前这里写死默认名，用户选了「50步/krea2」后
        手动指定的节点映射会存到默认名的键下 → 出片时完全不生效。
        """
        return [("配音工作流", TTS_WF_NAME),
                ("生图工作流", self.cfg.get("img_workflow") or IMG_WF_NAME)]

    def _current_wf_name(self):
        idx = self.wf_box.currentIndex()
        if 0 <= idx < len(self._wf_list):
            return self._wf_list[idx][1]
        return self.cfg.get("img_workflow") or IMG_WF_NAME

    def _load_workflow(self, _idx=None):
        name = self._current_wf_name()
        try:
            self.workflow = wm.load_workflow(workflow_path(name))
        except Exception as e:
            # 工作流文件被删/被改坏时，构造函数与下拉切换都会走到这里；
            # 裸抛异常会直接冒到 Qt 事件循环（点开对话框即报错/崩溃）
            QMessageBox.critical(
                self, "加载失败",
                "无法加载工作流 %s：\n%s\n\n请检查 workflows 目录下该文件是否存在、"
                "内容是否为合法 JSON。" % (name, e))
            self.workflow = {}
            self.nodes = []
            self.table.setRowCount(0)
            return
        nodes = wm.list_nodes(self.workflow)
        self.nodes = nodes

        self.table.setRowCount(len(nodes))
        for r, (nid, ct, title) in enumerate(nodes):
            self.table.setItem(r, 0, QTableWidgetItem(nid))
            self.table.setItem(r, 1, QTableWidgetItem(ct))
            self.table.setItem(r, 2, QTableWidgetItem(title))

        auto = wm.auto_map(self.workflow)
        saved = self.cfg.get("node_mappings", {}).get(name, {})
        for role, cb in self.combos.items():
            cb.blockSignals(True)
            cb.clear()
            cb.addItem("（未指定）", "")
            for nid, ct, title in nodes:
                label = "%s · %s%s" % (nid, ct, (" · " + title) if title else "")
                cb.addItem(label, nid)
            chosen = saved.get(role) or auto.get(role)
            self._select(cb, chosen or "")
            if not saved.get(role) and auto.get(role):
                cb.setToolTip("当前为自动识别结果")
            cb.blockSignals(False)

    @staticmethod
    def _select(cb, nid):
        for i in range(cb.count()):
            if cb.itemData(i) == str(nid):
                cb.setCurrentIndex(i)
                return
        cb.setCurrentIndex(0)

    def _restore_auto(self):
        auto = wm.auto_map(self.workflow)
        for role, cb in self.combos.items():
            self._select(cb, auto.get(role) or "")

    def _save(self):
        name = self._current_wf_name()
        auto = wm.auto_map(self.workflow)
        mappings = self.cfg.setdefault("node_mappings", {})
        overrides = {}
        for role, cb in self.combos.items():
            nid = cb.currentData()
            if nid and nid != auto.get(role):
                overrides[role] = nid
        if overrides:
            mappings[name] = overrides
        else:
            mappings.pop(name, None)
        self.accept()
