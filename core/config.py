# -*- coding: utf-8 -*-
"""
配置管理。配置文件位于用户数据目录（与工程产物解耦）。
首次运行自动迁移旧版（EXE / 程序同目录）config.json。
"""
import json
import os

from . import paths
from .app_logger import get_logger

TTS_WF_NAME = "TTS2.5.json"
IMG_WF_NAME = "image_qwen_image_2_1_t2i.json"
WORKFLOW_NAMES = (TTS_WF_NAME, IMG_WF_NAME)

# 画面风格模板
STYLE_TEMPLATES = [
    ("不使用风格（留空）", ""),
    ("古代中国历史纪录片",
     "古代中国历史纪录片质感，电影级柔和侧光，大地色系低饱和色调，"
     "细腻写实国风笔触，4K 超清，16:9 宽画幅，无文字，无水印"),
    ("水墨丹青国风",
     "中国传统水墨画风格，宣纸质感，淡墨晕染，留白意境，写意笔触，"
     "淡雅青灰色调，国风美学，4K，无文字，无水印"),
    ("西方古典油画",
     "西方古典写实油画风格，伦勃朗式柔和光影，暖棕色调，细腻笔触，"
     "厚重质感，博物馆藏画级别，4K，无文字，无水印"),
    ("史诗电影感",
     "史诗电影画面，宏大构图，电影级光影，戏剧性明暗对比，青橙色调，"
     "景深虚化，超高清电影质感，无文字，无水印"),
    ("现代纪实写实",
     "现代纪录片写实风格，自然光线，真实色彩，高细节，纪实摄影质感，"
     "平实客观构图，4K 超清，无文字，无水印"),
    ("怀旧老胶片",
     "怀旧老胶片质感，暖黄色调，轻微胶片颗粒，柔和光晕，复古色彩，"
     "年代电影感，4K，无文字，无水印"),
    ("冷调科技感",
     "现代科技感画面，冷蓝青色调，简洁构图，微光质感，高对比，"
     "未来氛围，4K 超清，无文字，无水印"),
    ("黑金质感",
     "黑金配色，低调奢华质感，暗背景金色高光，戏剧化聚光，"
     "高级商业摄影质感，4K，无文字，无水印"),
    ("韩式漫画（Webtoon）",
     "韩式网漫插画风格，干净流畅的线条，柔和赛璐璐上色，通透皮肤质感，"
     "清透自然光，粉嫩低饱和色调，唯美写实人物，现代都市背景，4K，无文字，无水印"),
    ("宫崎骏 / 吉卜力风格",
     "吉卜力动画风格，手绘水彩质感，温暖治愈的色调，蓝天白云绿草地，"
     "柔和自然光，细腻笔触，充满生活气息的场景，宫崎骏式背景，4K，无文字，无水印"),
    ("皮克斯 / 迪士尼 3D 动画",
     "皮克斯 3D 动画电影风格，圆润可爱的人物造型，次表面散射皮肤质感，"
     "柔和全局光照，色彩明快饱和，景深虚化，院线动画质感，4K，无文字，无水印"),
    ("新海诚风格",
     "新海诚动画电影风格，极致光影，通透蓝天与云层，反光玻璃与湿润街道，"
     "细腻空气感，蓝橙对比色调，梦幻唯美背景，4K，无文字，无水印"),
    ("日式赛璐璐动画",
     "日式动画赛璐璐风格，清晰轮廓线，平涂色块，高饱和色彩，"
     "经典日系动画背景，戏剧性光影，4K，无文字，无水印"),
    ("赛博朋克",
     "赛博朋克风格，霓虹灯蓝紫与品红配色，雨夜湿润街道反射，未来都市高楼，"
     "高对比暗调，发光元素，未来科技感，4K，无文字，无水印"),
    ("水彩绘本",
     "儿童绘本水彩插画风格，水彩晕染质感，柔和粉嫩色彩，手绘笔触，"
     "温馨治愈氛围，纸张纹理，4K，无文字，无水印"),
    ("暗黑哥特",
     "暗黑哥特风格，低暗冷色调，烛光与阴影，古老石砌城堡，神秘忧郁氛围，"
     "伦勃朗式暗部光影，4K，无文字，无水印"),
    ("复古 80 年代 VHS",
     "1980 年代复古 VHS 录像带质感，暖橙青色调，轻微扫描线与色偏，"
     "怀旧颗粒感，柔和光晕，年代纪录片氛围，4K，无文字，无水印"),
]
STYLE_DEFAULT_TEXT = STYLE_TEMPLATES[1][1]

