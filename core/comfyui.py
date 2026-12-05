# -*- coding: utf-8 -*-
"""ComfyUI HTTP API 客户端：提交、轮询、下载、上传音频、清理显存。"""
import json
import os
import time
import uuid
import urllib.parse

import requests


class ComfyUIError(Exception):
    pass


class ComfyUIClient:
    def __init__(self, base_url="http://127.0.0.1:8188", timeout=900, log=print):
        self.base_url = base_url.rstrip("/")
        self.timeout = int(timeout)
        self.log = log
        self.client_id = str(uuid.uuid4())
        # ComfyUI 是本机服务，必须绕过系统代理（7890/1992 等），
        # 否则请求会被代理拦截，表现为连不上 127.0.0.1
        self._no_proxy = {"http": None, "https": None}

    def test_connection(self):
        r = requests.get(self.base_url + "/system_stats", timeout=10,
                         proxies=self._no_proxy)
        r.raise_for_status()
        return r.json().get("system", {}).get("comfyui_version", "unknown")

    def queue_prompt(self, workflow):
        r = requests.post(
            self.base_url + "/prompt",
            json={"prompt": workflow, "client_id": self.client_id}, timeout=30,
            proxies=self._no_proxy)
        if r.status_code != 200:
            raise ComfyUIError(self._explain_reject(r))
        data = r.json()
        # 顶层 error（如 prompt_outputs_failed_validation）优先，否则用户只看到「未返回 prompt_id」
        if data.get("error"):
            raise ComfyUIError(self._explain_reject(r, data=data))
        real = {k: v for k, v in (data.get("node_errors") or {}).items()
                if v and isinstance(v, dict)
                and (v.get("errors") or v.get("valid") is False)}
        if real:
            raise ComfyUIError("工作流节点错误: "
                               + json.dumps(real, ensure_ascii=False)[:800])
        pid = data.get("prompt_id")
        if not pid:
            raise ComfyUIError("未返回 prompt_id: %s" % r.text[:300])
        return pid

    def _explain_reject(self, r, data=None):
        """把 ComfyUI 的校验拒绝翻译成可读的中文提示。"""
        try:
            if data is None:
                data = r.json()
            node_errors = data.get("node_errors") or {}
            lines = []
            for nid, ne in node_errors.items():
                if not isinstance(ne, dict):
                    continue
                ct = ne.get("class_type", "?")
                for e in ne.get("errors") or []:
                    if isinstance(e, dict):
                        msg, det = e.get("message", ""), e.get("details", "")
                    else:
                        msg, det = str(e), ""
                    lines.append("节点%s(%s): %s %s" % (nid, ct, msg, det))
            if not lines:
                # 顶层 error 结构：{"error": {"type":..., "message":..., "details":...}}
                err = data.get("error")
                if isinstance(err, dict):
                    t = err.get("type", "")
                    msg = err.get("message", "")
                    det = err.get("details", "")
                    lines.append("%s %s %s" % (t, msg, det))
                elif err:
                    lines.append(str(err))
            if lines:
                joined = "；".join(lines[:3])
                tip = ""
                if "Invalid audio file" in joined:
                    tip = ("\n解决：参考音频文件在 ComfyUI input 目录中不存在，"
                           "请在「设置」页重新选择音频模板（克隆音色参考）")
                elif "Invalid image file" in joined:
                    tip = ("\n解决：参考图片文件在 ComfyUI input 目录中不存在，"
                           "请重新选择对应素材")
                elif "not in list" in joined or "Value not in list" in joined:
                    tip = ("\n解决：工作流里引用的模型/文件在本机 ComfyUI 中不存在，"
                           "请检查模型是否已下载，或在「工作流节点映射」里改指定")
                return "工作流校验失败：%s%s" % (joined, tip)
        except Exception as e:
            # 解析失败也要给出原始文本 + 解析失败原因，不能静默吞成裸 JSON
            return "提交工作流失败 HTTP %s: %s（解析详情失败: %s）" % (
                r.status_code, r.text[:500], e)
        return "提交工作流失败 HTTP %s: %s" % (r.status_code, r.text[:500])

    @staticmethod
    def _msg_type(m):
        """兼容 ComfyUI 各版本的 status.messages 结构：
        旧版 [{"type":"execution_error","data":{...}}, ...]
        新版 [["execution_error", {...}], ...]
        以及 {"type": ...} 包装。返回事件名字符串，识别不出返回 None。"""
        if isinstance(m, dict):
            return m.get("type") or m.get("event")
        if isinstance(m, (list, tuple)) and m:
            head = m[0]
            if isinstance(head, dict):
                return head.get("type") or head.get("event")
            return head if isinstance(head, str) else None
        return None

    def wait_for_completion(self, prompt_id, poll_interval=2, stop_event=None):
        start = time.time()
        while True:
            if stop_event is not None and stop_event.is_set():
                raise ComfyUIError("已取消")
            r = requests.get("%s/history/%s" % (self.base_url, prompt_id),
                             timeout=15, proxies=self._no_proxy)
            r.raise_for_status()
            hist = r.json()
            if prompt_id in hist:
                item = hist[prompt_id]
                status = item.get("status", {}) or {}
                for m in status.get("messages", []) or []:
                    et = self._msg_type(m)
                    if et == "execution_interrupted":
                        # 用户点了「停止」（主窗口会 POST /interrupt）——
                        # 必须与真错误区分，否则 run_workflow 会把它当失败重跑
                        raise ComfyUIError("已取消：ComfyUI 任务被中断")
                    if et == "execution_error":
                        raise ComfyUIError(
                            "工作流执行出错: " + self._extract_err(m))
                if status.get("status_str") in ("error", "failed"):
                    raise ComfyUIError(
                        "工作流执行失败: " + json.dumps(status,
                                                    ensure_ascii=False)[:800])
                if status.get("completed") is True \
                        or status.get("status_str") == "success":
                    return item
            if time.time() - start > self.timeout:
                raise ComfyUIError("等待超时（%s 秒），prompt_id=%s"
                                   % (self.timeout, prompt_id))
            time.sleep(poll_interval)

    @staticmethod
    def _extract_err(m):
        """从 execution_error 消息里尽量抽出 exception_message（真实错误原因）。"""
        data = None
        if isinstance(m, dict):
            data = m.get("data") or m
        elif isinstance(m, (list, tuple)) and len(m) > 1:
            data = m[1]
        if isinstance(data, dict):
            msg = (data.get("exception_message")
                   or data.get("message")
                   or data.get("exception_type"))
            if msg:
                extra = ""
                if data.get("node_id") is not None:
                    extra = "（节点 %s）" % data.get("node_id")
                return "%s%s" % (msg, extra)
        return json.dumps(m, ensure_ascii=False)[:800]

    def download_output(self, file_info, dest_path):
        params = {"filename": file_info["filename"],
                  "type": file_info.get("type", "output")}
        if file_info.get("subfolder"):
            params["subfolder"] = file_info["subfolder"]
        url = "%s/view?%s" % (self.base_url, urllib.parse.urlencode(params))
        last = None
        for _ in range(3):
            try:
                r = requests.get(url, timeout=180, proxies=self._no_proxy)
                r.raise_for_status()
                ct = (r.headers.get("Content-Type") or "").lower()
                if "text/html" in ct or "charset" in ct:
                    # 文件不存在时 /view 可能返回 HTTP 200 的 HTML 错误页，
                    # 直接写盘会得到一个"伪装成图片的网页"，合成阶段才报错
                    raise ComfyUIError("下载返回的是错误页而非文件: %s"
                                       % r.text[:200])
                if len(r.content) < 64 and not r.content.startswith(
                        (b"\x89PNG", b"\xff\xd8", b"RIFF", b"ID3", b"OggS")):
                    raise ComfyUIError("下载内容过小，疑似失败")
                with open(dest_path, "wb") as f:
                    f.write(r.content)
                return dest_path
            except Exception as e:
                last = e
                time.sleep(2)
        raise ComfyUIError("下载产物失败 %s: %s"
                           % (file_info.get("filename"), last))

    @staticmethod
    def extract_outputs(history_item):
        audios, images, videos = [], [], []
        for _nid, out in (history_item.get("outputs", {}) or {}).items():
            if not isinstance(out, dict):
                continue
            for key in ("audio", "audios"):
                audios.extend(out.get(key, []) or [])
            for key in ("images", "gifs"):
                for f in out.get(key, []) or []:
                    if f.get("type", "output") == "temp":
                        continue
                    images.append(f)
            for key in ("videos",):
                for f in out.get(key, []) or []:
                    videos.append(f)
        return {"audio": audios, "images": images, "videos": videos}

    def run_workflow(self, workflow, retries=2, stop_event=None):
        last = None
        for attempt in range(retries + 1):
            if stop_event is not None and stop_event.is_set():
                raise ComfyUIError("已取消")
            try:
                pid = self.queue_prompt(workflow)
                self.log("    已提交(%s)，等待执行..." % pid[:8])
                item = self.wait_for_completion(pid, stop_event=stop_event)
                outputs = self.extract_outputs(item)
                if not outputs["audio"] and not outputs["images"]:
                    raise ComfyUIError("执行完成但无任何输出产物")
                return outputs
            except ComfyUIError as e:
                last = e
                if "已取消" in str(e):
                    raise
                if attempt < retries:
                    self.log("    失败(第%d次): %s，5秒后重试" % (attempt + 1, e))
                    time.sleep(5)
            except requests.RequestException as e:
                last = ComfyUIError("网络错误: %s" % e)
                if attempt < retries:
                    time.sleep(5)
            except Exception as e:
                # 兜底：非上述两类异常也要记到 last，避免最后 raise last 抛 TypeError
                last = ComfyUIError("工作流执行异常: %s" % e)
                if attempt < retries:
                    time.sleep(5)
        raise last or ComfyUIError("工作流执行失败（无详细信息）")

    def free_memory(self, unload_models=False):
        try:
            r = requests.post(self.base_url + "/free",
                              json={"unload_models": bool(unload_models),
                                    "free_memory": True}, timeout=30,
                       proxies=self._no_proxy)
            return r.status_code == 200
        except Exception:
            return False

    def upload_input_audio(self, local_path):
        url = self.base_url + "/upload/image"
        last = None
        for _ in range(3):
            try:
                with open(local_path, "rb") as f:
                    files = {"image": (os.path.basename(local_path), f)}
                    data = {"type": "input", "overwrite": "true"}
                    r = requests.post(url, files=files, data=data, timeout=180,
                                      proxies=self._no_proxy)
                r.raise_for_status()
                name = r.json().get("name")
                if not name:
                    raise ComfyUIError("上传返回缺少 name: %s" % r.text[:200])
                return name
            except Exception as e:
                last = e
                time.sleep(2)
        raise ComfyUIError("音频模板上传失败: %s" % last)

    def upload_input_file(self, local_path):
        """上传任意文件（图片/音频）到 ComfyUI input 目录，返回文件名。"""
        url = self.base_url + "/upload/image"
        last = None
        for _ in range(3):
            try:
                with open(local_path, "rb") as f:
                    files = {"image": (os.path.basename(local_path), f)}
                    data = {"type": "input", "overwrite": "true"}
                    r = requests.post(url, files=files, data=data, timeout=180,
                                      proxies=self._no_proxy)
                r.raise_for_status()
                name = r.json().get("name")
                if not name:
                    raise ComfyUIError("上传返回缺少 name: %s" % r.text[:200])
                return name
            except Exception as e:
                last = e
                time.sleep(2)
        raise ComfyUIError("上传失败 %s: %s" % (local_path, last))
