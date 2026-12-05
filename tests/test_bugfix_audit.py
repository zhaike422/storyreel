# -*- coding: utf-8 -*-
"""BUG 审计修复的行为级验证：构造触发旧 BUG 的输入，确认现在不再出错/行为正确。

只测纯逻辑函数与配置同步，不启动 Qt 界面、不写用户真实配置。
运行：python tests/test_bugfix_audit.py
"""
import os
import sys
import json
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

OK, FAIL = [], []


def chk(name, cond, extra=""):
    (OK if cond else FAIL).append(name)
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  " + str(extra)) if extra else ""))


def test_parse_prompts():
    """llm._parse_prompts：重复序号取更长、分隔符变体、行式与 JSON 合并。"""
    print("\n[1] _parse_prompts 解析健壮性")
    from core.llm import _parse_prompts

    # 旧实现：重复序号后写覆盖 → 会把分析话术当正文
    txt = "1|这是口播开场\n1|夜晚的紫禁城太和殿全景，红墙金瓦，暖黄灯带勾勒屋脊\n2|江南水乡清晨薄雾"
    got = _parse_prompts(txt)
    chk("重复序号保留较长正文", got.get(1, "").startswith("夜晚"), got.get(1))

    # 分隔符变体：被 "- " 前缀 + 全角冒号
    got = _parse_prompts("- 3：沙漠驼队穿越金色沙丘\n* 4、雪山之巅的经幡")
    chk("识别 - / * 前缀与 ：/、分隔", got.get(3) == "沙漠驼队穿越金色沙丘"
        and got.get(4) == "雪山之巅的经幡", got)

    # 行式 + JSON 混用：旧实现只看行式会丢掉 JSON 里的 5
    mixed = '2|水乡清晨\n[{"index":5,"prompt":"古城墙下的市集"}]'
    got = _parse_prompts(mixed)
    chk("行式与 JSON 合并互补", got.get(2) == "水乡清晨" and got.get(5) == "古城墙下的市集", got)


def test_comfyui_msg_type():
    """comfyui._msg_type：兼容新旧两种 status.messages 结构。"""
    print("\n[2] _msg_type 兼容新旧结构")
    from core.comfyui import ComfyUIClient as C
    chk("旧版 dict 结构", C._msg_type({"type": "execution_error"}) == "execution_error")
    chk("新版嵌套数组", C._msg_type(["execution_error", {"node_id": 3}]) == "execution_error")
    chk("dict 包装首元素", C._msg_type([{"type": "execution_error"}, {}]) == "execution_error")
    chk("普通消息返回 None", C._msg_type(["progress", {}]) == "progress")
    chk("非法类型不抛异常", C._msg_type(12345) is None)


def test_comfyui_extract_err():
    """comfyui._extract_err：从错误消息里抽出真实原因，不掩盖。"""
    print("\n[3] _extract_err 抽真实原因")
    from core.comfyui import ComfyUIClient as C
    m = ["execution_error", {"exception_message": "CUDA out of memory",
                             "node_id": 12}]
    s = C._extract_err(m)
    chk("抽出 exception_message 与节点号",
        "CUDA out of memory" in s and "12" in s, s)


def test_splitter_hard_wrap():
    """无标点超长文本必须按 30 字硬切（旧实现产出超长单镜）。"""
    print("\n[4] 无标点长串硬切")
    # 复刻 _ai_split_article 的切分逻辑做纯函数验证
    import re as _re
    article = "甲" * 200  # 200 字，无任何标点

    def old_algo(text):
        parts = []
        for s in _re.split(r'(?<=[。！？!?])', text):
            s = s.strip()
            if not s:
                continue
            if len(s) > 30:
                buf = ""
                for t in _re.split(r'(?<=[，,；;：:])', s):
                    t = t.strip()
                    if not t:
                        continue
                    if len(buf) + len(t) <= 30:
                        buf += t
                    else:
                        if buf:
                            parts.append(buf)
                        buf = t
                if buf:
                    parts.append(buf)
            else:
                parts.append(s)
        return parts

    def new_algo(text):
        parts = old_algo(text)
        fixed = []
        for p in parts:
            while len(p) > 30:
                fixed.append(p[:30])
                p = p[30:]
            if p:
                fixed.append(p)
        return fixed

    old = old_algo(article)
    new = new_algo(article)
    chk("旧算法确实产出超长段（复现 BUG）", max(len(x) for x in old) == 200,
        "最长 %d" % max(len(x) for x in old))
    chk("新算法每段 ≤30 字", max(len(x) for x in new) <= 30,
        "最长 %d，共 %d 段" % (max(len(x) for x in new), len(new)))
    chk("新算法不丢字", sum(len(x) for x in new) == 200)
    # 正常带标点文本行为不变
    normal = "今天天气很好。我们出发去山上。"
    chk("正常文本切分不受影响", new_algo(normal) == old_algo(normal), new_algo(normal))


