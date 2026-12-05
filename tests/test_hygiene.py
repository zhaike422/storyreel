# -*- coding: utf-8 -*-
"""输出目录卫生 / 工程目录自动清理 / 打包脚本安全守卫 —— 行为级回归测试。

背景（2026-10-02 桌面垃圾取证结论）：
  · out_dir 空值时兜底到「桌面根目录」→ 每次出片的 project_<时间戳>/
    （audio/ images/ segments/，一次 60+ 文件）直接堆在桌面上，逐次累积
  · 出片后从不清理由此产生的工程目录
  · tests/clean_build.py 用 shutil.rmtree 真删（不进回收站）且没有路径守卫

本测试锁定这三处修复，防止回归。
"""
import importlib.util
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from core import config as C
from core.pipeline import BuildPipeline

_p = _f = 0
_fails = []


def chk(name, ok, extra=""):
    global _p, _f
    if ok:
        _p += 1
        print("  PASS %s" % name)
    else:
        _f += 1
        _fails.append(name)
        print("  FAIL %s   %s" % (name, extra))


def _load_clean_build():
    spec = importlib.util.spec_from_file_location(
        "cb_under_test", os.path.join(HERE, "clean_build.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DESKTOP = os.path.join(os.path.expanduser("~"), "Desktop")


def test_default_out_dir():
    print("\n[1] default_out_dir 不落在桌面")
    d = C.default_out_dir()
    chk("是绝对路径", os.path.isabs(d), d)
    chk("结尾是专用目录名", d.endswith(C.OUTPUT_DIR_NAME), d)
    chk("不在桌面之下",
        not C._norm_path(d).startswith(C._norm_path(DESKTOP) + os.sep)
        and C._norm_path(d) != C._norm_path(DESKTOP), d)


def test_migrate():
    print("\n[2] 旧配置迁移：只迁「桌面根」，不动用户主动选的子目录")
    got = C.migrate_desktop_out_dir(DESKTOP)
    chk("桌面根 → 迁移到默认目录",
        C._norm_path(got) == C._norm_path(C.default_out_dir()), got)
    chk("带尾斜杠的桌面根 → 也迁移",
        C._norm_path(C.migrate_desktop_out_dir(DESKTOP + os.sep))
        == C._norm_path(C.default_out_dir()))
    chk("大小写不同的桌面根 → 也迁移",
        C._norm_path(C.migrate_desktop_out_dir(DESKTOP.upper()))
        == C._norm_path(C.default_out_dir()))
    sub = os.path.join(DESKTOP, "我的片子")
    chk("桌面子目录 → 保持不动（用户主动选择）",
        C.migrate_desktop_out_dir(sub) == sub, C.migrate_desktop_out_dir(sub))
    other = os.path.join(os.path.expanduser("~"), "Videos")
    chk("其他盘/目录 → 保持不动",
        C.migrate_desktop_out_dir(other) == other)
    chk("空串 → 原样返回", C.migrate_desktop_out_dir("") == "")


def test_load_config():
    print("\n[3] load_config 输出的 out_dir 可用且不在桌面")
    cfg = C.load_config()
    od = cfg.get("out_dir", "")
    chk("out_dir 非空", bool(od), od)
    chk("out_dir 不是桌面根", C._norm_path(od) != C._norm_path(DESKTOP), od)
    chk("DEFAULTS 里有 keep_projects", "keep_projects" in C.DEFAULTS)
    chk("keep_projects 默认 3", C.DEFAULTS.get("keep_projects") == 3)


def _make_projects(base, names, mtimes=None):
    for i, n in enumerate(names):
        p = os.path.join(base, n)
        os.makedirs(p, exist_ok=True)
        t = (mtimes[i] if mtimes else 1000 + i)
        os.utime(p, (t, t))


def test_prune():
    print("\n[4] _prune_projects 只清 project_*，且保住当前这次")
    names = ["project_20260101_000000", "project_20260102_000000",
             "project_20260103_000000", "project_20260104_000000"]

    tmp = tempfile.mkdtemp(prefix="hyg_a_")
    try:
        _make_projects(tmp, names)
        keepfile = os.path.join(tmp, "完整纪录片_20260101.mp4")
        with open(keepfile, "w", encoding="utf-8") as f:
            f.write("x")
        logs = []
        BuildPipeline._prune_projects(
            {"out_dir": tmp, "keep_projects": 2},
            os.path.join(tmp, names[3]), logs.append)
        left = sorted(d for d in os.listdir(tmp) if d.startswith("project_"))
        chk("keep=2 → 只剩 2 个工程目录", len(left) == 2, left)
        chk("留下的是最新的两个", left == names[2:], left)
        chk("非 project_* 的成片未被触碰", os.path.exists(keepfile))
        chk("写入了清理日志",
            any("已清理旧工程目录" in m for m in logs), logs)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    tmp = tempfile.mkdtemp(prefix="hyg_b_")
    try:
        _make_projects(tmp, names)
        cur_old = os.path.join(tmp, names[0])       # 把最旧的当作"当前这次"
        BuildPipeline._prune_projects(
            {"out_dir": tmp, "keep_projects": 2}, cur_old, lambda *a: None)
        chk("当前目录即使最旧也不被删", os.path.isdir(cur_old))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    tmp = tempfile.mkdtemp(prefix="hyg_c_")
    try:
        _make_projects(tmp, names)
        BuildPipeline._prune_projects(
            {"out_dir": tmp, "keep_projects": -1}, "", lambda *a: None)
        n = len([d for d in os.listdir(tmp) if d.startswith("project_")])
        chk("keep=-1（不自动清理）→ 一个都不删", n == 4, n)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    tmp = tempfile.mkdtemp(prefix="hyg_d_")
    try:
        _make_projects(tmp, names)
        BuildPipeline._prune_projects(
            {"out_dir": tmp, "keep_projects": "abc"}, "", lambda *a: None)
        n = len([d for d in os.listdir(tmp) if d.startswith("project_")])
        chk("keep 非法（'abc'）→ 回退为 3", n == 3, n)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    try:
        BuildPipeline._prune_projects(
            {"out_dir": os.path.join(tempfile.gettempdir(), "no_such_hyg_x"),
             "keep_projects": 1}, "", lambda *a: None)
        chk("out_dir 不存在 → 静默跳过不抛异常", True)
    except Exception as e:
        chk("out_dir 不存在 → 静默跳过不抛异常", False, e)

    try:
        BuildPipeline._prune_projects(
            {"keep_projects": 1}, "", lambda *a: None)
        chk("out_dir 缺失 → 静默跳过不抛异常", True)
    except Exception as e:
        chk("out_dir 缺失 → 静默跳过不抛异常", False, e)


def test_clean_build_guard():
    print("\n[5] clean_build 删除守卫（防真删误伤）")
    CB = _load_clean_build()
    ok, why = CB._safe(CB.ROOT)
    chk("拒绝删除工程根目录本身", not ok, why)
    ok, why = CB._safe(os.path.join(os.path.expanduser("~"), "Desktop"))
    chk("拒绝删除工程目录之外的路径", not ok, why)
    ok, why = CB._safe(os.path.dirname(CB.ROOT))
    chk("拒绝删除工程目录的父目录", not ok, why)
    ok, _ = CB._safe(os.path.join(CB.ROOT, "dist", "纪录片自动生成器"))
    chk("允许删除工程内的 dist 产物", ok)
    ok, _ = CB._safe(os.path.join(CB.ROOT, "build"))
    chk("允许删除工程内的 build 缓存", ok)
    chk("stash 函数存在（旧产物改为移走而非真删）", callable(getattr(CB, "stash", None)))


def test_settings_options():
    print("\n[6] 设置页「工程目录保留」选项与配置值一一对应")
    import ui.settings_tab as ST
    chk("选项与值数量一致",
        len(ST.KEEP_PROJECT_VALUES) == len(ST.KEEP_PROJECT_LABELS),
        (ST.KEEP_PROJECT_VALUES, ST.KEEP_PROJECT_LABELS))
    chk("包含「不自动清理」(-1)", -1 in ST.KEEP_PROJECT_VALUES)
    chk("包含默认值 3", 3 in ST.KEEP_PROJECT_VALUES)


def main():
    for fn in (test_default_out_dir, test_migrate, test_load_config,
               test_prune, test_clean_build_guard, test_settings_options):
        fn()
    print("\n" + "=" * 46)
    print("通过 %d 项，失败 %d 项" % (_p, _f))
    if _fails:
        print("失败项：")
        for n in _fails:
            print("  - %s" % n)
    return 1 if _f else 0


if __name__ == "__main__":
    sys.exit(main())
