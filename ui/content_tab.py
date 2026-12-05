# -*- coding: utf-8 -*-
"""内容分镜页。"""
import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QRadioButton, QLineEdit,
    QPushButton, QPlainTextEdit, QComboBox, QSpinBox, QLabel, QTableView,
    QDialog, QDialogButtonBox, QHeaderView, QMessageBox, QSplitter, QFrame,
    QScrollArea, QAbstractItemView, QInputDialog,
    QToolButton, QMenu)

from core.text_splitter import split_article, SplitError
from core.models import Shot
from core import llm
from core.config import resolve_bonsai_cmd
from .shot_model import ShotModel
from .worker import Worker

SPLIT_LABELS = [("按段落", "paragraph"), ("按行", "line"), ("按句号", "sentence"),
                ("按字数", "char")]


def _disp(mode):
    for d, v in SPLIT_LABELS:
        if v == mode:
            return d
    return SPLIT_LABELS[0][0]


def _inner(disp):
    for d, v in SPLIT_LABELS:
        if d == disp:
            return v
    return SPLIT_LABELS[0][1]


class ShotEditDialog(QDialog):
    def __init__(self, shot, parent=None):
        super().__init__(parent)
        self.setWindowTitle("编辑镜头")
        self.resize(640, 400)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("配音文本："))
        self.t = QPlainTextEdit()
        self.t.setPlainText(shot.text)
        self.t.setFixedHeight(90)
        lay.addWidget(self.t)
        lay.addWidget(QLabel("画面提示词："))
        self.p = QPlainTextEdit()
        self.p.setPlainText(shot.prompt)
        self.p.setFixedHeight(90)
        lay.addWidget(self.p)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def result_data(self):
        return {"text": self.t.toPlainText().strip(),
                "prompt": self.p.toPlainText().strip()}


class VisionDialog(QDialog):
    def __init__(self, vision, parent=None):
        super().__init__(parent)
        self.setWindowTitle("全片基调说明")
        self.resize(620, 440)
        lay = QVBoxLayout(self)
        self.edit = QPlainTextEdit()
        self.edit.setPlainText(vision)
        lay.addWidget(self.edit)
        hint = QLabel("AI 通读全文后写出的基调说明，是所有镜头提示词的统一前提。")
        hint.setObjectName("Hint")
        lay.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


