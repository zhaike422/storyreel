# -*- coding: utf-8 -*-
"""Bonsai 本地模型（llama-server）进程管理。

启动：开一个标题固定的独立 CMD 窗口跑启动脚本，
      llama.cpp 自带输出每次请求的 prompt eval / eval 速度（tokens/s），
      用户可直接在窗口里观察。
卸载：按进程名杀 llama-server，再按窗口标题关掉启动窗口。
"""

# 启动窗口标题：卸载时按这个标题找窗口关闭
WINDOW_TITLE = "BonsaiLLM"

# llama-server 进程名
SERVER_PROC = "llama-server.exe"


def start_server(cmd_path):
    """用独立控制台窗口启动本地模型脚本。

    cmd_path: 启动脚本完整路径（如 C:\\AI\\bonsai-mtp\\最终版.cmd）
    返回 Popen；失败抛异常由调用方处理。

    注意：必须用字符串形式传给 shell，保证 start 的第一个参数
    带引号（否则 start 会把它当成要运行的文件，报
    「Windows 找不到文件 'BonsaiLLM'」）。
    """
    import os
    import subprocess
    # 用 abspath 再取目录：cmd_path 为裸文件名时 dirname 会是 ""
    # （Windows 上 cwd="" 可能直接抛 OSError，被上层吞成"启动失败"）
    workdir = os.path.dirname(os.path.abspath(cmd_path))
    return subprocess.Popen(
        'start "%s" "%s"' % (WINDOW_TITLE, os.path.abspath(cmd_path)),
        shell=True, cwd=workdir)


def unload_server():
    """卸载本地模型：杀 llama-server 进程 + 关掉启动 CMD 窗口。

    返回 (model_killed, window_closed) 两个布尔值。
    窗口标题在管理员权限下会带「管理员: 」前缀，所以关窗用
    PowerShell 的子串匹配（*BonsaiLLM*），两种前缀都能关。
    """
    import subprocess
    r1 = subprocess.run(["taskkill", "/F", "/IM", SERVER_PROC],
                        capture_output=True)
    r2 = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-Process | Where-Object {$_.MainWindowTitle -like '*%s*'} | "
         "Stop-Process -Force" % WINDOW_TITLE],
        capture_output=True)
    return r1.returncode == 0, r2.returncode == 0


def is_running():
    """探测 llama-server 是否在运行。"""
    import subprocess
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq %s" % SERVER_PROC],
                       capture_output=True,
                       encoding="gbk", errors="replace")  # 中文系统 tasklist 输出 GBK
    return SERVER_PROC.lower() in (r.stdout or "").lower()
