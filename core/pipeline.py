# -*- coding: utf-8 -*-
"""
构建流水线编排（与界面解耦）。通过回调向外汇报，threading.Event 控制停止。

结构：
    ensure_comfyui()      —— 确保后端可用（已运行 / 按脚本拉起 / 报错）
    ShotJob               —— 一镜的全流程：配音 → 生图 → 合成（可单独复用）
    BuildPipeline         —— 整片编排：准备环境 → 逐镜跑 ShotJob → 总装 → 清理
    regen_shot()          —— 单个镜头重做（界面「重新生成此镜」用）

为什么把「一镜」和「整片」分开：以前逐镜的十个步骤全部内联在 run() 里，
想重做一个镜头只能复制整段流程；界面上的「重新生成」因此一直是个
只弹提示的占位功能。现在 ShotJob 是唯一的一镜实现，整片与单镜共用。

回调：
  log(message)
  status(message)
  progress(float 0~1)
  shot_updated(index)   某镜头的图片/状态变化（界面刷新缩略图）
"""
import datetime
import math
import os
import subprocess
import threading
import time

from . import video
from . import workflow_map as wm
from .comfyui import ComfyUIClient, ComfyUIError
from .config import (IMG_WF_NAME, TTS_WF_NAME, save_config)
from .constants import MAX_TAIL_SILENCE
from .paths import workflow_path


def ensure_comfyui(cfg, client, log, status, stop_event):
    try:
        ver = client.test_connection()
        log("ComfyUI 已在运行（版本 %s）" % ver)
        return
    except Exception:
        pass
    if not cfg.get("auto_start", True):
        raise ComfyUIError("ComfyUI 未运行，且已关闭「自动启动」")
    bat = cfg.get("comfy_bat", "")
    if not bat or not os.path.isfile(bat):
        raise ComfyUIError("ComfyUI 未运行，启动脚本不存在: %s" % bat)
    log("正在启动 ComfyUI: %s" % bat)
    status("正在启动 ComfyUI，首次加载约 1-2 分钟...")
    subprocess.Popen(
        ["cmd", "/c", bat], cwd=os.path.dirname(bat),
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0x00000008))
    for _ in range(120):
        if stop_event.is_set():
            raise ComfyUIError("已取消")
        time.sleep(3)
        try:
            ver = client.test_connection()
            log("ComfyUI 已上线（版本 %s），等待完全就绪..." % ver)
            time.sleep(4)
            return
        except Exception:
            pass
    raise ComfyUIError("等待 ComfyUI 启动超时（约 6 分钟）")


def upload_reference(cfg, client, log, status):
    """上传克隆音色模板；模板缺失时明确告知（返回 None 表示用工作流内置音色）。"""
    tpl = (cfg.get("audio_template") or "").strip()
    if not tpl:
        return None
    if not os.path.isfile(tpl):
        # 选了模板但文件不在（被移动/删除/改名）→ 明确告知，避免下游只报晦涩的 400
        log("提醒：配音模板文件不存在，本次将沿用工作流内置参考音频：%s" % tpl)
        return None
    status("上传音频模板...")
    name = client.upload_input_audio(tpl)
    log("音频模板已上传: %s" % name)
    return name


def project_dirs(project_dir):
    """工程目录下的三个子目录，缺就建。返回 dict。"""
    dirs = {
        "project": project_dir,
        "audio": os.path.join(project_dir, "audio"),
        "image": os.path.join(project_dir, "images"),
        "segment": os.path.join(project_dir, "segments"),
    }
    for key in ("audio", "image", "segment"):
        os.makedirs(dirs[key], exist_ok=True)
    return dirs


def _first_existing(dir_path, tag, exts):
    for ext in exts:
        p = os.path.join(dir_path, tag + ext)
        if os.path.exists(p):
            return p
    return ""


