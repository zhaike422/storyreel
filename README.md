# 纪录片自动生成器

把**配音文本 + 画面提示词**逐镜头送进本机 ComfyUI，自动完成 **TTS 配音 → 文生图 → 图片与音频合成（缓推/缓拉运镜）→ 镜头转场 → 总拼接 → 字幕烧录 / 透明素材叠加 / 背景音乐混音**，最后输出一个完整的 MP4 纪录片。

也支持直接粘贴整篇文章：先在标点处切成句子分镜，再让大语言模型通读全文、提炼统一基调，据此把每句解说词改写成约 200–400 字的画面描述（不是逐句字面翻译）。

界面为 PySide6 桌面应用，全中文，现代 App Shell 布局：菜单栏 + 命令条 + 左侧导航（内容分镜 / 参数设置）+ 右侧运行日志 + 底部状态栏，内置 `Ctrl+K` 命令面板。

## 工作流程

```
文章/CSV  →  切分成镜  →  AI 生成画面提示词  →  ComfyUI 逐镜出图  →  TTS 逐镜配音
                                                                    ↓
MP4 成片  ←  总拼接  ←  镜头转场  ←  图片+音频合成（运镜）  ←  音画对齐
                            ↓
              字幕烧录 / 透明素材叠加 / BGM 混音
```

## 环境要求

- Windows 10 / 11
- Python 3.13（打包环境实测版本）
- 本机可用的 **ComfyUI**，默认地址 `http://127.0.0.1:8188`
- ComfyUI 侧需要两套工作流：配音（TTS，如 IndexTTS2.5 声音克隆）、生图（如 Qwen-Image 文生图）
- **ffmpeg**：由 `imageio-ffmpeg` 提供，`build.bat` 会自动释放 `ffmpeg.exe`，无需手动安装

## 安装与运行

```bash
git clone https://github.com/zhaike422/documentary-generator.git
cd documentary-generator

python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

python main.py
```

首次启动会在 `%APPDATA%\纪录片自动生成器\` 生成配置文件，程序目录保持干净，重装/升级不丢配置。

## 配置

复制 `config.example.json` 为 `config.json`（或直接在界面「参数设置」页填写）：

| 字段 | 说明 |
|---|---|
| `server` | ComfyUI 地址，默认 `http://127.0.0.1:8188` |
| `comfy_bat` | 可选，一键启动 ComfyUI 的 bat 路径 |
| `audio_template` | 声音克隆用的参考音频 |
| `out_dir` | 成片输出目录 |
| `llm_base` / `llm_key` / `llm_model` | 大模型接口（默认 DeepSeek），用于生成画面提示词 |
| `style` | 统一画面风格前缀 |
| `width` / `height` / `fps` | 输出规格 |
| `split_mode` / `split_min` / `split_max` | 文章切分方式与字数范围 |

> `config.json` 含 API Key，已被 `.gitignore` 排除，**不要提交**。仓库里只提供空 Key 的 `config.example.json`。

## 目录结构

```
main.py                    程序入口
core/                      核心逻辑
  ├─ pipeline.py           总调度：出图 → 配音 → 合成 → 拼接
  ├─ comfyui.py            ComfyUI HTTP/WebSocket 客户端
  ├─ video.py              ffmpeg 合成、运镜、转场、混音
  ├─ subtitle.py           ASS 字幕生成与烧录
  ├─ llm.py                AI 画面提示词生成与自检
  ├─ text_splitter.py      文章按标点切分
  ├─ workflow_map.py       ComfyUI 工作流参数映射
  └─ config.py             配置读写与预设
ui/                        PySide6 界面（主窗口、内容页、设置页、命令面板）
workflows/                 内置 ComfyUI 工作流 JSON
tests/                     诊断脚本与自检工具
build.bat                  PyInstaller 一键打包
纪录片自动生成器.spec      PyInstaller 配置（onedir）
```

## 打包成 exe

```bash
build.bat
```

产物在 `dist\纪录片自动生成器\`，整个文件夹一起分发即可（双击 `纪录片自动生成器.exe` 启动）。

## 说明

- 画面提示词生成遵循「场景优先、时代考据、五维度写全」的规则，详见 `使用说明.md`
- 依赖第三方 ComfyUI 工作流与模型，本仓库不含模型权重
- ffmpeg 通过 `imageio-ffmpeg` 获取，遵循其原始许可