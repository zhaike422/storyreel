# -*- coding: utf-8 -*-
"""离屏渲染截图：把新布局真实画出来，用于目视检查。

用法：QT_QPA_PLATFORM=offscreen python _shot_preview.py
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core.config import DEFAULTS  # noqa: E402
from core.models import Shot  # noqa: E402
from ui.theme import QSS  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.command_palette import CommandPalette  # noqa: E402

DEMO = [
    ("两千多年前，一条连接东西方的商路在荒漠中悄然成形。", "广角航拍，驼队穿越塔克拉玛干沙丘，夕阳低照"),
    ("张骞手持汉节，独自走出长安城门，身后是渐渐远去的宫阙。", "中景，古代使者背影，长安城门与城楼，晨雾"),
    ("大漠孤烟升起，商队的铃声在风中一路向西。", "远景，孤烟与沙丘剪影，暖黄调，长焦压缩"),
    ("这条路上，丝绸、香料与思想一同流动，改变了世界的模样。", "俯拍，古地图与丝绸纹样叠化，烛光质感"),
]


def main():
    cfg = dict(DEFAULTS)
    cfg["out_dir"] = os.path.join(os.environ.get("TEMP", "."), "docgen_preview_out")

    app = QApplication([])
    app.setStyleSheet(QSS)

    win = MainWindow(cfg)
    win.content.shots = [Shot(text=t, prompt=p) for t, p in DEMO]
    win.content.article.setPlainText("\n".join(t for t, _ in DEMO))
    win.content._refresh()
    win.append_log("=== AI提示词 + 开始生成 ===")
    win.append_log("按字数切分，共 4 个镜头")
    win.append_log("切分完成，共 4 个镜头")
    win.append_log("提示词完成，正在卸载LLM释放显存...")
    win.append_log("任务开始，共 4 个镜头")
    win.status.setText("第 2/4 镜 · 生图中 · 剩余约 3 分 12 秒")
    win.progress.setValue(37)
    win.resize(1460, 900)
    win.show()
    app.processEvents()

    here = os.path.dirname(os.path.abspath(__file__))
    p1 = os.path.join(here, "_preview_content.png")
    win.grab().save(p1)
    print("saved", p1)

    win.nav.set_current(1)
    app.processEvents()
    p2 = os.path.join(here, "_preview_settings.png")
    win.grab().save(p2)
    print("saved", p2)
    win.nav.set_current(0)
    app.processEvents()

    pal = CommandPalette(win._commands, win)
    pal.resize(600, 440)
    pal.show()
    app.processEvents()
    p3 = os.path.join(here, "_preview_palette.png")
    pal.grab().save(p3)
    print("saved", p3)

    pal._refill("生成")
    app.processEvents()
    p4 = os.path.join(here, "_preview_palette_filtered.png")
    pal.grab().save(p4)
    print("saved", p4)

    win.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