class ShotJob:
    """一镜的装配器：配音（TTS）→ 生图 → 合成片段。

    只依赖 client/cfg/dirs，不依赖「整片」的状态，因此既能被主循环逐镜调用，
    也能被 regen_shot() 单独拿来重做一个镜头。
    """

    def __init__(self, client, cfg, dirs, ref_name=None, log=print,
                 status=print, stop_event=None, mapping_for=None):
        self.client = client
        self.cfg = cfg
        self.dirs = dirs
        self.ref_name = ref_name
        self.log = log
        self.status = status
        self.stop_event = stop_event or threading.Event()
        self._mapping_for = mapping_for or self._default_mapping
        # 工作流模板缓存：整片 200+ 镜时省掉每镜两次磁盘读 + JSON 解析
        self._wf_cache = {}

    def _default_mapping(self, wf_name, wf):
        overrides = self.cfg.get("node_mappings", {}).get(wf_name, {})
        return wm.resolve_mapping(wf, overrides)

    def _workflow(self, wf_name, hint=""):
        """读工作流模板（带缓存）。返回深拷贝，避免上一镜的改动串到下一镜。"""
        if wf_name not in self._wf_cache:
            path = workflow_path(wf_name)
            if not os.path.exists(path):
                # 配置里存着一个已不存在的工作流（如没随包提供的 Krea2）时，
                # 直接 open 会报"系统找不到指定的路径"，用户无从定位
                raise ComfyUIError(
                    "找不到工作流文件「%s」。\n%s" % (wf_name, hint or
                    "请到「设置」页重新选择一个可用的工作流后重试。"))
            self._wf_cache[wf_name] = wm.load_workflow(path)
        import copy
        return copy.deepcopy(self._wf_cache[wf_name])

    # ------------------------------------------------------------------ 配音
    def tts(self, tag, shot):
        cfg = self.cfg
        wf = self._workflow(TTS_WF_NAME)
        mp = self._mapping_for(TTS_WF_NAME, wf)
        node = mp.get(wm.ROLE_TTS_TEXT)
        if not node:
            raise ComfyUIError("未能定位 TTS 文本节点（可在节点映射中指定）")
        wm.set_node_text(wf, node, shot.text.strip())
        # 语言与克隆语速
        tts_lang = cfg.get("tts_lang", "EN")
        tts_speed = float(cfg.get("tts_speed", 1.0) or 1.0)
        for _nid, n in wf.items():
            if "IndexTTS" in n.get("class_type", ""):
                ins = n.get("inputs", {})
                if "lang" in ins:
                    ins["lang"] = tts_lang
                if "duration_factor" in ins:
                    ins["duration_factor"] = round(max(0.5, min(2.0, tts_speed)), 2)
                    self.log("    语速因子: %s" % ins["duration_factor"])
        la = mp.get(wm.ROLE_LOAD_AUDIO)
        if la and self.ref_name:
            wm.set_load_audio(wf, la, self.ref_name)
        elif la and not self.ref_name and wm.is_node_referenced(wf, la):
            # 工作流里残留的参考音频文件在 ComfyUI input 中不存在，
            # 提交必被 400 拒绝——提前给出可操作的报错
            raise ComfyUIError(
                "TTS 工作流需要参考音频（克隆音色），但「设置」页未配置音频模板。\n"
                "请到「设置」页选择一个音频模板文件（wav/flac/mp3）后重试")
        # 必须传 stop_event：否则用户在等 TTS 时点「停止」，
        # ComfyUI 被 /interrupt 中断后这里会当成"执行出错"并重跑最多 2 次
        out = self.client.run_workflow(wf, stop_event=self.stop_event)
        if not out["audio"]:
            raise ComfyUIError("TTS 未输出音频")
        info = out["audio"][0]
        path = os.path.join(self.dirs["audio"],
                            tag + os.path.splitext(info["filename"])[1])
        self.client.download_output(info, path)
        shot.audio_path = path
        shot.audio_duration = video.get_duration(path)
        self.log("    音频已保存")
        return path

    # ------------------------------------------------------------------ 生图
    def image(self, tag, shot):
        cfg = self.cfg
        wf_name = cfg.get("img_workflow") or IMG_WF_NAME
        # 先卸载 TTS 模型释放显存，避免生图模型部分 offload 到 CPU 导致极慢
        self.log("    释放TTS显存...")
        try:
            self.client.free_memory(unload_models=True)
        except Exception as e:
            self.log("    释放显存失败(忽略): %s" % e)
        self.log("    提示词: %s" % shot.prompt[:120])
        wf = self._workflow(wf_name, hint=(
            "请到「设置」页的「生图模型」下拉里重新选择一个可用的工作流后重试。"))
        mp = self._mapping_for(wf_name, wf)
        node = mp.get(wm.ROLE_IMAGE_PROMPT)
        if not node:
            raise ComfyUIError("未能定位画面提示词节点（可在节点映射中指定）")
        # 自动把风格前缀拼到 prompt 前面，确保全片风格统一
        style_prefix = (cfg.get("style") or "").strip()
        full = shot.prompt.strip()
        if style_prefix and style_prefix not in full:
            full = style_prefix + "，" + full
        wm.set_node_text(wf, node, full)
        samplers = wm.find_sampler_nodes(wf)
        steps = wf[samplers[0]]["inputs"].get("steps") if samplers else "?"
        self.log("    生图步数: %s" % steps)
        self._apply_canvas(wf)
        if cfg.get("random_seed", True):
            changed = wm.randomize_seeds(wf)
            if changed:
                self.log("    已随机化种子: %s" % ",".join(changed))
        out = self.client.run_workflow(wf, stop_event=self.stop_event)
        if not out["images"]:
            raise ComfyUIError("生图未输出图片")
        info = out["images"][0]
        path = os.path.join(self.dirs["image"],
                            tag + os.path.splitext(info["filename"])[1])
        self.client.download_output(info, path)
        shot.image_path = path
        self.log("    图片已保存")
        return path

    def _apply_canvas(self, wf):
        """按「百万像素 + 横竖屏」设置文生图节点的画布尺寸。"""
        mpix = float(self.cfg.get("img_mp", 1.0) or 1.0)
        orient = self.cfg.get("img_orient", "横屏")
        side = int(math.sqrt(mpix * 1e6 * 16 / 9)) // 2 * 2
        if orient == "横屏":
            w, h = side, int(side * 9 / 16) // 2 * 2
        else:
            h, w = side, int(side * 9 / 16) // 2 * 2
        for _nid, node in wf.items():
            if node.get("class_type") in ("EmptyLatentImage", "EmptySD3LatentImage"):
                wi = node["inputs"].get("width")
                hi = node["inputs"].get("height")
                # width/height 可能是连线引用到数字节点，也可能是直接数字
                if isinstance(wi, list) and wi:
                    wf[str(wi[0])]["inputs"]["value"] = w
                else:
                    node["inputs"]["width"] = w
                if isinstance(hi, list) and hi:
                    wf[str(hi[0])]["inputs"]["value"] = h
                else:
                    node["inputs"]["height"] = h
                self.log("    分辨率: %dx%d (%.1fMP %s)" % (w, h, mpix, orient))
                return

    # ------------------------------------------------------------------ 合成
    def segment(self, i, tag, shot):
        """图片 + 配音 → 带运镜的片段。i 为 0 基序号（决定运镜方向）。"""
        cfg = self.cfg
        motion = cfg["motion"]
        direction = ("in" if i % 2 == 0 else "out") if motion == "alternate" else motion
        # 中文配音时句间留更多停顿。
        # 原来中文直接 max(tail, 1.2)，配合「每镜都加满」的语义，
        # 224 个镜头的成片里每句之间都有 1.2s 空白，听起来一句一顿。
        # 现在只做小幅上调，且总量受 MAX_TAIL_SILENCE 封顶。
        tail = float(cfg.get("tail_silence", 0.35) or 0.0)
        if cfg.get("tts_lang", "EN") == "ZH":
            tail = max(tail, 0.35)
        tail = min(tail, MAX_TAIL_SILENCE)
        path = os.path.join(self.dirs["segment"], tag + ".mp4")
        video.make_segment(
            shot.image_path, shot.audio_path, path,
            direction=direction, zoom_ratio=cfg["zoom"],
            width=cfg["width"], height=cfg["height"], fps=cfg["fps"],
            tail_silence=tail)
        shot.segment_path = path
        # ⚠️ 下面这行是**唯一**的时长真相，务必以它为准。
        # make_segment 内部 `return duration` 返回的是**配音净时长**
        # （不含句末留白），与片段真实时长差着 tail，混用会误判。
        # 实测（tail=0.35）：配音 4.00 秒 -> 片段 4.36 秒，恒定差 +0.36 秒。
        shot.segment_duration = video.get_duration(path)
        shot.done = True
        self.log("    镜头完成，配音 %.2f 秒（含 %.2f 秒句末留白，片段共 %.2f 秒）"
                 % (shot.audio_duration or 0.0, tail, shot.segment_duration))
        return path

    # ------------------------------------------------------------------ 全流程
    def run(self, i, tag, shot, total=0, eta=""):
        """跑完一镜。返回 {"audio","image","segment"} 三个路径。"""
        idx = i + 1
        if total:
            self.status("第%d/%d镜 · 配音中%s" % (idx, total, eta))
        self.log("[%d/%d] 配音: %s" % (idx, total, shot.text[:120]) if total
                 else "[%d] 配音: %s" % (idx, shot.text[:120]))
        audio = self.tts(tag, shot)
        if self.stop_event.is_set():
            return {"audio": audio, "image": "", "segment": ""}

        if total:
            self.status("第%d/%d镜 · 生图中%s" % (idx, total, eta))
        image = self.image(tag, shot)
        if self.stop_event.is_set():
            return {"audio": audio, "image": image, "segment": ""}

        if total:
            self.status("第%d/%d镜 · 合成中%s" % (idx, total, eta))
        segment = self.segment(i, tag, shot)
        return {"audio": audio, "image": image, "segment": segment}