DEFAULTS = {
    # ComfyUI
    "server": "http://127.0.0.1:8188",
    "comfy_bat": r"C:\ComfyUI_windows_portable\run_nvidia_gpu.bat",
    "auto_start": True,
    # LLM
    "llm_preset": "DeepSeek",
    "llm_base": "https://api.deepseek.com",
    "llm_key": "",
    "llm_model": "deepseek-chat",
    "llm_concurrency": 0,   # 提示词生成并发批数；0=自动（本地2 / 在线API 6）
    "bonsai_start_cmd": "",   # 本地模型启动脚本；留空会自动探测常见位置
    "bonsai_stop_cmd": "",
    # 风格 / 切割
    "style": STYLE_DEFAULT_TEXT,
    "split_mode": "char",
    "split_min": 15,
    "split_max": 80,
    # 配音
    "audio_template": "",
    "tts_lang": "EN",   # IndexTTS 语言: EN/ZH/JP/KR/...
    "tts_speed": 1.0,   # 克隆语速（IndexTTS duration_factor）：<1 加快，>1 放慢
    # 生图（工作流 / 画幅）
    "img_workflow": IMG_WF_NAME,   # 工作流文件名，同时是 node_mappings 的键
    "img_mp": 1.0,                 # 生图分辨率（百万像素）
    "img_orient": "横屏",           # 横屏 / 竖屏
    # 视频
    "out_dir": "",
    # 最近一次"真正出片"写到的目录。「输出目录」按钮按它定位，
    # 避免设置页被改过后打开到一个没有成片的空文件夹
    "last_out_dir": "",
    "keep_projects": 3,           # 出片后保留最近 N 个 project_* 工程目录；-1 = 不自动清理
    "width": 1920,
    "height": 1080,
    "fps": 25,
    "motion": "alternate",
    "zoom": 0.10,
    "tail_silence": 0.35,
    # 硬件编码：auto=有独显就用 GPU / off=只用 CPU / on=强制 GPU(失败则回退)
    # 默认改为 off（仅 CPU）。2026-10-03 起：GPU 编码在这台机器上实测不稳，
    # 且最终汇合阶段的串行 xfade 无论 CPU/GPU 都会吃掉大量内存（见 video.X_CHUNK 注释），
    # 两者叠加导致整机失去响应。CPU 慢但稳定，慢十几分钟比死机划算。
    # 需要提速时可在「设置 → 叠加/烧字幕编码」手动选自动或强制 GPU。
    "hwaccel": "off",
    # 字幕
    "subtitle_enabled": True,
    "subtitle_script": "simplified",  # simplified 简体 / traditional 繁体
    "subtitle_size": 48,          # ASS坐标系(1920x1080)下字号
    "subtitle_outline": 1,
    "subtitle_margin_v": 56,      # 字幕距画面底部的像素距离
    "subtitle_margin_lr": 192,    # 左右各留10%空白 (1920*0.1)
    # 背景音乐
    "bgm_path": "",
    "bgm_volume": 0.18,
    "bgm_loop": True,
    # 透明视频叠加（水印/角标/光效等带 alpha 通道的 mov，循环铺满全片）
    "overlay_path": "",
    "overlay_list": [],           # 叠加视频库（可添加多个，选中即用）
    "overlay_enabled": False,
    "overlay_opacity": 1.0,       # 0~1，叠加视频的不透明度
    "overlay_scale": 1.0,         # 0.1~1，相对成片尺寸的缩放比例
    "overlay_pos": "center",      # center/top-left/top-right/bottom-left/bottom-right
    "overlay_loop": True,         # (旧字段，兼容保留) True=循环铺满 / False=只播一次
    "overlay_loop_mode": "loop",  # loop=循环铺满 / once=只播放一次 / freeze=播完后停在最后一帧
    # 转场
    "transition": "fade",        # none / fade / fadeblack / dissolve
    "transition_dur": 0.6,
    # 其他
    "timeout": 900,
    "free_cache": True,
    "random_seed": True,
    "skip_done": True,
    "history_avg": 0.0,
    "after_done_action": "none",  # none / shutdown / hibernate
    # 工作流节点手动映射（key: 工作流文件名，value: 角色->节点id）
    "node_mappings": {},
}


# 默认输出目录名（放在用户「文档」下，避免污染桌面）
OUTPUT_DIR_NAME = "纪录片成片"


