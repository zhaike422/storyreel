# -*- coding: utf-8 -*-
"""镜头数据模型。"""
from dataclasses import dataclass, asdict


@dataclass
class Shot:
    text: str = ""                 # 配音文本
    prompt: str = ""               # 文生图提示词
    audio_path: str = ""           # 生成的配音文件
    image_path: str = ""           # 生成的图片
    segment_path: str = ""         # 合成的镜头 mp4
    audio_duration: float = 0.0    # 配音净时长（秒，不含句末留白）
    segment_duration: float = 0.0  # 镜头总时长（含留白）
    done: bool = False             # 镜头是否已完成（断点续跑）

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)