class BuildPipeline:
    def __init__(self, shots, cfg, log=print, status=print,
                 progress=lambda v: None, shot_updated=lambda i: None,
                 stop_event=None):
        self.shots = shots
        self.cfg = cfg
        self.log = log
        self.status = status
        self.progress = progress
        self.shot_updated = shot_updated
        self.stop_event = stop_event or threading.Event()

    def _mapping(self, wf_name, wf):
        overrides = self.cfg.get("node_mappings", {}).get(wf_name, {})
        return wm.resolve_mapping(wf, overrides)

    # ------------------------------------------------------------------ 准备
    def _prepare(self):
        """连通后端 / 上传音色 / 建工程目录。返回运行上下文 dict。"""
        cfg = self.cfg
        client = ComfyUIClient(cfg["server"], timeout=cfg["timeout"], log=self.log)
        ensure_comfyui(cfg, client, self.log, self.status, self.stop_event)

        self.log("ffmpeg: %s" % video.get_ffmpeg_exe())
        ref_name = upload_reference(cfg, client, self.log, self.status)

        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        project_dir = os.path.join(cfg["out_dir"], "project_%s" % stamp)
        dirs = project_dirs(project_dir)
        self._write_vision(project_dir)
        return {"client": client, "ref_name": ref_name, "stamp": stamp,
                "project_dir": project_dir, "dirs": dirs}

    def _write_vision(self, project_dir):
        """保存基调说明（若提示词由本系统生成，界面会把文本塞进 cfg 临时字段）。"""
        vision = self.cfg.get("_vision")
        if not vision:
            return
        try:
            with open(os.path.join(project_dir, "基调说明.txt"),
                      "w", encoding="utf-8") as f:
                f.write(vision)
        except OSError:
            pass

    def _adopt_existing(self, i, tag, shot, dirs):
        """断点续跑：片段已在则回填音频/图片/时长，不重跑后端。"""
        seg_path = os.path.join(dirs["segment"], tag + ".mp4")
        shot.segment_path = seg_path
        shot.audio_path = _first_existing(dirs["audio"], tag, (".flac", ".wav", ".mp3")) \
            or os.path.join(dirs["audio"], tag + ".flac")
        image = _first_existing(dirs["image"], tag, (".png", ".jpg", ".webp"))
        if image:
            shot.image_path = image
        if os.path.exists(shot.audio_path):
            shot.audio_duration = video.get_duration(shot.audio_path)
        shot.segment_duration = video.get_duration(seg_path)
        shot.done = True
        self.shot_updated(i)

    # ------------------------------------------------------------------ 整片
    def run(self):
        cfg = self.cfg
        shots = self.shots
        total = len(shots)
        ctx = self._prepare()
        dirs = ctx["dirs"]
        project_dir = ctx["project_dir"]
        job = ShotJob(ctx["client"], cfg, dirs, ref_name=ctx["ref_name"],
                      log=self.log, status=self.status,
                      stop_event=self.stop_event, mapping_for=self._mapping)

        avg = float(cfg.get("history_avg", 0.0) or 0.0)
        gen_sum, gen_n, done_count = 0.0, 0, 0

        def _eta():
            return (" · 剩余约 " + self._fmt(avg * (total - done_count))) if avg else ""

        for i, shot in enumerate(shots):
            if self.stop_event.is_set():
                break
            tag = "%04d" % (i + 1)
            self.progress(i / total)
            if not shot.text.strip():
                self.log("第%d镜配音文本为空，跳过" % (i + 1))
                done_count += 1
                continue
            seg_path = os.path.join(dirs["segment"], tag + ".mp4")
            shot.segment_path = seg_path
            if cfg.get("skip_done", True) and os.path.exists(seg_path) \
                    and os.path.getsize(seg_path) > 1000:
                self.log("[%d/%d] 镜头已存在，跳过" % (i + 1, total))
                self._adopt_existing(i, tag, shot, dirs)
                done_count += 1
                continue

            t0 = time.time()
            job.run(i, tag, shot, total, _eta())
            if self.stop_event.is_set() and not shot.done:
                break

            if cfg.get("free_cache", True):
                ctx["client"].free_memory()

            # 单镜耗时 → 滑动平均 → 落盘（「剩余时间」全靠这个 avg）
            dt = time.time() - t0
            gen_sum += dt
            gen_n += 1
            new_avg = gen_sum / gen_n
            old = float(cfg.get("history_avg", 0.0) or 0.0)
            avg = (0.6 * new_avg + 0.4 * old) if old else new_avg
            cfg["history_avg"] = round(avg, 1)
            save_config(cfg)
            done_count += 1
            self.log("    本镜 %.1f 秒，平均 %.1f 秒/镜，剩余 %s"
                     % (dt, avg, self._fmt(avg * (total - done_count))))
            self.shot_updated(i)
            self.progress((i + 1) / total)

        return self._finalize(project_dir, ctx["stamp"])

    def _finalize(self, project_dir, stamp):
        shots = self.shots
        total = len(shots)
        existing = [s for s in shots if s.segment_path and os.path.exists(s.segment_path)]
        if not existing:
            if self.stop_event.is_set():
                # 第一镜还没合成完就点了停止：这是"已停止"，不是"出错中断"。
                # 原来抛 RuntimeError 会让主窗口弹红色错误框，误导用户以为程序出问题。
                self.status("已停止（尚无完成的镜头）")
                self.log("任务已停止：还没有任何已完成镜头，未输出成片")
                return {"path": "", "stopped": True, "duration": 0.0,
                        "segments": 0, "project_dir": project_dir}
            raise RuntimeError("没有任何已完成镜头可合并")

        if self.stop_event.is_set():
            self.status("已停止 · 合并 %d 个镜头..." % len(existing))
            self.log("任务停止，合并 %d/%d 个镜头" % (len(existing), total))
        else:
            self.status("正在合并 %d 个镜头..." % len(existing))
            self.log("全部完成，开始总装...")

        final_path = os.path.join(self.cfg["out_dir"], "完整纪录片_%s.mp4" % stamp)
        final_dur = video.assemble_final(
            existing, self.cfg, os.path.join(project_dir, "segments"),
            final_path, log=self.log)
        self.progress(1.0)
        self.log("成片输出: %s" % final_path)
        self.log("成片时长: %.2f 秒（%d 镜）" % (final_dur, len(existing)))
        self._prune_projects(self.cfg, project_dir, self.log)
        return {"path": final_path, "stopped": self.stop_event.is_set(),
                "duration": final_dur, "segments": len(existing),
                "project_dir": project_dir}

    @staticmethod
    def _prune_projects(cfg, cur_dir, log):
        """出片后清理输出目录里更早的 project_* 工程目录，只保留最近 N 个。

        keep_projects <= 0 表示不清理。只动**名为 project_* 的目录**，且必须
        位于 out_dir 之内，绝不触碰用户的其他文件；当前这次的目录永远跳过。
        """
        try:
            keep = int(cfg.get("keep_projects", 3))
        except (TypeError, ValueError):
            keep = 3
        out_dir = (cfg.get("out_dir") or "").strip()
        if keep <= 0 or not out_dir or not os.path.isdir(out_dir):
            return
        import glob as _glob
        import shutil as _shutil

        def _mt(d):
            try:
                return os.path.getmtime(d)
            except OSError:
                return 0.0

        try:
            dirs = [d for d in _glob.glob(os.path.join(out_dir, "project_*"))
                    if os.path.isdir(d)]
        except Exception:
            return
        if len(dirs) <= keep:
            return
        dirs.sort(key=_mt, reverse=True)
        cur = os.path.abspath(cur_dir)
        for d in dirs[keep:]:
            if os.path.abspath(d) == cur:
                continue          # 双保险：绝不删当前这次
            try:
                _shutil.rmtree(d)
                log("已清理旧工程目录：%s" % os.path.basename(d))
            except Exception as e:
                log("清理旧工程目录失败 %s：%s" % (os.path.basename(d), e))

    @staticmethod
    def _fmt(sec):
        sec = max(0, int(round(sec)))
        if sec >= 3600:
            return "%d时%02d分%02d秒" % (sec // 3600, sec % 3600 // 60, sec % 60)
        if sec >= 60:
            return "%d分%02d秒" % (sec // 60, sec % 60)
        return "%d秒" % sec


def regen_shot(shot, index, cfg, log=print, status=print, stop_event=None,
               project_dir=None, shot_updated=lambda i: None):
    """重做一个镜头（配音 + 生图 + 合成），原地更新 shot 的路径与时长。

    shot   : 要重做的镜头（已带 text / prompt；界面传副本以免失败时丢原值）
    index  : 1 基镜头序号，决定文件名（0001.mp4）与运镜方向
    project_dir: 指定则写回该工程目录（沿用工程，保证「重新合并」用的是新片段），
                 为空则按出片规则新建一个 project_<时间戳>_regen 目录。

    返回 {"segment","image","audio","duration","project_dir"}。
    """
    stop_event = stop_event or threading.Event()
    client = ComfyUIClient(cfg["server"], timeout=cfg["timeout"], log=log)
    ensure_comfyui(cfg, client, log, status, stop_event)
    log("ffmpeg: %s" % video.get_ffmpeg_exe())
    ref_name = upload_reference(cfg, client, log, status)

    if not project_dir:
        # 已有片段 → 写回原工程，避免同一镜的产物散落在两个工程里
        seg = getattr(shot, "segment_path", "") or ""
        if seg and os.path.exists(seg):
            project_dir = os.path.dirname(os.path.dirname(os.path.abspath(seg)))
        else:
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            project_dir = os.path.join(cfg["out_dir"], "project_%s_regen" % stamp)
    dirs = project_dirs(project_dir)
    log("单镜重做 → %s" % project_dir)

    def _mapping(wf_name, wf):
        overrides = cfg.get("node_mappings", {}).get(wf_name, {})
        return wm.resolve_mapping(wf, overrides)

    job = ShotJob(client, cfg, dirs, ref_name=ref_name, log=log, status=status,
                  stop_event=stop_event, mapping_for=_mapping)
    tag = "%04d" % int(index)
    # 旧片段先删：否则下游的 _probe/时长逻辑可能读到上一次的残留
    old_seg = os.path.join(dirs["segment"], tag + ".mp4")
    try:
        if os.path.exists(old_seg):
            os.remove(old_seg)
    except OSError:
        pass
    res = job.run(int(index) - 1, tag, shot)
    if os.path.exists(old_seg) and not res["segment"]:
        res["segment"] = old_seg
    shot_updated(int(index) - 1)
    return {"segment": res["segment"], "image": res["image"],
            "audio": res["audio"],
            "duration": float(getattr(shot, "segment_duration", 0.0) or 0.0),
            "project_dir": project_dir}
