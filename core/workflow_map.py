# -*- coding: utf-8 -*-
"""
工作流节点映射：解析工作流 JSON，自动定位关键角色节点，
并支持用户在「节点映射」对话框中手动覆盖（覆盖结果持久化到配置）。

角色：
  tts_text       TTS 配音文本节点
  image_prompt   文生图正向提示词节点
  load_audio     声音克隆参考音频节点
"""
import json
import random

ROLE_TTS_TEXT = "tts_text"
ROLE_IMAGE_PROMPT = "image_prompt"
ROLE_LOAD_AUDIO = "load_audio"

ROLE_LABELS = {
    ROLE_TTS_TEXT: "配音文本节点",
    ROLE_IMAGE_PROMPT: "画面提示词节点",
    ROLE_LOAD_AUDIO: "参考音频节点",
}


def load_workflow(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _ref_node_id(value):
    """节点输入若为连线引用 [node_id, slot]，返回 node_id 字符串，否则 None。"""
    if isinstance(value, list) and value and not isinstance(value[0], (int, float)):
        return str(value[0])
    return None


def list_nodes(workflow):
    """返回 [(node_id, class_type, title)]，按节点 id 数值/字符串排序。"""
    out = []
    for nid, node in workflow.items():
        if not isinstance(node, dict):
            continue
        ct = node.get("class_type", "")
        title = node.get("_meta", {}).get("title", "") if isinstance(node.get("_meta"), dict) else ""
        out.append((str(nid), ct, title))
    def _key(x):
        try:
            return (0, int(x[0]))
        except ValueError:
            return (1, x[0])
    return sorted(out, key=_key)


def _auto_tts_text(wf):
    for nid, node in wf.items():
        ct = node.get("class_type", "")
        if "TTS" in ct.upper() and "CACHE" not in ct.upper():
            ref = _ref_node_id(node.get("inputs", {}).get("text"))
            if ref:
                return ref
    cr = [nid for nid, n in wf.items() if n.get("class_type") == "CR Text"]
    return str(cr[0]) if cr else None


def _auto_image_prompt(wf):
    # 1) 先找TextEncodeQwenImage21这种，它的prompt字段是CR Text的连线引用
    for nid, node in wf.items():
        ct = node.get("class_type", "")
        if "TextEncode" in ct:
            ref = _ref_node_id(node.get("inputs", {}).get("prompt"))
            if ref:
                return ref
    # 2) CLIPTextEncode：text字段可能是直接文本，也可能是连线引用到文本节点
    clip = [nid for nid, n in wf.items() if n.get("class_type") == "CLIPTextEncode"]
    for cid in clip:
        t = wf[cid].get("inputs", {}).get("text")
        ref = _ref_node_id(t)
        if ref:
            # 顺着连线找到实际存文本的节点（PrimitiveStringMultiline / CR Text 等）
            return ref
        if isinstance(t, str) and t.strip():
            return cid
    # 3) 兜底CR Text / PrimitiveStringMultiline
    cr = [nid for nid, n in wf.items() if n.get("class_type") == "CR Text"]
    if cr:
        return str(cr[-1])
    ps = [nid for nid, n in wf.items() if n.get("class_type") == "PrimitiveStringMultiline"]
    return str(ps[-1]) if ps else None


def _auto_load_audio(wf):
    for nid, node in wf.items():
        if node.get("class_type") == "LoadAudio":
            return str(nid)
    return None


AUTO_FINDERS = {
    ROLE_TTS_TEXT: _auto_tts_text,
    ROLE_IMAGE_PROMPT: _auto_image_prompt,
    ROLE_LOAD_AUDIO: _auto_load_audio,
}


def auto_map(wf):
    """返回 {角色: 自动定位到的节点id or None}。"""
    return {role: fn(wf) for role, fn in AUTO_FINDERS.items()}


def resolve_mapping(wf, overrides):
    """
    合并手动覆盖与自动定位。
    overrides: {角色: 节点id}
    返回 {角色: 节点id or None}
    """
    result = auto_map(wf)
    for role, nid in (overrides or {}).items():
        if nid and str(nid) in wf:
            result[role] = str(nid)
    return result


def find_sampler_nodes(wf):
    """返回所有含 seed 的采样器节点 id。"""
    out = []
    for nid, node in wf.items():
        if "Sampler" in node.get("class_type", "") and "seed" in node.get("inputs", {}):
            out.append(str(nid))
    return out


def set_node_text(wf, node_id, text):
    node_id = str(node_id)
    if node_id not in wf:
        raise KeyError("工作流中找不到文本节点 %s" % node_id)
    wf[node_id]["inputs"]["text"] = text


def set_load_audio(wf, node_id, audio_name):
    node_id = str(node_id)
    if node_id in wf:
        wf[node_id]["inputs"]["audio"] = audio_name


def is_node_referenced(wf, node_id):
    """检查节点输出是否被其他节点的输入连线引用。"""
    node_id = str(node_id)
    for nid, node in wf.items():
        if nid == node_id:
            continue
        for v in (node.get("inputs") or {}).values():
            if isinstance(v, list) and v and str(v[0]) == node_id:
                return True
    return False


def randomize_seeds(wf):
    changed = []
    for nid in find_sampler_nodes(wf):
        wf[nid]["inputs"]["seed"] = random.randint(0, 2**53 - 1)
        changed.append(nid)
    return changed
