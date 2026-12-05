# -*- coding: utf-8 -*-
"""集成验证：在真实 SettingsTab 上验证配置同步修复（用离屏 Qt + 临时配置文件）。

关键点：把 core.config 的 CONFIG_FILE 指到临时目录，避免污染用户真实配置。
"""
import os
import sys
import json
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TMP = tempfile.mkdtemp(prefix="docgen_cfgtest_")
OK, FAIL = [], []


def chk(name, cond, extra=""):
    (OK if cond else FAIL).append(name)
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  " + str(extra)) if extra else ""))


def main():
    import core.config as C
    import core.paths as P
    # 隔离：配置文件与用户数据目录都指到临时目录
    C.CONFIG_FILE = os.path.join(TMP, "config.json")
    try:
        P.user_data_dir = lambda: TMP
    except Exception:
        pass

    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from ui.settings_tab import SettingsTab
    from core.config import DEFAULTS, IMG_WF_NAME

    print("\n[A] 输出目录保存生效（旧 BUG：改了不生效）")
    cfg = dict(DEFAULTS)
    cfg["out_dir"] = os.path.join(TMP, "old_out")
    tab = SettingsTab(cfg)
    new_out = os.path.join(TMP, "new_out")
    tab.out_dir_edit.setText(new_out)      # 模拟用户改目录
    chk("改目录立即回写 cfg", cfg.get("out_dir") == new_out, cfg.get("out_dir"))
    tab.save()
    chk("保存后 cfg 仍是新目录", cfg.get("out_dir") == new_out, cfg.get("out_dir"))
    disk = json.load(open(C.CONFIG_FILE, encoding="utf-8"))
    chk("落盘配置为新目录", disk.get("out_dir") == new_out, disk.get("out_dir"))

    print("\n[B] 未改动设置直接保存不篡改 img_workflow（旧 BUG：必被改成 25步）")
    cfg2 = dict(DEFAULTS)
    cfg2["out_dir"] = TMP
    cfg2["img_workflow"] = IMG_WF_NAME          # 默认名，不在下拉列表
    tab2 = SettingsTab(cfg2)
    tab2.save()
    chk("保存后仍是默认工作流名", cfg2.get("img_workflow") == IMG_WF_NAME,
        cfg2.get("img_workflow"))
    disk2 = json.load(open(C.CONFIG_FILE, encoding="utf-8"))
    chk("落盘也是默认工作流名", disk2.get("img_workflow") == IMG_WF_NAME,
        disk2.get("img_workflow"))

    print("\n[C] 用户主动改生图模型能正确写回")
    tab2.img_wf.setCurrentIndex(1)              # 主动选「50步」
    tab2.save()
    chk("主动改选择写回 50步", cfg2.get("img_workflow") == "qwen_50_step.json",
        cfg2.get("img_workflow"))

    print("\n[D] 输出目录清空时保存不崩（旧写法 makedirs(\"\") 会 FileNotFoundError）")
    cfg3 = dict(DEFAULTS)
    cfg3["out_dir"] = TMP
    tab3 = SettingsTab(cfg3)
    tab3.out_dir_edit.setText("")
    try:
        tab3.save()
        chk("清空目录后保存未抛异常", True)
        chk("已兜底为桌面目录", bool(cfg3.get("out_dir")), cfg3.get("out_dir"))
    except Exception as e:
        chk("清空目录后保存未抛异常", False, e)

    print("\n[E] 测试连接按钮连点不再堆积 Worker（workers 列表可回收）")
    chk("_run_worker 支持 btn 参数与回收", "def _run_worker(self, task, on_done, btn=None)" in
        open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "ui", "settings_tab.py"),
            encoding="utf-8").read())

    print("\n[F] 叠加视频：选中即自动启用（旧 BUG：选了文件却忘勾「启用叠加」→ 出片静默跳过）")
    import core.video as V
    src_video = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "core", "video.py"), encoding="utf-8").read()
    src_set = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "ui", "settings_tab.py"), encoding="utf-8").read()
    # 造一个假素材路径，直接入库（不弹文件对话框）
    fake = os.path.join(TMP, "smoke.mov")
    open(fake, "wb").write(b"\x00" * 8)
    cfg4 = dict(DEFAULTS)
    cfg4["out_dir"] = TMP
    cfg4["overlay_enabled"] = False        # 模拟用户真实配置：默认关闭
    cfg4["overlay_list"] = [fake]
    tab4 = SettingsTab(cfg4)
    chk("初始未勾选启用", not tab4.ov_enabled.isChecked())
    # 模拟"点选视频库条目"——这正是用户以为已经选好了的动作
    tab4.ov_list.setCurrentRow(0)
    chk("选中后 overlay_path 写回", cfg4.get("overlay_path") == fake, cfg4.get("overlay_path"))
    chk("选中即自动勾选启用", tab4.ov_enabled.isChecked())
    chk("选中即写回 overlay_enabled=True", cfg4.get("overlay_enabled") is True,
        cfg4.get("overlay_enabled"))
    tab4.save()
    disk4 = json.load(open(C.CONFIG_FILE, encoding="utf-8"))
    chk("落盘 overlay_enabled=True", disk4.get("overlay_enabled") is True)
    chk("落盘 overlay_path 正确", disk4.get("overlay_path") == fake)
    # 主动取消勾选要能立即写回（用户确实不想叠加时）
    tab4.ov_enabled.setChecked(False)
    chk("取消勾选立即写回 False", cfg4.get("overlay_enabled") is False)
    # 移除全部素材后开关自动关闭，避免悬空
    tab4.ov_enabled.setChecked(True)
    tab4.ov_list.setCurrentRow(0)
    tab4._overlay_remove_selected()
    chk("移除全部素材后自动关闭启用", not tab4.ov_enabled.isChecked())
    chk("移除后 overlay_path 清空", not cfg4.get("overlay_path"))
    # 出片侧兜底：只要 overlay_path 有值且文件存在，即便 enabled=False 也叠加
    chk("assemble_final 兜底：有素材即叠加",
        "_ov_on = bool(cfg.get(\"overlay_enabled\", False)) or bool(ov_path)" in src_video)
    chk("assemble_final 提示文件不存在", "叠加视频文件不存在，已跳过叠加" in src_video)
    chk("assemble_final 提示未选素材", "已勾选「启用叠加」但未选择视频" in src_video)
    chk("开关 toggled 立即写回", "def _on_overlay_toggled" in src_set)

    print("\n[G] 举一反三：所有「选文件类」设置改完即生效，无需点保存")
    # 用户报的 bug 本质是"改了设置但没点保存 → 出片用旧值"。除 overlay 外，
    # 其余同类控件（输出目录 / 配音模板 / BGM）也必须满足同一契约，用测试锁死。
    cfg5 = dict(DEFAULTS)
    cfg5["out_dir"] = TMP
    cfg5["audio_template"] = ""
    cfg5["bgm_path"] = ""
    tab5 = SettingsTab(cfg5)
    a_tpl = os.path.join(TMP, "voice.flac")
    b_tpl = os.path.join(TMP, "music.mp3")
    tab5.audio_tpl.setText(a_tpl)
    chk("配音模板改完立即写回", cfg5.get("audio_template") == a_tpl,
        cfg5.get("audio_template"))
    tab5.bgm_path.setText(b_tpl)
    chk("BGM 路径改完立即写回", cfg5.get("bgm_path") == b_tpl, cfg5.get("bgm_path"))
    tab5.audio_tpl.setText("")
    chk("清空配音模板也写回（可取消）", cfg5.get("audio_template") == "")
    tab5.out_dir_edit.setText(os.path.join(TMP, "out_x"))
    chk("输出目录改完立即写回", cfg5.get("out_dir") == os.path.join(TMP, "out_x"))
    # 源码级契约：三个控件都必须连了 textChanged
    chk("配音模板已接 textChanged", "self.audio_tpl.textChanged.connect" in src_set)
    chk("BGM 已接 textChanged", "self.bgm_path.textChanged.connect" in src_set)
    chk("输出目录已接 textChanged", "self.out_dir_edit.textChanged.connect" in src_set)

    print("\n[H] 举一反三：用户显式指定的文件丢失时有明确日志，不静默跳过")
    src_v = src_video
    src_p = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "core", "pipeline.py"), encoding="utf-8").read()
    chk("BGM 文件不存在有提示", "背景音乐文件不存在，已跳过混音" in src_v)
    chk("配音模板文件不存在有提示", "配音模板文件不存在" in src_p)
    chk("叠加文件不存在有提示", "叠加视频文件不存在" in src_v)

    print("\n" + "=" * 46)
    print("通过 %d 项，失败 %d 项" % (len(OK), len(FAIL)))
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        import shutil
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(code)
