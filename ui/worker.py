# -*- coding: utf-8 -*-
"""后台 Worker：把 core 的回调桥接到 Qt 信号。"""
import threading

from PySide6.QtCore import QThread, Signal


class Worker(QThread):
    sig_log = Signal(str)
    sig_status = Signal(str)
    sig_progress = Signal(float)
    sig_shot = Signal(int)
    sig_done = Signal(object)
    sig_error = Signal(str)

    def __init__(self, task_fn, parent=None):
        """
        task_fn(callbacks, stop_event) -> result
        callbacks: dict(log,status,progress,shot_updated)
        """
        super().__init__(parent)
        self.task_fn = task_fn
        self.stop_event = threading.Event()

    def run(self):
        cb = {
            "log": lambda m: self.sig_log.emit(str(m)),
            "status": lambda m: self.sig_status.emit(str(m)),
            "progress": lambda v: self.sig_progress.emit(float(v)),
            "shot_updated": lambda i: self.sig_shot.emit(int(i)),
        }
        try:
            result = self.task_fn(cb, self.stop_event)
            self.sig_done.emit(result)
        except Exception as e:
            import traceback
            self.sig_log.emit(traceback.format_exc())
            self.sig_error.emit(str(e))

    def request_stop(self):
        self.stop_event.set()
