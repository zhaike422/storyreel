# -*- coding: utf-8 -*-
"""主窗口：菜单栏 + 左侧导航 + 内容区 + 右侧日志 + 底部状态栏。"""
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QLabel, QProgressBar, QPlainTextEdit, QMessageBox,
    QSplitter, QFrame,
    QStackedWidget, QStyle)

from core.config import save_config, resolve_bonsai_cmd, default_out_dir
from core.pipeline import BuildPipeline, regen_shot
from core.app_logger import set_ui_sink
from .content_tab import ContentTab
from .settings_tab import SettingsTab
from .worker import Worker
from .nav_rail import NavRail
from .command_palette import CommandPalette


class MainWindow(QMainWindow):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.worker = None
        self._auto_after_prompts = False
        self._commands = []  # 命令面板用的命令表
        self.setWindowTitle("纪录片自动生成器")
        self.resize(1440, 900)
        self.setMinimumSize(1120, 720)
        self._build_status_bar()
        self._build()
        self._build_menu_bar()
        self._autoload_last()

    def _autoload_last(self):
        """启动时自动加载最近一次保存的快照。"""
        import json, glob
        out = self.cfg.get("out_dir", "")
        if not out:
            return
        snap_dir = os.path.join(out, "_snapshots")
        if not os.path.isdir(snap_dir):
            return
        snaps = sorted(glob.glob(os.path.join(snap_dir, "shots_*.json")))
        if not snaps:
            return
        try:
            with open(snaps[-1], "r", encoding="utf-8") as f:
                data = json.load(f)
            # 恢复表格
            from core.models import Shot
            self.content.shots = [Shot.from_dict(s) for s in data.get("shots", [])]
            self.content._refresh()
            self.append_log("已自动恢复上次保存的 %d 个镜头" % len(self.content.shots))
        except Exception as e:
            self.append_log("自动恢复失败: %s" % e)

    # ================= 主布局 =================
    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---------- 顶部命令条 ----------
        topbar = QFrame()
        topbar.setObjectName("TopBar")
        tb = QHBoxLayout(topbar)
        tb.setContentsMargins(12, 8, 12, 8)
        tb.setSpacing(8)

        # 1) 生成
        self.start_btn = QPushButton("开始生成")
        self.start_btn.setObjectName("Primary")
        self.start_btn.setToolTip("按当前分镜表直接出片（Ctrl+R）")
        self.start_btn.clicked.connect(self._start)
        tb.addWidget(self.start_btn)

        self.stop_btn = QPushButton("停止")
        self.stop_btn.setObjectName("Danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.setToolTip("在当前镜头结束后停止，并合并已完成的镜头（Ctrl+.）")
        self.stop_btn.clicked.connect(self._stop)
        tb.addWidget(self.stop_btn)

        self.unload_btn = QPushButton("卸载LLM")
        self.unload_btn.setObjectName("Danger")
        self.unload_btn.setToolTip("关闭本地大模型并释放显存（提示词生成完成后也会自动卸载）")
        self.unload_btn.clicked.connect(self._unload_bonsai)
        tb.addWidget(self.unload_btn)

        # 完成后关机：勾上就写 cfg["after_done_action"]，出片/合并全部完成时下发命令。
        # 关机命令在弹任何对话框之前下发（否则用户不在电脑前、对话框没人点，
        # 关机永远不会执行）。
        self.poweroff_btn = QPushButton("完成后关机")
        self.poweroff_btn.setObjectName("Danger")
        self.poweroff_btn.setCheckable(True)
        self.poweroff_btn.setChecked(
            (self.cfg.get("after_done_action") or "none") == "shutdown")
        self.poweroff_btn.setToolTip(
            "勾选后：每次出片（或重新合并）全部完成时，60 秒后自动关机。\n"
            "取消关机：在命令行执行 shutdown /a")
        self.poweroff_btn.toggled.connect(self._on_poweroff_toggled)
        tb.addWidget(self.poweroff_btn)

        tb.addWidget(self._sep())

        # 3) 常用工具
        save_btn = QPushButton("保存")
        save_btn.setToolTip("保存设置与当前分镜表（快照，Ctrl+S）")
        save_btn.clicked.connect(self._save_info)
        tb.addWidget(save_btn)

        out_btn = QPushButton("输出目录")
        out_btn.setToolTip("打开成片输出目录")
        out_btn.clicked.connect(self._open_out)
        tb.addWidget(out_btn)

        tb.addStretch()

        # 4) 命令面板入口
        self.cmd_btn = QPushButton("搜索命令     Ctrl+K")
        self.cmd_btn.setObjectName("CommandBtn")
        self.cmd_btn.setToolTip("打开命令面板，搜索并执行任意功能")
        self.cmd_btn.clicked.connect(self.open_palette)
        tb.addWidget(self.cmd_btn)

        tb.addWidget(self._sep())

        # 5) 视图开关
        self.toggle_panel_btn = QPushButton("控制面板")
        self.toggle_panel_btn.setObjectName("Toggle")
        self.toggle_panel_btn.setCheckable(True)
        self.toggle_panel_btn.setChecked(True)
        self.toggle_panel_btn.setToolTip("显示 / 隐藏内容页左侧控制面板（Ctrl+1）")
        self.toggle_panel_btn.clicked.connect(self._toggle_panel)
        tb.addWidget(self.toggle_panel_btn)

        self.toggle_log_btn = QPushButton("运行日志")
        self.toggle_log_btn.setObjectName("Toggle")
        self.toggle_log_btn.setCheckable(True)
        self.toggle_log_btn.setChecked(True)
        self.toggle_log_btn.setToolTip("显示 / 隐藏右侧运行日志（Ctrl+2）")
        self.toggle_log_btn.clicked.connect(self._toggle_log)
        tb.addWidget(self.toggle_log_btn)

        root.addWidget(topbar)

        # ---------- 主体：左导航 + 内容栈 + 右日志 ----------
        body = QSplitter(Qt.Horizontal)
        body.setChildrenCollapsible(False)

        # 左导航栏
        st = self.style()
        self.nav = NavRail([
            ("内容分镜", st.standardIcon(QStyle.SP_FileDialogDetailedView)),
            ("参数设置", st.standardIcon(QStyle.SP_FileDialogContentsView)),
        ])
        body.addWidget(self.nav)

        # 内容栈
        self.content = ContentTab(self.cfg)
        self.settings = SettingsTab(self.cfg)
        self.stack = QStackedWidget()
        self.stack.setObjectName("MainStack")
        self.stack.addWidget(self.content)
        self.stack.addWidget(self.settings)
        holder = QFrame()
        holder.setObjectName("ContentHolder")
        hv = QVBoxLayout(holder)
        hv.setContentsMargins(10, 10, 10, 10)
        hv.addWidget(self.stack)
        body.addWidget(holder)

        # 右日志
        self.right = QFrame()
        self.right.setObjectName("LogPanel")
        rv = QVBoxLayout(self.right)
        rv.setContentsMargins(10, 8, 10, 10)
        rv.setSpacing(6)
        log_title = QLabel("运行日志")
        log_title.setObjectName("PanelTitle")
        rv.addWidget(log_title)
        self.log = QPlainTextEdit(); self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        rv.addWidget(self.log)
        body.addWidget(self.right)

        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 5)
        body.setStretchFactor(2, 1)
        body.setSizes([104, 1080, 320])
        self.right.setMinimumWidth(240)
        self.right.setMaximumWidth(460)
        root.addWidget(body, 1)

        # 接线
        self.nav.changed.connect(self.stack.setCurrentIndex)
        self.content.regen_shot.connect(self._regen_one)
        self.content.remux.connect(self._remux_only)
        self.content.prompts_ready.connect(self._on_prompts_ready)
        self.content.llm_release.connect(self._release_llm)
        self.content.auto_flow.connect(self._on_auto_flow)
        self.content.start_direct.connect(self._on_start_direct)
        self.content.flow_failed.connect(self._on_flow_failed)
        self.content.shots_changed.connect(self._update_count)
        self.content.status_message.connect(self.status.setText)
        self.content.log_message.connect(self.append_log)
        self.settings.status_message.connect(self.status.setText)
        self.settings.log_message.connect(self.append_log)
        self.settings.saved.connect(self._sync_poweroff_btn)
        set_ui_sink(lambda lvl, m: self.append_log(m))

    def _sep(self):
        f = QFrame()
        f.setFixedWidth(1)
        f.setFixedHeight(22)
        f.setStyleSheet("background:#e2e8f0; border:none;")
        return f

    # ================= 菜单栏 =================
    def _cmd(self, text, slot=None, shortcut=None, checkable=False,
             checked=False, hint=None):
        """创建一个 QAction，同时登记进命令面板。"""
        act = QAction(text, self)
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
        if checkable:
            act.setCheckable(True)
            act.setChecked(checked)
        if slot is not None:
            act.triggered.connect(lambda _c=False, s=slot: s())
        self._commands.append({
            "title": text.replace("&", ""),
            "hint": hint if hint is not None else (shortcut or ""),
            "run": slot,
            "action": act,
        })
        return act

    def _build_menu_bar(self):
        mb = self.menuBar()
        mb.setNativeMenuBar(False)

        # ---- 文件 ----
        m = mb.addMenu("文件(&F)")
        m.addAction(self._cmd("新建项目", self._new_project, "Ctrl+N"))
        m.addAction(self._cmd("打开文章文件…", self._open_article, "Ctrl+O"))
        m.addSeparator()
        m.addAction(self._cmd("导入 CSV…", lambda: self.content._load_csv()))
        m.addSeparator()
        m.addAction(self._cmd("保存快照", self._save_info, "Ctrl+S"))
        m.addAction(self._cmd("打开输出目录", self._open_out, "Ctrl+E"))
        m.addSeparator()
        m.addAction(self._cmd("退出", self.close, "Ctrl+Q"))

        # ---- 编辑 ----
        m = mb.addMenu("编辑(&E)")
        m.addAction(self._cmd("编辑选中镜头…", lambda: self.content._edit_shot(), "F2"))
        m.addAction(self._cmd("删除选中镜头", lambda: self.content._delete_shot(), "Ctrl+Del"))
        m.addAction(self._cmd("清空全部镜头", lambda: self.content._clear_shots()))
        m.addSeparator()
        m.addAction(self._cmd("导出为 CSV…", lambda: self.content._export_csv()))
        m.addAction(self._cmd("打开选中镜头图片", lambda: self.content._open_image()))
        m.addSeparator()
        m.addAction(self._cmd("审阅并修正提示词", lambda: self.content._review_prompts()))

        # ---- 生成 ----
        m = mb.addMenu("生成(&R)")
        m.addAction(self._cmd("开始生成", self._start, "Ctrl+R"))
        m.addAction(self._cmd("停止", self._stop, "Ctrl+."))
        m.addSeparator()
        m.addAction(self._cmd("AI 生成画面提示词", lambda: self.content._gen_prompts()))
        m.addAction(self._cmd("AI提示词 + 开始生成", lambda: self.content.auto_flow.emit()))
        m.addAction(self._cmd("重新合并视频", self._remux_only))
        m.addAction(self._cmd("重新生成选中镜头", lambda: self.content._regen_shot()))

        # ---- 视图 ----
        m = mb.addMenu("视图(&V)")
        self.act_view_panel = self._cmd(
            "显示控制面板",
            lambda: self._set_panel(self.act_view_panel.isChecked()),
            "Ctrl+1", checkable=True, checked=True)
        # 命令面板执行时只调用 run()，不会触发 QAction.triggered，
        # checkable 的勾选态因此不会翻转 —— 命令"点了没反应"。
        # 改走 trigger()：由 Qt 翻转勾选态并触发绑定槽，菜单与面板行为一致。
        self._commands[-1]["run"] = self.act_view_panel.trigger
        m.addAction(self.act_view_panel)
        self.act_view_log = self._cmd(
            "显示运行日志",
            lambda: self._set_log(self.act_view_log.isChecked()),
            "Ctrl+2", checkable=True, checked=True)
        self._commands[-1]["run"] = self.act_view_log.trigger
        m.addAction(self.act_view_log)
        m.addSeparator()
        m.addAction(self._cmd("内容分镜页", lambda: self.nav.set_current(0), "Ctrl+Shift+1"))
        m.addAction(self._cmd("参数设置页", lambda: self.nav.set_current(1), "Ctrl+Shift+2"))
        m.addSeparator()
        m.addAction(self._cmd("全屏切换", self._toggle_fullscreen, "F11"))

        # ---- 工具 ----
        m = mb.addMenu("工具(&T)")
        m.addAction(self._cmd("命令面板…", self.open_palette, "Ctrl+K"))
        m.addSeparator()
        m.addAction(self._cmd("启动本地模型", lambda: self.settings._start_bonsai()))
        m.addAction(self._cmd("卸载本地模型（释放显存）", self._unload_bonsai))
        m.addSeparator()
        m.addAction(self._cmd("工作流节点映射…", lambda: self.settings._open_node_map()))
        m.addAction(self._cmd("测试 ComfyUI 连接", lambda: self.settings._test_conn()))
        m.addAction(self._cmd("测试大模型连接", lambda: self.settings._test_llm()))

        # ---- 帮助 ----
        m = mb.addMenu("帮助(&H)")
        m.addAction(self._cmd("使用说明", self._open_manual, "F1"))
        m.addAction(self._cmd("打开日志目录", self._open_logs))
        m.addSeparator()
        m.addAction(self._cmd("关于", self._about))

    # ================= 状态栏 =================
    def _build_status_bar(self):
        sb = self.statusBar()
        sb.setSizeGripEnabled(True)

        self.llm_dot = QLabel("●")
        self.llm_dot.setStyleSheet("color:#cbd5e1; font-size:16px;")
        self.llm_dot.setToolTip("大模型状态：灰=未知 / 绿=可用")
        sb.addWidget(self.llm_dot)

        self.status = QLabel("就绪")
        sb.addWidget(self.status)

        self.count_label = QLabel("分镜 0")
        self.count_label.setObjectName("Hint")
        sb.addPermanentWidget(self.count_label)

        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.progress.setFixedWidth(240)
        self.progress.setTextVisible(True)
        sb.addPermanentWidget(self.progress)

    def _update_count(self):
        try:
            self.count_label.setText("分镜 %d" % len(self.content.shots))
        except Exception:
            pass

    # ================= 命令面板 =================
    def open_palette(self):
        cmds = list(self._commands)
        # 追加几个不在菜单里的直达命令
        cmds.append({"title": "切换到 内容分镜", "hint": "Ctrl+Shift+1",
                     "run": lambda: self.nav.set_current(0)})
        cmds.append({"title": "切换到 参数设置", "hint": "Ctrl+Shift+2",
                     "run": lambda: self.nav.set_current(1)})
        dlg = CommandPalette(cmds, self)
        dlg.exec()

    # ================= 菜单对应动作 =================
    def _new_project(self):
        if self.content.shots or self.content.article.toPlainText().strip():
            if QMessageBox.question(
                    self, "新建项目",
                    "新建将清空当前文章、分镜与导入的文档，确定继续吗？") \
                    != QMessageBox.Yes:
                return
        self.content.reset_all()
        self.nav.set_current(0)
        self.status.setText("已新建，等待导入内容")
        self.append_log("=== 新建项目 ===")

    def _open_article(self):
        self.content.load_article_file()
        self.nav.set_current(0)

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _open_manual(self):
        from core import paths
        for cand in (paths.resource_path("使用说明.md"),
                     os.path.join(paths.app_dir(), "使用说明.md")):
            if cand and os.path.isfile(cand):
                os.startfile(cand)
                return
        QMessageBox.information(self, "提示", "未找到《使用说明.md》")

    def _open_logs(self):
        from core import paths
        try:
            d = paths.logs_dir()
            os.makedirs(d, exist_ok=True)
            os.startfile(d)
        except Exception as e:
            QMessageBox.warning(self, "提示", "无法打开日志目录：%s" % e)

    def _about(self):
        from core import paths
        QMessageBox.about(
            self, "关于 纪录片自动生成器",
            "<b>纪录片自动生成器</b><br><br>"
            "把一篇文章变成一部带配音、字幕与转场的纪录片。<br>"
            "流程：切分分镜 → AI 画面提示词 → ComfyUI 配音 + 生图 → "
            "ffmpeg 合成总装。<br><br>"
            "数据目录：<br><code>%s</code>" % paths.user_data_dir())

    # ================= 完成后关机 =================
    def _on_poweroff_toggled(self, on):
        if on and QMessageBox.question(
                self, "开启自动关机",
                "开启后，每次出片（或重新合并）全部完成，都会在 60 秒后自动关机。\n"
                "关闭电脑前请确认没有未保存的工作。\n"
                "想取消时可在命令行执行：shutdown /a\n\n确定开启？"
        ) != QMessageBox.Yes:
            # 用户反悔：把勾去掉（屏蔽信号，避免再次进入本函数）
            self.poweroff_btn.blockSignals(True)
            self.poweroff_btn.setChecked(False)
            self.poweroff_btn.blockSignals(False)
            return
        self._set_after_done("shutdown" if on else "none")

    def _set_after_done(self, action):
        """写回 cfg，并同步设置页的下拉（两个入口共用一个配置项）。"""
        self.cfg["after_done_action"] = action
        combo = getattr(self.settings, "after_done", None)
        idx = {"none": 0, "shutdown": 1, "hibernate": 2}.get(action)
        if combo is not None and idx is not None:
            combo.blockSignals(True)
            combo.setCurrentIndex(idx)
            combo.blockSignals(False)
        save_config(self.cfg)
        self.append_log("已设置：全部完成后自动关机" if action == "shutdown"
                        else "已取消：完成后自动关机")

    def _sync_poweroff_btn(self):
        """设置页保存后把顶栏按钮拉回与配置一致，避免两个入口各说一套。"""
        action = (self.cfg.get("after_done_action") or "none")
        self.poweroff_btn.blockSignals(True)
        self.poweroff_btn.setChecked(action == "shutdown")
        self.poweroff_btn.blockSignals(False)

    def _schedule_poweroff(self):
        """按配置下发关机/休眠命令（由下面的模态对话框阻塞，只能在这里调）。"""
        action = (self.cfg.get("after_done_action") or "none").strip()
        if action not in ("shutdown", "hibernate"):
            return
        # 跑测试/批处理时可以用 DOCGEN_NO_POWEROFF=1 屏蔽，避免手滑把机器关掉
        import os
        if os.environ.get("DOCGEN_NO_POWEROFF") == "1":
            self.append_log("已配置 %s，但 DOCGEN_NO_POWEROFF=1，跳过" % action)
            return
        import subprocess
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            if action == "shutdown":
                subprocess.Popen(["shutdown", "/s", "/t", "60"],
                                  creationflags=flags)
                self.append_log("★ 已下发关机命令：60 秒后关机"
                                "（取消请执行 shutdown /a）")
                self.status.setText("全部完成 · 60 秒后自动关机")
            else:
                subprocess.Popen(["shutdown", "/h"], creationflags=flags)
                self.append_log("★ 已下发休眠命令")
                self.status.setText("全部完成 · 正在休眠")
        except Exception as e:
            self.append_log("自动关机/休眠下发失败：%s" % e)
            self.status.setText("自动关机失败（详见日志）")

    def _resolve_out_dir(self):
        """返回"真实"的输出目录。

        为什么不能直接用设置里的 out_dir：
          1) 设置里的路径可能被人手改/清空过，此时 load_config 会回落默认的
             `文档\\纪录片成片`，而上一批成片其实还在旧目录里 —— 点「输出目录」
             打开的就是一个空壳文件夹，"不是真实的输出目录"；
          2) 中途改过设置但没重新出片时，cfg 里的新路径同样没有成片。
        所以优先级是：最近一次真正出片的目录 → 当前设置 → 默认目录。
        """
        for key in ("last_out_dir", "out_dir"):
            p = (self.cfg.get(key) or "").strip()
            if p and os.path.isdir(p):
                return p
        d = default_out_dir()
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
        return d

    def _open_out(self):
        import subprocess
        try:
            self.settings.sync_to_cfg()
        except Exception as e:
            # 与 _start/_save_info 一致地兜住：sync_to_cfg 内含多个
            # currentText()/currentIndex() 取值，控件状态异常时会抛异常，
            # 裸调用会冒到 Qt 事件循环，表现为"按钮点了没反应"且无任何提示
            self.append_log("同步设置失败: %s" % e)
            QMessageBox.critical(self, "同步设置失败",
                                 "读取设置失败：%s" % e)
            return
        d = self._resolve_out_dir()
        # 设置页写的路径与真正有片子的路径不一致时，说清楚为什么切换，
        # 否则用户会以为"打开错了"
        cfg_dir = (self.cfg.get("out_dir") or "").strip()
        if cfg_dir and os.path.normcase(os.path.abspath(cfg_dir)) != \
                os.path.normcase(os.path.abspath(d)):
            self.append_log("输出目录：设置页是 %s，但成片在 %s，已按后者打开"
                            % (cfg_dir, d))
        # 有成片就选中最新那一个（explorer 会打开所在文件夹并高亮），
        # 比只打开文件夹更容易确认"这批片子到底在哪"
        latest = ""
        try:
            import glob
            found = sorted(glob.glob(os.path.join(d, "完整纪录片_*.mp4")),
                           key=os.path.getmtime, reverse=True)
            latest = found[0] if found else ""
        except OSError:
            latest = ""
        try:
            if latest:
                subprocess.Popen(["explorer", "/select,", latest])
                self.append_log("已打开输出目录并选中最新成片：%s"
                                % os.path.basename(latest))
            else:
                subprocess.Popen(["explorer", d])
                self.append_log("已打开输出目录：%s" % d)
        except Exception as e:
            self.append_log("打开输出目录失败: %s" % e)
            QMessageBox.warning(self, "提示", "无法打开目录：\n%s\n%s" % (d, e))

    def _release_llm(self):
        """本地LLM用完（含失败路径），无条件释放显存。"""
        self.append_log("正在卸载本地模型、释放显存...")
        self._unload_bonsai_async()

    def _unload_bonsai_async(self):
        """后台卸载本地模型。

        unload_server 会起 taskkill 与一个 PowerShell 进程（冷启动 1-3 秒），
        同步执行会把界面冻住。这里属"尽力而为"的显存释放，不阻塞 UI，失败无妨。
        """
        import threading

        def _work():
            try:
                self._unload_bonsai()
            except Exception:
                pass

        threading.Thread(target=_work, daemon=True).start()

    def _on_prompts_ready(self):
        """提示词生成完成后一律卸载LLM；自动流程卸载后自动开始生成。"""
        if not self._auto_after_prompts:
            # 手动路径没人等卸载结果 → 放后台，避免界面卡顿
            self.append_log("提示词完成，正在卸载LLM释放显存...")
            self._unload_bonsai_async()
            return
        self._auto_after_prompts = False
        self.append_log("提示词完成，正在卸载LLM释放显存...")
        # 自动出片马上要用显存，这一步必须等卸载真正完成
        self._unload_bonsai()
        # 自动开始
        self.append_log("自动开始生成视频...")
        self._start()

    def _on_auto_flow(self):
        """AI提示词 + 开始生成：先切分（若无镜头）再生成提示词，完成后自动出片。"""
        article = self.content.article.toPlainText().strip()
        if not article:
            QMessageBox.warning(self, "提示", "请先粘贴文章或载入 CSV")
            return
        if not self.content.shots:
            self.append_log("=== AI提示词 + 开始生成：先按字数切分 ===")
            # 用临时参数切分，不污染用户在设置页选好的切分方式
            self.content.split_by_params("按字数", 1, 80)
        if not self.content.shots:
            QMessageBox.warning(self, "提示", "切分后没有镜头")
            return
        self.append_log("=== AI提示词 + 开始生成 ===")
        # 只有提示词任务真的启动了，才挂"完成后自动出片"标记。
        # 否则 _gen_prompts 的任一早退分支（已有任务在跑/文本为空/未配 Key/
        # 全部已有提示词）都不会发 flow_failed，标记会残留下来，
        # 让之后任何一次手动生成（甚至单独重写一条）莫名触发出片。
        self._auto_after_prompts = bool(self.content._gen_prompts())


    def _on_start_direct(self):
        """已有画面提示词 → 跳过 AI 生成，直接开始出片。

        为什么要单独一个入口：提示词阶段可能在中途失败（模型报错/网络断/
        用户点了停止），但**已经写好的提示词是可用的**。原来的「AI提示词 +
        开始生成」在"全部已有提示词"时会直接早退（_gen_prompts 返回 False），
        等于没有出片入口；而重跑一遍 LLM 又要十几分钟。
        """
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "提示", "已有任务正在运行，请先停止或等待完成")
            return
        shots = self.content.shots
        if not shots:
            QMessageBox.warning(self, "提示", "请先切割文本或载入 CSV")
            return
        empty_text = [i + 1 for i, s in enumerate(shots) if not s.text.strip()]
        if empty_text:
            QMessageBox.warning(
                self, "提示",
                "以下镜头配音文本为空，无法出片：\n第 %s 镜"
                % "、".join(map(str, empty_text[:20])))
            return
        no_prompt = [i + 1 for i, s in enumerate(shots) if not s.prompt.strip()]
        if no_prompt:
            more = "" if len(no_prompt) <= 20 else "…等共 %d 个" % len(no_prompt)
            QMessageBox.warning(
                self, "提示",
                "以下镜头还没有画面提示词：\n第 %s 镜%s\n\n"
                "可以先点「AI 生成画面提示词」——它只补缺失的镜头，"
                "已生成的不会重跑；补完再点本按钮直接出片。"
                % ("、".join(map(str, no_prompt[:20])), more))
            return
        self.append_log("=== 跳过提示词，直接开始生成（%d 镜，全部已有提示词）==="
                        % len(shots))
        self._start()

    def _on_flow_failed(self):
        """自动流程在生成提示词阶段中断 → 清除待自动出片标记，避免下次手动生成完误触发出片。"""
        if self._auto_after_prompts:
            self._auto_after_prompts = False
            self.append_log("自动出片流程已中断，取消后续自动开始生成")

    def _set_panel(self, show):
        self.content.control_panel.setVisible(show)
        self.toggle_panel_btn.setChecked(show)
        if hasattr(self, "act_view_panel"):
            self.act_view_panel.setChecked(show)

    def _set_log(self, show):
        self.right.setVisible(show)
        self.toggle_log_btn.setChecked(show)
        if hasattr(self, "act_view_log"):
            self.act_view_log.setChecked(show)

    def _toggle_log(self):
        self._set_log(self.toggle_log_btn.isChecked())

    def _toggle_panel(self):
        self._set_panel(self.toggle_panel_btn.isChecked())

    def _unload_bonsai(self):
        from core import bonsai
        model_ok, _ = bonsai.unload_server()
        if model_ok:
            self.append_log("LLM模型已卸载，显存已释放，CMD窗口已关闭")
        else:
            self.append_log("未发现运行中的本地模型（llama-server）")

    def _start_bonsai(self):
        from core import bonsai
        cmd = resolve_bonsai_cmd(self.cfg)
        if not cmd:
            self.append_log("找不到本地模型启动脚本（配置项 bonsai_start_cmd 无效）")
            return
        self.append_log("正在启动 LLM 模型（约30-60秒），CMD窗口内可见加载进度与生成速度…")
        try:
            bonsai.start_server(cmd)
        except Exception as e:
            self.append_log("启动失败: %s" % e)

    def append_log(self, msg):
        import datetime
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.log.appendPlainText("[%s] %s" % (ts, msg))

    # ---------------- 开始 / 停止 ----------------
    def _start(self):
        # 守卫：防止「AI提示词+开始生成」的自动流程与用户手点「开始生成」撞车，
        # 两个 Worker 并发会同时写同一个输出目录，导致成片花屏/错乱
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "提示", "已有任务正在运行，请先停止或等待完成")
            return
        try:
            self.settings.sync_to_cfg()
        except Exception as e:
            import traceback
            self.append_log('读取设置失败：' + str(e))
            self.append_log(traceback.format_exc())
            QMessageBox.critical(self, '启动失败', '读取设置失败：' + str(e))
            return
        shots = self.content.shots
        if not shots:
            QMessageBox.warning(self, "提示", "请先载入 CSV 或切割文章")
            return
        empty_text = [i + 1 for i, s in enumerate(shots) if not s.text.strip()]
        if empty_text:
            more = "" if len(empty_text) <= 20 else "…等共 %d 个" % len(empty_text)
            msg = "以下镜头配音文本为空：\n第 %s 镜%s" % (
                "、".join(map(str, empty_text[:20])), more)
            QMessageBox.warning(self, "提示", msg)
            return
        no_prompt = [i + 1 for i, s in enumerate(shots) if not s.prompt.strip()]
        if no_prompt:
            more = "" if len(no_prompt) <= 20 else "…等共 %d 个" % len(no_prompt)
            msg = "以下镜头没有画面提示词：\n第 %s 镜%s" % (
                "、".join(map(str, no_prompt[:20])), more)
            QMessageBox.warning(self, "提示", msg)
            return
        c = self.cfg
        # 先校验再接日志：原顺序下若 cfg 缺 width/fps 等键，会先在日志行 KeyError，
        # 被外层 except 吞成一大段 traceback，友好提示永远走不到
        if c.get("width", 0) < 320 or c.get("height", 0) < 320:
            QMessageBox.warning(self, "提示", "分辨率不合理"); return
        if not (1 <= c.get("fps", 0) <= 120):
            QMessageBox.warning(self, "提示", "帧率不合理"); return
        if not (0 <= c.get("zoom", 0) <= 0.5):
            QMessageBox.warning(self, "提示", "运镜幅度应在 0～0.5"); return
        self.append_log('参数：%dx%d @%dfps 运镜%.2f 输出目录 %s' % (
            c['width'], c['height'], c['fps'], c['zoom'], c.get('out_dir', '')))

        try:
            os.makedirs(c["out_dir"], exist_ok=True)
            # 记下"这次真正写到哪"，供「输出目录」按钮定位：
            # 之后即使设置页被改成别的路径，也能打开到有成片的那个目录
            c["last_out_dir"] = c["out_dir"]
            c["_vision"] = self.content.vision
            save_config(c)
            shot_copy = [type(s).from_dict(s.to_dict()) for s in shots]

            def task(cb, stop):
                pipe = BuildPipeline(
                    shot_copy, c, log=cb["log"], status=cb["status"],
                    progress=cb["progress"], shot_updated=cb["shot_updated"],
                    stop_event=stop)
                return pipe.run()

            self.worker = Worker(task, self)
            self.worker.sig_log.connect(self.append_log)
            self.worker.sig_status.connect(self.status.setText)
            self.worker.sig_progress.connect(lambda v: self.progress.setValue(int(v*100)))
            self.worker.sig_shot.connect(self.content.highlight_row)
            self.worker.sig_done.connect(self._on_done)
            self.worker.sig_error.connect(self._on_error)

            self.start_btn.setEnabled(False); self.stop_btn.setEnabled(True)
            self.progress.setValue(0)
            self.worker.start()
            self.append_log("任务开始，共 %d 个镜头" % len(shots))
        except Exception as e:
            import traceback
            self.append_log("启动失败: " + str(e))
            self.append_log(traceback.format_exc())
            QMessageBox.critical(self, "启动失败", str(e) + "\n\n" + traceback.format_exc()[-500:])

    def _stop(self):
        if self.worker is None or not self.worker.isRunning():
            # 空闲期点「停止」不应误卸载 LLM —— 提示词后台任务可能正在用本地模型，
            # 无条件卸载会让它报"本地模型未能就绪"
            self.append_log("当前没有运行中的任务")
            return
        self.worker.request_stop()
        # 中断 ComfyUI 当前任务。地址取配置：写死 127.0.0.1:8188 时，
        # 用户改了服务器地址/端口，中断请求发不到真正在跑的服务上。
        try:
            import requests
            srv = (self.cfg.get("server") or "http://127.0.0.1:8188").rstrip("/")
            requests.post(srv + "/interrupt", timeout=3,
                          proxies={"http": None, "https": None})
            self.append_log("已通知 ComfyUI 中断当前任务")
        except Exception:
            pass
        # 卸载LLM释放显存（后台执行：taskkill + PowerShell 同步跑会冻住界面数秒）
        self.append_log("已请求卸载LLM")
        self._unload_bonsai_async()
        self.status.setText("正在停止，将合并已完成镜头…")

    def _on_done(self, payload):
        self.start_btn.setEnabled(True); self.stop_btn.setEnabled(False)
        self.worker = None
        path = (payload or {}).get("path") if isinstance(payload, dict) else None
        path = path or ""
        if payload.get("stopped") if isinstance(payload, dict) else False:
            self.progress.setValue(0)
            self.status.setText("已停止，部分成片已输出")
            QMessageBox.warning(self, "已停止", "任务已停止。\n成片：\n%s" % path)
            return
        self.progress.setValue(100)
        self.status.setText("全部完成")
        self.append_log("全部完成：%s" % path)
        # 关机必须在这里下发：下面的「是否打开文件夹」是模态框，
        # 人不在电脑前时没人点，关机就永远不会执行
        self._schedule_poweroff()
        if QMessageBox.question(
                self, "完成",
                "全部完成！\n成片：\n%s\n\n是否打开所在文件夹？" % path) \
                == QMessageBox.Yes:
            import subprocess
            subprocess.Popen(["explorer", "/select,", path])

    def _on_error(self, msg):
        self.start_btn.setEnabled(True); self.stop_btn.setEnabled(False)
        self.worker = None
        self.progress.setValue(0)
        self.status.setText("出错中断")
        QMessageBox.critical(self, "出错", "任务出错中断：\n%s\n详情见日志。" % msg)

    def _save_info(self):
        """保存当前所有内容：设置 + 表格。"""
        import json, datetime
        try:
            self.settings.sync_to_cfg()
        except Exception as e:
            self.append_log("同步设置警告: %s" % e)
        from core.config import save_config
        save_config(self.cfg)
        out = self.cfg.get("out_dir", "")
        if not out:
            QMessageBox.warning(self, "提示", "请先在设置页选择输出目录")
            return
        os.makedirs(out, exist_ok=True)
        snapshots_dir = os.path.join(out, "_snapshots")
        os.makedirs(snapshots_dir, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        snap = os.path.join(snapshots_dir, "shots_%s.json" % ts)
        data = {
            "cfg": {k: v for k, v in self.cfg.items() if not k.startswith("_")},
            "shots": [s.to_dict() for s in self.content.shots],
        }
        with open(snap, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        self.append_log("已保存: %s" % snap)
        QMessageBox.information(self, "已保存", "设置和分镜已保存")

    def _regen_one(self, idx):
        """重跑某一镜（配音 → 生图 → 合成），结果写回原工程目录。

        与整片出片共用 core.pipeline.ShotJob，所以重做出来的片段与整片
        其余镜头参数完全一致（同分辨率/帧率/运镜/句末留白），可以直接
        「重新合并」而不会出现音画不同步。
        """
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.warning(self, "请稍候", "已有任务在运行，请等它结束或先点「停止」。")
            return
        if not (0 <= idx < len(self.content.shots)):
            QMessageBox.warning(self, "提示", "请先在表格里选中一个镜头")
            return
        shot = self.content.shots[idx]
        if not (shot.text or "").strip():
            QMessageBox.warning(self, "提示", "第 %d 镜没有配音文本" % (idx + 1))
            return
        if not (shot.prompt or "").strip():
            QMessageBox.warning(self, "提示",
                                "第 %d 镜还没有画面提示词。\n"
                                "请先「AI 生成画面提示词」或手工填写后再重做。" % (idx + 1))
            return
        if QMessageBox.question(
                self, "重新生成",
                "将重新配音、生图并合成第 %d 镜（约 1～3 分钟），继续？" % (idx + 1)
        ) != QMessageBox.Yes:
            return
        try:
            self.settings.sync_to_cfg()
        except Exception as e:
            self.append_log("同步设置警告: %s" % e)
        c = dict(self.cfg)
        c["_vision"] = self.content.vision
        if not c.get("out_dir"):
            QMessageBox.warning(self, "提示", "请先在设置页选择输出目录")
            return
        try:
            os.makedirs(c["out_dir"], exist_ok=True)
        except OSError as e:
            QMessageBox.critical(self, "出错", "输出目录不可用：%s" % e)
            return
        # 跑副本：中途失败时界面里那一镜的原值不会被半截结果污染
        shot_copy = type(shot).from_dict(shot.to_dict())
        project_dir = ""
        if not shot.segment_path:
            # 界面里的 segment_path 常常是空的（流水线只写在深拷贝上）。
            # 必须先按镜号找回，否则重做会另建一个 project_*_regen 目录，
            # 「重新合并」时又按「片段最多的工程」去找，拿到的是旧片段。
            self._rediscover_segments(self.content.shots,
                                      (c.get("out_dir") or "").strip(),
                                      self.append_log)
        if shot.segment_path:
            project_dir = os.path.dirname(os.path.dirname(os.path.abspath(shot.segment_path)))

        def task(cb, stop):
            return regen_shot(shot_copy, idx + 1, c, log=cb["log"],
                              status=cb["status"], stop_event=stop,
                              project_dir=project_dir or None,
                              shot_updated=cb["shot_updated"])

        self.worker = Worker(task, self)
        self.worker.sig_log.connect(self.append_log)
        self.worker.sig_status.connect(self.status.setText)
        self.worker.sig_progress.connect(lambda v: self.progress.setValue(int(v * 100)))
        self.worker.sig_shot.connect(self.content.highlight_row)
        self.worker.sig_done.connect(
            lambda payload: self._on_regen_done(idx, shot, shot_copy, payload))
        self.worker.sig_error.connect(self._on_error)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.progress.setValue(0)
        self.status.setText("重做第 %d 镜..." % (idx + 1))
        self.worker.start()
        self.append_log("开始重做第 %d 镜" % (idx + 1))

    def _on_regen_done(self, idx, shot, copy, payload):
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.worker = None
        self.progress.setValue(100)
        if not (payload or {}).get("segment"):
            self.status.setText("第 %d 镜未完成" % (idx + 1))
            QMessageBox.warning(self, "已停止", "第 %d 镜未重做完成，原片段保持不变。" % (idx + 1))
            return
        # 成功才把副本的结果写回界面里那一镜
        for f in ("audio_path", "audio_duration", "image_path", "segment_path",
                  "segment_duration", "done"):
            if hasattr(copy, f):
                setattr(shot, f, getattr(copy, f))
        self.content._refresh()
        self.content.highlight_row(idx)
        self.status.setText("第 %d 镜已重做" % (idx + 1))
        self.append_log("第 %d 镜已重做：%s（片段 %.2f 秒）"
                        % (idx + 1, copy.segment_path, copy.segment_duration or 0.0))
        if QMessageBox.question(
                self, "完成",
                "第 %d 镜已重做。\n片段：\n%s\n\n是否用现有片段重新合并成片？"
                % (idx + 1, copy.segment_path)) == QMessageBox.Yes:
            self._remux_only()

    @staticmethod
    def _rediscover_segments(shots, out_dir, log):
        """按镜号在输出目录的工程目录里找回已生成的镜头文件。

        生成流水线拿到的是界面 shots 的**深拷贝**，segment_path 只写在副本上。
        因此界面里的 shot 往往没有路径（快照恢复出来的更是全空），
        「重新合并」只看 shot.segment_path 就永远判定"没有可合并的镜头"，
        而磁盘上几百个片段其实都在。这里按 0001.mp4 这样的镜号回填。
        """
        import glob
        from core import video
        if not out_dir or not os.path.isdir(out_dir):
            return 0
        try:
            projs = [d for d in glob.glob(os.path.join(out_dir, "project_*"))
                     if os.path.isdir(os.path.join(d, "segments"))]
        except Exception:
            return 0
        # 片段最多的工程目录优先，其次按时间新的优先
        projs.sort(key=lambda d: (
            len(os.listdir(os.path.join(d, "segments"))),
            os.path.getmtime(d)), reverse=True)
        found = 0
        for i, s in enumerate(shots):
            tag = "%04d" % (i + 1)
            for d in projs:
                p = os.path.join(d, "segments", tag + ".mp4")
                if not (os.path.exists(p) and os.path.getsize(p) > 1000):
                    continue
                s.segment_path = p
                found += 1
                # 必须同时把时长补回来。只填 segment_path 是不够的：
                # segment_duration=0 会让 xfade offset 算成负数导致 ffmpeg 报错；
                # audio_duration=0 会让字幕时长全变成 0.2 秒、且句末留白无法收紧。
                if not s.segment_duration:
                    try:
                        s.segment_duration = video.get_duration(p)
                    except Exception:
                        pass
                if not s.audio_duration:
                    for ext in (".flac", ".wav", ".mp3", ".m4a"):
                        ap = os.path.join(d, "audio", tag + ext)
                        if os.path.exists(ap):
                            try:
                                s.audio_duration = video.get_duration(ap)
                            except Exception:
                                pass
                            break
                s.done = True
                break
        if found:
            log("已在输出目录找回 %d/%d 个已生成镜头"
                % (found, len(shots)))
        return found

    def _remux_only(self):
        """只用已有的segment重新合并+加字幕。"""
        # 与 _start 相同的守卫：两个 Worker 并发会同时写同一个输出目录（成片错乱），
        # 且 self.worker 被覆盖后「停止」会作用到错误的任务上
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "提示", "已有任务正在运行，请先停止或等待完成")
            return
        shots = self.content.shots
        if not shots:
            QMessageBox.information(self, "提示", "还没有任何已完成的镜头可合并")
            return
        existing = [s for s in shots if s.segment_path and os.path.exists(s.segment_path)]
        if not existing:
            # 界面里的 segment_path 常为空（流水线只写在深拷贝上），
            # 先按镜号去输出目录找回片段，再判断
            out0 = (self.settings.out_dir_edit.text().strip()
                    or self.cfg.get("out_dir", ""))
            self._rediscover_segments(shots, out0, self.append_log)
            existing = [s for s in shots
                        if s.segment_path and os.path.exists(s.segment_path)]
        if not existing:
            QMessageBox.information(
                self, "提示",
                "还没有任何已完成的镜头可合并。\n\n"
                "若之前生成过，请确认「设置」里的输出目录仍是当初的目录"
                "（镜头片段保存在其下的 project_*\\segments 中）。")
            return
        self.append_log("开始重新合并 %d 个镜头..." % len(existing))
        try:
            self.settings.sync_to_cfg()
        except Exception as e:
            self.append_log("同步设置失败: %s" % e)
            QMessageBox.critical(self, "同步设置失败", "读取设置失败：%s" % e)
            return
        c = self.cfg
        out = self.settings.out_dir_edit.text().strip()
        if out:
            c["out_dir"] = out
        # 片段实际所在的工程目录的上级，才是"真实的输出目录"。
        # 设置页刚被改过（或从别处找回片段）时用设置值，会把成片写到
        # 一个既没有片段、也没有成片的空目录里。
        try:
            first = os.path.abspath(existing[0].segment_path)
            proj = os.path.dirname(os.path.dirname(first))          # project_*
            real = os.path.dirname(proj)                            # out_dir
            if os.path.basename(proj).startswith("project_") and os.path.isdir(real):
                if os.path.normcase(real) != os.path.normcase(os.path.abspath(c["out_dir"])):
                    self.append_log("重新合并：片段在 %s，成片就写到该目录"
                                    "（而不是设置页里的 %s）" % (real, c["out_dir"]))
                    c["out_dir"] = real
        except Exception as e:
            self.append_log("定位片段所在目录失败（沿用设置页路径）: %s" % e)
        c["last_out_dir"] = c["out_dir"]
        save_config(c)

        def task(cb, stop):
            import datetime
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            final_path = os.path.join(c["out_dir"], "完整纪录片_%s.mp4" % stamp)
            from core import video
            d = video.assemble_final(existing, c, os.path.join(c["out_dir"], "_tmp_seg"),
                                     final_path, log=cb["log"])
            return {"path": final_path, "stopped": False, "duration": d}

        from .worker import Worker
        self.worker = Worker(task, self)
        self.worker.sig_log.connect(self.append_log)
        self.worker.sig_status.connect(self.status.setText)
        self.worker.sig_progress.connect(lambda v: self.progress.setValue(int(v * 100)))
        self.worker.sig_done.connect(self._on_done)
        self.worker.sig_error.connect(self._on_error)
        self.start_btn.setEnabled(False); self.stop_btn.setEnabled(True)
        self.progress.setValue(0)
        self.worker.start()
        self.append_log("合并任务开始")
