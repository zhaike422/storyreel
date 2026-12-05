# -*- coding: utf-8 -*-
"""新增功能测试：跳过提示词出片 / 完成后关机 / 输出目录定位。

三项都是用户直接点的按钮，所以测试要按"点下去会发生什么"来写，
而不是只看源码里有没有那行字：
  [1] 「跳过提示词，直接开始生成」：提示词齐全 → 真的进 _start；
      有缺 → 拦住并说明"只补缺失的"
  [2] 「完成后关机」：按钮状态 ↔ cfg；完成时下发 shutdown /s /t 60；
      取消勾选后不再下发；休眠走 shutdown /h
  [3] 「输出目录」：优先打开最近真正出片的目录，并选中最新成片

用法：python tests/test_usability_addons.py
"""
import os
import sys
import tempfile
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 这条测试会验证关机命令的拼装：既要替掉 subprocess.Popen，也把程序里的
# DOCGEN_NO_POWEROFF 开关打开，双保险确保跑测试时绝不会真关机
os.environ["DOCGEN_NO_POWEROFF"] = "1"

OK, FAIL = [], []


def chk(name, cond, extra=""):
    (OK if cond else FAIL).append(name)
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  " + str(extra)) if extra else ""))


class FakeBox:
    """替掉 QMessageBox：记录调用，question 一律按预设回答。"""
    last = None
    answer = None
    asked = []
    Yes = 1
    No = 0

    @staticmethod
    def warning(parent, title, text, *a, **k):
        FakeBox.last = ("warning", title, text)
        return FakeBox.Yes

    @staticmethod
    def information(parent, title, text, *a, **k):
        FakeBox.last = ("information", title, text)
        return FakeBox.Yes

    @staticmethod
    def critical(parent, title, text, *a, **k):
        FakeBox.last = ("critical", title, text)
        return FakeBox.Yes

    @staticmethod
    def question(parent, title, text, *a, **k):
        FakeBox.asked.append(text)
        FakeBox.last = ("question", title, text)
        return FakeBox.answer


def make_window(tmp):
    from PySide6.QtWidgets import QApplication
    from ui.theme import QSS
    from core.config import DEFAULTS
    from ui.main_window import MainWindow

    cfg = dict(DEFAULTS)
    cfg["out_dir"] = tmp
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(QSS)
    win = MainWindow(cfg)
    return win, app


def test_skip_prompt():
    print("\n[1] 「跳过提示词，直接开始生成」")
    from core.models import Shot
    tmp = tempfile.mkdtemp(prefix="addon_skip_")
    win, app = make_window(tmp)
    chk("按钮存在", hasattr(win.content, "skip_btn"))
    chk("按钮文案是「跳过提示词」", "跳过提示词" in win.content.skip_btn.text(),
        win.content.skip_btn.text())
    chk("有独立信号 start_direct", hasattr(win.content, "start_direct"))

    import ui.main_window as MW
    real_box = MW.QMessageBox

    started = []
    real_start = win._start
    win._start = lambda: started.append(1)

    # A. 提示词齐全 → 直接出片
    win.content.shots = [Shot(text="甲。", prompt="灯下的纸窗。"),
                         Shot(text="乙。", prompt="雪后的长街。")]
    FakeBox.last = None
    MW.QMessageBox = FakeBox
    try:
        win._on_start_direct()
    finally:
        MW.QMessageBox = real_box
    chk("提示词齐全时真的进入 _start", started == [1], started)
    chk("没有弹任何拦截框", FakeBox.last is None, FakeBox.last)

    # B. 有镜头缺提示词 → 拦住，并提示"只补缺失的"
    started.clear()
    win.content.shots = [Shot(text="甲。", prompt="灯下的纸窗。"),
                         Shot(text="乙。", prompt="")]
    MW.QMessageBox = FakeBox
    try:
        win._on_start_direct()
    finally:
        MW.QMessageBox = real_box
    chk("缺提示词时不出片", started == [], started)
    txt = (FakeBox.last or ("", "", ""))[2]
    chk("提示里点名了缺提示词的镜号", "第 2 镜" in txt, txt.splitlines()[:2])
    chk("提示里说明「只补缺失的」", "只补缺失" in txt)

    # C. 配音文本为空 → 拦住
    started.clear()
    win.content.shots = [Shot(text="  ", prompt="某景。")]
    MW.QMessageBox = FakeBox
    try:
        win._on_start_direct()
    finally:
        MW.QMessageBox = real_box
    chk("配音文本为空时不出片", started == [])

    win._start = real_start
    win.close()
    app.processEvents()