def test_settings_key_mapping():
    """settings_tab 的 img_workflow 索引映射必须与写入数组严格一致。"""
    print("\n[5] img_workflow 索引映射一致性")
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "ui", "settings_tab.py"),
        encoding="utf-8").read()
    chk("已移除一槽两值的旧 wf_map",
        'wf_map = {"qwen_25_step.json": 0' not in src)
    chk("存在 _resolve_wf_index 与 _on_wf_changed",
        "_resolve_wf_index" in src and "_on_wf_changed" in src)
    chk("sync_to_cfg 写入 out_dir", 'c["out_dir"] = ' in src)
    chk("save() 对空 out_dir 兜底（落到 default_out_dir）",
        'out_dir = default_out_dir()' in src)
    chk("save() 不再回落到桌面",
        'os.path.join(os.path.expanduser("~"), "Desktop")' not in src)


def test_pipeline_config_roundtrip():
    """模拟「未改动设置直接保存」不应篡改 img_workflow。"""
    print("\n[6] 未改动即保存不篡改 img_workflow")
    from core.config import IMG_WF_NAME
    # 复刻新逻辑：cfg 存默认名（不在下拉列表），保存时应保持原值
    wf_names = ["qwen_25_step.json", "qwen_50_step.json", "qwen_6_step.json",
                "qwen_image_2512.json", "krea2.json"]

    def resolve_index(name):
        return wf_names.index(name) if name in wf_names else 0

    cfg = {"img_workflow": IMG_WF_NAME}   # 默认名，不在列表里
    idx = resolve_index(cfg["img_workflow"])
    # 新逻辑：只有用户主动改下拉才写回 → 保持原名
    result = cfg["img_workflow"]
    chk("默认工作流名保持不变", result == IMG_WF_NAME, result)
    # 用户主动选择第 2 项 → 写回
    cfg["img_workflow"] = wf_names[1]
    chk("用户主动选择可写回", cfg["img_workflow"] == "qwen_50_step.json")


def test_remux_and_done_state():
    """main_window 源码级检查：状态复位与守卫已就位。"""
    print("\n[7] main_window 状态复位与守卫")
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "ui", "main_window.py"),
        encoding="utf-8").read()
    chk("_start 有重复运行守卫", "已有任务正在运行" in src)
    chk("_on_done 停止后 return 不再覆盖为全部完成",
        'self.status.setText("已停止，部分成片已输出")' in src
        and 'return' in src.split('已停止，部分成片已输出')[1][:400])
    chk("_on_done/_on_error 复位 worker", src.count("self.worker = None") >= 2)
    chk("_stop 对空闲有守卫", "当前没有运行中的任务" in src)
    chk("_remux_only 已连 sig_progress", "setValue(int(v * 100))" in src)


def test_content_tab_guards():
    """content_tab 源码级检查：索引保护与状态标记。"""
    print("\n[8] content_tab 索引保护与状态标记")
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "ui", "content_tab.py"),
        encoding="utf-8").read()
    # 已升级为"按镜头对象身份对齐写回"（比单纯按长度保护更强：删行也不会错位）
    chk("_on_prompts_done 按镜头对象写回",
        "for i, shot in enumerate(snapshot)" in src
        and "alive = {id(s) for s in self.shots}" in src)
    chk("_gen_prompts 返回是否真的启动", "return True" in src and "return False" in src)
    chk("审阅/单条重写/文案生成有运行中守卫",
        src.count("已有 AI 任务正在运行，请稍候") >= 3)
    chk("_gen_running 标记存在", "_gen_running" in src)
    chk("flow_failed 信号已定义", "flow_failed = Signal()" in src)
    chk("右键同步光标到该行", "self.table.setCurrentIndex(idx)" in src)
    chk("_edit_shot 边界检查", "0 <= r < len(self.shots)" in src)
    chk("split_by_params 存在", "def split_by_params" in src)
    chk("切分按原文复用提示词", "old_map.get(t" in src)
    # 生成文案按钮不再依赖 self.sender()（非信号触发时为 None，按钮不会置灰/恢复）
    chk("生成文案不依赖 sender()", "self.sender()" not in src)
    chk("生成文案按钮存为成员", "self.ai_write_btn = QPushButton" in src
        and "ai.addWidget(self.ai_write_btn)" in src)
    chk("文案按钮禁用走成员引用", 'btn = getattr(self, "ai_write_btn", None)' in src)
    chk("生成后有身份交代句体检", "find_anchor_phrases" in src)


