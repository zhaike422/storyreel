# -*- coding: utf-8 -*-
"""程序入口。"""
import sys

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFont

from core.config import load_config, WORKFLOW_NAMES
from core import paths
from core.app_logger import get_logger
from ui.theme import QSS
from ui.main_window import MainWindow


def main():
    log = get_logger()
    log.info("==== 程序启动 ====")
    paths.ensure_user_workflows(WORKFLOW_NAMES, log=log.info)

    app = QApplication(sys.argv)
    app.setApplicationName("纪录片自动生成器")
    app.setStyleSheet(QSS)
    app.setFont(QFont("Microsoft YaHei UI", 9))

    cfg = load_config()
    win = MainWindow(cfg)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
