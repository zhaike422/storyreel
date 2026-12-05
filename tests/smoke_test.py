# -*- coding: utf-8 -*-
"""离屏冒烟测试：验证新布局能真正构建起来（不依赖显示器 / ComfyUI）。

用法：QT_QPA_PLATFORM=offscreen python _smoke_test.py
"""
import os
import sys
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

OK = []
FAIL = []


def chk(name, cond, extra=""):
    (OK if cond else FAIL).append(name)
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name, ("  " + str(extra)) if extra else ""))


def main():
    from PySide6.QtWidgets import QApplication
    from ui.theme import QSS
    from core.config import DEFAULTS
    from ui.main_window import MainWindow
    from ui.command_palette import CommandPalette, fuzzy_score

    cfg = dict(DEFAULTS)
    cfg["out_dir"] = os.path.join(os.environ.get("TEMP", "."), "docgen_smoke_out")

    app = QApplication([])
    app.setStyleSheet(QSS)

    win = MainWindow(cfg)
    win.show()
    app.processEvents()

    print("\n[1] 菜单栏")
    menus = [a.text().replace("&", "") for a in win.menuBar().actions()]
    print("  菜单：", menus)
    chk("菜单栏有 6 个菜单", len(menus) == 6, menus)

    print("\n[2] 命令面板命令表")
    n_cmd = len(win._commands)
    chk("命令数 > 30", n_cmd > 30, "实际 %d" % n_cmd)
    bad = [c["title"] for c in win._commands if not callable(c.get("run"))]
    chk("每条命令都可调用", not bad, bad[:5])
    dup = len(set(c["title"] for c in win._commands)) != n_cmd
    print("  命令标题是否重复：", dup)

    print("\n[3] 导航栏")
    chk("初始在内容页", win.stack.currentIndex() == 0)
    win.nav.set_current(1)
    chk("切到参数设置页", win.stack.currentIndex() == 1)
    win.nav.set_current(0)
    chk("切回内容分镜页", win.stack.currentIndex() == 0)
    chk("导航栏按钮数 = 2", len(win.nav._buttons) == 2)

    print("\n[4] 视图开关")
    win._set_panel(False)
    app.processEvents()
    chk("隐藏控制面板", not win.content.control_panel.isVisible())
    chk("菜单勾选同步为假", not win.act_view_panel.isChecked())
    win._set_panel(True)
    app.processEvents()
    chk("恢复控制面板", win.content.control_panel.isVisible())

    win._set_log(False)
    app.processEvents()
    chk("隐藏运行日志", not win.right.isVisible())
    win._set_log(True)
    app.processEvents()
    chk("恢复运行日志", win.right.isVisible())

    print("\n[5] 状态栏")
    chk("状态栏存在", win.statusBar() is not None)
    chk("进度条存在", win.progress is not None)
    win.content.shots = []
    win._update_count()
    chk("分镜计数文案", win.count_label.text() == "分镜 0", win.count_label.text())

    print("\n[6] 模糊匹配")
    chk("空查询全命中", fuzzy_score("", "任意命令") > 0)
    chk("连续子串命中", fuzzy_score("输出", "打开输出目录") > 0)
    chk("首字优先分更高", fuzzy_score("打开", "打开输出目录") > fuzzy_score("目录", "打开输出目录"))
    chk("顺序子序列命中", fuzzy_score("打目", "打开输出目录") > 0)
    chk("无关查询不命中", fuzzy_score("zzzz", "打开输出目录") == 0)

    print("\n[7] 命令面板")
    called = []
    pal = CommandPalette(
        [{"title": "打开输出目录", "hint": "Ctrl+E", "run": lambda: called.append("a")},
         {"title": "关闭程序", "hint": "Ctrl+Q", "run": lambda: called.append("b")}],
        win)
    chk("初始列出全部", pal.list.count() == 2, pal.list.count())
    pal._refill("输出")
    chk("过滤后剩 1 条", pal.list.count() == 1, pal.list.count())
    pal._refill("")
    pal.list.setCurrentRow(0)
    pal._move(1)
    chk("↓ 移动选中", pal.list.currentRow() == 1)
    pal._run_current()
    chk("回车执行的是第 2 条", called == ["b"], called)

    real = CommandPalette(win._commands, win)
    real._refill("生成")
    chk("真实命令表可搜索", real.list.count() > 0, real.list.count())
    real._refill("")
    chk("空查询列出全部命令", real.list.count() == len(win._commands), real.list.count())

    print("\n[8] 新建项目")
    win._new_project()
    chk("新建后分镜清空", win.content.shots == [])
    chk("新建后仍可操作", win.content.count_label.text() == "共 0 个镜头")

    print("\n[9] 顶栏与主体")
    chk("顶栏按钮齐全", all(hasattr(win, x) for x in
                            ("start_btn", "stop_btn", "unload_btn",
                             "cmd_btn", "toggle_panel_btn", "toggle_log_btn")))
    chk("一键生成/序列已移除",
        not hasattr(win, "oneclick_btn") and not hasattr(win, "queue_btn"))
    chk("AI提示词+开始生成按钮存在",
        all(hasattr(win.content, x) for x in ("gen_btn", "auto_btn")))
    chk("主区域 3 列", win.centralWidget().layout().itemAt(1).widget().count() == 3)
    chk("内容栈有 2 页", win.stack.count() == 2)

    win.close()
    app.processEvents()

    print("\n" + "=" * 46)
    print("通过 %d 项，失败 %d 项" % (len(OK), len(FAIL)))
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
