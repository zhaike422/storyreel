# -*- coding: utf-8 -*-
"""回归测试：句间音频空档过大 + 字幕时间轴错位（2026-10-03 修复）。

背景
----
1. 音频：默认 tail_silence=1.0 秒，IndexTTS 音频自身尾部还带约 0.3 秒静音，
   两者叠加使每句之间有 1.6~1.9 秒空白，224 镜的成片"一句一顿"。
2. 字幕：视频侧把转场时长收敛成 t_use（受最短镜头限制），字幕却仍按原始
   t_dur 递推，每个接缝多算 (t_dur - t_use) 秒，几十镜后整体后移。
3. 字幕只覆盖配音净时长，接缝留白处字幕提前消失，观感上"字幕断一截"。

跑法：python tests/test_audio_subtitle_gap.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.constants import MAX_TAIL_SILENCE
from core.models import Shot
from core.video import _plan_trim, subtitle_timeline

FAILS = []


def check(name, cond, detail=""):
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         "" if cond else "  -> " + detail))
    if not cond:
        FAILS.append(name)


print("=== [1] 留白上限：不得回到 1 秒级 ===")
check("MAX_TAIL_SILENCE <= 0.5", MAX_TAIL_SILENCE <= 0.5,
      "实际 %.2f" % MAX_TAIL_SILENCE)

from core.config import DEFAULTS  # noqa: E402
check("默认 tail_silence <= 0.5", DEFAULTS["tail_silence"] <= 0.5,
      "实际 %.2f" % DEFAULTS["tail_silence"])

print("\n=== [2] _plan_trim：老片段能被救回 ===")
old = [Shot(audio_duration=4.0, segment_duration=5.0) for _ in range(5)]
plan = _plan_trim(old, 0.35)
check("老片段(留白1.0s)全部生成裁剪目标", all(p is not None for p in plan))
check("目标时长 = 配音 + 新留白", all(abs(p - 4.35) < 0.01 for p in plan if p),
      str(plan))

fresh = [Shot(audio_duration=4.0, segment_duration=4.35) for _ in range(5)]
check("已按新默认值生成的片段不重复裁",
      all(p is None for p in _plan_trim(fresh, MAX_TAIL_SILENCE)))

unknown = [Shot(audio_duration=0.0, segment_duration=5.0) for _ in range(3)]
check("audio_duration 缺失时保守不裁", all(p is None for p in _plan_trim(unknown, 0.35)))

print("\n=== [3] 字幕时间轴：与实际转场一致，不累积漂移 ===")
# 最短镜 1.0 秒 -> 视频侧 t_use = min(0.6, 1.0*0.5) = 0.5
shots = [Shot(text="短镜", audio_duration=0.8, segment_duration=1.0)]
shots += [Shot(text="第%d句" % i, audio_duration=4.0, segment_duration=5.0)
          for i in range(3)]
durs = [s.segment_duration for s in shots]
t_use = min(0.6, max(0.05, min(durs) * 0.5))
entries = subtitle_timeline(shots, "fade", t_use)
# 每条字幕起点应等于前面所有镜头累计时长（用同一个 t_use 递推）
cursor = 0.0
ok = True
for i, (st, en, _tx) in enumerate(entries):
    if abs(st - cursor) > 0.01:
        ok = False
    cursor += (durs[i] - t_use) if i < len(shots) - 1 else durs[i]
check("字幕起点按 t_use 递推（无累积漂移）", ok,
      str([(round(a, 2)) for a, _, _ in entries]))

# 若字幕错用原始 0.6，末条起点会明显不同 —— 断言两者不等（证明修复有意义）
wrong = subtitle_timeline(shots, "fade", 0.6)
check("与「误用原始 t_dur」的结果不同（修复有效）",
      abs(entries[-1][0] - wrong[-1][0]) > 0.1,
      "同值 %.2f" % entries[-1][0])

print("\n=== [4] 字幕尾部补齐，句间无空档 ===")
shots = [Shot(text="第%d句" % i, audio_duration=4.0, segment_duration=4.4)
         for i in range(4)]
ent = subtitle_timeline(shots, "none", 0.6)
gaps = [round(ent[i + 1][0] - ent[i][1], 3) for i in range(len(ent) - 1)]
check("相邻字幕无空档", all(g <= 0.01 for g in gaps), str(gaps))
check("字幕时长不超下一句起点",
      all(ent[i][1] <= ent[i + 1][0] + 0.01 for i in range(len(ent) - 1)))

print("\n=== [5] 时长兜底：只填 segment_path 也不该出坏片 ===")
# 「重新合并」按镜号找回片段时，只知道路径，segment_duration/audio_duration 是 0。
# 旧实现直接信任这些 0，导致：
#   · xfade offset = 0 - t = 负数 -> ffmpeg 报错
#   · 字幕时长 = max(0.2, 0) = 0.2 秒 -> 完全错乱
#   · _plan_trim 全部 None -> 留白一个都没收紧
import inspect
import core.video as _v
# 时长兜底在 assemble_final；裁剪分支在它调用的 _assemble 里
src = inspect.getsource(_v.assemble_final)
src_as = inspect.getsource(_v._assemble)
check("assemble_final 内有 segment_duration 兜底",
      "if not s.segment_duration" in src, "未找到兜底逻辑")
check("兜底用 get_duration 从文件补", "get_duration(p)" in src)

print("\n=== [6] 部分镜头缺 audio_duration 时仍要裁剪 ===")
# 回归：原条件 `elif n_trim and all(trim)`，只要有一个镜头缺 audio_duration
# -> all() 为 False -> 整个裁剪分支被跳过，所有留白原样保留。
check("不再使用 all(trim) 作为裁剪前提",
      "elif n_trim and all(trim)" not in src_as, "仍用 all(trim)，一个缺失就全跳过")
check("部分裁剪走按需分支", "elif n_trim:" in src_as)

# 混合：3 个需裁 + 1 个缺 audio_duration
mixed = [Shot(audio_duration=4.0, segment_duration=5.0),
         Shot(audio_duration=4.0, segment_duration=5.0),
         Shot(audio_duration=0.0, segment_duration=5.0),   # 缺失
         Shot(audio_duration=4.0, segment_duration=5.0)]
plan = _plan_trim(mixed, 0.35)
check("混合场景下有裁剪目标", sum(1 for x in plan if x) == 3,
      "实际 %d" % sum(1 for x in plan if x))
check("缺 audio_duration 的那个不裁（防误伤）", plan[2] is None)

print("\n=== [7] 界面找回片段必须同时补时长 ===")
import io
import re as _re
with io.open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "..", "ui", "main_window.py"),
             encoding="utf-8") as f:
    mw = f.read()
i = mw.find("def _rediscover_segments")
body = mw[i:i + 2600] if i >= 0 else ""
check("_rediscover_segments 回填 segment_duration", "segment_duration" in body)
check("_rediscover_segments 回填 audio_duration", "audio_duration" in body)
check("_rediscover_segments 标记 done", "s.done = True" in body)
check("找回逻辑探测 audio 目录", '"audio"' in body)

print("\n=== [8] 转场必须有缓冲余量（否则 acrossfade 吞语音）===")
# 用户实测：tail_silence=0.0 + 转场0.6 -> 每镜裁到 audio+0，
# acrossfade 只能从正在说话的声音里借 0.6s，224 镜累计吞掉约 134 秒。
plan_t = _plan_trim([Shot(audio_duration=4.0, segment_duration=5.0)], 0.0, 0.6)
check("有转场时保留 转场+余量", abs(plan_t[0] - 4.75) < 0.01,
      "实际 %.2f（应为 4.00+0.75）" % plan_t[0])
check("留白必须大于转场时长，否则会吃语音",
      (plan_t[0] - 4.0) > 0.6, "留白 %.2f <= 转场 0.6" % (plan_t[0] - 4.0))
plan_n = _plan_trim([Shot(audio_duration=4.0, segment_duration=5.0)], 0.35, 0.0)
check("无转场时按 tail_silence 保留", abs(plan_n[0] - 4.35) < 0.01,
      "实际 %.2f" % plan_n[0])

print("\n=== [9] 合并结果必须校验（防冻结帧坏片）===")
check("存在 _verify_merged", hasattr(_v, "_verify_merged"))
vsrc = inspect.getsource(_v._verify_merged)
check("校验真实解码帧数", "-f" in vsrc and "null" in vsrc)
check("按比例阈值拦截", "ratio" in vsrc and "0.9" in vsrc)
asrc2 = inspect.getsource(_v._assemble)
check("_assemble 调用了校验", "_verify_merged(" in asrc2)
bsrc = inspect.getsource(_v._xfade_batch)
check("拒绝无效时长", "segment_duration" in bsrc or "缺少有效时长" in bsrc)
check("拒绝超长转场", "超过最短镜头" in bsrc)

print("\n=== [10] 音画同步：音频必须按视频 offset 显式摆位 ===")
# 回归：原来用链式 acrossfade，它只对齐「前一镜末尾」，
# 且混合过的音轨再取末尾 t 秒时比例错乱 -> 每处音频比视频短 0.43 秒
# （16 镜差 6.4 秒、32 镜差 12.9 秒、224 镜差 90.5 秒）。
bsrc2 = inspect.getsource(_v._xfade_batch)
# 只看真正的滤镜语句（排除注释/文档字符串里对 acrossfade 的说明）
code_only = "\n".join(l.split("#")[0] for l in bsrc2.splitlines()
                      if not l.strip().startswith(('"""', "#")))