# ---------------------------------------------------------------------------
# 配置契约：单一真相
# ---------------------------------------------------------------------------
# 为什么要有这一段：以前每加一个配置项，要分别改三处——DEFAULTS 里的默认值、
# SettingsTab 构造函数里的读值、以及 SettingsTab.sync_to_cfg 里的写回。
# 三处没人强制对齐，于是陆续漂移出这些问题：
#   subtitle_font / t2i_steps  有默认值、落过盘，但没有任何代码读取；
#   img_mp / img_orient / img_workflow  只在界面写回，DEFAULTS 里根本没有，
#   pipeline 只能靠 cfg.get(key, 硬编码兜底) 自己补默认值 —— 两套真相。
# 现在由下表统一约束「类型 / 范围 / 合法枚举」，load_config 逐键归一化：
# 越界、类型不对、枚举不认识的值一律回落默认值并记日志，
# 下游（pipeline / video / settings）可以直接信任 cfg，不再各写一份兜底。
#
# 加新配置项的正确姿势：先在 DEFAULTS 里写默认值，再在下面的表里声明约束
# （纯字符串/路径类可以只放 DEFAULTS）。运行期临时字段一律用 "_" 前缀，
# 它们不会被写进 config.json。

# 运行期字段前缀：只活在内存里，save_config 落盘时剥掉
RUNTIME_PREFIX = "_"

# 已废弃的键：老配置里还留着，读盘时直接丢弃，避免"看着有、其实没人用"
DEPRECATED_KEYS = (
    "t2i_steps",      # 采样步数已由工作流自身决定
    "subtitle_font",  # 字幕字体由 subtitle_script 推导（见 core.subtitle.font_name）
)

# 合法枚举：不在表里的值视为无效，回落 DEFAULTS
ENUMS = {
    "split_mode": ("char", "paragraph", "line", "sentence"),
    "tts_lang": ("EN", "ZH", "JP", "KR", "ES", "AR", "ZH/EN"),
    "motion": ("alternate", "in", "out", "still"),
    "hwaccel": ("off", "auto", "on"),
    "subtitle_script": ("simplified", "traditional"),
    "overlay_pos": ("center", "top-left", "top-right",
                    "bottom-left", "bottom-right"),
    "overlay_loop_mode": ("loop", "once", "freeze"),
    "transition": ("none", "fade", "fadeblack", "dissolve"),
    "after_done_action": ("none", "shutdown", "hibernate"),
    "img_orient": ("横屏", "竖屏"),
}

# 整数范围（闭区间）。keep_projects 的 -1 表示"永不清理"
INT_RANGES = {
    "width": (320, 7680),
    "height": (320, 4320),
    "fps": (1, 120),
    "subtitle_size": (10, 60),
    "subtitle_outline": (0, 5),
    "subtitle_margin_v": (0, 400),
    "subtitle_margin_lr": (0, 960),
    "timeout": (30, 7200),
    "keep_projects": (-1, 100),
    "llm_concurrency": (0, 16),
}

# 浮点范围（闭区间）
FLOAT_RANGES = {
    "zoom": (0.0, 0.5),
    "tail_silence": (0.0, 3.0),
    "bgm_volume": (0.0, 1.0),
    "overlay_opacity": (0.0, 1.0),
    "overlay_scale": (0.01, 1.0),
    "transition_dur": (0.1, 3.0),
    "tts_speed": (0.5, 2.0),
    "img_mp": (0.25, 4.0),
}

# 布尔开关
BOOL_KEYS = (
    "auto_start", "subtitle_enabled", "bgm_loop", "overlay_enabled",
    "overlay_loop", "free_cache", "random_seed", "skip_done",
)

# 字符串类键的通用清洗（去掉路径首尾空白与包裹引号）
_PATH_KEYS = (
    "out_dir", "last_out_dir", "ref_audio", "audio_template", "bgm_path",
    "overlay_path", "bonsai_start_cmd", "bonsai_stop_cmd", "http_url",
    "local_url", "llm_video_model", "img_workflow",
)


def _to_int(v, default):
    if isinstance(v, bool):
        return default
    if isinstance(v, int):
        return v
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return default


def _to_float(v, default):
    if isinstance(v, bool):
        return default
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return default


def _to_bool(v, default):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    s = str(v).strip().lower()
    if s in ("1", "true", "yes", "on", "y"):
        return True
    if s in ("0", "false", "no", "off", "n", ""):
        return False
    return default


