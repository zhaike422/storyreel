# -*- coding: utf-8 -*-
"""核验打包产物：新模块是否真的进了最终 EXE。

PyInstaller 会把字节码压进 PYZ，直接 grep EXE 搜不到源码符号（假阴性）。
正确做法：从 EXE 这个 CArchive 里取出内嵌的 PYZ.pyz，再按模块名取出 code object，
检查模块名表 / 函数名 / 字符串常量。

用法：python tests/verify_package.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE = ROOT / "dist" / "纪录片自动生成器" / "纪录片自动生成器.exe"
INTERNAL = ROOT / "dist" / "纪录片自动生成器" / "_internal"

# 期望出现在包里的模块
WANT_MODULES = [
    "ui.main_window", "ui.nav_rail", "ui.command_palette",
    "ui.content_tab", "ui.settings_tab", "ui.theme", "ui.worker",
    "core.paths", "core.config", "core.pipeline", "core.video", "core.llm",
]

# (模块, [必须命中的符号])  —— 中文串阈值低，用子串匹配
WANT_SYMBOLS = {
    "ui.content_tab": ["load_article_file", "reset_all", "AI 生成画面提示词",
                       "_on_regen_one_done", "prompts_ready", "start_server",
                       "llm_release", "_on_review_done",
                       "AI提示词 + 开始生成", "auto_btn", "auto_flow",
                       "flow_failed", "split_by_params", "_gen_running",
                       "ai_write_btn",
                       # 2026-11-22 加「跳过提示词，直接开始生成」：
                       # 已有提示词时不再白跑一遍 LLM
                       "skip_btn", "start_direct", "跳过提示词，直接开始生成",
                       "不合时代的现代元素", "缺少场景交代"],
    "ui.main_window": ["_on_start_direct", "_on_poweroff_toggled",
                       "_set_after_done", "_schedule_poweroff",
                       "_sync_poweroff_btn", "_resolve_out_dir",
                       "poweroff_btn", "last_out_dir", "DOCGEN_NO_POWEROFF"],
    "ui.settings_tab": ["tts_speed", "克隆语速", "llm_conc", "生成并发数",
                        "start_server", "unload_server",
                        "_resolve_wf_index", "_on_wf_changed", "_on_out_dir_changed",
                        "_overlay", "ov_enabled", "ov_list", "ov_opacity",
                        "ov_scale", "ov_pos", "ov_loop_mode",
                        "_overlay_add_files", "_overlay_remove_selected",
                        "_on_overlay_selected", "_on_overlay_toggled",
                        "_on_audio_tpl_changed", "_on_bgm_path_changed",
                        "叠加视频库", "循环方式"],
    "core.pipeline": ["tts_speed", "duration_factor",
                      "配音模板文件不存在，本次将沿用工作流内置参考音频"],
    "core.video": ["_overlay_video", "has_alpha", "_probe_fps",
                   "OVERLAY_POS", "OVERLAY_POS_LABELS", "OVERLAY_LOOP_LABELS",
                   "_overlay_loop_mode", "overlay_enabled", "overlay_opacity",
                   "colorchannelmixer", "-stream_loop",
                   "tpad=stop_mode=clone", "eof_action=pass",
                   "叠加视频文件不存在，已跳过叠加",
                   "背景音乐文件不存在，已跳过混音",
                   # 2026-10-04 修「成片里混进别的配音」——
                   # AAC priming 样本经 concat demuxer 逐批累积，
                   # 必须确认这三个符号进了包，否则成片音画又会错位。
                   "_count_frames", "-frames:v",
                   "视频流复制 + 音频重编码对齐汇合"],
    "core.config": ["tts_speed", "llm_concurrency", "last_out_dir",
                    "after_done_action"],
    "core.llm": ["_run_batch", "detect_local_slots", "max_workers",
                 "REGEN_SYS", "regen_single_prompt", "文字载体",
                 "normalize_quotes", "clean_prompt", "find_vision_leaks",
                 "strip_stray_latin",
                 "find_modern_leaks", "find_person_only", "_starts_with_scene",
                 "_MODERN_WORDS", "_MODERN_BAN_CTX", "_SCENE_WORDS",
                 "一字不漏、不增不减", "不用拼音、不用英文", "必须按下列顺序逐项写全",
                 "整批重试一次", "模型输出漂移",
                 "MIN_PROMPT_CHARS", "_enrich_once", "已自动补写到",
                 "QWEN_SPEC", "场景 → 环境层次 → 光线 → 材质 → 构图」的顺序分层展开", "越靠前权重越高",
                 "SCENE_SPEC", "ERA_SPEC", "画面主体＝一幕场景，不是一个人物的肖像",
                 "严禁把每一镜都写成「一个人站在某处做某事」的人物照",
                 "东亚汉族面容", "绝不出现现代短发、寸头、染发", "不得把朝代混搭",
                 "①场景主体", "②场景中的人与物", "时代考据基准",
                 "strip_anchor_sentence", "find_anchor_phrases",
                 "严禁写「这是一张……的画面」",
                 "strip_style_tail", "find_style_tails",
                 "结尾也不要写整体风格、色调、质感的收束句",
                 "TEXT_CARRIER_SPEC", "find_text_carrier_missing",
                 "建筑门楣类", "书籍典籍类", "生活日用小件",
                 "不写「××字」", "逐处分别写出",
                 "只要画面里存在带字的载体，这就是硬指标，漏写视为本条不合格"],
    "core.comfyui": ["_msg_type", "_extract_err", "exception_message"],
    "ui.main_window": ["_cmd", "_build_menu_bar", "open_palette", "_build_status_bar",
                       "搜索命令", "命令面板", "_set_panel", "_set_log", "新建项目",
                       "卸载LLM", "_release_llm", "_on_auto_flow", "_on_flow_failed"],
    "ui.nav_rail": ["NavRail", "set_current", "changed", "NavButton"],
    "ui.command_palette": ["CommandPalette", "fuzzy_score", "_run_current", "_refill",
                           "输入命令关键词"],
    "core.bonsai": ["start_server", "unload_server", "BonsaiLLM", "llama-server.exe"],
}


def walk_code(code, want):
    """递归收集 code object 里命中的符号。"""
    found = set()
    found.update(s for s in code.co_names if s in want)
    found.update(s for s in code.co_varnames if s in want)   # 局部变量在 co_varnames
    for k in code.co_consts:
        if isinstance(k, str):
            if k in want:
                found.add(k)
            else:
                found.update(w for w in want if len(w) >= 3 and w in k)  # f-string 子串
        elif isinstance(k, (tuple, list, frozenset)):
            for it in k:
                if isinstance(it, str):
                    if it in want:
                        found.add(it)
                    else:
                        found.update(w for w in want if len(w) >= 3 and w in it)
        elif hasattr(k, "co_consts"):
            found |= walk_code(k, want)
    return found


def main():
    if not EXE.exists():
        print("[失败] 找不到 EXE:", EXE)
        return 1

    from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

    size_mb = EXE.stat().st_size / 1024 / 1024
    print("EXE: %s  (%.1f MB)" % (EXE.name, size_mb))
    total_mb = sum(f.stat().st_size for f in (ROOT / "dist" / "纪录片自动生成器").rglob("*") if f.is_file())
    print("产物总大小: %.0f MB" % (total_mb / 1024 / 1024))

    arch = CArchiveReader(str(EXE))
    toc = list(arch.toc)
    print("CArchive 条目:", toc)

    pyz_name = "PYZ.pyz" if "PYZ.pyz" in toc else [t for t in toc if "PYZ" in t][0]
    tmp = Path(tempfile.gettempdir()) / "_verify_pyz.pyz"
    tmp.write_bytes(arch.extract(pyz_name))
    z = ZlibArchiveReader(str(tmp))
    names = sorted(z.toc)
    print("PYZ 模块总数:", len(names))

    fail = []

    print("\n--- 新模块是否在包内 ---")
    for m in WANT_MODULES:
        ok = m in names
        print("  %s %s" % ("PASS" if ok else "FAIL", m))
        if not ok:
            fail.append(m)

    print("\n--- 新代码符号是否在包内 ---")
    for mod, want in WANT_SYMBOLS.items():
        if mod not in names:
            print("  FAIL %s 不在包内，跳过" % mod)
            fail.append(mod + "(缺失)")
            continue
        code = z.extract(mod)
        hit = walk_code(code, set(want))
        miss = [w for w in want if w not in hit]
        print("  %s %s  命中 %d/%d %s" % (
            "PASS" if not miss else "FAIL", mod, len(hit), len(want),
            ("缺: " + "、".join(miss)) if miss else ""))
        if miss:
            fail.append("%s 缺符号 %s" % (mod, miss))

    print("\n--- PYZ 内的可选功能模块 ---")
    opt_mods = ["win32com", "win32com.client", "pythoncom", "docx",
                "opencc", "imageio_ffmpeg"]
    for m in opt_mods:
        ok = m in names
        print("  %s %s" % ("PASS" if ok else "FAIL", m))
        if not ok:
            fail.append("PYZ 缺 " + m)

    print("\n--- _internal 关键依赖 ---")
    checks = {
        "python 运行库": list(INTERNAL.glob("python3*.dll")),
        "Qt6Core": list(INTERNAL.glob("PySide6/Qt6Core.dll")),
        "QtWidgets": list(INTERNAL.glob("PySide6/QtWidgets.pyd")),
        "Qt platforms 插件": list(INTERNAL.glob("PySide6/plugins/platforms/qwindows.dll")),
        "ffmpeg.exe": list(INTERNAL.glob("ffmpeg.exe")),
        "imageio_ffmpeg": (list(INTERNAL.glob("imageio_ffmpeg*")) +
                           list(INTERNAL.glob("imageio_ffmpeg*/*.py"))),
        "opencc": list(INTERNAL.glob("opencc")),
        "docx": list(INTERNAL.glob("docx")),
        "pywin32 扩展": list(INTERNAL.glob("win32")) + list(INTERNAL.glob("pywin32_system32")),
        "ui 源文件": list(INTERNAL.glob("ui/nav_rail.py")) + list(INTERNAL.glob("ui/command_palette.py")),
        "workflows": list(INTERNAL.glob("workflows/*.json")),
    }
    for label, items in checks.items():
        ok = len(items) > 0
        print("  %s %s (%d)" % ("PASS" if ok else "FAIL", label, len(items)))
        if not ok:
            fail.append("缺依赖 " + label)

    print("\n" + "=" * 50)
    if fail:
        print("核验失败项：")
        for f in fail:
            print("  -", f)
        return 1
    print("核验通过：新代码与依赖均已进入最终 EXE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