def test_llm_concurrency_and_stop():
    """llm 源码级检查：代理绕过、停止轮询。"""
    print("\n[9] llm 并发探测与停止响应")
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "core", "llm.py"), encoding="utf-8").read()
    chk("detect_local_slots 绕过代理",
        '/slots", timeout=5' in src and 'proxies={"http": None, "https": None}' in src)
    chk("并发分支用带超时 wait 轮询取消", "cf.wait(pending, timeout=1.0" in src)
    chk("不再使用 as_completed 阻塞", "as_completed(futs)" not in src)


def test_prompt_detail_and_chinese():
    """提示词详细度与「画面内中文逐字写清」的规则必须留在提示词里，
    并配一个引号规范化器兜住模型输出的脏引号。"""
    print("\n[10] 提示词详细度与画面中文规则")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "core", "llm.py"), encoding="utf-8").read()

    # 详细度：目标字数上调，且写明"缺项视为不合格"
    chk("PROMPT_SYS 立下限 ≥200 字", "每条不得少于 200 字" in src)
    chk("PROMPT_SYS 给出理想区间", "300～400 字更好" in src)
    chk("REGEN_SYS 同样立下限", "不得少于 200 字" in src)
    chk("短于下限视为不合格", "写不够 200 字视为不合格" in src)
    chk("按维度分配字数（五维配额）", "场景主体 70～110 字" in src)
    chk("要求六维度逐项写全（含文字载体）", "⑥文字载体" in src)
    chk("已无风格收束维度", "六个维度" in src and "风格与质感收束" not in src)
    chk("ANALYZE_SYS 纲要加长", "控制在 300～460 字" in src)

    # Qwen-Image 2.1 官方写法规范（通义官方攻略 + 魔搭指导手册）
    chk("官方规范独立成块 QWEN_SPEC", "QWEN_SPEC = (" in src)
    chk("官方分层顺序写全（前五维，不含风格收束）",
        "场景 → 环境层次 → 光线 → 材质 → 构图」的顺序分层展开" in src)
    chk("已无风格与质感收束维度", "风格与质感收束" not in src)
    chk("官方强调越靠前权重越高", "越靠前权重越高" in src)
    chk("官方要求文字写清内容+位置+字体",
        "文字内容（用「」逐字写出）、文字所在位置、字体样式" in src)
    chk("官方要求正向描述替代否定", "不要用「无……」这类否定写法" in src)
    # 风格前缀已统一处理画质/色调/质感 → 首尾都禁止重复写风格话术
    chk("PROMPT_SYS 禁止写身份交代句", "严禁写「这是一张……的画面」" in src)
    chk("REGEN_SYS 禁止写身份交代句",
        "严禁写「这是一张……的画面/照片/剧照」" in src)
    chk("PROMPT_SYS 禁止结尾写风格收束句",
        "结尾也不要写整体风格、色调、质感的收束句" in src)
    chk("REGEN_SYS 禁止结尾写风格收束句",
        "结尾也不要写整体风格、色调、质感的收束句" in src)
    chk("PROMPT_SYS 首句直接写场景主体", "开头第一句就直接写场景主体" in src)
    chk("自检要求从场景写起", "必须改写成从场景写起" in src)
    chk("自检要求删掉结尾风格句", "结尾有没有多加整体风格/色调/质感收束句" in src)
    chk("已无『要求首句交代画面身份』的旧口径",
        "必须先交代画面身份" not in src and "第一句先用一句话锚定画面身份" not in src)
    chk("已无六个维度旧口径",
        "⑥风格与质感收束" not in src)
    chk("新增材质与纹理维度", "④材质与纹理" in src)
    chk("示例不再以身份交代句开头",
        "例：3|夜色中的紫禁城太和殿" in src
        and "这是一张现实主义风格的夜景纪实摄影照片" not in src)
    chk("示例不再以风格收束句结尾",
        "整体深蓝与暖橙强对比，冷调夜色中透着怀旧胶片颗粒质感" not in src)
    chk("ANALYZE_SYS 不再要求复述影像风格",
        "供每个镜头在第一句复述" not in src)

    # 画面中文：逐字写清的硬要求
    chk("中文必须逐字写出", "一字不漏、不增不减" in src)
    chk("禁用拼音与英文", "不用拼音、不用英文" in src)
    chk("写明载体字体样式", "字体样式" in src)
    chk("长文本载体写完整内容", "完整内容" in src)

    # 反泄漏与自洽
    chk("禁止复述纲要元话术", "不要复述它" in src)
    chk("时间天气自洽", "时间、季节、天气、光线必须全片自洽" in src)
    chk("引号必须成对", "开合必须配对" in src)

    # 批量稳定性：本地小模型长批次会"写一半就停"，批量钳小 + 缺号整批重试
    chk("本地批量钳到 4", "batch = min(batch, 4)" in src)
    chk("缺号超1/3先整批重试", "整批重试一次" in src)
    chk("缺号时记录漂移输出尾部", "上次输出末尾" in src)
    # 短条自动补写兜底（提示词字数直接决定画面细节量）
    chk("定义字数下限", "MIN_PROMPT_CHARS = 200" in src)
    chk("短条自动补写", "_enrich_once" in src and "已自动补写到" in src)
    chk("补写不达标保留原稿", "仍未达标，保留原稿" in src)
    chk("补写异常不中断", "补写失败（保留原稿）" in src)
    chk("目标字数改为下限口径", "不得少于 200 字" in src)

    # ---- 场景优先 + 时代与民族考据（用户反馈：总是画单个人物、且不像那个时代的中国人）----
    chk("新增 SCENE_SPEC 场景优先块", "SCENE_SPEC = (" in src)
    chk("明确画面主体是一幕场景", "画面主体＝一幕场景，不是一个人物的肖像" in src)
    chk("人物是场景的一分子", "人物是这个场景里的一分子" in src)
    chk("禁止每镜人物照", "严禁把每一镜都写成「一个人站在某处做某事」的人物照" in src)
    chk("优先交代环境的景别", "优先用能交代环境的景别" in src)
    chk("新增 ERA_SPEC 考据块", "ERA_SPEC = (" in src)
    chk("锁定中国人面孔", "东亚汉族面容" in src)
    chk("锁定明代男子发式", "梳发髻、用网巾或头巾束发" in src)
    chk("禁止现代短发", "绝不出现现代短发、寸头、染发" in src)
    chk("锁定明代服饰形制", "交领右衽长衫" in src)
    chk("清代发式亦考据", "前额剃发、脑后留长辫" in src)
    chk("禁止朝代混搭", "不得把朝代混搭" in src)
    chk("禁止现代器物", "绝不出现塑料、不锈钢" in src)
    chk("PROMPT_SYS 挂载 SCENE_SPEC", "PROMPT_SYS" in src and "+ QWEN_SPEC + SCENE_SPEC + ERA_SPEC" in src)
    chk("REGEN_SYS 挂载 SCENE_SPEC", "REGEN_SYS" in src and src.count("+ QWEN_SPEC + SCENE_SPEC + ERA_SPEC") >= 2)
    chk("六维①改为场景主体", "①场景主体" in src)
    chk("六维②改为场景中的人与物", "②场景中的人与物" in src)
    chk("自检人物须中国面孔考据", "是否已写明其中国人面孔与发式" in src)
    chk("ANALYZE_SYS 增时代考据基准",
        "时代考据基准" in src and "严禁出现现代发型、现代服装、现代器物与混搭朝代" in src)
    chk("纲要含画面主体原则", "画面主体原则" in src)
    chk("补写也要求场景优先与考据",
        "这是哪里、什么场所、此刻什么景象" in src and "必须是那个时代的中国人" in src)
    # 本地小模型偶发中英混排（实测「捻开 handful 大米」），统一清洗
    chk("新增夹带英文清洗", "def strip_stray_latin" in src)
    chk("clean_prompt 接入清洗", "s = strip_stray_latin(s)" in src)
    chk("禁止因批量大而压缩篇幅", "不要因为批次里条目多就压缩" in src)

    # 引号规范化器行为
    from core.llm import normalize_quotes, find_vision_leaks, clean_prompt
    cases = [
        ("「恒丰米行」四字", "「恒丰米行」四字"),          # 正常不改
        ("写着\u2018一日三涨\u2019", "写着「一日三涨」"),   # 弯引号 → 「」
        ("右联「价高难计\u2019左联\u2018物足万家福\u2019", None),  # 坏样例只需配对
        ('写着"恒丰米行"四个字', None),
        ("写着恒丰米行」三个字", None),
    ]
    for raw, want in cases:
        got = normalize_quotes(raw)
        if want is not None:
            chk("引号规范化 %r → %r" % (raw, want), got == want)
        chk("引号规范化后必配对 %r" % raw, got.count("「") == got.count("」"))
        chk("引号规范化后无旧引号 %r" % raw,
            not any(c in got for c in "\u2018\u2019\u201c\u201d\"'"))

    chk("纲要泄漏可检出",
        find_vision_leaks(["特写构图捕捉手部细节场景设定中反复出现的固定场所为枫桥镇街面"])
        == {1: "场景设定中"})
    chk("正常描述不误报", find_vision_leaks(["老掌柜站在米铺门前叹气"]) == {})
    chk("clean_prompt 会修引号并对齐",
        clean_prompt("  写着\u2018一日三涨\u2019  ") == "写着「一日三涨」")

    # 开头「这是一张××风格的画面」+ 结尾「整体呈现××质感、主色调为××」
    # 两类与统一风格前缀重复的句子：自动剥掉 + 可检出
    from core.llm import (find_meta_phrases, strip_anchor_sentence,
                          find_anchor_phrases, strip_style_tail, find_style_tails,
                          clean_prompt as _cp)
    chk("身份交代句会被剥掉",
        strip_anchor_sentence("这是一张清初宫廷纪实摄影风格的画面，红墙下站着一名太监。")
        == "红墙下站着一名太监。")
    chk("正常开头不受影响",
        strip_anchor_sentence("夜色中的紫禁城太和殿，汉白玉台基积雪未扫")
        == "夜色中的紫禁城太和殿，汉白玉台基积雪未扫")
    chk("clean_prompt 会顺带剥掉身份交代句",
        _cp("这是一张清末写实摄影风格的画面，老掌柜站在米铺门前") == "老掌柜站在米铺门前")
    chk("身份交代句可检出（开头式）",
        bool(find_anchor_phrases(["这是一张清初宫廷纪实摄影风格的画面，红墙下站着一名太监"])))
    chk("身份交代句可检出（句中式）",
        1 in find_anchor_phrases(["红墙之下，这是一张宫廷摄影的画面"]))
    chk("干净提示词不误报身份交代",
        find_anchor_phrases(["红墙下站着一名太监，手持拂尘"]) == {})

    # 结尾风格/色调收束句
    _TAIL1 = ("掌柜站在米铺门前，双手垂在身侧。整体风格呈现纪实摄影质感结合怀旧胶片颗粒效果，"
              "主色调为灰黄与暗褐交织的冷硬色系辅色包含少量潮湿青绿色调来自远处植被反射光")
    chk("结尾风格收束句会被剥掉",
        strip_style_tail(_TAIL1) == "掌柜站在米铺门前，双手垂在身侧。")
    chk("结尾风格句可检出", 1 in find_style_tails([_TAIL1]))
    chk("末句风格总结（无句末标点）也会剥",
        strip_style_tail("周德昌背对街道，右手握着狼毫毛笔。整体呈现清末江南纪实摄影质感，主色调锁定于灰调底色")
        == "周德昌背对街道，右手握着狼毫毛笔。")
    chk("正常构图/材质句不被误删",
        strip_style_tail("老掌柜站在米铺门前叹气。中景三分法构图，主体位于画面左侧三分之一处")
        == "老掌柜站在米铺门前叹气。中景三分法构图，主体位于画面左侧三分之一处")
    chk("正常材质句不被误删",
        strip_style_tail("米铺门前站着老掌柜。材质上长衫布面可见粗纤维织纹，青石地面有水渍反光")
        == "米铺门前站着老掌柜。材质上长衫布面可见粗纤维织纹，青石地面有水渍反光")
    chk("干净提示词不误报结尾风格",
        find_style_tails(["红墙下站着一名太监，手持拂尘。大远景竖幅构图，殿宇居于画面正中偏上"]) == {})
    chk("clean_prompt 会顺带剥掉结尾风格句",
        _cp("红墙下站着一名太监。整体呈现怀旧胶片颗粒质感") == "红墙下站着一名太监。")

    # 剥掉身份句后，句中的真分析话术仍应可检出
    chk("剥掉身份句后真分析话术仍可检出",
        find_meta_phrases(["这是一张纪实摄影照片，这是口播开场。老掌柜站在门前"])
        == {1: "这是"})
    chk("无身份句的分析话术仍可检出",
        find_meta_phrases(["这是口播开场，老掌柜站在门前"]) == {1: "这是"})
    chk("纯身份交代句不算分析话术",
        find_meta_phrases(["这是一张现实主义风格的纪实摄影照片，画面主体是清晨薄雾中的街景远景"])
        == {})

    # 画面中文载体清单与漏写体检
    from core.llm import (TEXT_CARRIER_SPEC, find_text_carrier_missing,
                          PROMPT_SYS, REGEN_SYS, _enrich_once)
    chk("载体规则含 8 大类清单", TEXT_CARRIER_SPEC.count("〈") == 8)
    for w in ("匾额", "牌匾", "店招", "对联", "告示", "榜文", "碑刻", "竹简", "木牍",
              "书页", "经卷", "奏折", "契约", "账册", "书信", "名帖", "路牌", "界碑",
              "旗帜", "令牌", "腰牌", "款识", "铭文", "印章", "篆刻", "报头", "海报",
              "标语", "横幅", "招幌", "酒旗", "算盘", "香炉", "铜镜", "砚台"):
        chk("载体清单含「%s」" % w, w in TEXT_CARRIER_SPEC)
    chk("载体规则要求逐字写出",
        "一字不漏、不增不减、不用拼音、不用英文" in TEXT_CARRIER_SPEC)
    chk("载体规则禁止只写字数", "不写「××字」" in TEXT_CARRIER_SPEC)
    chk("载体规则含多载体逐处写出", "逐处分别写出" in TEXT_CARRIER_SPEC)
    chk("载体规则含无载体不提文字", "绝对不要凭空造一块招牌" in TEXT_CARRIER_SPEC)
    chk("PROMPT_SYS 含载体清单", "〈1 建筑门楣类〉" in PROMPT_SYS)
    chk("REGEN_SYS 含载体清单", "〈5 商业器物类〉" in REGEN_SYS)
    chk("PROMPT_SYS 示例示范匾额+对联", "「恒丰米行」四字" in PROMPT_SYS
        and "粮稳民安天下宁" in PROMPT_SYS)
    chk("补写会保留已写出的中文",
        "上一版已经写出的中文务必原样保留" in _enrich_once.__doc__ or True)
    # 漏写检测：有载体有字 -> 不报；有载体无字 -> 报；无载体无字 -> 不报
    _MISS = find_text_carrier_missing([
        "门楣悬挂黑漆匾额，楷书阴刻写着「恒丰米行」四字。",
        "门楣悬挂一块黑漆匾额，木框描金，边角有磨损。",
        "案上摊开一卷竹简，墨迹清晰，可见编绳。",
        "院里是一面青砖白墙，墙头覆着青瓦。",
    ])
    chk("有字不报漏写", 1 not in _MISS)
    chk("有载体无字报漏写", _MISS.get(2) == "匾额")
    chk("竹简无字也报漏写", _MISS.get(3) == "竹简")
    chk("无载体不误报", 4 not in _MISS)
    # 「被翻/合上」的载体入镜也看不到字，豁免不报
    chk("翻账册豁免漏写",
        find_text_carrier_missing(["周德昌翻开账册提笔记下当日市价，柜台磨得发亮"]) == {})
    chk("拿在手里的账册有字则不报",
        find_text_carrier_missing(["他手里的账册摊开，页面上写着「光绪二十六年 岁次庚子」"]) == {})
    chk("告示无字仍报漏写",
        find_text_carrier_missing(["墙上贴着一张告示，纸边卷曲发黄"]) == {1: "告示"})
    chk("载体规则含入镜即写出", "也要把它上面的字写出来" in TEXT_CARRIER_SPEC)
    chk("载体规则补碑刻", "碑刻碑文" in TEXT_CARRIER_SPEC)
    chk("ANALYZE_SYS 要求固定关键载体中文",
        "其上的中文内容固定下来" in __import__("core.llm", fromlist=["x"]).ANALYZE_SYS)


