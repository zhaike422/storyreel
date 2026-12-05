# -*- coding: utf-8 -*-
"""小说推文生成器 · Web 版后端

把桌面版（PySide6）的界面层换成浏览器界面，核心逻辑（core/）原样复用。
设计要点：
  - core/ 与 Qt 完全解耦，全部是 log / status / progress 回调，直接接到 SSE 日志流上
  - 单任务模型：同一时刻只跑一个生成任务，用线程 + 事件控制启停
  - 配置与桌面版共用同一份 config.json，互不影响
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core import config as cfgmod
from core import llm as llm_mod
from core.models import Shot
from core.pipeline import BuildPipeline
from core.text_splitter import SplitError, split_article

STATIC_DIR = Path(__file__).resolve().parent / "static"
MASK = "••••••••"

app = FastAPI(title="小说推文生成器 StoryReel Web")


# ---------------------------------------------------------------- 任务管理
class Job:
    """单例任务：记录日志、进度、状态，供前端轮询 / SSE 拉取。"""

    def __init__(self, kind: str = "", total: int = 0):
        self.kind = kind
        self.total = total
        self.progress = 0.0
        self.running = False
        self.error = ""
        self.stage = ""
        self.result: dict = {}
        self.logs: deque = deque(maxlen=3000)
        self.seq = 0
        self._lock = threading.Lock()
        self.stop_event = threading.Event()
        self.started_at = 0.0

    # core 里的 log/status 回调都指向这里
    def log(self, msg=""):
        with self._lock:
            self.seq += 1
            self.logs.append(
                {"i": self.seq, "t": time.strftime("%H:%M:%S"), "m": str(msg)}
            )

    def status(self, msg=""):
        self.stage = str(msg)
        self.log(msg)

    def set_progress(self, v):
        try:
            self.progress = max(0.0, min(1.0, float(v)))
        except Exception:
            pass

    def stop_check(self):
        return self.stop_event.is_set()

    def snapshot(self, since: int = 0):
        with self._lock:
            items = [x for x in self.logs if x["i"] > since]
        return {
            "kind": self.kind,
            "running": self.running,
            "progress": round(self.progress, 4),
            "stage": self.stage,
            "error": self.error,
            "seq": self.seq,
            "logs": items,
            "result": self.result,
        }


JOB = Job()


def _ensure_idle():
    if JOB.running:
        raise HTTPException(409, "已有任务在运行，请先停止")


# ---------------------------------------------------------------- 配置
def _public_config(cfg: dict) -> dict:
    out = dict(cfg)
    if out.get("llm_key"):
        out["llm_key"] = MASK
        out["llm_key_set"] = True
    else:
        out["llm_key_set"] = False
    return out


def _build_conn(cfg: dict) -> dict:
    return {
        "base_url": (cfg.get("llm_base") or "").strip(),
        "key": (cfg.get("llm_key") or "").strip(),
        "model": (cfg.get("llm_model") or "").strip(),
    }


@app.get("/api/bootstrap")
def bootstrap():
    cfg = cfgmod.load_config()
    return {
        "config": _public_config(cfg),
        "presets": llm_mod.PRESETS,
        "styles": [{"name": n, "text": t} for n, t in cfgmod.STYLE_TEMPLATES],
        "split_modes": [
            {"key": "sentence", "label": "按句号"},
            {"key": "para", "label": "按段落"},
            {"key": "line", "label": "按行"},
            {"key": "char", "label": "按字数"},
        ],
    }


class ConfigPayload(BaseModel):
    data: dict


@app.post("/api/config")
def save_cfg(payload: ConfigPayload):
    cfg = cfgmod.load_config()
    data = dict(payload.data)
    # 前端回传的掩码表示"没改过 Key"，保留原来的
    if data.get("llm_key") == MASK:
        data.pop("llm_key", None)
    data.pop("llm_key_set", None)
    cfg.update(data)
    cfg = cfgmod.normalize_config(cfg)
    cfgmod.save_config(cfg)
    return {"ok": True, "config": _public_config(cfg)}


class LLMTest(BaseModel):
    base_url: str = ""
    api_key: str = ""
    model: str = ""


@app.post("/api/llm/test")
def test_llm(p: LLMTest):
    key = p.api_key
    if key == MASK:
        key = cfgmod.load_config().get("llm_key", "")
    try:
        out = llm_mod.chat(
            p.base_url.strip(),
            key.strip(),
            p.model.strip(),
            [{"role": "user", "content": "回复两个字：正常"}],
            timeout=45,
            max_tokens=16,
        )
        return {"ok": True, "reply": (out or "").strip()[:200]}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------- 切分
class SplitPayload(BaseModel):
    text: str
    mode: str = "sentence"
    min_len: int = 10
    max_len: int = 30


@app.post("/api/split")
def do_split(p: SplitPayload):
    try:
        parts = split_article(p.text, mode=p.mode, min_len=p.min_len, max_len=p.max_len)
    except SplitError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"切分失败：{e}")
    return {"shots": [{"text": s, "prompt": ""} for s in parts]}


# ---------------------------------------------------------------- 生成提示词
class PromptPayload(BaseModel):
    article: str
    shots: list[dict]
    style: str = ""


@app.post("/api/job/prompts")
def job_prompts(p: PromptPayload):
    _ensure_idle()
    cfg = cfgmod.load_config()
    conn = _build_conn(cfg)
    if not conn["base_url"] or not conn["model"]:
        raise HTTPException(400, "请先在「参数设置」里配置大语言模型")

    JOB.__init__(kind="prompts", total=len(p.shots))
    JOB.running = True
    JOB.started_at = time.time()
    style = p.style or cfg.get("style", "")
    texts = [s.get("text", "") for s in p.shots]

    def worker():
        try:
            JOB.log(f"开始生成画面提示词，共 {len(texts)} 镜")
            prompts, vision = llm_mod.generate_prompts(
                p.article,
                texts,
                style,
                conn,
                vision_text=None,
                log=JOB.log,
                stop_check=JOB.stop_check,
            )
            JOB.result = {"prompts": prompts, "vision": vision}
            if JOB.stop_check():
                JOB.log("已停止，已完成的提示词可以继续使用")
            else:
                JOB.log("提示词生成完成")
        except Exception as e:
            JOB.error = str(e)
            JOB.log(f"[错误] {e}")
        finally:
            JOB.running = False

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True}


# ---------------------------------------------------------------- 出片
class RunPayload(BaseModel):
    shots: list[dict]


@app.post("/api/job/run")
def job_run(p: RunPayload):
    _ensure_idle()
    cfg = cfgmod.load_config()
    shots = []
    for s in p.shots:
        shot = Shot(text=s.get("text", ""), prompt=s.get("prompt", ""))
        shots.append(shot)
    if not shots:
        raise HTTPException(400, "没有镜头")
    missing = [i + 1 for i, s in enumerate(shots) if not s.prompt.strip()]
    if missing:
        raise HTTPException(
            400,
            "第 %s 镜还没有画面提示词，请先生成提示词或手动填写"
            % "、".join(str(i) for i in missing[:10]),
        )

    JOB.__init__(kind="pipeline", total=len(shots))
    JOB.running = True
    JOB.started_at = time.time()

    def worker():
        try:
            pipe = BuildPipeline(
                shots,
                cfg,
                log=JOB.log,
                status=JOB.status,
                progress=JOB.set_progress,
                shot_updated=lambda i: None,
                stop_event=JOB.stop_event,
            )
            out = pipe.run()
            if isinstance(out, dict):
                JOB.result = out
            elif out:
                JOB.result = {"path": str(out)}
            if JOB.stop_check():
                JOB.log("已手动停止，已完成的镜头会保留，下次运行可续跑")
            else:
                JOB.log("全部完成")
        except Exception as e:
            if JOB.stop_check():
                JOB.log("已停止（已完成的镜头会保留，下次可续跑）")
            else:
                JOB.error = str(e)
                JOB.log(f"[错误] {e}")
        finally:
            JOB.running = False

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True}


@app.post("/api/job/stop")
def job_stop():
    if not JOB.running:
        return {"ok": True, "msg": "当前没有运行中的任务"}
    JOB.stop_event.set()
    JOB.log("已发送停止信号，正在收尾…")
    return {"ok": True}


@app.get("/api/job/state")
def job_state(since: int = 0):
    return JOB.snapshot(since)


@app.get("/api/job/stream")
def job_stream(since: int = 0):
    def gen():
        cursor = since
        idle = 0.0
        while True:
            snap = JOB.snapshot(cursor)
            if snap["logs"]:
                cursor = snap["seq"]
                yield "data: " + json.dumps(
                    {"logs": snap["logs"], "progress": snap["progress"],
                     "stage": snap["stage"], "running": snap["running"]},
                    ensure_ascii=False,
                ) + "\n\n"
                idle = 0.0
            else:
                idle += 0.5
                if not snap["running"] and idle > 3:
                    yield "data: " + json.dumps({"done": True}, ensure_ascii=False) + "\n\n"
                    return
                yield ": keep-alive\n\n"
            time.sleep(0.5)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- 成片
@app.get("/api/outputs")
def outputs():
    cfg = cfgmod.load_config()
    out_dir = cfg.get("out_dir") or cfgmod.default_out_dir()
    files = []
    if os.path.isdir(out_dir):
        for root, _dirs, names in os.walk(out_dir):
            for n in names:
                if n.lower().endswith((".mp4", ".mov")):
                    fp = os.path.join(root, n)
                    try:
                        st = os.stat(fp)
                    except OSError:
                        continue
                    files.append({
                        "name": n,
                        "path": fp,
                        "size": st.st_size,
                        "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                    })
    files.sort(key=lambda x: x["path"], reverse=True)
    return {"dir": out_dir, "files": files[:100]}


@app.get("/api/download")
def download(path: str = Query(...)):
    cfg = cfgmod.load_config()
    out_dir = os.path.abspath(cfg.get("out_dir") or cfgmod.default_out_dir())
    target = os.path.abspath(path)
    if not target.startswith(out_dir):
        raise HTTPException(403, "只能下载输出目录里的文件")
    if not os.path.isfile(target):
        raise HTTPException(404, "文件不存在")
    return FileResponse(target, filename=os.path.basename(target))


# ---------------------------------------------------------------- 静态页
@app.get("/", response_class=HTMLResponse)
def index():
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/favicon.ico")
def favicon():
    return JSONResponse(status_code=204, content=None)


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")