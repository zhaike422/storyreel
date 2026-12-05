# -*- coding: utf-8 -*-
"""设置页（可滚动，分组表单）。"""
import os
from PySide6.QtCore import Signal, QObject, QEvent, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGroupBox, QLabel,
    QLineEdit, QPushButton, QComboBox, QSpinBox, QDoubleSpinBox, QCheckBox,
    QFileDialog, QScrollArea, QFrame, QMessageBox, QDialog, QDialogButtonBox,
    QListWidget, QListWidgetItem)


class _NoWheelFilter(QObject):
    """拦截 QSpinBox / QDoubleSpinBox 的鼠标滚轮事件，防止滚动误改数字。"""
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel:
            event.accept()
            return True
        return super().eventFilter(obj, event)

from core import llm
from core import video
from core.comfyui import ComfyUIClient
from core.config import (STYLE_TEMPLATES, save_config, resolve_bonsai_cmd,
                         IMG_WF_NAME, default_out_dir)

# 出片后工程目录（project_<时间戳>/）的保留策略：值为"保留个数"，-1 = 不自动清理
KEEP_PROJECT_VALUES = (-1, 1, 3, 5, 10)
KEEP_PROJECT_LABELS = ("不自动清理", "保留最近 1 次", "保留最近 3 次",
                       "保留最近 5 次", "保留最近 10 次")
from .worker import Worker
from .node_map_dialog import NodeMapDialog

MOTION = [("缓推缓拉交替", "alternate"), ("缓推", "in"),
          ("缓拉", "out"), ("静止", "still")]
TRANS = [("无转场", "none"), ("淡入淡出", "fade"),
         ("黑场过渡", "fadeblack"), ("溶解", "dissolve")]

# 合并阶段的编码器选择。注意：cur_hw 用显示文本反查 index，
# 所以改这里的顺序/文案不会破坏配置读取，但改 value 字符串会影响老配置。
# 默认项「仅 CPU」放首位 —— 2026-10-03 起 GPU 在本机实测会导致整机假死。
HWACCEL_LABELS = [("仅 CPU（稳定性最好，推荐）", "off"),
                 ("自动（有独显就用 GPU，快但本机不稳）", "auto"),
                 ("强制 GPU（失败自动回落 CPU）", "on")]


def _find(labels, value):
    for d, v in labels:
        if v == value:
            return d
    return labels[0][0]


