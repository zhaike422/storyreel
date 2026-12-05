# -*- coding: utf-8 -*-
"""结构契约测试：配置单一真相 + 一镜装配器。

这几项锁的是**结构**，不是某个具体功能：
  [1] 配置归一化（类型/范围/枚举/布尔）
  [2] 持久化边界（运行时临时字段不落盘、废弃键读盘即丢）
  [3] 界面写回的每个配置键都必须在 DEFAULTS 里有默认值
  [4] ShotJob 一镜装配：regen_shot 能用假后端跑通并回填镜头字段
      （整片出片走的是同一个 ShotJob，所以这里跑通即代表单镜/整片共用一套实现）

用法：python tests/test_structure.py
"""
import os
import re
import sys
import tempfile
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

OK, FAIL = [], []


def chk(name, cond, extra=""):
    (OK if cond else FAIL).append(name)
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  " + str(extra)) if extra else ""))


def test_normalize():
    print("\n[1] 配置归一化")
    from core import config as C
    cfg = {
        "width": "1920", "height": 1080.9, "fps": "abc",
        "zoom": "0.08", "tts_speed": 0.999999,
        "llm_concurrency": 99, "keep_projects": -2,
        "motion": "摇镜", "tts_lang": "zh", "img_orient": "竖屏",
        "subtitle_enabled": "false", "random_seed": 1,
        "out_dir": '  "D:/片场"  ',
    }
    out = C.normalize_config(dict(cfg), log=lambda *a: None)
    chk("width 字符串转 int", out["width"] == 1920, out["width"])
    chk("height 浮点去小数", out["height"] == 1080, out["height"])
    chk("fps 非法值回落默认", out["fps"] == C.DEFAULTS["fps"], out["fps"])
    chk("zoom 字符串转 float", abs(out["zoom"] - 0.08) < 1e-9, out["zoom"])
    chk("llm_concurrency 超上限被收", out["llm_concurrency"] == 16,
        out["llm_concurrency"])
    chk("keep_projects 低于下限被收为 -1", out["keep_projects"] == -1,
        out["keep_projects"])
    chk("motion 非法枚举回落默认", out["motion"] == C.DEFAULTS["motion"],
        out["motion"])
    chk("tts_lang 小写不被误认", out["tts_lang"] == C.DEFAULTS["tts_lang"],
        out["tts_lang"])
    chk("合法枚举原样保留", out["img_orient"] == "竖屏")
    chk("布尔字符串 'false' 转 False", out["subtitle_enabled"] is False)
    chk("布尔数字 1 转 True", out["random_seed"] is True)
    chk("路径去空白与引号", out["out_dir"] == "D:/片场", out["out_dir"])
    again = C.normalize_config(dict(out), log=lambda *a: None)
    chk("归一化幂等", again == out)


def test_persistence():
    print("\n[2] 持久化边界")
    from core import config as C
    from core import paths
    tmp = tempfile.mkdtemp(prefix="cfg_")
    old = paths.config_path
    paths.config_path = lambda: os.path.join(tmp, "config.json")
    try:
        cfg = dict(C.DEFAULTS)
        cfg["out_dir"] = tmp
        cfg["_vision"] = "这是一段只在本轮有效的基调说明"
        cfg["t2i_steps"] = 50           # 已废弃键
        C.save_config(cfg)
        import json
        with open(paths.config_path(), encoding="utf-8") as f:
            disk = json.load(f)
        chk("运行时字段 _vision 不落盘", "_vision" not in disk, list(disk)[:8])
        chk("正常字段照常落盘", disk.get("out_dir") == tmp)
        # 模拟老配置：磁盘上残留 _vision / 废弃键
        disk["_vision"] = "老残留"
        disk["subtitle_font"] = "微软雅黑"
        with open(paths.config_path(), "w", encoding="utf-8") as f:
            json.dump(disk, f, ensure_ascii=False)
        back = C.load_config()
        chk("读盘丢弃 _vision", "_vision" not in back)
        chk("读盘丢弃废弃键 subtitle_font", "subtitle_font" not in back)
        chk("读盘丢弃废弃键 t2i_steps", "t2i_steps" not in back)
    finally:
        paths.config_path = old


