# -*- coding: utf-8 -*-
"""跨模块共享的常量。

单独成模块是为了避免循环导入：`core.pipeline` 会 import `core.video`，
若 video 反过来 import pipeline 就会形成环。
"""

# 单镜句末额外留白上限（秒）。
# 留白只是接缝缓冲，不是越长越好：成片有几百个镜头时，每镜 1 秒留白会累积成
# 大量句间空档，听感上"一句一顿"。
# 注意 IndexTTS 产出的音频**自身尾部已带约 0.3 秒静音**，这里的 tail 是叠在
# 它之上的额外留白，所以不宜再给到 1 秒。
MAX_TAIL_SILENCE = 0.35