def normalize_config(cfg, log=None):
    """把 cfg 归一化到「可信任」状态，原地修改并返回 cfg。

    幂等：对已经是合法值的配置再跑一遍不产生任何改动，
    所以可以放心在每次 load_config 之后调用。
    log: 可选，回调 (level, msg, args)；默认写 app_logger。
    """
    log = log or (lambda level, msg, args: getattr(get_logger(), level)(msg, *args))

    for k, (lo, hi) in INT_RANGES.items():
        if k not in cfg:
            continue
        d = _to_int(DEFAULTS.get(k), 0)
        v = _to_int(cfg[k], d)
        clamped = min(max(v, lo), hi)
        if clamped != v:
            log("info", "配置 %s=%r 超出范围 [%s, %s]，已收到 %s", (k, cfg[k], lo, hi, clamped))
        cfg[k] = clamped

    for k, (lo, hi) in FLOAT_RANGES.items():
        if k not in cfg:
            continue
        d = _to_float(DEFAULTS.get(k), 0.0)
        v = _to_float(cfg[k], d)
        if DEFAULTS.get(k) == 1.0:      # 倍率类保留三位，避免 0.9999999
            v = round(v, 3)
        clamped = min(max(v, lo), hi)
        if clamped != v:
            log("info", "配置 %s=%r 超出范围 [%s, %s]，已收到 %s", (k, cfg[k], lo, hi, clamped))
        cfg[k] = clamped

    for k in BOOL_KEYS:
        if k in cfg:
            cfg[k] = _to_bool(cfg[k], bool(DEFAULTS.get(k)))

    for k, allowed in ENUMS.items():
        if k not in cfg:
            continue
        v = str(cfg[k]).strip()
        if v not in allowed:
            log("warning", "配置 %s=%r 不是合法取值 %s，已回落默认 %r",
                (k, cfg[k], allowed, DEFAULTS.get(k)))
            v = DEFAULTS.get(k)
        cfg[k] = v

    for k in _PATH_KEYS:
        if k in cfg and isinstance(cfg[k], str):
            cfg[k] = cfg[k].strip().strip('"').strip("'")

    # 所有 DEFAULTS 键在缺失时补齐（老配置缺新键）
    for k, v in DEFAULTS.items():
        cfg.setdefault(k, json.loads(json.dumps(v)))
    return cfg


def persistable(cfg):
    """返回可写盘的配置副本：剥掉运行时字段（"_" 前缀）。"""
    return {k: v for k, v in cfg.items() if not str(k).startswith(RUNTIME_PREFIX)}



def default_out_dir():
    """默认的成片输出目录：~/Documents/纪录片成片。

    历史版本把空值兜底成桌面根目录，于是每次出片的 project_<时间戳> 工程目录
    （一次 60+ 个文件）直接堆在桌面上，长年累积成"桌面垃圾"。
    """
    home = os.path.expanduser("~")
    docs = os.path.join(home, "Documents")
    base = docs if os.path.isdir(docs) else home
    return os.path.join(base, OUTPUT_DIR_NAME)


def _norm_path(p):
    return os.path.normcase(os.path.normpath(os.path.abspath(p or "")))


def migrate_desktop_out_dir(p):
    """旧版兜底把 out_dir 写成了桌面根目录 → 迁到文档下的专用目录。

    只在**精确等于桌面根目录**时迁移；子目录（如 桌面\\我的片子）视为用户
    主动选择，保持不动。返回迁移后的路径。
    """
    if not p:
        return p
    try:
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        if _norm_path(p) != _norm_path(desktop):
            return p
    except Exception:
        return p
    newp = default_out_dir()
    get_logger().info(
        "输出目录由桌面根目录迁移到 %s（原设置会让每次出片的工程目录堆在桌面）", newp)
    return newp


# 随软件目录一起分发的本地模型（_bonsai 子目录：runtime / gguf / 最终版.cmd）
# 放在最前面：换一台电脑时无需重新指定路径，程序目录跟着走就能用
BONSAI_BUNDLED_SCRIPT = os.path.join(paths.app_dir(), "_bonsai", "最终版.cmd")

# 本地模型启动脚本的常见位置（配置无效时自动探测并写回配置）
BONSAI_SCRIPT_CANDIDATES = (
    BONSAI_BUNDLED_SCRIPT,
    r"C:\AI\bonsai-mtp\最终版.cmd",
    r"D:\AI\bonsai-mtp\start-bonsai.cmd",
)
BONSAI_STOP_NAMES = ("stop-bonsai.cmd", "停止版.cmd", "stop.cmd")