class ContentTab(QWidget):
    status_message = Signal(str)
    log_message = Signal(str)
    shots_changed = Signal()
    regen_shot = Signal(int)   # 重新生成第i镜
    remux = Signal()           # 重新合并
    prompts_ready = Signal()   # 提示词生成完成
    llm_release = Signal()     # 本地LLM用完，请求主窗口卸载释放显存
    auto_flow = Signal()       # AI提示词+开始生成（自动流程）
    start_direct = Signal()    # 已有提示词 → 跳过 AI 生成，直接出片
    flow_failed = Signal()     # 自动流程中断（生成提示词失败），主窗口据此清除待出片标记

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.shots = []
        self.vision = None
        self.worker = None
        self._gen_running = False   # 批量生成提示词是否在跑（错误槽据此决定是否恢复按钮）
        self._build()
        self._toggle_source()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        splitter = QSplitter(Qt.Horizontal)

        # ---------- 左边控制面板 ----------
        self.control_panel = QFrame()
        self.control_panel.setObjectName("ControlPanel")
        self.control_panel.setMinimumWidth(280)
        self.control_panel.setMaximumWidth(380)
        cl = QVBoxLayout(self.control_panel)
        cl.setContentsMargins(6, 6, 6, 6)
        cl.setSpacing(6)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        cv = QVBoxLayout(host)
        cv.setContentsMargins(0, 0, 0, 0)

        # 来源
        src = QGroupBox("第一步 · 选择内容来源")
        sr = QVBoxLayout(src)
        self.rb_csv = QRadioButton("导入 CSV（配音 + 提示词）")
        self.rb_art = QRadioButton("输入整篇文章（AI 自动分镜）")
        self.rb_ai = QRadioButton("AI 生成文案（输入想法自动写稿）")
        self.rb_csv.setChecked(True)
        self.rb_csv.toggled.connect(self._toggle_source)
        self.rb_ai.toggled.connect(self._toggle_source)
        sr.addWidget(self.rb_csv)
        sr.addWidget(self.rb_art)
        sr.addWidget(self.rb_ai)
        cv.addWidget(src)

        # CSV
        self.csv_box = QGroupBox("CSV 文件")
        cr = QVBoxLayout(self.csv_box)
        self.csv_path = QLineEdit()
        cr.addWidget(self.csv_path)
        brow = QHBoxLayout()
        b = QPushButton("浏览"); b.clicked.connect(self._pick_csv)
        brow.addWidget(b)
        b = QPushButton("载入 CSV"); b.clicked.connect(self._load_csv)
        brow.addWidget(b)
        cr.addLayout(brow)
        cv.addWidget(self.csv_box)

        # AI文案输入
        self.ai_box = QGroupBox("AI 生成文案")
        ai = QVBoxLayout(self.ai_box)
        # 模板选择
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("模板："))
        self.ai_tpl = QComboBox()
        self._load_templates()
        row1.addWidget(self.ai_tpl, 3)
        ai.addLayout(row1)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("字数："))
        self.ai_words = QSpinBox()
        self.ai_words.setRange(100, 10000)
        self.ai_words.setValue(1000)
        row2.addWidget(self.ai_words)
        b = QPushButton("保存模板"); b.clicked.connect(self._save_template)
        row2.addWidget(b)
        row2.addStretch()
        ai.addLayout(row2)
        ai.addWidget(QLabel("输入题目或想法："))
        self.ai_idea = QPlainTextEdit()
        self.ai_idea.setFixedHeight(250)
        ai.addWidget(self.ai_idea)
        self.ai_write_btn = QPushButton("生成文案"); self.ai_write_btn.clicked.connect(self._ai_write_box)
        ai.addWidget(self.ai_write_btn)
        self.ai_box.setVisible(False)
        cv.addWidget(self.ai_box)

        # 文章
        self.art_box = QGroupBox("第二步 · 粘贴文章并切割")
        av = QVBoxLayout(self.art_box)
        self.article = QPlainTextEdit()
        self.article.setPlaceholderText("把整篇解说词粘贴到这里…")
        self.article.setFixedHeight(300)
        av.addWidget(self.article)
        sr2 = QHBoxLayout()
        sr2.addWidget(QLabel("切割："))
        self.split_mode = QComboBox()
        for d, _ in SPLIT_LABELS:
            self.split_mode.addItem(d)
        self.split_mode.setCurrentText(_disp(self.cfg["split_mode"]))
        sr2.addWidget(self.split_mode)
        av.addLayout(sr2)
        sr3 = QHBoxLayout()
        sr3.addWidget(QLabel("最少："))
        self.split_min = QSpinBox(); self.split_min.setMaximum(9999)
        self.split_min.setValue(self.cfg["split_min"])
        sr3.addWidget(self.split_min)
        sr3.addWidget(QLabel("最多："))
        self.split_max = QSpinBox(); self.split_max.setMaximum(9999)
        self.split_max.setValue(self.cfg["split_max"])
        sr3.addWidget(self.split_max)
        av.addLayout(sr3)
        b = QPushButton("切割成分镜"); b.setObjectName("Primary")
        b.setToolTip("按标点切分，字数范围可在上面自定义")
        b.clicked.connect(self._do_split)
        av.addWidget(b)
        b = QPushButton("快速切分（每句≤30字）")
        b.setToolTip("本地规则切分：按标点断句，每句不超过 30 字，不调用 AI")
        b.clicked.connect(self._ai_split_article)
        av.addWidget(b)
        cv.addWidget(self.art_box)

        # AI 生成
        gen = QGroupBox("第三步 · AI 生成提示词")
        gr = QVBoxLayout(gen)
        self.gen_btn = QPushButton("AI 生成画面提示词")
        self.gen_btn.setObjectName("Primary")
        self.gen_btn.setToolTip("AI 先通读全文写出全片统一基调，再逐镜生成画面提示词")
        self.gen_btn.clicked.connect(self._gen_prompts)
        gr.addWidget(self.gen_btn)
        self.auto_btn = QPushButton("AI提示词 + 开始生成")
        self.auto_btn.setObjectName("Primary")
        self.auto_btn.setToolTip("自动流程：AI 生成提示词 → 完成后自动卸载LLM并开始生成视频")
        self.auto_btn.clicked.connect(self.auto_flow.emit)
        gr.addWidget(self.auto_btn)
        # 已有提示词时的入口：跳过 AI 生成，直接按当前分镜表出片。
        # 场景：提示词已经写好了，生成视频的阶段出过故障；重开软件后
        # 再点上面那个按钮要么重跑一遍 LLM（十几分钟），要么因为
        # 「全部已有提示词」直接早退、根本不出片。
        self.skip_btn = QPushButton("跳过提示词，直接开始生成")
        self.skip_btn.setToolTip(
            "已有画面提示词时用这个：不调用任何大模型，"
            "立刻按当前分镜表配音、生图、合成")
        self.skip_btn.clicked.connect(self.start_direct.emit)
        gr.addWidget(self.skip_btn)
        self.vision_btn = QPushButton("查看基调说明")
        self.vision_btn.setToolTip("查看 AI 写出的全片基调（所有镜头的统一前提）")
        self.vision_btn.clicked.connect(self._show_vision)
        self.vision_btn.setEnabled(False)
        gr.addWidget(self.vision_btn)
        self.review_btn = QPushButton("审阅并修正提示词")
        self.review_btn.setToolTip("让 AI 对照原文逐条检查并修正有问题的提示词")
        self.review_btn.clicked.connect(self._review_prompts)
        gr.addWidget(self.review_btn)

        cv.addWidget(gen)
        cv.addStretch()

        scroll.setWidget(host)
        cl.addWidget(scroll)
        splitter.addWidget(self.control_panel)

        # ---------- 右边镜头表 ----------
        table_box = QGroupBox("分镜头表（双击行编辑）")
        tv = QVBoxLayout(table_box)
        self.model = ShotModel(self.shots)
        self.table = QTableView()
        self.table.setModel(self.model)
        # 允许按行多选（Ctrl/Shift 点选）
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._apply_columns()
        self.table.doubleClicked.connect(self._edit_shot)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        tv.addWidget(self.table)
        br = QHBoxLayout()
        br.setSpacing(8)
        b = QPushButton("编辑"); b.setToolTip("编辑选中镜头（也可双击行）")
        b.clicked.connect(self._edit_shot); br.addWidget(b)
        b = QPushButton("删除"); b.setToolTip("删除选中的镜头（可 Ctrl / Shift 多选）")
        b.clicked.connect(self._delete_shot); br.addWidget(b)
        b = QPushButton("清空"); b.setToolTip("清空全部分镜")
        b.clicked.connect(self._clear_shots); br.addWidget(b)
        br.addStretch()
        self.count_label = QLabel("共 0 个镜头")
        br.addWidget(self.count_label)
        br.addSpacing(6)
        b = QPushButton("重新合并"); b.setObjectName("Primary")
        b.setToolTip("用已生成的镜头重新拼接成片（改过转场 / 字幕后可重出）")
        b.clicked.connect(self.remux.emit); br.addWidget(b)
        self.more_btn = QToolButton()
        self.more_btn.setText("更多")
        self.more_btn.setToolTip("图片、导出、重生成等操作")
        self.more_btn.setPopupMode(QToolButton.InstantPopup)
        self.more_btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.more_btn.setMenu(self._build_more_menu())
        br.addWidget(self.more_btn)
        tv.addLayout(br)
        splitter.addWidget(table_box)

        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 4)
        splitter.setSizes([320, 800])
        root.addWidget(splitter)

    # ---------------- 来源 ----------------
    def _apply_columns(self):
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 50)
        h.setSectionResizeMode(1, QHeaderView.Interactive)
        self.table.setColumnWidth(1, 300)
        h.setSectionResizeMode(2, QHeaderView.Stretch)

    def _toggle_source(self):
        is_csv = self.rb_csv.isChecked()
        is_ai = self.rb_ai.isChecked()
        self.csv_box.setVisible(is_csv)
        self.ai_box.setVisible(is_ai)
        self.art_box.setVisible(not is_csv and not is_ai)

    def _load_templates(self):
        """加载提示词模板。"""
        import json, os
        self._tpl_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates.json")
        default = {
            "通用纪录片": "你是纪录片文案撰稿人。写一篇纪录片解说词，语言流畅适合配音，每句完整。",
            "成语故事": "你是儿童教育作家。写一个成语故事的解说词，适合配音讲述，生动有趣，解释成语含义和故事。",
            "健康养生": "你是健康养生节目撰稿人。写一篇健康养生解说词，通俗易懂，科学可信，适合中老年人听。",
            "国学解读": "你是国学讲师。写一篇国学经典解读解说词，通俗易懂，结合现代生活举例。",
            "儿童绘本": "你是儿童绘本作家。写一篇儿童绘本故事解说词，语言简单温暖，有画面感，适合3-8岁孩子。",
            "世界名著解读": "你是读书节目主持人。写一篇世界名著解读解说词，介绍故事梗概和核心思想，吸引读者去读原著。",
            "历史故事": "你是历史纪录片撰稿人。写一篇历史事件解说词，还原历史场景，生动有画面感。",
        }
        try:
            if os.path.exists(self._tpl_path):
                with open(self._tpl_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                self._templates = loaded if isinstance(loaded, dict) and loaded \
                    else default
            else:
                self._templates = default
        except Exception as e:
            # 不用裸 except：模板文件损坏时静默回退会让用户自定义模板"凭空消失"
            self._templates = default
            if os.path.exists(self._tpl_path):
                try:
                    self._log("模板文件读取失败，已用默认模板：%s" % e)
                except Exception:
                    pass
        self.ai_tpl.clear()
        self.ai_tpl.addItems(list(self._templates.keys()))

    def _save_template(self):
        """把当前输入框内容保存为新模板。"""
        name, ok = QInputDialog.getText(self, "保存模板", "模板名称：")
        if not ok or not name.strip():
            return
        idea = self.ai_idea.toPlainText().strip()
        if not idea:
            QMessageBox.warning(self, "提示", "输入框为空")
            return
        self._templates[name.strip()] = idea
        import json
        try:
            with open(self._tpl_path, "w", encoding="utf-8") as f:
                json.dump(self._templates, f, ensure_ascii=False, indent=2)
        except OSError as e:
            QMessageBox.critical(self, "保存失败", "模板写入失败：%s" % e)
            return
        self.ai_tpl.addItem(name.strip())
        self.ai_tpl.setCurrentText(name.strip())
        QMessageBox.information(self, "成功", "模板已保存")

    def _ai_write_box(self):
        if self.worker is not None and self.worker.isRunning():
            # 与生成/审阅互斥：否则 self.worker 被覆盖，且文案结果可能覆盖用户正在编辑的文章
            QMessageBox.information(self, "提示", "已有 AI 任务正在运行，请稍候")
            return
        idea = self.ai_idea.toPlainText().strip()
        if not idea:
            QMessageBox.warning(self, "提示", "请先输入题目或想法")
            return
        self._log("AI正在生成文案...")
        from core.llm import chat
        tpl_name = self.ai_tpl.currentText()
        tpl = self._templates.get(tpl_name, "")
        words = self.ai_words.value()
        sys_p = (tpl + "\n要求：总字数约%d字。直接输出文案正文，不要标题不要解释。" % words)
        base = self.cfg["llm_base"]; key = self.cfg["llm_key"]; model = self.cfg["llm_model"]
        # 固定引用成员按钮，不依赖 sender()（非信号触发时为 None）
        btn = getattr(self, "ai_write_btn", None)
        if btn is not None:
            btn.setEnabled(False)
        self._ai_write_btn = btn

        def task(cb, stop):
            if not self._ensure_llm_ready(stop):
                raise RuntimeError("本地模型未能就绪（未启动/启动失败/已取消），详见日志")
            return chat(base, key, model,
                        [{"role": "system", "content": sys_p},
                         {"role": "user", "content": idea}],
                        max_tokens=8192, temperature=0.8)

        def done(txt):
            if getattr(self, "_ai_write_btn", None):
                self._ai_write_btn.setEnabled(True)
            self.llm_release.emit()  # 本地LLM用完，释放显存
            txt = (txt or "").strip()
            if not txt:
                QMessageBox.warning(self, "提示", "模型返回了空文案，请重试")
                return
            self.article.setPlainText(txt)
            self.rb_art.setChecked(True)
            self._toggle_source()
            self._log("文案生成完成，共%d字" % len(txt))
            QMessageBox.information(self, "完成", "文案已生成，已切换到文章模式，可编辑修改")

        def err(msg):
            if getattr(self, "_ai_write_btn", None):
                self._ai_write_btn.setEnabled(True)
            self.llm_release.emit()  # 失败也要释放（模型可能已启动）
            QMessageBox.critical(self, "出错", "文案生成失败：%s" % msg)

        self.worker = Worker(task, self)
        self.worker.sig_log.connect(self.log_message)
        self.worker.sig_done.connect(done)
        self.worker.sig_error.connect(err)
        self.worker.start()

    def _ai_split_article(self):
        """对文章框里的文字做AI智能切镜。"""
        article = self.article.toPlainText().strip()
        if not article:
            QMessageBox.warning(self, "提示", "文章框为空")
            return
        self._log("正在切分镜头...")
        import re as _re
        # 本地规则切分：按标点切，10-30字一段
        parts = []
        # 先按句号问号感叹号切
        sents = _re.split(r'(?<=[。！？!?])', article)
        for s in sents:
            s = s.strip()
            if not s:
                continue
            # 如果超过30字，再按逗号切
            if len(s) > 30:
                sub = _re.split(r'(?<=[，,；;：:])', s)
                buf = ""
                for t in sub:
                    t = t.strip()
                    if not t: continue
                    if len(buf) + len(t) <= 30:
                        buf += t
                    else:
                        if buf: parts.append(buf)
                        buf = t
                if buf: parts.append(buf)
            else:
                parts.append(s)
        # 无标点的长串按 30 字硬切：否则整段（可能几百字）会成为一个超长镜头，
        # 与按钮承诺的"每句≤30字"不符，也拖慢 TTS/生图
        fixed = []
        for p in parts:
            while len(p) > 30:
                fixed.append(p[:30])
                p = p[30:]
            if p:
                fixed.append(p)
        self.shots = [Shot(text=t.strip(), prompt="") for t in fixed if t.strip()]
        self._refresh()
        self._log("切分完成，共%d个镜头" % len(self.shots))
        QMessageBox.information(self, "完成", "切分完成，共%d个镜头" % len(self.shots))

    def _pick_csv(self):
        from PySide6.QtWidgets import QFileDialog
        p, _ = QFileDialog.getOpenFileName(
            self, "选择 CSV", "", "CSV (*.csv);;所有文件 (*.*)")
        if p:
            self.csv_path.setText(p)

    # ---------------- 菜单入口 ----------------
    def load_article_file(self, path=None):
        """把 txt/md 文本读进文章框（供「文件 → 打开文章文件」调用）。"""
        if not path:
            from PySide6.QtWidgets import QFileDialog
            path, _ = QFileDialog.getOpenFileName(
                self, "打开文章文件", "",
                "文本文件 (*.txt *.md *.markdown);;所有文件 (*.*)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                txt = f.read()
        except Exception as e:
            QMessageBox.critical(self, "错误", "读取失败：%s" % e)
            return
        self.article.setPlainText(txt)
        self.rb_art.setChecked(True)
        self._toggle_source()
        self._log("已载入文章：%s（%d 字）" % (os.path.basename(path), len(txt)))

    def reset_all(self):
        """清空文章、分镜与导入的内容，回到初始状态。"""
        self.article.setPlainText("")
        self.shots = []
        self.vision = None
        self.rb_csv.setChecked(True)
        self._toggle_source()
        self._refresh()
        self.vision_btn.setEnabled(False)

    def _load_csv(self):
        from core.csv_reader import read_csv_rows
        path = self.csv_path.text().strip()
        if not path or not os.path.isfile(path):
            QMessageBox.warning(self, "提示", "请选择有效的 CSV 文件")
            return
        try:
            rows = read_csv_rows(path)
        except Exception as e:
            QMessageBox.critical(self, "错误", "CSV 载入失败: %s" % e)
            return
        self.shots = [Shot(text=(r[0].strip() if len(r) > 0 else ""),
                           prompt=(r[1].strip() if len(r) > 1 else ""))
                      for r in rows]
        self._refresh()
        self._log("已载入 CSV，共 %d 个镜头" % len(self.shots))

    def _ensure_llm_ready(self, stop=None):
        """确保 LLM 可用：在线 API 直接通过；本地模型探测 /models，没开才启动。
        可能等待较久，请在后台线程调用；stop 传入 threading.Event 可随时取消。"""
        import time, requests as req
        llm_base = self.cfg.get("llm_base", "")
        if "127.0.0.1" not in llm_base and "localhost" not in llm_base:
            return True  # 在线 API 无需预启动，鉴权问题由真正的请求报出来
        try:
            r = req.get(llm_base.rstrip("/") + "/models", timeout=3,
                        proxies={"http": None, "https": None})
            if r.status_code == 200:
                self._log("LLM已在运行")
                return True
        except Exception:
            pass
        cmd = resolve_bonsai_cmd(self.cfg)
        if not cmd:
            self._log("本地模型未运行，且找不到启动脚本；"
                      "请在设置页指定启动脚本（如 C:\\AI\\bonsai-mtp\\最终版.cmd）")
            return False
        self._log("启动本地模型: %s" % cmd)
        try:
            from core import bonsai
            bonsai.start_server(cmd)
            self._log("已弹出CMD窗口启动模型，窗口内可见加载进度与生成速度（tokens/s）")
        except Exception as e:
            self._log("启动失败: %s" % e)
            return False
        for i in range(60):
            if stop is not None and stop.is_set():
                self._log("已取消等待本地模型")
                return False
            try:
                r = req.get(llm_base.rstrip("/") + "/models", timeout=5,
                        proxies={"http": None, "https": None})
                if r.status_code == 200:
                    self._log("LLM已就绪")
                    time.sleep(2)
                    return True
            except Exception:
                pass
            if i == 0:
                self._log("等待本地模型加载（每 3 秒探测一次，最多 3 分钟；期间可点停止取消）…")
            time.sleep(3)
        self._log("等待本地模型超时（约 3 分钟仍未就绪）")
        return False

    def _do_split(self):
        article = self.article.toPlainText().strip()
        if not article:
            QMessageBox.warning(self, "提示", "请先粘贴文章")
            return
        mode = _inner(self.split_mode.currentText())
        self.cfg["split_mode"] = mode
        self.cfg["split_min"] = self.split_min.value()
        self.cfg["split_max"] = self.split_max.value()
        self._split_with(article, mode, self.split_min.value(), self.split_max.value())

    def split_by_params(self, mode, min_len, max_len):
        """按给定参数切分（不改动界面上/配置里的切分设置），供自动流程调用。"""
        article = self.article.toPlainText().strip()
        if not article:
            QMessageBox.warning(self, "提示", "请先粘贴文章")
            return
        self._split_with(article, mode, min_len, max_len)

    def _split_with(self, article, mode, min_len, max_len):
        try:
            parts = split_article(article, mode=mode,
                                  min_len=min_len, max_len=max_len)
        except SplitError as e:
            QMessageBox.warning(self, "无法切割", str(e))
            return
        except Exception as e:
            QMessageBox.critical(self, "错误", "切割失败: %s" % e)
            return
        # 按「原文完全相同」复用旧提示词。原实现按位置对齐（旧第 i 段给新第 i 段），
        # 改过切分参数后段落内容通常已变，会把提示词配到不相干的镜头上。
        old_map = {}
        for s in self.shots:
            if s.text not in old_map or not old_map[s.text]:
                old_map[s.text] = s.prompt
        self.shots = [Shot(text=t, prompt=old_map.get(t, "")) for t in parts]
        self._refresh()
        self._log("切割完成，共 %d 个镜头" % len(self.shots))

    # ---------------- 镜头操作 ----------------
    def _refresh(self):
        self.model.set_shots(self.shots)
        self.count_label.setText("共 %d 个镜头" % len(self.shots))
        self.shots_changed.emit()

    def highlight_row(self, row):
        """执行到第row行时高亮该行并滚动到可见位置。"""
        if 0 <= row < len(self.shots):
            idx = self.model.index(row, 0)
            self.table.selectRow(row)
            self.table.scrollTo(idx)

    def _selected_row(self):
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    def _build_more_menu(self):
        """表格底部「更多」菜单：低频操作收进来，保持按钮栏清爽。"""
        m = QMenu(self)
        a = m.addAction("打开选中镜头图片")
        a.triggered.connect(self._open_image)
        a = m.addAction("导出为 CSV")
        a.triggered.connect(self._export_csv)
        m.addSeparator()
        a = m.addAction("重新生成选中镜提示词")
        a.triggered.connect(self._regen_one_prompt)
        a = m.addAction("重新生成选中镜头")
        a.triggered.connect(self._regen_shot)
        return m

    def _table_menu(self, pos):
        m = QMenu(self)
        # 右键时把光标同步到该行，否则「重新生成此条提示词」读 currentIndex()
        # 会拿到右键前选中的另一行，改错镜头
        idx = self.table.indexAt(pos)
        if idx.isValid():
            self.table.setCurrentIndex(idx)
        a = m.addAction("编辑此镜头")
        a.triggered.connect(lambda: self._edit_shot(self.table.indexAt(pos)))
        m.addSeparator()
        a = m.addAction("重新生成此条提示词")
        a.triggered.connect(self._regen_one_prompt)
        a = m.addAction("打开此镜头图片")
        a.triggered.connect(self._open_image)
        m.addSeparator()
        a = m.addAction("删除选中行")
        a.triggered.connect(self._delete_selected)
        m.exec(self.table.mapToGlobal(pos))

    def _delete_selected(self):
        rows = [i.row() for i in self.table.selectionModel().selectedRows()]
        for i in sorted(rows, reverse=True):
            if 0 <= i < len(self.shots):
                self.shots.pop(i)
        self._refresh()

    def _regen_one_prompt(self):
        if self.worker is not None and self.worker.isRunning():
            # 批量生成/审阅正在跑时再起一个 Worker：两个线程同时改 self.shots[i].prompt，
            # 且 self.worker 被覆盖后「停止」会作用到错误的任务上
            QMessageBox.information(self, "提示", "已有 AI 任务正在运行，请稍候")
            return
        idx = self.table.currentIndex().row()
        if idx < 0 or idx >= len(self.shots):
            return
        if not self.cfg.get("llm_key") and \
                "127.0.0.1" not in self.cfg.get("llm_base", ""):
            QMessageBox.warning(self, "提示",
                                "请先在「设置」页配置大模型 API Key")
            return
        self._log("重新生成第%d条提示词..." % (idx+1))
        # 上下文：前后各2句
        ctx_before = "".join(s.text for s in self.shots[max(0,idx-2):idx])
        ctx_after = "".join(s.text for s in self.shots[idx+1:idx+3])
        shot = self.shots[idx]          # 记对象：期间删行也不会写到别的镜头上
        cur = shot.text
        conn = {"base_url": self.cfg["llm_base"], "key": self.cfg["llm_key"],
                "model": self.cfg["llm_model"]}

        def task(cb, stop):
            # 后台线程确保 LLM 就绪（本地模型没开会自动启动并等待，UI 不卡）
            if not self._ensure_llm_ready(stop):
                raise RuntimeError("本地模型未能就绪（未启动/启动失败/已取消），详见日志")
            cb["status"]("正在重写第%d条提示词…" % (idx+1))
            txt = llm.regen_single_prompt(cur, ctx_before, ctx_after, conn,
                                          log=cb["log"])
            return (shot, txt)

        self.worker = Worker(task, self)
        self.worker.sig_log.connect(self.log_message)
        self.worker.sig_status.connect(self.status_message)
        self.worker.sig_done.connect(self._on_regen_one_done)
        self.worker.sig_error.connect(self._on_prompts_error)
        self.status_message.emit("AI 正在重写提示词…")
        self.worker.start()

    def _on_regen_one_done(self, payload):
        shot, txt = payload
        pos = next((i for i, s in enumerate(self.shots) if s is shot), -1)
        if pos >= 0:
            shot.prompt = (txt or "").strip()
            self._refresh()
            self._log("第%d条提示词已更新" % (pos + 1))
        else:
            self._log("目标镜头已被删除，本次重写结果已丢弃")
        self.status_message.emit("提示词已更新")
        # 发射信号让主窗口卸载本地模型、释放显存（与批量生成同一链路）
        self.prompts_ready.emit()

    def _edit_shot(self, index=None):
        if index is not None and hasattr(index, 'isValid') and index.isValid():
            r = index.row()
        else:
            cur = self.table.currentIndex()
            r = cur.row() if cur.isValid() else None
        if r is None or not (0 <= r < len(self.shots)):
            return
        dlg = ShotEditDialog(self.shots[r], parent=self)
        if dlg.exec() == QDialog.Accepted:
            d = dlg.result_data()
            self.shots[r].text = d["text"]
            self.shots[r].prompt = d["prompt"]
            self.model.refresh_row(r)
            self.shots_changed.emit()

    def _delete_shot(self):
        rows = sorted(set(i.row() for i in
                          self.table.selectionModel().selectedRows()), reverse=True)
        if not rows:
            # 没选中整行时，尝试用当前索引
            cur = self.table.currentIndex()
            if cur.isValid():
                rows = [cur.row()]
        if not rows:
            QMessageBox.information(self, "提示", "请先在表格里选中要删除的行（可按住 Ctrl 多选）")
            return
        if QMessageBox.question(
                self, "确认", "确定删除选中的 %d 行吗？此操作不可撤销。" % len(rows)) \
                != QMessageBox.Yes:
            return
        for r in sorted((r for r in rows if 0 <= r < len(self.shots)),
                        reverse=True):
            del self.shots[r]
        self._refresh()

    def _open_image(self):
        rows = [i.row() for i in self.table.selectionModel().selectedRows()]
        if not rows or not (0 <= rows[0] < len(self.shots)):
            QMessageBox.information(self, "提示", "请先选中一行")
            return
        s = self.shots[rows[0]]
        if not s.image_path or not os.path.exists(s.image_path):
            QMessageBox.information(self, "提示", "这一行还没有生成图片")
            return
        try:
            os.startfile(s.image_path)
        except OSError as e:
            QMessageBox.warning(self, "提示", "无法打开图片：%s" % e)

    def _regen_shot(self):
        rows = [i.row() for i in self.table.selectionModel().selectedRows()]
        if not rows:
            QMessageBox.information(self, "提示", "请先选中一行")
            return
        self.regen_shot.emit(rows[0])

    def _clear_shots(self):
        if self.shots:
            if QMessageBox.question(self, "确认", "确定清空全部镜头？") \
                    != QMessageBox.Yes:
                return
        self.shots = []
        self._refresh()

    def _export_csv(self):
        if not self.shots:
            QMessageBox.warning(self, "提示", "没有镜头可导出")
            return
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 CSV", "分镜头.csv", "CSV (*.csv)")
        if not path:
            return
        import csv
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["配音文本", "画面提示词"])
                for s in self.shots:
                    w.writerow([s.text, s.prompt])
            QMessageBox.information(self, "成功", "已导出到:\n%s" % path)
        except Exception as e:
            QMessageBox.critical(self, "错误", "导出失败: %s" % e)

    # ---------------- AI 生成 ----------------
    def _gen_prompts(self):
        """返回 True 表示任务确实启动了。

        调用方（「AI提示词 + 开始生成」）要据此决定是否挂"完成后自动出片"标记：
        若只是弹个提示就早退，标记挂上去却没人清除，之后任意一次手动生成
        （甚至单独重写一条提示词）都会莫名触发出片。
        """
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "提示", "已有 AI 任务正在运行，请稍候")
            return False
        if not self.shots:
            # 还没切分，如果文章输入框有内容就自动切分
            article_text = self.article.toPlainText().strip()
            if article_text:
                self._do_split()
            if not self.shots:
                QMessageBox.warning(self, "提示", "请先切割文本或载入 CSV")
                return False
        if any(not s.text.strip() for s in self.shots):
            QMessageBox.warning(self, "提示", "存在配音文本为空的镜头，请先处理")
            return False
        if not self.cfg.get("llm_key") and \
                "127.0.0.1" not in self.cfg.get("llm_base", ""):
            QMessageBox.warning(self, "提示",
                                "请先在「设置」页配置大模型 API Key")
            return False

        article = self.article.toPlainText().strip() or \
            "\n".join(s.text for s in self.shots)
        conn = {"base_url": self.cfg["llm_base"], "key": self.cfg["llm_key"],
                "model": self.cfg["llm_model"]}
        style = self.cfg.get("style", "")
        # 快照镜头列表：生成期间用户可能删行/插入行，只按行号写回会整体错位。
        # 同时记下各镜生成前的提示词，用于识别"期间被用户手工改过"的行。
        snapshot = list(self.shots)
        old_prompts = [s.prompt for s in snapshot]
        texts = [s.text for s in snapshot]

        # 增量生成：只处理还没有提示词的镜头，重跑不浪费已生成的
        todo = [i for i, s in enumerate(self.shots) if not s.prompt.strip()]
        if not todo:
            QMessageBox.information(self, "提示", "所有镜头都已有提示词，无需生成")
            return False
        if len(todo) < len(self.shots):
            self._log("增量生成：跳过已完成的 %d 镜，只生成 %d 镜"
                      % (len(self.shots) - len(todo), len(todo)))

        # 基调缓存：同一篇文章不重复通读（省一次长请求）
        art_key = hash(article)
        if self.vision and getattr(self, "_vision_key", None) == art_key:
            self._log("复用已生成的基调说明（跳过通读全文）")
        else:
            self.vision = None
        self._pending_vision_key = art_key

        def task(cb, stop):
            # 后台线程确保 LLM 就绪（本地模型没开会自动启动并等待，UI 不卡）
            if not self._ensure_llm_ready(stop):
                raise RuntimeError("本地模型未能就绪（未启动/启动失败/已取消），详见日志")
            # 第一步：通读全文 → 一段基调说明（有缓存则跳过）
            vision_text = self.vision
            if not vision_text:
                cb["status"]("正在通读全文、理解中心思想…")
                vision_text = llm.analyze_article(article, style, conn, log=cb["log"])
            # 第二步：据此把解说词转成画面提示词（并发生成）
            cb["status"]("正在把解说词转成画面提示词…")
            results, vision_text = llm.generate_prompts(
                article, texts, style, conn, vision_text=vision_text,
                batch=10, log=cb["log"], stop_check=stop.is_set,
                max_workers=self.cfg.get("llm_concurrency", 0),
                pending=todo)
            return (results, vision_text, snapshot, old_prompts)

        self.worker = Worker(task, self)
        self.worker.sig_log.connect(self.log_message)
        self.worker.sig_status.connect(self.status_message)
        self.worker.sig_done.connect(self._on_prompts_done)
        self.worker.sig_error.connect(self._on_prompts_error)
        self._gen_running = True
        self.gen_btn.setEnabled(False)
        self.status_message.emit("AI 正在生成提示词…")
        self.worker.start()
        return True

    def _on_prompts_done(self, payload):
        self._gen_running = False
        if len(payload) == 4:
            results, vision_text, snapshot, old_prompts = payload
        else:                                   # 兼容旧的两元组返回
            results, vision_text = payload
            snapshot = list(self.shots)
            old_prompts = [""] * len(snapshot)
        self.vision = vision_text
        self._vision_key = getattr(self, "_pending_vision_key", None)
        filled = 0
        # 按「镜头对象身份」写回，而不是按行号：
        # 生成期间用户删过/插过行时，results[i] 对应的是任务启动时那一镜，
        # 直接写 self.shots[i] 会把提示词整体错位到别的镜头上。
        alive = {id(s) for s in self.shots}
        for i, shot in enumerate(snapshot):
            if i >= len(results):
                break
            p = results[i]
            if not p or id(shot) not in alive:
                continue
            if shot.prompt != old_prompts[i]:
                continue        # 用户在生成期间手工改过这一条 → 不覆盖他的手改
            shot.prompt = p
            filled += 1
        if len(snapshot) != len(self.shots):
            self._log("提醒：生成期间镜头数发生变化（%d→%d），已按镜头对象对齐写回 %d 条"
                      % (len(snapshot), len(self.shots), filled))
        self._refresh()
        self.gen_btn.setEnabled(True)
        self.vision_btn.setEnabled(True)
        # 体检：本地小模型偶尔夹带分析话术（"这是口播开场"等），提示用户
        hits = llm.find_meta_phrases([s.prompt for s in self.shots])
        if hits:
            brief = "、".join("第%d镜(%s)" % (k, v) for k, v in list(hits.items())[:5])
            self._log("提醒：以下提示词疑似夹带了说明性文字，建议右键「重新生成此条」：%s" % brief)
        # 体检：开头多余的「这是一张××风格的画面」——画质/风格已由统一前缀负责，
        # 这类身份交代句属画蛇添足（自动清洗已尽力去除，仍漏网的在此提示）
        anchors = llm.find_anchor_phrases([s.prompt for s in self.shots])
        if anchors:
            brief = "、".join("第%d镜" % k for k in list(anchors.keys())[:5])
            self._log("提醒：以下提示词开头仍在交代画面身份/风格（与统一风格前缀重复），"
                      "建议删除该句或右键「重新生成此条」：%s" % brief)
        # 体检：结尾多余的「整体呈现××质感、主色调为××」——同样与统一前缀重复
        tails = llm.find_style_tails([s.prompt for s in self.shots])
        if tails:
            brief = "、".join("第%d镜" % k for k in list(tails.keys())[:5])
            self._log("提醒：以下提示词结尾仍在重复整体风格/色调（与统一风格前缀重复），"
                      "建议删除该句或右键「重新生成此条」：%s" % brief)
        # 体检：画面点名了带中文的载体（匾额/对联/告示/竹简/书页…）却没写出其上的中文原文
        missing = llm.find_text_carrier_missing([s.prompt for s in self.shots])
        if missing:
            brief = "、".join("第%d镜(%s)" % (k, v) for k, v in list(missing.items())[:5])
            self._log("提醒：以下镜头出现了带中文的载体但没写出其上的中文原文，"
                      "生图时字会画错，建议右键「重新生成此条」补齐：%s" % brief)
        # 体检：整批偏人物特写（画面主体应是"场景"，人物只是场景里的一分子）
        _prompts_all = [s.prompt for s in self.shots]
        _kinds = llm.find_person_only(_prompts_all)
        if _kinds and len(_kinds) > max(1, len(_prompts_all) // 2):
            brief = "、".join("第%d镜" % k for k in list(_kinds.keys())[:6])
            self._log("提醒：以下镜头以人物外貌起笔、缺少场景交代（画面主体应为场景），"
                      "建议右键「重新生成此条」：%s" % brief)
        # 体检：画面里出现不合时代的现代物件/发型/服装（时代考据失败）
        _modern = llm.find_modern_leaks(_prompts_all)
        if _modern:
            brief = "、".join("第%d镜(%s)" % (k, v) for k, v in list(_modern.items())[:6])
            self._log("提醒：以下镜头出现了不合时代的现代元素，建议右键「重新生成此条」：%s" % brief)
        self.status_message.emit("提示词生成完成，共填充 %d 条" % filled)
        self.prompts_ready.emit()
        QMessageBox.information(
            self, "完成",
            "画面提示词生成完成（%d 条）！\nAI 已先通读全文、理解中心思想，"
            "确保全片风格与内涵统一。\n可双击镜头表修改，然后点「开始生成」。" % filled)

    def _on_prompts_error(self, msg):
        # 只有批量生成会禁用 gen_btn；单条重写/审阅失败时若无条件启用，
        # 会把正在跑的批量生成按钮提前解禁，用户重复点击会导致并发
        if self._gen_running:
            self.gen_btn.setEnabled(True)
            self._gen_running = False
            # 批量生成失败：通知主窗口清除「AI提示词+开始生成」的待自动出片标记，
            # 否则标记残留会让之后任意一次手动生成成功时莫名自动开始出片
            self.flow_failed.emit()
        self.status_message.emit("提示词生成出错")
        # 模型可能已启动，失败也要释放显存
        self.llm_release.emit()
        QMessageBox.critical(self, "出错", "提示词生成出错：%s" % msg)

    def _review_prompts(self):
        """让LLM对比原文和提示词，自行修正有问题的（后台线程，不卡UI）。"""
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "提示", "已有 AI 任务正在运行，请稍候")
            return
        if not self.shots:
            QMessageBox.warning(self, "提示", "没有镜头")
            return
        if not any(s.prompt for s in self.shots):
            QMessageBox.warning(self, "提示", "提示词还没生成")
            return
        self._log("开始审阅全部提示词...")
        # 预先收集所有批次输入（UI线程），LLM调用放后台。
        # 快照镜头对象：审阅期间用户删行时，返回的序号仍要能对回原来那一镜。
        snapshot = list(self.shots)
        batch = 8
        batches = []   # [(start_idx, end_idx, user_text), ...]
        for start in range(0, len(snapshot), batch):
            end = min(start + batch, len(snapshot))
            lines = []
            for i in range(start, end):
                lines.append("%d. 原文:%s" % (i+1, snapshot[i].text))
                lines.append("   提示词:%s" % snapshot[i].prompt)
            batches.append((start, end, "\n".join(lines)))
        sys_p = ("你是提示词审核员。对比原文和提示词，如果提示词与原文不符、不完整、"
                 "包含「这是口播开场/这是交代/暗示…氛围/象征/寓意/画面可以是/用于表现」"
                 "这类分析点评话术、出现「镜头推进、拉近、摇移」等动态词、"
                 "或带「**画面主体**：」「①场景主体：」这类字段标签/问卷格式/markdown符号，请改写。"
                 "改写后的提示词要80～120字、直接描写画面本身的连贯散文，"
                 "维度名称不要出现在输出里，"
                 "画面中的文字载体（匾额、招牌、告示等）要用「」写出具体中文内容。"
                 "只输出JSON数组，格式严格如下（key必须带双引号）："
                 '[{"index":3,"prompt":"修正后的提示词"}]。'
                 "没问题的不要出现在数组里。")
        conn = {"base_url": self.cfg["llm_base"], "key": self.cfg["llm_key"],
                "model": self.cfg["llm_model"]}

        def task(cb, stop):
            if not self._ensure_llm_ready(stop):
                raise RuntimeError("本地模型未能就绪（未启动/启动失败/已取消），详见日志")
            import json as _j
            fixes = {}   # index(0基) -> 新提示词
            for start, end, user_text in batches:
                cb["status"]("正在审阅第%d-%d条提示词…" % (start+1, end))
                txt = llm.chat(conn["base_url"], conn["key"], conn["model"],
                               [{"role": "system", "content": sys_p},
                                {"role": "user", "content": user_text}],
                               max_tokens=4096, temperature=0.3)
                try:
                    t = txt or ""
                    l, r = t.find("["), t.rfind("]")
                    if l >= 0:
                        t = t[l:r+1]
                    items = _j.loads(t)
                    for it in items:
                        fixes[int(it["index"]) - 1] = str(it["prompt"]).strip()
                except Exception as e:
                    cb["log"]("第%d-%d条审阅失败: %s" % (start+1, end, e))
            return (fixes, snapshot)

        self.worker = Worker(task, self)
        self.worker.sig_log.connect(self.log_message)
        self.worker.sig_status.connect(self.status_message)
        self.worker.sig_done.connect(self._on_review_done)
        self.worker.sig_error.connect(self._on_prompts_error)
        self.status_message.emit("AI 正在审阅提示词…")
        self.worker.start()

    def _on_review_done(self, payload):
        # 兼容旧签名（直接传 fixes 字典）
        if isinstance(payload, tuple) and len(payload) == 2:
            fixes, snapshot = payload
        else:
            fixes, snapshot = payload, list(self.shots)
        alive = {id(s) for s in self.shots}
        fixed = 0
        for i, new_p in fixes.items():
            if not (0 <= i < len(snapshot)):
                continue
            shot = snapshot[i]          # 按对象写回，避免删行后整体错位
            if id(shot) not in alive or not new_p:
                continue
            if new_p != shot.prompt:
                shot.prompt = new_p
                fixed += 1
        self._refresh()
        self._log("审阅完成，修正了%d条" % fixed)
        self.status_message.emit("审阅完成，修正 %d 条" % fixed)
        self.llm_release.emit()  # 审阅用完LLM，释放显存
        QMessageBox.information(self, "完成", "审阅完成，修正了%d条提示词" % fixed)

    def _show_vision(self):
        if self.vision:
            VisionDialog(self.vision, self).exec()

    def _log(self, m):
        self.log_message.emit(m)

