# -*- coding: utf-8 -*-
"""
路径管理 —— 配置 / 日志 / 工作流 与 工程产物目录彻底解耦。

- 程序目录(app_dir)：源码所在目录或打包后 EXE 所在目录（只读资源 + 可选覆盖）
- 用户数据目录(user_data_dir)：%APPDATA%\\纪录片自动生成器
    config.json   用户配置
    logs\\        运行日志（按日期切分）
    workflows\\   可被用户替换的工作流（首次从内置资源释放）
- 工程产物目录：由配置 out_dir 指定（默认桌面），与上面完全分离
"""
import os
import sys

APP_NAME = "纪录片自动生成器"


def is_frozen():
    return getattr(sys, "frozen", False)


def app_dir():
    """程序所在目录（EXE 目录 / 源码目录）。"""
    if is_frozen():
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_path(rel):
    """打包后只读资源位于 _MEIPASS；源码时位于程序目录。"""
    if is_frozen():
        base = getattr(sys, "_MEIPASS", app_dir())
    else:
        base = app_dir()
    return os.path.join(base, rel)


def user_data_dir():
    """用户数据根目录（%APPDATA%\\纪录片自动生成器）。"""
    root = os.environ.get("APPDATA") or os.path.expanduser("~")
    p = os.path.join(root, APP_NAME)
    os.makedirs(p, exist_ok=True)
    return p


def logs_dir():
    p = os.path.join(user_data_dir(), "logs")
    os.makedirs(p, exist_ok=True)
    return p


def user_workflows_dir():
    """用户可编辑的工作流目录。"""
    p = os.path.join(user_data_dir(), "workflows")
    os.makedirs(p, exist_ok=True)
    return p


def config_path():
    return os.path.join(user_data_dir(), "config.json")


def ensure_user_workflows(names, log=lambda *a: None):
    """
    首次运行把内置工作流释放到用户工作流目录；
    已存在则保留用户版本（不覆盖）。同时兼容 EXE 同目录 workflows（优先级最高）。
    """
    udir = user_workflows_dir()
    for name in names:
        dst = os.path.join(udir, name)
        if not os.path.exists(dst):
            src = resource_path(os.path.join("workflows", name))
            if os.path.exists(src):
                import shutil
                try:
                    shutil.copy(src, dst)
                    log("已释放内置工作流: %s" % name)
                except Exception as e:
                    log("释放工作流失败 %s: %s" % (name, e))


def workflow_path(name):
    """
    查找工作流，优先级：
      1) EXE/程序同目录 workflows（便于绿色版随包携带）
      2) 用户数据目录 workflows（可自由替换）
      3) 打包内置只读资源
    """
    local = os.path.join(app_dir(), "workflows", name)
    if os.path.exists(local):
        return local
    user = os.path.join(user_workflows_dir(), name)
    if os.path.exists(user):
        return user
    return resource_path(os.path.join("workflows", name))
