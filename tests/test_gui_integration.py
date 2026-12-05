# -*- coding: utf-8 -*-
"""界面层集成验证（离屏 Qt）：在**真实模块**上构造主窗口/设置页/节点映射对话框，
断言本轮修复的界面行为确实生效。

只读用户配置，不写盘、不启动真实任务。
运行：python tests/test_gui_integration.py
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from PySide6.QtWidgets import QApplication          # noqa: E402

_app = QApplication.instance() or QApplication([])

from core.config import load_config, IMG_WF_NAME    # noqa: E402
from core.paths import workflow_path               # noqa: E402
from core import workflow_map as wm                # noqa: E402

OK, FAIL = [], []


def chk(name, cond, extra=""):
    (OK if cond else FAIL).append(name)
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  " + str(extra)) if extra else ""))


def test_main_window_and_commands():
    print("\n[1] 主窗口构造与命令面板")
    from ui.main_window import MainWindow
    cfg = load_config()
    w = MainWindow(cfg)
    chk("MainWindow 构造成功", True)
    chk("设置页构造成功（叠加库已建）", hasattr(w.settings, "ov_list"))
    chk("叠加库有后台探测容器", hasattr(w.settings, "_probe_workers"))

    view_cmd = next((c for c in w._commands if c["title"] == "显示控制面板"), None)
    chk("视图命令已注册进命令面板", view_cmd is not None)
    # 命令面板只调 run()，不走 QAction.triggered —— run 必须是 trigger 才能翻转勾选态
    chk("视图命令的 run 绑定 QAction.trigger",
        getattr(view_cmd["run"], "__self__", None) is w.act_view_panel)
    before = w.act_view_panel.isChecked()
    view_cmd["run"]()
    chk("执行后勾选态被翻转", w.act_view_panel.isChecked() != before,
        "%s -> %s" % (before, w.act_view_panel.isChecked()))
    return w


def test_workflow_dropdown(w):
    print("\n[2] 生图工作流下拉只列真实存在的文件")
    names = w.settings._wf_option_names()
    chk("下拉非空", bool(names), names)
    chk("每一项的文件都真实存在",
        all(os.path.exists(workflow_path(n)) for n in names), names)


def test_node_map_dialog():
    print("\n[3] 节点映射对话框与实际工作流一致")
    from ui.node_map_dialog import NodeMapDialog

    cfg = load_config()
    wf = cfg.get("img_workflow") or IMG_WF_NAME
    # 若配置里存着一个不存在的工作流，挑一个真实存在的来测
    if not os.path.exists(workflow_path(wf)):
        wf = "qwen_50_step.json"
    cfg["img_workflow"] = wf

    d = NodeMapDialog(dict(cfg), None)
    chk("对话框的生图工作流跟随配置",
        [n for _l, n in d._wf_list][1] == wf, d._wf_list)

    d.wf_box.setCurrentIndex(1)          # 切到「生图工作流」页
    chk("切页后当前工作流名正确", d._current_wf_name() == wf, d._current_wf_name())
    chk("切页后节点表被填充", len(d.nodes) > 0, len(d.nodes))

    # 保存的映射键必须与 pipeline 读取的键（工作流文件名）一致
    auto = wm.auto_map(d.workflow)
    d.cfg.pop("node_mappings", None)
    picked = False
    for role, cb in d.combos.items():
        for i in range(cb.count()):
            nid = cb.itemData(i)
            if nid and nid != auto.get(role):
                cb.setCurrentIndex(i)
                picked = True
                break
        if picked:
            break
    chk("能构造出一个手动映射项", picked)
    d._save()
    keys = list((d.cfg.get("node_mappings") or {}).keys())
    chk("映射存到实际工作流名下的键", keys == [wf], keys)
    chk("没有写到默认工作流名下", IMG_WF_NAME not in keys or wf == IMG_WF_NAME)


def main():
    tests = [test_main_window_and_commands, test_workflow_dropdown,
             test_node_map_dialog]
    w = None
    for t in tests:
        try:
            if t is test_workflow_dropdown:
                t(w)
            elif t is test_main_window_and_commands:
                w = t()
            else:
                t()
        except Exception as e:
            import traceback
            traceback.print_exc()
            FAIL.append("%s 抛异常: %s" % (t.__name__, e))

    print("\n" + "=" * 46)
    print("通过 %d 项，失败 %d 项" % (len(OK), len(FAIL)))
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