def test_single_truth():
    print("\n[3] 单一真相：界面写回的键都在 DEFAULTS")
    from core import config as C
    src = open(os.path.join(ROOT, "ui", "settings_tab.py"),
               encoding="utf-8-sig").read()
    keys = set(re.findall(r'c\["([a-z_0-9]+)"\]\s*=', src))
    chk("扫到足够多的写回语句", len(keys) > 30, len(keys))
    missing = sorted(k for k in keys if k not in C.DEFAULTS)
    chk("没有「界面写、默认值里没有」的键", not missing, missing)
    # 反向：默认值里不许留没人读的键（历史上 subtitle_font / t2i_steps 就是这种）
    dead = []
    for k in ("t2i_steps", "subtitle_font"):
        dead.append(k) if k in C.DEFAULTS else None
    chk("没有已知的僵尸配置键", not dead, dead)
    for k in ("img_workflow", "img_mp", "img_orient"):
        chk("生图配置 %s 有默认值" % k, k in C.DEFAULTS)


def test_shot_job():
    print("\n[4] 一镜装配器：regen_shot 跑通（假后端，不联网/不调 ffmpeg）")
    from core import pipeline as P
    from core import config as C
    from core.models import Shot

    tmp = tempfile.mkdtemp(prefix="regen_")
    pdir = os.path.join(tmp, "project_test")
    os.makedirs(os.path.join(pdir, "segments"))
    old_seg = os.path.join(pdir, "segments", "0003.mp4")
    with open(old_seg, "wb") as f:
        f.write(b"OLD" * 100)

    tpl = os.path.join(tmp, "voice.flac")
    with open(tpl, "wb") as f:
        f.write(b"\x00" * 64)

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def test_connection(self):
            return "9.9"

        def upload_input_audio(self, p):
            return "ref.flac"

        def free_memory(self, unload_models=False):
            return True

        def run_workflow(self, wf, stop_event=None):
            return {"images": [{"filename": "img.png", "subfolder": "",
                                "type": "output"}],
                    "audio": [{"filename": "aud.flac", "subfolder": "",
                               "type": "output"}]}

        def download_output(self, info, path):
            with open(path, "wb") as f:
                f.write(b"DATA" * 800)
            return path

    def fake_segment(image, audio, out, **kw):
        with open(out, "wb") as f:
            f.write(b"SEG" * 900)
        return 4.0

    originals = (P.ComfyUIClient, P.video.get_duration, P.video.make_segment)
    P.ComfyUIClient = FakeClient
    P.video.get_duration = lambda p: 4.0
    P.video.make_segment = fake_segment
    try:
        cfg = dict(C.DEFAULTS)
        cfg["out_dir"] = tmp
        cfg["audio_template"] = tpl
        cfg["motion"] = "still"
        cfg["img_mp"] = 1.0
        cfg["img_orient"] = "横屏"
        shot = Shot(text="他在灯下抄经。", prompt="灯下抄经，纸窗透光。")
        res = P.regen_shot(shot, 3, cfg, log=lambda m: None,
                           status=lambda m: None, project_dir=pdir)
    finally:
        P.ComfyUIClient, P.video.get_duration, P.video.make_segment = originals

    chk("返回片段路径", bool(res.get("segment")), res.get("segment"))
    chk("片段确实重写成新文件", os.path.getsize(res["segment"]) != 300,
        os.path.getsize(res["segment"]) if os.path.exists(res["segment"]) else None)
    chk("图片回填到镜头", bool(shot.image_path) and os.path.exists(shot.image_path))
    chk("音频回填到镜头", bool(shot.audio_path) and os.path.exists(shot.audio_path))
    chk("时长回填到镜头", shot.segment_duration == 4.0, shot.segment_duration)
    chk("镜头标记完成", shot.done is True)
    chk("写回原工程目录", os.path.dirname(os.path.dirname(res["segment"])) == pdir)
    chk("单镜与整片共用 ShotJob",
        "job = ShotJob(" in open(os.path.join(ROOT, "core", "pipeline.py"),
                                 encoding="utf-8-sig").read())


def main():
    for fn in (test_normalize, test_persistence, test_single_truth, test_shot_job):
        fn()
    print("\n" + "=" * 46)
    print("通过 %d 项，失败 %d 项" % (len(OK), len(FAIL)))
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