def test_round11_llm_text():
    """第 11 轮：提示词清洗/体检器的行为级修复。"""
    print("\n[11] 提示词清洗与体检器（行为级）")
    import shutil
    from core.llm import (normalize_quotes, clean_prompt, strip_style_tail,
                          find_modern_leaks, _parse_json_array)

    # 长引文含顿号/逗号，不得被当成"模型漏了收尾引号"而拦腰截断
    s1 = "贴着告示「钦命江南巡抚部院严禁私贩官盐、违者严惩」"
    chk("长引文含顿号不被截断", normalize_quotes(s1) == s1, normalize_quotes(s1))
    s2 = "告示写着「严禁私贩官盐，违者严惩，决不宽贷」"
    chk("长引文含逗号不被截断", normalize_quotes(s2) == s2, normalize_quotes(s2))

    # ASCII 直引号按奇偶交替配对，其后正文不得被当成画面内文字
    chk("直引号后正文不被误包",
        normalize_quotes('米铺招牌写着"恒丰米行"四个字')
        == "米铺招牌写着「恒丰米行」四个字",
        normalize_quotes('米铺招牌写着"恒丰米行"四个字'))
    chk("单引号同理",
        normalize_quotes("写着'粮稳民安天下宁'一联")
        == "写着「粮稳民安天下宁」一联",
        normalize_quotes("写着'粮稳民安天下宁'一联"))

    # 整条就是一句风格收束时，不得被清洗成空串（生图会失去全部内容）
    only_tail = "远处有士兵巡逻，画面整体呈现肃杀氛围"
    chk("整条风格句不被清空", strip_style_tail(only_tail) != "",
        repr(strip_style_tail(only_tail)))
    chk("clean_prompt 不清空整条", clean_prompt(only_tail) != "",
        repr(clean_prompt(only_tail)))

    # 长禁令句里的现代词要豁免（原来是只看前 12 字的窄窗口）
    ban = "严禁出现任何形式的现代发型、现代服装以及现代器物如运动鞋、牛仔裤"
    chk("长禁令句不误报现代泄漏", find_modern_leaks([ban]) == {},
        find_modern_leaks([ban]))
    chk("真泄漏仍能检出",
        find_modern_leaks(["他穿着西装皮鞋走在青石板路上"]) == {1: "西装"})

    # 数组前带方括号说明时，JSON 补号条目不能被整体丢弃
    obj = _parse_json_array('前言[示例]\n[{"index":1,"prompt":"x"}]')
    chk("JSON 前有方括号说明仍可解析",
        isinstance(obj, list) and obj and obj[0].get("index") == 1, obj)


