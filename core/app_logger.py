# -*- coding: utf-8 -*-
"""
日志：同时输出到界面友好的控制台与按日期切分的日志文件。
用法：
    from core.app_logger import get_logger
    log = get_logger()
    log.info("...")          # 文件 + stdout
    log.to_ui(message)       # 交给界面回调（通过 set_ui_sink 注册）
"""
import datetime
import logging
import os

from .paths import logs_dir

_ui_sink = None


def set_ui_sink(fn):
    """注册界面日志回调 fn(level:str, message:str)。"""
    global _ui_sink
    _ui_sink = fn


class _UIHandler(logging.Handler):
    def emit(self, record):
        if _ui_sink is not None:
            try:
                _ui_sink(record.levelname, record.getMessage())
            except Exception:
                pass


def _build_logger():
    logger = logging.getLogger("docgen")
    if logger.handlers:
        return logger
    logger.setLevel(logging.DEBUG)

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")

    # 文件日志（按日期命名，保留最近 20 个）
    # 必须加保护：本模块在导入期即执行（core.config → core.app_logger），
    # 若 %APPDATA% 不可写/被杀软锁定/磁盘满，FileHandler 抛异常会沿导入链
    # 直接冒到 main() 之外——表现为双击 EXE 一闪即退，且日志系统本身就是崩点。
    try:
        fname = "run_%s.log" % datetime.datetime.now().strftime("%Y%m%d")
        fh = logging.FileHandler(os.path.join(logs_dir(), fname),
                                 encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except Exception:
        pass

    # 控制台（打包 windowed 后无 stdout，加保护）
    try:
        ch = logging.StreamHandler()
        ch.setLevel(logging.INFO)
        ch.setFormatter(fmt)
        logger.addHandler(ch)
    except Exception:
        pass

    # 界面
    uh = _UIHandler()
    uh.setLevel(logging.INFO)
    logger.addHandler(uh)

    _purge_old_logs(keep=20)
    return logger


def _purge_old_logs(keep=20):
    try:
        d = logs_dir()
        files = [os.path.join(d, f) for f in os.listdir(d)
                 if f.startswith("run_") and f.endswith(".log")]
        files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for p in files[keep:]:
            try:
                os.remove(p)
            except Exception:
                pass
    except Exception:
        pass


_logger = _build_logger()


def get_logger():
    return _logger