def resolve_bonsai_cmd(cfg, key="bonsai_start_cmd"):
    """返回可用的本地模型脚本路径；配置里的路径无效时探测常见位置并写回。

    找不到返回空字符串。start 脚本按候选表探测；stop 脚本在同目录按常见名探测。
    """
    cmd = (cfg.get(key) or "").strip()
    if cmd and os.path.isfile(cmd):
        return cmd
    for cand in BONSAI_SCRIPT_CANDIDATES:
        if key == "bonsai_stop_cmd":
            base = os.path.dirname(cand)
            hit = next((os.path.join(base, n)
                        for n in BONSAI_STOP_NAMES
                        if os.path.isfile(os.path.join(base, n))), None)
            if not hit:
                continue
            cand = hit
        if os.path.isfile(cand):
            cfg[key] = cand
            try:
                save_config(cfg)
            except Exception:
                pass
            return cand
    return ""


def _migrate_legacy():
    """若用户数据目录还没有 config，但旧位置有，则迁移。"""
    if os.path.exists(paths.config_path()):
        return
    for loc in (os.path.join(paths.app_dir(), "config.json"),
                os.path.join(os.path.dirname(paths.app_dir()), "config.json")):
        if os.path.exists(loc):
            try:
                with open(loc, "r", encoding="utf-8") as f:
                    data = json.load(f)
                with open(paths.config_path(), "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                get_logger().info("已迁移旧版配置: %s", loc)
                return
            except Exception:
                pass


def _migrate_saved(cfg, saved, dropped):
    """把旧版配置迁移到当前结构；saved 是磁盘上的原始内容（可能缺键）。"""
    # 旧版只有 overlay_loop 布尔；迁移成循环方式字符串
    if "overlay_loop_mode" not in saved:
        cfg["overlay_loop_mode"] = "loop" if cfg.get("overlay_loop", True) else "once"
    # 旧版只选了一个文件但库里还没有：把它加进视频库
    if cfg.get("overlay_path") and cfg.get("overlay_path") not in (cfg.get("overlay_list") or []):
        cfg["overlay_list"] = [cfg["overlay_path"]] + list(cfg.get("overlay_list") or [])
    if not isinstance(cfg.get("overlay_list"), list):
        cfg["overlay_list"] = []
    if dropped:
        get_logger().info("已忽略废弃配置项: %s", "、".join(dropped))
    return cfg


def load_config():
    _migrate_legacy()
    cfg = json.loads(json.dumps(DEFAULTS))
    p = paths.config_path()
    dropped = []
    try:
        with open(p, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if not isinstance(saved, dict):
            raise ValueError("config.json 根节点不是对象（实际为 %s）"
                             % type(saved).__name__)
        for k, v in saved.items():
            # 运行时字段（如流水线塞进去的 _vision 基调文本）不还原：
            # 它们只在一次运行的上下文里有效，落进 cfg 只会让配置越滚越大。
            if str(k).startswith(RUNTIME_PREFIX):
                continue
            if k in DEPRECATED_KEYS:
                dropped.append(k)
                continue
            cfg[k] = v
    except FileNotFoundError:
        saved = {}                 # 首次运行，正常
    except Exception as e:
        # 文件存在但损坏/被手改坏：备份原文件后用默认值，避免下次保存把它彻底覆盖掉
        saved = {}
        try:
            import shutil
            shutil.copy(p, p + ".bak")
            get_logger().warning(
                "配置文件损坏，已备份为 config.json.bak 并使用默认值: %s", e)
        except Exception:
            get_logger().warning("配置文件损坏且备份失败，将使用默认值: %s", e)
    _migrate_saved(cfg, saved, dropped)
    if not cfg.get("out_dir"):
        cfg["out_dir"] = default_out_dir()
    else:
        # 旧版兜底写死的桌面根目录 → 迁到文档下，避免继续污染桌面
        cfg["out_dir"] = migrate_desktop_out_dir(cfg["out_dir"])
    return normalize_config(cfg)


def save_config(cfg):
    """原子写盘：先写临时文件再替换。

    出片流程每完成一个镜头就会调用一次；若直接以 "w" 打开目标文件，
    进程被杀/断电/磁盘满时会留下半截 JSON，下次启动即"配置全丢"。
    """
    p = paths.config_path()
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            # 只写持久项："_" 前缀的运行时字段（如 _vision）不进 config.json
            json.dump(persistable(cfg), f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)         # 同分区原子替换
    except Exception as e:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        get_logger().warning("保存配置失败: %s", e)