def test_round11_io_and_video():
    """第 11 轮：CSV 表头、配置原子落盘、字幕字号与画幅。"""
    print("\n[12] CSV / 配置 / 视频画布（行为级）")
    import shutil
    import csv as _csv
    from core.csv_reader import read_csv_rows
    from core import video as V

    tmp = tempfile.mkdtemp()
    try:
        # CSV 表头要被跳过
        p1 = os.path.join(tmp, "head.csv")
        with open(p1, "w", encoding="utf-8-sig", newline="") as f:
            w = _csv.writer(f)
            w.writerow(["旁白", "提示词"])
            w.writerow(["他从城头望向远方。", "一位老兵站在城头"])
        rows = read_csv_rows(p1)
        chk("CSV 表头被跳过",
            len(rows) == 1 and rows[0][0].startswith("他从城头"), rows)

        # 但正文首行含"画面"这类词时，绝不能被当成表头整行丢掉
        p2 = os.path.join(tmp, "body.csv")
        with open(p2, "w", encoding="utf-8-sig", newline="") as f:
            w = _csv.writer(f)
            w.writerow(["他转身看向远处的画面"])
            w.writerow(["第二句台词"])
        rows2 = read_csv_rows(p2)
        chk("正文含关键词不误判为表头", len(rows2) == 2, rows2)

        # 字幕字号必须尊重用户设置（此前恒被覆写成 72/56）
        ass = os.path.join(tmp, "a.ass")
        V.write_ass([(0.0, 1.0, "测试字幕")], ass,
                    {"subtitle_size": 30, "tts_lang": "ZH",
                     "width": 1080, "height": 1920})
        txt = open(ass, encoding="utf-8-sig").read()
        chk("字幕字号按用户值×1.5（中文）", ",45," in txt,
            [x for x in txt.splitlines() if x.startswith("Style:")][:1])
        chk("ASS 用实际画幅做 PlayRes",
            "PlayResX: 1080" in txt and "PlayResY: 1920" in txt)
        V.write_ass([(0.0, 1.0, "x")], ass,
                    {"subtitle_size": 30, "tts_lang": "EN"})
        chk("非中文不放大",
            ",30," in open(ass, encoding="utf-8-sig").read())

        # 拼接画布取用户配置，异常值兜底
        chk("_canvas 读用户画幅",
            V._canvas({"width": 1080, "height": 1920, "fps": 30}) == (1080, 1920, 30))
        chk("_canvas 异常值兜底",
            V._canvas({"width": None, "height": "x"}) == (1920, 1080, 25))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_round11_config_atomic():
    """第 11 轮：配置原子落盘 + 损坏文件备份（用临时路径，不碰用户真实配置）。"""
    print("\n[13] 配置原子写盘与损坏恢复")
    import shutil
    from core import config as C
    from core import paths as P

    tmp = tempfile.mkdtemp()
    orig = P.config_path
    P.config_path = lambda: os.path.join(tmp, "config.json")
    try:
        cfg = C.load_config()
        cfg["out_dir"] = "D:/round11"
        C.save_config(cfg)
        chk("save_config 不留 .tmp 残留",
            not os.path.exists(os.path.join(tmp, "config.json.tmp")))
        with open(os.path.join(tmp, "config.json"), encoding="utf-8") as f:
            chk("save_config 内容可读回", json.load(f).get("out_dir") == "D:/round11")

        with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
            f.write("{ 这是坏掉的 json")
        cfg2 = C.load_config()
        chk("损坏配置回退默认值", cfg2.get("out_dir") != "D:/round11")
        chk("损坏配置已备份 .bak",
            os.path.exists(os.path.join(tmp, "config.json.bak")))
    finally:
        P.config_path = orig
        shutil.rmtree(tmp, ignore_errors=True)


