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


def main() -> None:
    ap = argparse.ArgumentParser(description="小说推文生成器 Web 版")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    try:
        import uvicorn
    except ImportError:
        print("缺少依赖 uvicorn，请先执行：pip install -r requirements.txt")
        sys.exit(1)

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