check("不再使用链式 acrossfade", "acrossfade" not in code_only,
      "仍在用 acrossfade，会累积音画错位")
check("用 adelay 按视频 offset 摆位", "adelay" in bsrc2)
check("用 amix 混合", "amix=" in bsrc2)
check("音频按视频总长 atrim 对齐", "atrim=0:%.3f[aout]" in bsrc2)
check("offset 递推用 eff 而非原始 seg_durations",
      "cum += eff[j] - t" in bsrc2, "offset 与裁剪时长不一致")

print("\n=== [11] 合并校验要同时检查音画同步 ===")
vsrc2 = inspect.getsource(_v._verify_merged)
check("校验音频流时长", "_stream_duration" in vsrc)
check("音画差超阈值即报错", "音画不同步" in vsrc)
check("存在 _stream_duration", hasattr(_v, "_stream_duration"))

print("\n=== [12] GPU 硬件编码可用且可回落 ===")
check("存在 _has_nvenc", hasattr(_v, "_has_nvenc"))
check("存在 _venc_args", hasattr(_v, "_venc_args"))
gsrc = inspect.getsource(_v._venc_args)
check("off 模式回落到 libx264", "libx264" in gsrc)
check("auto 模式尝试 nvenc", "h264_nvenc" in gsrc)
# 实际探测一次（本机有独显时应为 True）
try:
    n = _v._has_nvenc()
    print("     本机 NVENC 探测结果: %s" % n)
    check("探测函数返回布尔", isinstance(n, bool))
except Exception as e:
    check("探测函数不抛异常", False, str(e))
bsrc3 = inspect.getsource(_v._xfade_batch)
check("GPU 失败时回落 CPU", "自动回落到 CPU" in bsrc3)
check("配置里有 hwaccel 开关", "hwaccel" in io.open(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core", "config.py"),
    encoding="utf-8").read())

print("\n" + "=" * 50)
if FAILS:
    print("失败项：")
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("全部通过：音频空档与字幕时间轴回归项均正常")