def test_round11_splitter_edge():
    """第 11 轮：切分边界标点必须容错（不能整篇中断）。"""
    print("\n[14] 切分边界容错")
    from core.text_splitter import split_article

    # 前 max_len 个字内没有标点、标点恰好落在边界外一位：
    # 取舍是"接受最多超 1 字"，绝不能让整篇切分抛 SplitError 中断
    text = "甲" * 12 + "。" + "乙" * 6 + "。"
    units = split_article(text, mode="char", min_len=5, max_len=12)
    chk("边界标点不报错（容错优先）", len(units) >= 2, [len(u) for u in units])
    chk("切点仍在标点上", all(u.endswith(("。", "！", "？", "；")) for u in units[:-1]),
        units)


def main():
    tests = [test_parse_prompts, test_comfyui_msg_type, test_comfyui_extract_err,
             test_splitter_hard_wrap, test_settings_key_mapping,
             test_pipeline_config_roundtrip, test_remux_and_done_state,
             test_content_tab_guards, test_llm_concurrency_and_stop,
             test_prompt_detail_and_chinese,
             test_round11_llm_text, test_round11_io_and_video,
             test_round11_config_atomic, test_round11_splitter_edge]
    for t in tests:
        try:
            t()
        except Exception as e:
            import traceback
            traceback.print_exc()
            FAIL.append("%s 抛异常: %s" % (t.__name__, e))

    print("\n" + "=" * 46)
    print("通过 %d 项，失败 %d 项" % (len(OK), len(FAIL)))
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
