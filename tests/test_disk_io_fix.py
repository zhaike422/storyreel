# -*- coding: utf-8 -*-
"""针对「C 盘写盘打满 / 假死机」四项修复的专项回归测试。

覆盖：
  1. 叠加、烧字幕、裁剪拼接是否都走 _venc_args（即是否会用 GPU），
     而不是像修复前那样硬编码 libx264。
  2. GPU 编码失败时是否自动回落 CPU 而不是直接失败。
  3. 中间文件是否分步即删（峰值同时只留当前 + 下一份，而非四份并存）。
  4. 空间预检是否在 ffmpeg 启动前拦截，以及 C 盘提醒。
  5. 空间预检的估算公式是否随画布分辨率线性变化。

不依赖真实 ComfyUI / TTS，全部用 monkeypatch 与临时目录。
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import video  # noqa: E402
from core.models import Shot  # noqa: E402

# 原函数留一份：test_merge_progress_logged 会把 video._xfade_batch 换成空实现，
# 必须在 finally 里恢复，否则同一进程内后续测试会被污染。
_ORIG_BATCH = video._xfade_batch


def _make_shot(i, dur=5.0):
    # 必须用真实的 Shot：_assemble 内部会 from_dict/to_dict 构造裁剪后的副本，
    # 拿 SimpleNamespace 替身会因缺方法而报 AttributeError。
    # 注意 Shot 没有 index 字段，镜序号不进模型。
    return Shot(segment_path="seg%03d.mp4" % i,
                segment_duration=dur, audio_duration=dur - 0.3,
                text="第%d句字幕" % i, done=True)


class Recorder(object):
    """替换 _run，记录每次 ffmpeg 命令。

    注意：必须同时把 _NVENC_OK 置为 True 来模拟「本机有可用 NVIDIA 编码器」。
    否则 _venc_args() 会因探测不到 nvenc 而直接给 libx264，测试就会**假通过**
    ——断言只看命令里有没有 h264_nvenc，而回落路径同样拦得住。
    """

    def __init__(self, fail_gpu=False, force_gpu=True):
        self.cmds = []
        self.fail_gpu = fail_gpu
        self.gpu_calls = 0
        self._old_nvenc = video._NVENC_OK[0]
        if force_gpu:
            video._NVENC_OK[0] = True

    def restore(self):
        video._NVENC_OK[0] = self._old_nvenc

    def __call__(self, cmd, timeout=3600):
        # 先记录再抛错：否则「模拟 GPU 失败」时这次调用不会进 cmds，
        # 断言会误以为回落没发生。
        self.cmds.append(list(cmd))
        if "h264_nvenc" in cmd:
            self.gpu_calls += 1
            if self.fail_gpu:
                raise video.VideoError("模拟 GPU 编码失败")
        # 命令末尾是输出路径，造个占位文件让后续 exists() 检查通过
        out = cmd[-1]
        d = os.path.dirname(out)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(out, "wb") as f:
            f.write(b"\x00" * 2048)
        return ""


def test_overlay_uses_gpu_encoder():
    """叠加视频的重编码必须走 _venc_args，不得硬编码 libx264。"""
    rec = Recorder()
    old_run, old_dur = video._run, video.get_duration
    old_probe, old_has = video._probe_fps, video.has_alpha
    video._run, video.get_duration = rec, lambda p: 10.0
    video._probe_fps, video.has_alpha = (lambda p: 25.0), (lambda p: True)
    try:
        src = os.path.abspath("_t_main.mp4")
        with open(src, "wb") as f:
            f.write(b"\x00" * 2048)
        mov = os.path.abspath("_t_ov.mov")
        with open(mov, "wb") as f:
            f.write(b"\x00" * 2048)
        video._overlay_video(src, mov, {"hwaccel": "on"},
                             os.path.abspath("_t_ov_out.mp4"))
    finally:
        video._run, video.get_duration = old_run, old_dur
        video._probe_fps, video.has_alpha = old_probe, old_has
        rec.restore()
    ov = [c for c in rec.cmds if "-stream_loop" in c or "overlay" in " ".join(c)]
    assert ov, "叠加命令未生成"
    assert rec.gpu_calls == 1, "叠加应恰好走 1 次 GPU，实际 %d" % rec.gpu_calls
    assert "h264_nvenc" in ov[-1], "叠加仍在用 CPU libx264，未走 GPU"
    print("PASS 叠加走 GPU")


def test_burn_subtitles_uses_gpu_encoder():
    """烧字幕必须走 GPU。"""
    rec = Recorder()
    old_run = video._run
    video._run = rec
    try:
        src = os.path.abspath("_t_s_main.mp4")
        with open(src, "wb") as f:
            f.write(b"\x00" * 2048)
        ass = os.path.abspath("_t_s.ass")
        with open(ass, "w", encoding="utf-8") as f:
            f.write("[Script Info]\n")
        video._burn_subtitles(src, ass, {"hwaccel": "on"},
                              os.path.abspath("_t_s_out.mp4"))
    finally:
        video._run = old_run
        rec.restore()
    assert rec.cmds, "烧字幕命令未生成"
    assert rec.gpu_calls == 1, "烧字幕应恰好走 1 次 GPU，实际 %d" % rec.gpu_calls
    assert "h264_nvenc" in rec.cmds[-1], "烧字幕仍在用 CPU libx264"
    print("PASS 烧字幕走 GPU")


def test_gpu_failure_falls_back_to_cpu():
    """GPU 失败必须自动回落 CPU 重跑，而不是抛错。"""
    rec = Recorder(fail_gpu=True)
    old_run = video._run
    video._run = rec
    try:
        src = os.path.abspath("_t_f_main.mp4")
        with open(src, "wb") as f:
            f.write(b"\x00" * 2048)
        ass = os.path.abspath("_t_f.ass")
        with open(ass, "w", encoding="utf-8") as f:
            f.write("[Script Info]\n")
        video._burn_subtitles(src, ass, {"hwaccel": "on"},
                              os.path.abspath("_t_f_out.mp4"))
    finally:
        video._run = old_run
        rec.restore()
    assert len(rec.cmds) == 2, "应先 GPU 再回落 CPU，实际 %d 次" % len(rec.cmds)
    assert "h264_nvenc" in rec.cmds[0]
    assert "libx264" in rec.cmds[1], "第二次应是 CPU 回落"
    print("PASS GPU 失败回落 CPU")


def test_intermediates_deleted_step_by_step():
    """分步即删：跑完后只剩成片，中间文件不应堆积。"""
    import tempfile
    old_run, old_dur, old_ver = video._run, video.get_duration, video._verify_merged
    old_sub, old_has, old_probe = (video.subtitle_timeline,
                                   video.has_alpha, video._probe_fps)
    rec = Recorder()
    video._run, video.get_duration, video._verify_merged = rec, (lambda p: 20.0), (lambda p, log=print: None)
    video.subtitle_timeline = lambda *a, **k: [(0.0, 1.0, "x")]
    video.has_alpha = lambda p: True
    video._probe_fps = lambda p: 25.0
    tmp = tempfile.mkdtemp(prefix="dd_")
    try:
        shots = [_make_shot(i) for i in range(3)]
        for s in shots:
            p = os.path.join(tmp, s.segment_path)
            with open(p, "wb") as f:
                f.write(b"\x00" * 2048)
            s.segment_path = p
        cfg = {"width": 1920, "height": 1080, "fps": 25, "transition": "none",
               "subtitle_enabled": False, "bgm_path": "", "overlay_path": "",
               "hwaccel": "on", "tail_silence": 0.0}
        final = os.path.join(tmp, "final.mp4")
        video.assemble_final(shots, cfg, tmp, final, log=lambda *a: None)
        left = sorted(os.listdir(tmp))
        assert "final.mp4" in left, "成片未生成"
        leftovers = [f for f in left
                     if f.startswith("_main") or f.startswith("_xfpart")
                     or f.startswith("_t_")]
        assert not leftovers, "仍有中间文件残留: %s" % leftovers
    finally:
        video._run, video.get_duration = old_run, old_dur
        video._verify_merged, video.subtitle_timeline = old_ver, old_sub
        video.has_alpha, video._probe_fps = old_has, old_probe
        rec.restore()
    print("PASS 分步即删无残留")


def _mksegs(tmp, n, size_bytes=6 * 1024 * 1024):
    """造 n 个真实存在的假片段文件（让 get_duration/getsize 至少有一条能用）。"""
    paths = []
    for i in range(n):
        p = os.path.join(tmp, "s%d.mp4" % i)
        with open(p, "wb") as f:
            f.write(b"\x00" * size_bytes)
        paths.append(p)
    return paths


def test_precheck_blocks_when_space_insufficient():
    """空间不足时必须在 ffmpeg 启动前抛错。"""
    import tempfile
    old_run, old_dur = video._run, video.get_duration
    old_free = video._free_bytes
    tmp = tempfile.mkdtemp(prefix="pc1_")
    paths = _mksegs(tmp, 4)
    video._run = Recorder()
    video.get_duration = lambda p: 5.0
    # 4 镜 × 5 秒 = 20 秒，1080p 约需 47MB；留 10MB 必然不足
    video._free_bytes = lambda p: 10 * 1024 * 1024
    try:
        raised = False
        try:
            video._precheck_space(paths, {"width": 1920, "height": 1080},
                                  tmp, os.path.join(tmp, "f.mp4"),
                                  log=lambda *a: None)
        except video.VideoError as e:
            raised = True
            assert "磁盘空间不足" in str(e)
        assert raised, "空间不足时未拦截"
    finally:
        video._run, video.get_duration = old_run, old_dur
        video._free_bytes = old_free
    print("PASS 空间不足被提前拦截")


def test_precheck_passes_with_enough_space():
    """空间充足时不应拦截，并应输出一条日志。"""
    import tempfile
    old_dur, old_free = video.get_duration, video._free_bytes
    tmp = tempfile.mkdtemp(prefix="pc2_")
    paths = _mksegs(tmp, 4)
    video.get_duration = lambda p: 5.0
    video._free_bytes = lambda p: 500 * 1024 ** 3
    logs = []
    try:
        video._precheck_space(paths, {"width": 1920, "height": 1080},
                              tmp, os.path.join(tmp, "f.mp4"), log=logs.append)
    finally:
        video.get_duration, video._free_bytes = old_dur, old_free
    assert any("预检通过" in l for l in logs), "未输出预检通过日志: %s" % logs
    print("PASS 空间充足放行")


def test_precheck_scales_with_resolution():
    """估算公式应随像素数上升：4K 需求必须大于 1080p。"""
    import tempfile
    old_dur, old_free = video.get_duration, video._free_bytes
    tmp = tempfile.mkdtemp(prefix="pc3_")
    paths = _mksegs(tmp, 1, size_bytes=2048)
    video.get_duration = lambda p: 60.0
    # 60 秒 1080p 约需 142MB，4K 约需 568MB —— 留 300MB 可区分两者
    video._free_bytes = lambda p: 300 * 1024 ** 2
    try:
        video._precheck_space(paths, {"width": 1920, "height": 1080},
                              tmp, os.path.join(tmp, "f.mp4"),
                              log=lambda *a: None)
        p1080_ok = True
    except video.VideoError:
        p1080_ok = False
    try:
        video._precheck_space(paths, {"width": 3840, "height": 2160},
                              tmp, os.path.join(tmp, "f.mp4"),
                              log=lambda *a: None)
        p4k_ok = True
    except video.VideoError:
        p4k_ok = False
    finally:
        video.get_duration, video._free_bytes = old_dur, old_free
    assert p1080_ok, "1080p 单镜 60 秒（约 142MB）应能通过 300MB 预检"
    assert not p4k_ok, "4K 在 300MB 下应被拦截（约需 568MB），说明估算没随分辨率放大"
    print("PASS 估算随分辨率缩放")


def test_precheck_survives_unprobeable_files():
    """片段完全无法探测时也不能静默放行（否则预检形同虚设）。"""
    import tempfile
    old_dur, old_free = video.get_duration, video._free_bytes
    tmp = tempfile.mkdtemp(prefix="pc4_")
    ghost = [os.path.join(tmp, "nope%d.mp4" % i) for i in range(10)]

    def _boom(p):
        raise RuntimeError("probe fail")

    video.get_duration = _boom
    video._free_bytes = lambda p: 1          # 只剩 1 字节，必拦
    raised = False
    try:
        video._precheck_space(ghost, {"width": 1920, "height": 1080},
                              tmp, os.path.join(tmp, "f.mp4"),
                              log=lambda *a: None)
    except video.VideoError:
        raised = True
    finally:
        video.get_duration, video._free_bytes = old_dur, old_free
    assert raised, "片段无法探测且空间不足时应拦截，而不是静默放行"
    print("PASS 无法探测时仍能拦截")


def test_merge_progress_logged():
    """分批合并必须把「哪一批 / 用时 / 剩余时间 / 编码器」写进日志。

    背景：上一次现场死机时，日志在合并阶段 27 分钟零输出，事后无法判断
    卡在哪一步。日志用的是参数 log，修复前这里用的是裸 print，进不了日志文件。
    """
    import tempfile
    import shutil as _sh
    tmp = tempfile.mkdtemp(prefix="xfade_log_")
    lines = []

    def rec(msg):
        lines.append(str(msg))

    n = video.X_CHUNK * 2 + 3          # 强制走分批路径（3 批）
    segs = []
    for i in range(n):
        p = os.path.join(tmp, "s%03d.mp4" % i)
        open(p, "wb").write(b"x")     # 仅占位，_xfade_batch 已被替换
        segs.append(p)

    # 占位文件不是真视频，_probe_sig 必然探测失败 -> 走「退回递归 xfade」分支。
    # 这里要验的是**分批阶段的日志**，退回分支本身由 test_streamcopy_merge 覆盖。
    old_batch, old_dur = video.get_duration, video._concat_copy
    try:
        video._xfade_batch = lambda *a, **k: None
        video.get_duration = lambda p: 5.0
        video._concat_copy = lambda *a, **k: None
        video._xfade_concat(segs, [5.0] * n, "fade", 0.5,
                            os.path.join(tmp, "out.mp4"),
                            cfg={}, log=rec)
    finally:
        video.get_duration = old_dur
        video._concat_copy = old_batch
        video._xfade_batch = _ORIG_BATCH
        _sh.rmtree(tmp, ignore_errors=True)

    blob = "\n".join(lines)
    assert "分批编码" in blob, "分批编码应写日志"
    assert "本批编码器" in blob, "必须记录本批用的 CPU 还是 GPU 编码器"
    assert "剩余约" in blob, "必须给出剩余时间估算，便于判断卡在第几批"
    assert "总用时" in blob, "合并结束应记录总用时"
    print("PASS 合并进度与编码器已写入日志")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    ok = 0
    for fn in fns:
        try:
            fn()
            ok += 1
        except AssertionError as e:
            print("FAIL %s -> %s" % (fn.__name__, e))
        except Exception as e:
            print("ERROR %s -> %s: %s" % (fn.__name__, type(e).__name__, e))
    print("\n通过 %d/%d" % (ok, len(fns)))
    sys.exit(0 if ok == len(fns) else 1)