def test_poweroff():
    print("\n[2] 「完成后关机」")
    import subprocess
    import ui.main_window as MW
    tmp = tempfile.mkdtemp(prefix="addon_power_")
    win, app = make_window(tmp)
    chk("顶栏有按钮", hasattr(win, "poweroff_btn"))
    chk("是开关型按钮", win.poweroff_btn.isCheckable())
    chk("默认不勾（配置 none）", not win.poweroff_btn.isChecked())

    calls = []

    class FakePopen:
        def __init__(self, args, *a, **k):
            calls.append(list(args))

    real_box = MW.QMessageBox
    real_popen = subprocess.Popen
    real_guard = os.environ.get("DOCGEN_NO_POWEROFF")
    subprocess.Popen = FakePopen          # 拦死真实命令，只看拼装结果
    os.environ.pop("DOCGEN_NO_POWEROFF", None)   # 让 _schedule_poweroff 走到 Popen
    try:
        # A. 关闭状态：完成时不发命令
        win.cfg["after_done_action"] = "none"
        win._schedule_poweroff()
        chk("关闭时不发任何命令", calls == [], calls)

        # B. 打开状态：完成时 60 秒后关机（给用户留取消窗口）
        win.cfg["after_done_action"] = "shutdown"
        win._schedule_poweroff()
        chk("下发关机命令", calls and calls[0][0] == "shutdown", calls)
        chk("关机带 60 秒延迟", calls and calls[0][1:] == ["/s", "/t", "60"],
            calls[0] if calls else None)

        # C. 休眠
        calls.clear()
        win.cfg["after_done_action"] = "hibernate"
        win._schedule_poweroff()
        chk("休眠走 shutdown /h", calls and calls[0][1:] == ["/h"], calls)

        # C2. 安全开关：设了 DOCGEN_NO_POWEROFF=1 就只记日志、不下发
        calls.clear()
        os.environ["DOCGEN_NO_POWEROFF"] = "1"
        win._schedule_poweroff()
        chk("DOCGEN_NO_POWEROFF=1 时不下发命令", calls == [], calls)
        chk("跳过关机时日志里有说明",
            "跳过" in win.log.toPlainText().splitlines()[-1])
        os.environ.pop("DOCGEN_NO_POWEROFF", None)

        # D. 勾选 → 弹一次确认；确认后写配置并同步设置页下拉
        calls.clear()
        FakeBox.answer = FakeBox.Yes
        FakeBox.asked.clear()
        MW.QMessageBox = FakeBox
        win.poweroff_btn.setChecked(True)
        chk("勾选时先弹确认框", len(FakeBox.asked) == 1, FakeBox.asked)
        chk("确认后 cfg 记为 shutdown",
            win.cfg.get("after_done_action") == "shutdown",
            win.cfg.get("after_done_action"))
        chk("设置页下拉同步到「完成后自动关机」",
            win.settings.after_done.currentIndex() == 1,
            win.settings.after_done.currentIndex())

        # E. 确认框选「否」→ 勾回去、配置保持 none
        win.cfg["after_done_action"] = "none"
        FakeBox.answer = FakeBox.No
        win.poweroff_btn.setChecked(False)
        win.poweroff_btn.setChecked(True)
        chk("取消确认后按钮回到未勾选", not win.poweroff_btn.isChecked())
        chk("取消确认后配置仍是 none",
            win.cfg.get("after_done_action") == "none")

        # F. 设置页改了并保存 → 顶栏按钮跟着变
        win.cfg["after_done_action"] = "shutdown"
        win._sync_poweroff_btn()
        chk("设置页保存后按钮跟着勾上", win.poweroff_btn.isChecked())
    finally:
        MW.QMessageBox = real_box
        subprocess.Popen = real_popen
        if real_guard is not None:
            os.environ["DOCGEN_NO_POWEROFF"] = real_guard
    win.close()
    app.processEvents()


def test_open_out():
    print("\n[3] 「输出目录」定位到真正有片子的目录")
    import subprocess
    tmp = tempfile.mkdtemp(prefix="addon_out_")
    real_dir = os.path.join(tmp, "老目录")
    new_dir = os.path.join(tmp, "设置里新填的目录")
    for d in (real_dir, new_dir):
        os.makedirs(d)
    film = os.path.join(real_dir, "完整纪录片_20260101_000000.mp4")
    with open(film, "wb") as f:
        f.write(b"x" * 32)
    win, app = make_window(tmp)
    win.cfg["last_out_dir"] = real_dir
    win.cfg["out_dir"] = new_dir
    win.settings.out_dir_edit.setText(new_dir)

    chk("优先返回最近出片目录", win._resolve_out_dir() == real_dir,
        win._resolve_out_dir())

    calls = []

    class FakePopen:
        def __init__(self, args, *a, **k):
            calls.append(list(args))

    real_popen = subprocess.Popen
    try:
        subprocess.Popen = FakePopen
        win._open_out()
    finally:
        subprocess.Popen = real_popen
    chk("打开了最近出片目录并选中成片",
        calls and calls[0][:2] == ["explorer", "/select,"], calls[:1])
    chk("选中的就是最新成片",
        calls and os.path.basename(calls[0][2]) == os.path.basename(film), calls[:1])
    log = "\n".join(win.log.toPlainText().splitlines()[-4:]) \
        if hasattr(win, "log") else ""
    chk("日志说明为什么切到另一个目录", "成片在" in log, log)

    # 配置里的目录都不存在 → 回落默认目录并建出来
    win.cfg["last_out_dir"] = os.path.join(tmp, "不存在")
    win.cfg["out_dir"] = os.path.join(tmp, "也不存在")
    win.settings.out_dir_edit.setText("")
    d = win._resolve_out_dir()
    chk("两个路径都失效时回落默认目录", os.path.isdir(d), d)
    win.close()
    app.processEvents()


def main():
    for fn in (test_skip_prompt, test_poweroff, test_open_out):
        fn()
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
