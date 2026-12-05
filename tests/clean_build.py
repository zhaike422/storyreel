# -*- coding: utf-8 -*-
"""清理工程里的无用文件。

Windows 上 `rmdir /s /q` 遇到中文路径或被占用的文件会**静默失败**，
所以这里统一用 shutil 删并打印真实结果。

用法：
    python tests/clean_build.py            # 只清构建垃圾（build/、__pycache__、*.pyc）
    python tests/clean_build.py --runtime  # 再清运行产物（project_*/、成片、快照）
"""
import os
import shutil
import sys
import glob

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST_APP = os.path.join(ROOT, "dist", "纪录片自动生成器")


def _safe(path):
    """删除前的路径守卫：只允许删 ROOT 之下的东西。

    这个脚本用的是 shutil.rmtree（真删，不进回收站），一旦 ROOT/路径算错
    （例如以 cwd 为基准而 cwd 变成了桌面），会把整棵无关目录删掉且无法找回。
    这里做三重拦截：必须在 ROOT 内、不能是 ROOT 本身、不能是盘根或用户主目录。
    """
    p = os.path.abspath(path)
    root = os.path.abspath(ROOT)
    if p == root:
        return False, "拒绝：目标是工程根目录本身"
    if not p.startswith(root + os.sep):
        return False, "拒绝：目标不在工程目录内（%s）" % p
    if p in (os.path.abspath(os.sep),
             os.path.abspath(os.path.expanduser("~"))):
        return False, "拒绝：目标是盘根或用户主目录"
    return True, ""


def remove(path, note=""):
    if not os.path.exists(path):
        return 0
    ok, why = _safe(path)
    if not ok:
        print("  [拦截] %s  ->  %s" % (path, why))
        return 0
    try:
        if os.path.isdir(path):
            size = sum(os.path.getsize(os.path.join(d, f))
                       for d, _, fs in os.walk(path) for f in fs)
            shutil.rmtree(path)
        else:
            size = os.path.getsize(path)
            os.remove(path)
        print("  已删除 %-46s %8.1f KB %s"
              % (os.path.relpath(path, ROOT), size / 1024, note))
        return 1
    except Exception as e:
        print("  [失败] %s  ->  %s" % (path, e))
        return 0


def stash(path, note=""):
    """把旧产物整体移进 _旧产物\\，而不是直接 rmtree。

    打包场景确实要清掉旧 dist（否则 PyInstaller 不会重建），但"真删"一旦
    删错就找不回。改成同盘重命名 → 可回退，且只保留最近一份不占两份空间。
    """
    if not os.path.exists(path):
        return 0
    ok, why = _safe(path)
    if not ok:
        print("  [拦截] %s  ->  %s" % (path, why))
        return 0
    dst = os.path.join(ROOT, "_旧产物")
    try:
        if os.path.isdir(dst):
            shutil.rmtree(dst)
        shutil.move(path, dst)
        print("  已移走 %-44s -> _旧产物\\ %s"
              % (os.path.relpath(path, ROOT), note))
        return 1
    except Exception as e:
        print("  [失败] %s  ->  %s" % (path, e))
        return 0


def main():
    runtime = "--runtime" in sys.argv
    n = 0

    print("=== 1. 构建垃圾 ===")
    n += remove(os.path.join(ROOT, "build"), "(PyInstaller 缓存)")
    n += remove(os.path.join(ROOT, "_pkg_build.log"), "(打包日志)")
    for d, dirs, files in os.walk(ROOT):
        if os.path.basename(d) == "__pycache__":
            n += remove(d, "(Python 缓存)")
            dirs[:] = []
    for f in glob.glob(os.path.join(ROOT, "**", "*.pyc"), recursive=True):
        n += remove(f)

    if runtime:
        print("\n=== 2. 运行产物 ===")
        for d in sorted(glob.glob(os.path.join(ROOT, "project_*"))):
            if os.path.isdir(d):
                n += remove(d, "(工程目录)")
        for f in sorted(glob.glob(os.path.join(ROOT, "完整纪录片_*.mp4")) +
                        glob.glob(os.path.join(ROOT, "完整纪录片_*.ass"))):
            n += remove(f, "(成片)")
        n += remove(os.path.join(ROOT, "_snapshots"), "(分镜快照)")

    print("\n=== 3. 产物目录体检 ===")
    if "--dist" in sys.argv and os.path.isdir(DIST_APP):
        n += stash(DIST_APP, "(旧产物，将被重建)")
    if os.path.isdir(DIST_APP):
        exe = os.path.join(DIST_APP, "纪录片自动生成器.exe")
        internal = os.path.join(DIST_APP, "_internal")
        print("  EXE      : %s" % ("存在 %.1f MB" % (os.path.getsize(exe) / 1024 / 1024)
                                   if os.path.exists(exe) else "缺失!"))
        print("  _internal: %s" % ("存在 %d 项" % len(os.listdir(internal))
                                   if os.path.isdir(internal) else "缺失!"))
        for junk in ("error.log", "error.log.1"):
            p = os.path.join(DIST_APP, junk)
            if os.path.exists(p):
                n += remove(p, "(运行时错误日志)")
    else:
        print("  dist/纪录片自动生成器 不存在（还没打包）")

    print("\n共清理 %d 项" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