class SettingsTab(QWidget):
    status_message = Signal(str)
    log_message = Signal(str)
    saved = Signal()

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.workers = []
        self._build()
        # 禁用所有数字框的滚轮误触
        self._wheel_filter = _NoWheelFilter(self)
        for w in self.findChildren(QSpinBox) + self.findChildren(QDoubleSpinBox):
            w.installEventFilter(self._wheel_filter)

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(8, 8, 14, 8)

        self._llm(v)
        self._style(v)
        self._comfy(v)
        self._audio_tpl(v)
        self._video(v)
        self._output(v)
        self._subtitle(v)
        self._bgm(v)
        self._overlay(v)
        self._transition(v)
        self._misc(v)
        v.addStretch()

        scroll.setWidget(host)

        # 顶部固定操作栏（始终可见，无需滚动到底部）
        topbar = QFrame()
        topbar.setObjectName("TopBar")
        th = QHBoxLayout(topbar)
        top_save = QPushButton("保存当前设置")
        top_save.setObjectName("Primary")
        top_save.setMinimumWidth(140)
        top_save.clicked.connect(self.save)
        th.addWidget(top_save)
        self.top_hint = QLabel("修改任意项后点此保存；关闭窗口也会自动保存")
        self.top_hint.setObjectName("Hint")
        th.addWidget(self.top_hint)
        th.addStretch()
        outer.addWidget(topbar)

        outer.addWidget(scroll)

    def _section(self, parent, title):
        box = QGroupBox(title)
        form = QFormLayout(box)
        form.setLabelAlignment(form.labelAlignment())
        parent.addWidget(box)
        return form

    # ---------- LLM ----------
    def _llm(self, parent):
        f = self._section(parent, "大语言模型（通读全文、生成视觉总纲与画面提示词）")
        self.llm_preset = QComboBox()
        for k in llm.PRESETS:
            self.llm_preset.addItem(k)
        self.llm_preset.setCurrentText(self.cfg["llm_preset"])
        self.llm_preset.currentTextChanged.connect(self._apply_preset)
        f.addRow("服务商：", self.llm_preset)
        self.llm_model = QLineEdit(self.cfg["llm_model"])
        f.addRow("模型：", self.llm_model)
        self.llm_base = QLineEdit(self.cfg["llm_base"])
        f.addRow("接口地址：", self.llm_base)
        self.llm_key = QLineEdit(self.cfg["llm_key"]); self.llm_key.setEchoMode(QLineEdit.Password)
        f.addRow("API Key：", self.llm_key)
        self.llm_conc = QSpinBox(); self.llm_conc.setRange(0, 16)
        # get(k, default) 只在"键缺失"时用默认值；键存在但为 null/"" 时
        # int(None)/int("") 会抛 TypeError/ValueError → 设置页构造直接失败。
        # 统一补 `or 默认值`（与本文件 306 行的写法保持一致）。
        self.llm_conc.setValue(int(self.cfg.get("llm_concurrency") or 0))
        self.llm_conc.setToolTip(
            "生成提示词时同时发出的批数。0=自动（本地模型 2 路 / 在线 API 6 路）。\n"
            "调大可明显提速，但太大会被服务限流或占满显存。")
        f.addRow("生成并发数：", self.llm_conc)
        brow = QHBoxLayout()
        self.test_llm_btn = QPushButton("测试连接"); self.test_llm_btn.clicked.connect(self._test_llm)
        brow.addWidget(self.test_llm_btn)
        b = QPushButton("启动本地模型"); b.clicked.connect(self._start_bonsai)
        brow.addWidget(b)
        b = QPushButton("卸载本地模型"); b.setObjectName("Danger"); b.clicked.connect(self._stop_bonsai)
        brow.addWidget(b)
        w = QWidget(); w.setLayout(brow)
        f.addRow("", w)

    def _apply_preset(self, name):
        p = llm.PRESETS.get(name, {})
        if p.get("base_url"):
            self.llm_base.setText(p["base_url"])
        if p.get("model"):
            self.llm_model.setText(p["model"])

    # ---------- 风格 ----------
    def _style(self, parent):
        f = self._section(parent, "统一画面风格（全片基调，可留空）")
        self.style_tpl = QComboBox()
        for name, _ in STYLE_TEMPLATES:
            self.style_tpl.addItem(name)
        for i, (n, t) in enumerate(STYLE_TEMPLATES):
            if t == self.cfg["style"]:
                self.style_tpl.setCurrentIndex(i)
        self.style_tpl.currentIndexChanged.connect(self._apply_style)
        f.addRow("风格模板：", self.style_tpl)
        self.style = QLineEdit(self.cfg["style"])
        f.addRow("风格文本：", self.style)
        # 预览按钮
        row = QHBoxLayout()
        self.preview_btn = QPushButton("预览此风格（用Qwen Image 2.1生成示例图）")
        self.preview_btn.setObjectName("Primary")
        self.preview_btn.clicked.connect(self._preview_style)
        row.addWidget(self.preview_btn)
        row.addStretch()
        w = QWidget(); w.setLayout(row)
        f.addRow("", w)

    def _wf_options(self):
        """只列出**磁盘上真实存在**的生图工作流。

        内置清单与实际文件可能脱节（例如 Krea2 的 json 没随包提供），
        用户在设置页选中一个不存在的工作流后，要等到出片时才报
        「系统找不到指定的路径」，极难定位。这里以磁盘为准过滤。
        """
        from core.paths import workflow_path
        opts, missing = [], []
        for label, name in zip(self._wf_items, self._wf_names):
            try:
                hit = os.path.exists(workflow_path(name))
            except Exception:
                hit = False
            (opts if hit else missing).append((label, name))
        if missing:
            self.log_message.emit(
                "提醒：以下生图工作流的文件在 workflows 目录中不存在，"
                "已从下拉中隐藏：%s" % "、".join(n for _l, n in missing))
        return opts or [(self._wf_items[0], IMG_WF_NAME)]

    def _wf_option_names(self):
        return [n for _l, n in getattr(self, "_wf_opts", [])] or list(self._wf_names)

    def _resolve_wf_index(self, name):
        """把 cfg 里的工作流文件名映射到下拉索引。

        旧配置可能存默认名 IMG_WF_NAME（image_qwen_image_2_1_t2i.json，本身是
        50 步工作流）。原实现把未识别的名字一律归到 0（首项=25步），于是界面
        显示「25步」而实跑默认的 50 步工作流 —— 显示与实际不符。
        因此默认名必须归到语义等价的 50 步项；其它未知名字才回落到首项。
        """
        names = self._wf_option_names()
        if name in names:
            return names.index(name)
        if name in ("", IMG_WF_NAME) and "qwen_50_step.json" in names:
            return names.index("qwen_50_step.json")
        return 0

    def _effective_wf_name(self):
        """界面当前选择对应的实际工作流文件名（供预览等不走下拉的地方使用）。"""
        names = self._wf_option_names()
        idx = self._resolve_wf_index(self.cfg.get("img_workflow") or "")
        if 0 <= idx < len(names):
            return names[idx]
        return names[0] if names else ""


    def _on_wf_changed(self, i):
        """用户主动改选择才写回 cfg —— 防止未改动时保存把旧名刷成下拉首项。"""
        self._wf_dirty = True
        names = self._wf_option_names()
        if 0 <= i < len(names):
            self.cfg["img_workflow"] = names[i]

    def _apply_style(self, i):
        t = STYLE_TEMPLATES[i][1]
        self.style.setText(t)

    def _preview_style(self):
        """用当前风格文本生成一张示例图，弹出预览。"""
        self.sync_to_cfg()
        style_text = self.style.text().strip()
        # 固定的测试场景：一个人物在山巅远眺，适合展示各种画风
        scene = "一位古代学者独自站在山巅远眺远方群山，电影级构图，人物剪影与宏大风景"
        full_prompt = (style_text + "，" + scene) if style_text else scene

        self.preview_btn.setEnabled(False)
        self.status_message.emit("正在生成风格预览图…")

        def task(cb, stop):
            from core import workflow_map as wm
            from core.paths import workflow_path
            # 用用户实际选中的生图工作流（原来写死 25 步那个，
            # 选了 50步/krea2 后"预览此风格"仍跑旧工作流）；
            # 配置里若存着一个已不存在/旧默认的工作流名，按与下拉一致的规则归一，
            # 否则会出现"预览跑 25 步、实际出片跑 50 步"的错位
            _wf_name = self._effective_wf_name()
            wf = wm.load_workflow(workflow_path(_wf_name))
            mp = wm.auto_map(wf)
            img_node = mp.get(wm.ROLE_IMAGE_PROMPT)
            if not img_node:
                raise RuntimeError("未能在文生图工作流里找到提示词节点")
            wm.set_node_text(wf, img_node, full_prompt)
            wm.randomize_seeds(wf)
            # 超时调小到 180 秒（原 300 秒会让按钮长时间灰着），并让 ComfyUI 客户端
            # 在轮询中响应 stop，用户取消能及时结束
            client = ComfyUIClient(self.cfg["server"], timeout=180, log=cb["log"])
            outputs = client.run_workflow(wf, stop_event=stop)
            if not outputs["images"]:
                raise RuntimeError("未生成图片")
            if stop is not None and stop.is_set():
                raise RuntimeError("已取消预览")
            import tempfile
            tmp = os.path.join(tempfile.gettempdir(), "style_preview.png")
            client.download_output(outputs["images"][0], tmp)
            return tmp

        def done(path):
            self.preview_btn.setEnabled(True)
            self.status_message.emit("风格预览图已生成")
            dlg = QDialog(self)
            dlg.setWindowTitle("风格预览：%s" % self.style_tpl.currentText())
            dlg.resize(960, 600)
            lay = QVBoxLayout(dlg)
            lbl = QLabel()
            pix = QPixmap(path)
            if not pix.isNull():
                lbl.setPixmap(pix.scaledToWidth(900, Qt.SmoothTransformation))
            else:
                lbl.setText("图片加载失败: %s" % path)
            lay.addWidget(lbl)
            box = QDialogButtonBox(QDialogButtonBox.Close)
            box.rejected.connect(dlg.reject)
            box.accepted.connect(dlg.accept)
            lay.addWidget(box)
            dlg.exec()

        def err(msg):
            self.preview_btn.setEnabled(True)
            self.status_message.emit("预览失败")
            QMessageBox.critical(self, "预览失败", str(msg))

        w = Worker(task, self)
        w.sig_log.connect(self.log_message)
        w.sig_done.connect(done)
        w.sig_error.connect(err)
        self.workers.append(w)
        w.start()

    def _cancel_preview(self):
        """取消正在进行的风格预览（由 Worker 的 stop_event 控制）。"""
        for w in list(self.workers):
            if w.isRunning():
                w.request_stop()

    # ---------- ComfyUI ----------
    def _comfy(self, parent):
        f = self._section(parent, "ComfyUI 引擎")
        self.server = QLineEdit(self.cfg["server"])
        row = QHBoxLayout(); row.addWidget(self.server)
        self.test_conn_btn = QPushButton("测试连接")
        self.test_conn_btn.clicked.connect(self._test_conn); row.addWidget(self.test_conn_btn)
        w = QWidget(); w.setLayout(row)
        f.addRow("服务地址：", w)
        self.bat = QLineEdit(self.cfg["comfy_bat"])
        row2 = QHBoxLayout(); row2.addWidget(self.bat)
        bb = QPushButton("浏览"); bb.clicked.connect(lambda: self._pick_file(self.bat, "批处理 (*.bat)")); row2.addWidget(bb)
        w2 = QWidget(); w2.setLayout(row2)
        f.addRow("启动脚本：", w2)
        self.auto_start = QCheckBox("未运行时点开始自动启动")
        self.auto_start.setChecked(self.cfg["auto_start"])
        f.addRow("", self.auto_start)
        b = QPushButton("工作流节点映射（可视化查看 / 修改）")
        b.clicked.connect(self._open_node_map)
        f.addRow("", b)

    def _open_node_map(self):
        self.sync_to_cfg()
        NodeMapDialog(self.cfg, self).exec()

    # ---------- 配音模板 ----------
    def _audio_tpl(self, parent):
        f = self._section(parent, "配音音频模板（声音克隆参考，留空用工作流内置）")
        self.audio_tpl = QLineEdit(self.cfg["audio_template"])
        # 改完立即写回 cfg（与输出目录/叠加视频同一策略）：防止"换完模板忘保存直接出片"用旧值
        self.audio_tpl.textChanged.connect(self._on_audio_tpl_changed)
        row = QHBoxLayout(); row.addWidget(self.audio_tpl)
        b = QPushButton("浏览"); b.clicked.connect(lambda: self._pick_file(
            self.audio_tpl, "音频 (*.wav *.mp3 *.flac *.m4a)")); row.addWidget(b)
        c = QPushButton("清除"); c.clicked.connect(lambda: self.audio_tpl.setText("")); row.addWidget(c)
        w = QWidget(); w.setLayout(row)
        f.addRow("参考音频：", w)
        self.tts_lang = QComboBox()
        self.tts_lang.addItems(["EN 英语", "ZH 中文", "JA 日语", "ES 西班牙语", "AR 阿拉伯语", "ZH/EN 中英混合"])
        cur_lang = self.cfg.get("tts_lang", "EN")
        idx = 0
        for i in range(self.tts_lang.count()):
            if self.tts_lang.itemText(i).startswith(cur_lang):
                idx = i; break
        self.tts_lang.setCurrentIndex(idx)
        f.addRow("配音语言：", self.tts_lang)
        self.tts_speed = QDoubleSpinBox()
        self.tts_speed.setRange(0.5, 2.0)
        self.tts_speed.setSingleStep(0.05)
        self.tts_speed.setDecimals(2)
        self.tts_speed.setValue(float(self.cfg.get("tts_speed", 1.0) or 1.0))
        self.tts_speed.setToolTip(
            "克隆语音的语速（IndexTTS 原生 duration_factor）：\n"
            "1.0 = 原速；小于 1 加快（如 0.8 快 20%）；大于 1 放慢（如 1.2 慢 20%）")
        f.addRow("克隆语速：", self.tts_speed)

    # ---------- 视频参数 ----------
    def _video(self, parent):
        f = self._section(parent, "视频参数")
        row = QHBoxLayout()
        self.width = QSpinBox(); self.width.setRange(320, 7680); self.width.setValue(self.cfg["width"])
        self.height = QSpinBox(); self.height.setRange(320, 4320); self.height.setValue(self.cfg["height"])
        self.fps = QSpinBox(); self.fps.setRange(1, 120); self.fps.setValue(self.cfg["fps"])
        row.addWidget(self.width); row.addWidget(QLabel("×")); row.addWidget(self.height)
        row.addSpacing(12); row.addWidget(QLabel("帧率")); row.addWidget(self.fps)
        w = QWidget(); w.setLayout(row); f.addRow("分辨率：", w)

        self.motion = QComboBox()
        for d, _ in MOTION:
            self.motion.addItem(d)
        self.motion.setCurrentText(_find(MOTION, self.cfg["motion"]))
        f.addRow("运镜方式：", self.motion)
        self.zoom = QDoubleSpinBox(); self.zoom.setRange(0, 0.5)
        self.zoom.setSingleStep(0.02); self.zoom.setValue(self.cfg["zoom"])
        f.addRow("运镜幅度：", self.zoom)
        self.tail = QDoubleSpinBox(); self.tail.setRange(0, 3)
        # 步长原来 0.2、上限 10 秒：句间留白本是"接缝缓冲"，调到现在这个量级
        # 0.2 的步长会一跳一档（0.4→0.6），且 10 秒上限会诱导用户设出极长空档
        self.tail.setSingleStep(0.1); self.tail.setDecimals(1)
        self.tail.setValue(self.cfg["tail_silence"])
        f.addRow("句间留白(秒)：", self.tail)

        # GPU 硬件编码：合并几百镜时 CPU 要跑十几分钟，独显可快 5~10 倍
        self.hwaccel = QComboBox()
        for label, val in (HWACCEL_LABELS):
            self.hwaccel.addItem(label, val)
        # 注意 _find 返回的是**显示文本**，要用它去列表里取 index，
        # 拿它去 .index() 找值会抛 ValueError
        cur_hw = _find(HWACCEL_LABELS, self.cfg.get("hwaccel", "auto"))
        idx_hw = [i for i, (d, v) in enumerate(HWACCEL_LABELS) if d == cur_hw]
        self.hwaccel.setCurrentIndex(idx_hw[0] if idx_hw else 0)
        f.addRow("叠加/烧字幕编码：", self.hwaccel)

    # ---------- 字幕 ----------
    def _subtitle(self, parent):
        f = self._section(parent, "字幕轨（配音自动生成字幕并烧录，同时输出 SRT）")
        self.sub_enabled = QCheckBox("启用字幕")
        self.sub_enabled.setChecked(self.cfg["subtitle_enabled"])
        f.addRow("", self.sub_enabled)
        self.sub_script = QComboBox()
        self.sub_script.addItems(["简体中文（微软雅黑）", "繁体中文（微軟正黑體）"])
        self.sub_script.setCurrentIndex(
            1 if self.cfg.get("subtitle_script", "simplified") == "traditional" else 0)
        f.addRow("字幕字体：", self.sub_script)
        self.sub_size = QSpinBox(); self.sub_size.setRange(10, 60); self.sub_size.setValue(self.cfg["subtitle_size"])
        f.addRow("字号：", self.sub_size)
        self.sub_outline = QSpinBox(); self.sub_outline.setRange(0, 5); self.sub_outline.setValue(self.cfg["subtitle_outline"])
        f.addRow("描边粗细：", self.sub_outline)
        self.sub_margin_v = QSpinBox(); self.sub_margin_v.setRange(0, 400)
        self.sub_margin_v.setValue(int(self.cfg.get("subtitle_margin_v") or 56))
        self.sub_margin_v.setToolTip("字幕距画面底部的像素；越大字幕越靠上，越小越贴底")
        f.addRow("字幕上下位置(px)：", self.sub_margin_v)

    # ---------- BGM ----------
    def _bgm(self, parent):
        f = self._section(parent, "背景音乐 BGM")
        self.bgm_path = QLineEdit(self.cfg["bgm_path"])
        # 改完立即写回 cfg（与输出目录/叠加视频同一策略）
        self.bgm_path.textChanged.connect(self._on_bgm_path_changed)
        row = QHBoxLayout(); row.addWidget(self.bgm_path)
        b = QPushButton("浏览"); b.clicked.connect(lambda: self._pick_file(
            self.bgm_path, "音频 (*.mp3 *.wav *.flac *.m4a *.aac)")); row.addWidget(b)
        c = QPushButton("清除"); c.clicked.connect(lambda: self.bgm_path.setText("")); row.addWidget(c)
        w = QWidget(); w.setLayout(row); f.addRow("音乐文件：", w)
        self.bgm_vol = QDoubleSpinBox(); self.bgm_vol.setRange(0, 1)
        self.bgm_vol.setSingleStep(0.02); self.bgm_vol.setValue(self.cfg["bgm_volume"])
        f.addRow("音量：", self.bgm_vol)
        self.bgm_loop = QCheckBox("循环并铺满全片")
        self.bgm_loop.setChecked(self.cfg["bgm_loop"])
        f.addRow("", self.bgm_loop)

    # ---------- 透明视频叠加 ----------
    def _overlay(self, parent):
        f = self._section(parent, "透明视频叠加（水印 / 角标 / 烟雾 / 光效等，带 alpha 通道的视频循环叠加全片）")
        self.ov_enabled = QCheckBox("启用叠加")
        self.ov_enabled.setChecked(bool(self.cfg.get("overlay_enabled", False)))
        self.ov_enabled.setToolTip("选中视频库里的条目会自动勾选；取消勾选则本次出片不叠加")
        # 勾选状态立即写回 cfg，避免"改完忘保存直接出片用旧值"
        self.ov_enabled.toggled.connect(self._on_overlay_toggled)
        f.addRow("", self.ov_enabled)

        # 叠加视频库：可添加多个，选中哪个就用哪个
        f.addRow("叠加视频库（点选即使用）：", self._overlay_library_row())

        self.ov_opacity = QDoubleSpinBox(); self.ov_opacity.setRange(0, 1)
        self.ov_opacity.setSingleStep(0.05)
        self.ov_opacity.setValue(float(self.cfg.get("overlay_opacity") or 1.0))
        self.ov_opacity.setToolTip("0=完全透明（看不见），1=完全不透明；0.3~0.6 常用于淡雅光效")
        f.addRow("不透明度：", self.ov_opacity)

        self.ov_scale = QDoubleSpinBox(); self.ov_scale.setRange(0.1, 1.0)
        self.ov_scale.setSingleStep(0.05)
        self.ov_scale.setValue(float(self.cfg.get("overlay_scale") or 1.0))
        self.ov_scale.setToolTip("相对成片尺寸的缩放：1.0=原样铺满，0.3=缩到三成（适合角标）")
        f.addRow("缩放比例：", self.ov_scale)

        self.ov_pos = QComboBox()
        for _v, _label in video.OVERLAY_POS_LABELS:
            self.ov_pos.addItem(_label)
        _cur_pos = self.cfg.get("overlay_pos", "center")
        self.ov_pos.setCurrentIndex(
            next((i for i, (v, _l) in enumerate(video.OVERLAY_POS_LABELS) if v == _cur_pos), 0))
        f.addRow("叠加位置：", self.ov_pos)

        self.ov_loop_mode = QComboBox()
        for _v, _label in video.OVERLAY_LOOP_LABELS:
            self.ov_loop_mode.addItem(_label)
        _cur_mode = video._overlay_loop_mode(self.cfg)
        self.ov_loop_mode.setCurrentIndex(
            next((i for i, (v, _l) in enumerate(video.OVERLAY_LOOP_LABELS) if v == _cur_mode), 0))
        f.addRow("循环方式：", self.ov_loop_mode)

    def _overlay_library_row(self):
        """叠加视频库：左侧列表 + 右侧 添加/移除 按钮。"""
        self._probe_workers = []      # 后台探测线程引用（防止被 GC 提前回收）
        host = QWidget(); h = QHBoxLayout(host); h.setContentsMargins(0, 0, 0, 0)
        self.ov_list = QListWidget()
        self.ov_list.setSelectionMode(QListWidget.SingleSelection)
        self.ov_list.setMinimumHeight(72)
        self.ov_list.setToolTip("双击条目或选中后由「启用叠加」控制是否使用；条目标注了是否带透明通道")
        for p in (self.cfg.get("overlay_list") or []):
            self._overlay_add_item(p)
        self.ov_list.itemSelectionChanged.connect(self._on_overlay_selected)
        h.addWidget(self.ov_list, 1)

        side = QWidget(); v = QVBoxLayout(side); v.setContentsMargins(0, 0, 0, 0)
        b_add = QPushButton("添加视频…")
        b_add.clicked.connect(self._overlay_add_files)
        b_del = QPushButton("移除选中")
        b_del.clicked.connect(self._overlay_remove_selected)
        v.addWidget(b_add); v.addWidget(b_del); v.addStretch()
        h.addWidget(side)

        # 旧配置里已有选中文件 → 高亮它。
        # 必须屏蔽信号：setCurrentRow 会同步触发 itemSelectionChanged →
        # _on_overlay_selected（"选中即启用"），会把用户上次特意取消的
        # 「启用叠加」在每次打开设置页时又悄悄勾上。
        cur = self.cfg.get("overlay_path", "")
        if cur:
            self.ov_list.blockSignals(True)
            try:
                for i in range(self.ov_list.count()):
                    if self.ov_list.item(i).data(Qt.UserRole) == cur:
                        self.ov_list.setCurrentRow(i)
                        break
            finally:
                self.ov_list.blockSignals(False)
        # 透明通道/帧率放后台探测后回填（跑 ffmpeg -i 会阻塞界面）
        QTimer.singleShot(0, self._overlay_probe_async)
        return host

    def _overlay_add_item(self, path):
        """往列表加一条（只放文件名；标注由后台探测回填）。"""
        it = QListWidgetItem(os.path.basename(path))
        it.setData(Qt.UserRole, path)
        it.setToolTip(path)
        self.ov_list.addItem(it)

    def _overlay_probe_async(self):
        """后台探测「是否带透明通道 + 帧率」并回填条目标注。

        探测要跑 ffmpeg -i（每个文件约 0.1-0.3 秒）。此前在 GUI 线程同步执行：
        设置页里存了几个叠加素材，点开「参数设置」就要卡好几秒；多选添加时直接假死。
        """
        self._probe_workers = [w for w in self._probe_workers if w.isRunning()]
        targets = []
        for i in range(self.ov_list.count()):
            it = self.ov_list.item(i)
            if it is not None:
                targets.append((i, it.data(Qt.UserRole)))
        if not targets:
            return

        def task(cb, stop):
            out = {}
            for i, p in targets:
                try:
                    out[i] = (bool(video.has_alpha(p)), video._probe_fps(p))
                except Exception:
                    out[i] = (False, None)
            return out

        w = Worker(task, self)
        w.sig_done.connect(self._on_overlay_probe_done)
        self._probe_workers.append(w)
        w.start()

    def _on_overlay_probe_done(self, results):
        for i, pair in (results or {}).items():
            it = self.ov_list.item(i)
            if it is None:
                continue
            alpha, fps = pair
            tag = "✓ 透明通道" if alpha else "⚠ 无透明通道"
            if fps:
                tag += " · %.0ffps" % fps
            it.setText("%s   [%s]" % (os.path.basename(it.data(Qt.UserRole)), tag))

    def _overlay_add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择带透明通道的视频（可多选）", "",
            "视频 (*.mov *.webm *.mp4 *.mkv *.avi)")
        if not paths:
            return
        lst = list(self.cfg.get("overlay_list") or [])
        added = []
        for p in paths:
            p = os.path.normpath(p)
            if p not in lst:
                lst.append(p)
                self._overlay_add_item(p)
                added.append(p)
        self.cfg["overlay_list"] = lst
        # 选中新加的最后一个条目（用户刚选的，多半就是想用的那个），省一步点击
        if added:
            for i in range(self.ov_list.count()):
                if self.ov_list.item(i).data(Qt.UserRole) == added[-1]:
                    self.ov_list.setCurrentRow(i)
                    break
            self._overlay_probe_async()   # 只探测新加的，避免整库重跑 ffmpeg
        elif self.ov_list.currentRow() < 0 and self.ov_list.count():
            self.ov_list.setCurrentRow(0)

    def _overlay_remove_selected(self):
        row = self.ov_list.currentRow()
        if row < 0:
            return
        it = self.ov_list.takeItem(row)
        p = it.data(Qt.UserRole)
        lst = [x for x in (self.cfg.get("overlay_list") or []) if x != p]
        self.cfg["overlay_list"] = lst
        if self.cfg.get("overlay_path") == p:
            self.cfg["overlay_path"] = ""
        # 库空了就顺手关掉启用开关，避免"开着但没素材"的悬空状态
        if not lst:
            self.ov_enabled.setChecked(False)

    def _on_overlay_toggled(self, on):
        """开关立即写回 cfg。"""
        self.cfg["overlay_enabled"] = bool(on)

    def _on_overlay_selected(self):
        """选中即写回 cfg 并自动勾选「启用叠加」。

        用户的心智是"我选了文件就是要用它"——早期版本要求额外勾一次启用（且默认关闭），
        导致选了 smoke.mov 却没勾启用、出片时叠加被静默跳过。这里选中即视为启用；
        确实不想用时，手动取消勾选即可（勾选状态同样立即写回）。
        """
        it = self.ov_list.currentItem()
        path = it.data(Qt.UserRole) if it else ""
        self.cfg["overlay_path"] = path
        if path and not self.ov_enabled.isChecked():
            self.ov_enabled.setChecked(True)      # 触发 toggled → 写回 cfg["overlay_enabled"]=True

    # ---------- 输出目录 ----------
    def _output(self, parent):
        f = self._section(parent, "输出目录")
        row = QHBoxLayout()
        self.out_dir_edit = QLineEdit(self.cfg.get("out_dir", ""))
        self.out_dir_edit.textChanged.connect(self._on_out_dir_changed)
        row.addWidget(self.out_dir_edit)
        b = QPushButton("浏览"); b.clicked.connect(self._pick_out)
        row.addWidget(b)
        w = QWidget(); w.setLayout(row)
        f.addRow("成片保存到：", w)

        # 每次出片都会在输出目录建 project_<时间戳>/（内含 audio/images/segments
        # 三套中间文件，几十上百个）。旧版本从不清理，输出目录会越堆越多，
        # 而默认输出目录恰好是桌面 → 桌面被工程目录淹没。
        self.keep_projects = QComboBox()
        self.keep_projects.addItems(list(KEEP_PROJECT_LABELS))
        self.keep_projects.setCurrentIndex(self._resolve_keep_index())
        self.keep_projects.currentIndexChanged.connect(self._on_keep_changed)
        f.addRow("工程目录保留：", self.keep_projects)
        tip = QLabel("出片后自动清理输出目录里更旧的工程文件夹（中间素材），"
                     "只保留最近几次；成片 mp4 不受影响。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#888;")
        f.addRow(tip)

    def _pick_out(self):
        from PySide6.QtWidgets import QFileDialog
        d = QFileDialog.getExistingDirectory(self, "选择输出目录", self.out_dir_edit.text())
        if d:
            self.out_dir_edit.setText(d)

    def _on_out_dir_changed(self, text):
        """输出目录立即写回 cfg：主窗口「开始生成」「保存快照」都会直接读 cfg["out_dir"]，
        若等点「保存设置」才写，用户改完目录直接点出片会仍写旧目录。"""
        # 空串也要写回：否则界面显示为空、cfg 里还留着旧目录，
        # 用户以为清掉了，出片却仍写进旧目录（找不到文件）
        self.cfg["out_dir"] = (text or "").strip()

    def _resolve_keep_index(self):
        """把 cfg 里的 keep_projects 映射到下拉索引（非预设值就近归位）。"""
        try:
            v = int(self.cfg.get("keep_projects", 3))
        except (TypeError, ValueError):
            v = 3
        if v in KEEP_PROJECT_VALUES:
            return KEEP_PROJECT_VALUES.index(v)
        return min(range(len(KEEP_PROJECT_VALUES)),
                   key=lambda i: abs(KEEP_PROJECT_VALUES[i] - v))

    def _on_keep_changed(self, idx):
        """立即写回 cfg：出片收尾时直接读它决定清理几个旧工程目录。"""
        if 0 <= idx < len(KEEP_PROJECT_VALUES):
            self.cfg["keep_projects"] = KEEP_PROJECT_VALUES[idx]

    def _on_audio_tpl_changed(self, text):
        """配音模板立即写回 cfg：出片的 TTS 阶段直接读 cfg["audio_template"]，
        若等点「保存设置」才写，用户换完模板直接出片会用旧模板（甚至旧模板已失效导致 400）。"""
        self.cfg["audio_template"] = (text or "").strip()

    def _on_bgm_path_changed(self, text):
        """BGM 路径立即写回 cfg：出片混音阶段直接读 cfg["bgm_path"]，避免改完忘保存。"""
        self.cfg["bgm_path"] = (text or "").strip()

    # ---------- 转场 ----------
    def _transition(self, parent):
        f = self._section(parent, "镜头转场")
        self.trans = QComboBox()
        for d, _ in TRANS:
            self.trans.addItem(d)
        self.trans.setCurrentText(_find(TRANS, self.cfg["transition"]))
        f.addRow("转场方式：", self.trans)
        self.trans_dur = QDoubleSpinBox(); self.trans_dur.setRange(0.1, 3)
        self.trans_dur.setSingleStep(0.1); self.trans_dur.setValue(self.cfg["transition_dur"])
        f.addRow("转场时长：", self.trans_dur)

    # ---------- 其他 ----------
    def _misc(self, parent):
        f = self._section(parent, "其他")
        self.timeout = QSpinBox(); self.timeout.setRange(30, 7200); self.timeout.setValue(self.cfg["timeout"])
        f.addRow("单任务超时(秒)：", self.timeout)

        # 工作流选择（wf_items 与 wf_names 必须严格一一对应，顺序即索引）
        from core.config import IMG_WF_NAME
        self._wf_items = ["Qwen Image 2.1 25步", "Qwen Image 2.1 50步",
                          "Qwen Image 2.1 6步（极速）", "Qwen Image 2512（2步）",
                          "Krea2（6步）"]
        self._wf_names = ["qwen_25_step.json", "qwen_50_step.json",
                          "qwen_6_step.json", "qwen_image_2512.json",
                          "krea2.json"]
        self._wf_opts = self._wf_options()          # 以磁盘为准过滤掉缺失项
        self.img_wf = QComboBox()
        self.img_wf.addItems([_l for _l, _n in self._wf_opts])
        cur_wf = self.cfg.get("img_workflow", IMG_WF_NAME)
        self.img_wf.setCurrentIndex(self._resolve_wf_index(cur_wf))
        # 显示与配置强制对齐：若 cfg 里的名字不在下拉里（且不是等价映射的旧默认名），
        # 就把 cfg 改成下拉真正显示的那一项，避免"界面写 25 步、实际跑 50 步"这类错位
        _names_now = self._wf_option_names()
        _idx_now = self.img_wf.currentIndex()
        self._wf_dirty = False   # 仅当用户真的动了下拉才写回，防止"只保存就换工作流"
        if 0 <= _idx_now < len(_names_now) and _names_now[_idx_now] != cur_wf \
                and cur_wf != IMG_WF_NAME:
            self.cfg["img_workflow"] = _names_now[_idx_now]
            self._wf_dirty = True
        self.img_wf.currentIndexChanged.connect(self._on_wf_changed)
        f.addRow("生图模型：", self.img_wf)
        # 分辨率
        self.img_mp = QComboBox()
        self.img_mp.addItems(["0.5MP（快）", "1.0MP（标清）", "1.5MP（高清）", "2.0MP（超清）"])
        cur_mp = float(self.cfg.get("img_mp") or 1.0)
        mp_map = {0.5: 0, 1.0: 1, 1.5: 2, 2.0: 3}
        self.img_mp.setCurrentIndex(mp_map.get(cur_mp, 1))
        f.addRow("分辨率：", self.img_mp)
        # 横竖屏
        self.img_orient = QComboBox()
        self.img_orient.addItems(["横屏16:9", "竖屏9:16"])
        cur_o = self.cfg.get("img_orient", "横屏")
        self.img_orient.setCurrentIndex(0 if cur_o == "横屏" else 1)
        f.addRow("画幅：", self.img_orient)
        self.after_done = QComboBox()
        self.after_done.addItems(["不操作", "完成后自动关机", "完成后自动休眠"])
        cur_action = self.cfg.get("after_done_action", "none")
        idx = {"none": 0, "shutdown": 1, "hibernate": 2}.get(cur_action, 0)
        self.after_done.setCurrentIndex(idx)
        f.addRow("生成完毕：", self.after_done)
        self.free_cache = QCheckBox("每个镜头后清理缓存 / 显存")
        self.free_cache.setChecked(self.cfg["free_cache"])
        f.addRow("", self.free_cache)
        self.rand_seed = QCheckBox("每张图随机种子")
        self.rand_seed.setChecked(self.cfg["random_seed"])
        f.addRow("", self.rand_seed)
        self.skip = QCheckBox("跳过已完成镜头（断点续跑）")
        self.skip.setChecked(self.cfg["skip_done"])
        f.addRow("", self.skip)

    # ---------------- 工具 ----------------
    def _pick_file(self, var, flt):
        start = os.path.dirname(var.text().strip()) if var.text().strip() else ""
        p, _ = QFileDialog.getOpenFileName(self, "选择文件", start, flt)
        if p:
            var.setText(p)

    def _run_worker(self, task, on_done, btn=None):
        """跑一个后台 Worker。btn 传入时测试期间禁用，结束/出错复原；
        Worker 结束后从 self.workers 移除，避免长时间运行持续累积线程对象。"""
        if btn is not None:
            btn.setEnabled(False)
        w = Worker(task, self)
        w.sig_log.connect(self.log_message)
        w.sig_done.connect(on_done)
        w.sig_error.connect(lambda m: QMessageBox.critical(self, "出错", str(m)))

        def _cleanup(*_a):
            if btn is not None:
                btn.setEnabled(True)
            try:
                self.workers.remove(w)
            except ValueError:
                pass
        w.sig_done.connect(_cleanup)
        w.sig_error.connect(_cleanup)

        self.workers.append(w)
        w.start()

    def _test_llm(self):
        self.status_message.emit("正在测试模型…")
        conn = {"base_url": self.llm_base.text(), "key": self.llm_key.text(),
                "model": self.llm_model.text()}
        def task(cb, stop):
            return llm.chat(conn["base_url"], conn["key"], conn["model"],
                            [{"role": "user", "content": "只回复两个字：正常"}],
                            max_tokens=20)
        def done(c):
            self.status_message.emit("模型连接成功")
            QMessageBox.information(self, "成功",
                                    "模型连接成功！返回: %s" % (c or "")[:40])
        self._run_worker(task, done, btn=self.test_llm_btn)

    def _start_bonsai(self):
        from core import bonsai
        cmd = resolve_bonsai_cmd(self.cfg)
        if not cmd:
            QMessageBox.warning(
                self, "提示",
                "找不到本地模型启动脚本。\n"
                "请在下方「本地模型启动脚本」里填入实际路径，例如：\n"
                "C:\\AI\\bonsai-mtp\\最终版.cmd")
            return
        self.status_message.emit("正在启动本地模型，进度见弹出的CMD窗口…")
        self.log_message.emit("启动本地模型: %s" % cmd)
        try:
            bonsai.start_server(cmd)
        except Exception as e:
            self.log_message.emit("启动失败: %s" % e)
            QMessageBox.warning(self, "启动失败",
                                "启动脚本执行失败：%s" % e)
            return
        QMessageBox.information(self, "已启动",
            "已弹出 CMD 窗口启动本地模型（约 30-60 秒）。\n"
            "窗口内可看到加载进度，以及每次生成请求的输出速度（tokens/s）。\n"
            "加载完成后点「测试连接」确认可用。")

    def _stop_bonsai(self):
        from core import bonsai
        model_ok, _ = bonsai.unload_server()
        if model_ok:
            self.status_message.emit("本地模型已卸载，GPU 已释放")
            self.log_message.emit("本地模型已卸载")
            QMessageBox.information(self, "完成", "本地模型已卸载，GPU 显存已释放。")
        else:
            QMessageBox.information(self, "提示", "未发现运行中的本地模型。")

    def _test_conn(self):
        self.status_message.emit("正在测试连接…")
        server = self.server.text()
        def task(cb, stop):
            return ComfyUIClient(server, log=lambda m: None).test_connection()
        def done(ver):
            self.status_message.emit("连接成功")
            QMessageBox.information(self, "成功", "ComfyUI 连接成功！版本 %s" % ver)
        self._run_worker(task, done, btn=self.test_conn_btn)

    # ---------------- 同步 / 保存 ----------------
    def sync_to_cfg(self):
        c = self.cfg
        c["llm_preset"] = self.llm_preset.currentText()
        c["llm_base"] = self.llm_base.text().strip()
        c["llm_key"] = self.llm_key.text()
        c["llm_model"] = self.llm_model.text().strip()
        c["llm_concurrency"] = self.llm_conc.value()
        c["style"] = self.style.text()
        c["server"] = self.server.text().strip()
        c["comfy_bat"] = self.bat.text().strip()
        c["auto_start"] = self.auto_start.isChecked()
        c["audio_template"] = self.audio_tpl.text().strip()
        c["tts_lang"] = self.tts_lang.currentText().split(" ")[0]
        c["tts_speed"] = round(self.tts_speed.value(), 2)
        c["width"] = self.width.value(); c["height"] = self.height.value()
        c["fps"] = self.fps.value()
        c["motion"] = dict(MOTION)[self.motion.currentText()]
        c["zoom"] = self.zoom.value(); c["tail_silence"] = self.tail.value()
        c["hwaccel"] = self.hwaccel.currentData()
        c["subtitle_enabled"] = self.sub_enabled.isChecked()
        c["subtitle_script"] = "traditional" if self.sub_script.currentIndex() == 1 else "simplified"
        c["subtitle_size"] = self.sub_size.value()
        c["subtitle_outline"] = self.sub_outline.value()
        c["subtitle_margin_v"] = self.sub_margin_v.value()
        c["bgm_path"] = self.bgm_path.text().strip()
        c["bgm_volume"] = self.bgm_vol.value(); c["bgm_loop"] = self.bgm_loop.isChecked()
        c["overlay_list"] = list(self.cfg.get("overlay_list") or [])
        _ov_it = self.ov_list.currentItem()
        c["overlay_path"] = _ov_it.data(Qt.UserRole) if _ov_it else ""
        c["overlay_enabled"] = self.ov_enabled.isChecked()
        c["overlay_opacity"] = round(self.ov_opacity.value(), 3)
        c["overlay_scale"] = round(self.ov_scale.value(), 3)
        c["overlay_pos"] = video.OVERLAY_POS_LABELS[self.ov_pos.currentIndex()][0]
        c["overlay_loop_mode"] = video.OVERLAY_LOOP_LABELS[self.ov_loop_mode.currentIndex()][0]
        c["overlay_loop"] = c["overlay_loop_mode"] != "once"   # 旧字段兼容
        c["transition"] = dict(TRANS)[self.trans.currentText()]
        c["transition_dur"] = self.trans_dur.value()
        c["timeout"] = self.timeout.value()
        # 只在用户真的改过生图模型下拉时才写回；否则保持 cfg 原值
        # （否则"未改动直接保存"会把默认工作流名冲成下拉首项 qwen_25_step.json）
        if getattr(self, "_wf_dirty", False):
            self._on_wf_changed(self.img_wf.currentIndex())
        # 不再用 `or 旧值` 回落——空就写空，由 save() 统一兜底到桌面，
        # 保证"界面显示"与"实际配置"永远一致
        c["out_dir"] = self.out_dir_edit.text().strip()
        mp_vals = [0.5, 1.0, 1.5, 2.0]
        c["img_mp"] = mp_vals[self.img_mp.currentIndex()]
        c["img_orient"] = "横屏" if self.img_orient.currentIndex() == 0 else "竖屏"
        c["after_done_action"] = ["none", "shutdown", "hibernate"][self.after_done.currentIndex()]
        c["free_cache"] = self.free_cache.isChecked()
        c["random_seed"] = self.rand_seed.isChecked()
        c["skip_done"] = self.skip.isChecked()

    def save(self):
        try:
            self.sync_to_cfg()
            import os
            # 输出目录兜底：为空则落到文档下的专用目录，避免 makedirs("") 抛
            # FileNotFoundError（旧版回落到桌面，导致每次出片的工程目录堆在桌面）
            out_dir = (self.cfg.get("out_dir") or "").strip()
            if not out_dir:
                out_dir = default_out_dir()
                self.cfg["out_dir"] = out_dir
                self.out_dir_edit.setText(out_dir)
            os.makedirs(out_dir, exist_ok=True)
            save_config(self.cfg)
            import datetime
            ts = datetime.datetime.now().strftime("%H:%M:%S")
            self.top_hint.setText("设置已保存（%s）" % ts)
            self.status_message.emit("设置已保存")
            self.saved.emit()
        except Exception as e:
            QMessageBox.critical(self, "保存失败", "请检查各项输入：%s" % e)

