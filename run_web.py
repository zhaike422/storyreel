# -*- coding: utf-8 -*-
"""小说推文生成器 · Web 版启动入口

用法：
    python run_web.py             # 默认 127.0.0.1:8000，自动打开浏览器
    python run_web.py --port 8081
    python run_web.py --no-browser
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _prefer_venv() -> None:
    """如果用系统 python 直接跑、恰好缺依赖，而本目录有 .venv，就自动换过去。"""
    venv_py = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
    if not os.path.exists(venv_py):
        return
    if os.path.abspath(sys.executable).lower() == os.path.abspath(venv_py).lower():
        return
    try:
        import fastapi  # noqa: F401
        return  # 系统环境也齐活，不用切
    except ImportError:
        pass
    print("检测到本目录自带虚拟环境，改用 .venv 里的 Python 启动…")
    sys.stdout.flush()
    os.execv(venv_py, [venv_py, os.path.abspath(__file__), *sys.argv[1:]])


def main() -> None:
    _prefer_venv()
    ap = argparse.ArgumentParser(description="小说推文生成器 Web 版")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    missing = []
    for mod in ("fastapi", "uvicorn"):
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        venv_py = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
        print("!" * 58)
        print(f"  当前 Python 缺少依赖：{', '.join(missing)}")
        print(f"  正在使用的解释器：{sys.executable}")
        print("")
        if os.path.exists(venv_py) and os.path.abspath(sys.executable).lower() != venv_py.lower():
            print("  本目录已自带虚拟环境，直接用它启动即可：")
            print(f'    "{venv_py}" run_web.py')
        else:
            print("  请先安装依赖（任选其一）：")
            print(f'    "{sys.executable}" -m pip install -r requirements.txt')
            print("  或者直接双击目录里的「启动网页版.bat」，它会自动处理。")
        print("!" * 58)
        sys.exit(1)

    import uvicorn

    url = f"http://{args.host}:{args.port}"
    print("=" * 58)
    print("  小说推文生成器 · StoryReel  (Web)")
    print(f"  服务地址： {url}")
    print("  需要本机已启动 ComfyUI，并在「参数设置」里配好大模型")
    print("  按 Ctrl+C 退出")
    print("=" * 58)

    if not args.no_browser:
        def _open():
            time.sleep(1.2)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()

    os.chdir(ROOT)
    uvicorn.run("web.server:app", host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()