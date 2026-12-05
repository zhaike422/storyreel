# 小说推文生成器 · StoryReel

把**小说 / 解说文案 + 画面提示词**逐镜头送进本机 ComfyUI，自动完成 **TTS 配音 → 文生图 → 图片与音频合成（缓推/缓拉运镜）→ 镜头转场 → 总拼接 → 字幕烧录 / 透明素材叠加 / 背景音乐混音**，最后输出一条可直接发布的 MP4 推文视频。

也支持直接粘贴整段小说或解说稿：先在标点处切成句子分镜，再让大语言模型通读全文、提炼统一基调，据此把每句原文改写成约 200–400 字的画面描述（不是逐句字面翻译）。

**网页版**：后端 FastAPI 跑在本机，界面在浏览器里打开，全中文。不需要装桌面客户端、不用打包 exe，`python run_web.py` 一条命令就能用。出图/配音仍然走你自己机器上的 ComfyUI 和显卡，素材不上传任何服务器。

## 工作流程

```
文章/CSV  →  切分成镜  →  AI 生成画面提示词  →  ComfyUI 逐镜出图  →  TTS 逐镜配音
                                                                    ↓
MP4 成片  ←  总拼接  ←  镜头转场  ←  图片+音频合成（运镜）  ←  音画对齐
                            ↓
              字幕烧录 / 透明素材叠加 / BGM 混音
```

## 前置准备（必读）

**本仓库只包含程序本身。** ComfyUI、所有模型权重、本地大语言模型都不在仓库里（加起来几十 GB，不可能塞进 git），必须你自己先装好。下面三块缺任何一块，程序能打开但跑不出片。

### 一、ComfyUI（必需）

1. 装好 ComfyUI，能正常启动并监听 `http://127.0.0.1:8188`（用官方 Windows 便携包或你现有的环境都行）
2. 装工作流需要的**自定义节点**（IndexTTS2.5、Qwen-Image 系列节点，按你选用的工作流来）
3. 把模型文件按下面的文件名放到位——**文件名必须一字不差**，否则工作流加载直接报红

| 工作流 | 用途 | 需要的模型文件 | 放到 ComfyUI 的 |
|---|---|---|---|
| `image_qwen_image_2_1_t2i.json`（默认生图） | 文生图 | `qwen_image_2.1_int8_convrot.safetensors` | `models/diffusion_models/` |
| | | `qwen_image_2.1_vae_bf16.safetensors` | `models/vae/` |
| | | `qwen3vl_8b_int8_convrot.safetensors` | `models/text_encoders/` |
| `TTS2.5.json`（默认配音） | IndexTTS 2.5 声音克隆 | IndexTTS 2.5 模型权重 | 按该节点的要求放置 |
| `音色库58-TTS2.5-基础.json` | 58 个内置音色 | 音色库目录 `IndexTTS2_5/timbre_voice` | 按该节点要求放置 |

其他备选工作流（都在 `workflows/` 里，可在「参数设置 → 生图工作流」中切换）：

- `qwen_6_step.json` / `qwen_25_step.json` / `qwen_50_step.json` — 同一套模型，只是采样步数不同，6 步最快
- `krea2.json` — 需要 `krea2_turbo_int8_convrot.safetensors` + `qwen_image_vae.safetensors` + `qwen3vl_4b_fp8_scaled.safetensors`
- `qwen_image_2512.json` — GGUF 量化版（`qwen-image-2512-Q3_K_M.gguf`、`Qwen2.5-VL-7B-Instruct-Q3_K_M.gguf` + Turbo LoRA），需要额外安装 ComfyUI-GGUF 节点

> Qwen-Image 2.1 int8 加 8B 文本编码器，显存占用不低，建议 **16 GB 显存起步**，24 GB 更稳；实际以你自己实测为准。
> 如果模型路径或文件名和上表不一致，不用改工作流文件，在「参数设置 → 工作流节点映射」里把节点参数重新指一下即可。

**验证方法**：在 ComfyUI 里手动 Queue 一次这两套工作流，都能出结果，再回来跑程序。

### 二、大语言模型（二选一）

程序靠 LLM 把文案改写成画面提示词。两条路，选一条：

**方案 A · 云端 API（最省事，推荐新手）**

在「参数设置 → 大语言模型」里选服务商、填 API Key 即可，程序内置这些预设：

| 服务商 | 接口地址 | 默认模型 |
|---|---|---|
| DeepSeek | `https://api.deepseek.com` | `deepseek-chat` |
| 通义千问 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` |
| 智谱清言 | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` |
| 豆包（火山方舟） | `https://ark.cn-beijing.volces.com/api/v3` | `doubao-seed-1-6-250615` |
| OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` |
| 自定义 | 任意 OpenAI 兼容接口 | 自填 |

填完点 **测试连接**，通了就能用。Token 消耗主要在生提示词阶段，一篇 30 镜的文章大概几万 token。

**方案 B · 本地部署 llama.cpp（免费、不联网，需要显卡）**

1. 下载 llama.cpp 的 Windows 版（要的是 **`llama-server.exe`**），解压到任意目录
2. 准备一个 **GGUF 格式**的对话模型，例如 Qwen3 系列或 Bonsai 27B。注意：**云端模型不能直接用**，必须是 GGUF 量化文件（如 `-Q4_K_M.gguf`）
3. 用 OpenAI 兼容模式启动，端口必须是 **8080**：

```bat
llama-server.exe -m "D:\models\Qwen3-27B-Q4_K_M.gguf" ^
  --host 127.0.0.1 --port 8080 ^
  -c 32768 -ngl 999 --jinja
```

参数说明：`-c` 上下文长度（这篇程序要通读全文，建议 32k 以上）、`-ngl` 卸载到显卡的层数（999 = 全部上卡，显存不够就调小）、`--jinja` 让模型用自带的对话模板。

4. 在「参数设置 → 大语言模型」里选 **本地 Qwen3.8 (Bonsai 27B)** 或 **本地模型（llama.cpp）**，接口地址 `http://127.0.0.1:8080/v1`，API Key 留空，模型名填你实际加载的模型名
5. 想一键启停，把启动/停止命令写进 `config.json` 的 `bonsai_start_cmd` / `bonsai_stop_cmd`

**验证方法**：先在浏览器打开 `http://127.0.0.1:8080`（llama.cpp 自带 Web UI），能对话说明服务正常；再回程序点「测试连接」。

### 三、ffmpeg（已内置，不用管）

合成、转场、混音全靠 ffmpeg，但**不用你手动装**：依赖 `imageio-ffmpeg` 自带二进制，装依赖时会自动下载。

## 环境要求

- Windows 10 / 11（程序大量调用 Windows 原生能力，暂不支持 macOS / Linux）
- Python 3.10+（开发环境实测 3.13）
- 按上一节备齐：ComfyUI + 模型、LLM（云端 Key 或本地 llama.cpp）、ffmpeg（内置）

## 安装与运行

### 最省事：双击 `启动网页版.bat`

Windows 下直接双击项目根目录的 **`启动网页版.bat`** 就行。它会自动完成：建虚拟环境 `.venv` → 装依赖 → 启动服务 → 打开浏览器。第一次要等几分钟装依赖，之后秒开。

### 手动：命令行

```bash
git clone https://github.com/zhaike422/storyreel.git
cd storyreel

python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

python run_web.py
```

如果你忘了激活 venv、直接用系统 `python run_web.py`：程序会自己发现目录里的 `.venv` 并切过去启动，不用管。系统 Python 里一个依赖都没有、目录里也没有 `.venv` 时，它会打印明确的提示告诉你怎么装。

默认起在 `http://127.0.0.1:8000` 并自动打开浏览器。端口被占或想换端口：

```bash
python run_web.py --port 8010
python run_web.py --host 0.0.0.0 --port 8010   # 允许局域网其他设备访问
python run_web.py --no-browser                  # 不自动开浏览器
```

配置保存在 `%APPDATA%\纪录片自动生成器\config.json`，程序目录保持干净，重装/升级不丢配置。

## 快速上手（图文教程）

### 第一步 · 打开界面

浏览器访问 `http://127.0.0.1:8000`，顶部三个标签就是全部功能：**内容分镜 / 参数设置 / 运行日志**，右上角是 `开始生成`、`停止`、`成片列表`。

![内容分镜](docs/images/web-01-内容分镜.png)

界面分三块：

- **左栏**：内容来源（粘贴整篇文章 / 导入 CSV）、切分设置、AI 提示词按钮
- **右栏**：分镜头表，每行一镜，`#` / `配音文本` / `画面提示词` 三列，双击单元格可直接改
- **运行日志**：在第三个标签页，每个镜头的出图、配音、合成进度都打在这里，出错先看这里

### 第二步 · 选内容来源

左栏「第一步 · 内容来源」有两个选项：

- **粘贴整篇文章（AI 自动分镜）**：最省事，贴文章即可，推荐
- **导入 CSV（配音 + 提示词）**：每行一镜，第 1 列配音文本、第 2 列画面提示词，编码自动识别 UTF-8 / GBK

### 第三步 · 粘贴文章并切割成分镜

1. 把整篇解说词粘进输入框
2. `切割` 选「按句号」（也可按段落 / 按行 / 按字数）
3. 设好 `最少` / `最多` 字数，点 **切割成分镜**
4. 切完右边表格里就是一行一镜，双击可改

![分镜结果](docs/images/web-03-分镜结果.png)

切点必须落在标点上，某个窗口里没标点软件会拒绝并提示，把字数范围调大或补个标点即可。

### 第四步 · 配置大模型和画面风格

点顶部 `参数设置`：

![参数设置](docs/images/web-02-参数设置.png)

四块从上往下填：

| 区块 | 填什么 |
|---|---|
| **大语言模型** | 服务商（DeepSeek / 本地 Qwen 等）、接口地址、API Key、模型名；填完点 `测试连接` |
| **统一画面风格** | 选模板或自己写风格文本，全片共用，例如「中国传统水墨画风格，宣纸质感……」 |
| **ComfyUI 与输出** | 服务地址（默认 `http://127.0.0.1:8188`）、输出目录 |
| **输出规格** | 宽高、帧率、运镜方式、句末留白 |

改完点右下角 **保存设置**，配置写入本地文件，下次启动自动带出来。

### 第五步 · 生成提示词

回到 `内容分镜`，点 **AI 生成画面提示词**。程序会先通读全文写一段全片基调（可点 `查看基调说明` 看到），再据此把每句解说词改写成 200–400 字的画面描述，同时校验景别节奏、时代考据、字数下限，不合格的自动退回重写。

生成完直接回填到表格「画面提示词」列，逐条可手改。

### 第六步 · 出片

两种走法：

- **AI 提示词 + 开始生成**：一条龙，生成提示词后直接逐镜出图、配音、合成
- **开始生成**：表格里已经有提示词时用这个（缺提示词会直接提示第几镜没填）

进度在 `运行日志` 里实时滚动：

![运行日志](docs/images/web-04-运行日志.png)

生成过程中随时可点 `停止`，已完成的镜头不会重做（配置里 `skip_done` 打开时），下次点开始会接着跑。全部跑完，成片在 `输出目录` 里，点 `成片列表` 可直接查看。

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
启动网页版.bat             一键启动：建 .venv、装依赖、起服务、开浏览器
run_web.py                 命令行入口（--host / --port / --no-browser）
web/
  ├─ server.py             FastAPI 后端：分镜切分、提示词、任务启动/停止、SSE 日志流
  └─ static/               前端页面（index.html / app.js / style.css，零构建）
core/                      核心逻辑（与前端无关，桌面版/网页版共用）
  ├─ pipeline.py           总调度：出图 → 配音 → 合成 → 拼接
  ├─ comfyui.py            ComfyUI HTTP/WebSocket 客户端
  ├─ video.py              ffmpeg 合成、运镜、转场、混音
  ├─ subtitle.py           ASS 字幕生成与烧录
  ├─ llm.py                AI 画面提示词生成与自检
  ├─ text_splitter.py      文章按标点切分
  ├─ workflow_map.py       ComfyUI 工作流参数映射
  └─ config.py             配置读写与预设
ui/                        旧桌面版（PySide6），已停止维护，保留备查
workflows/                 内置 ComfyUI 工作流 JSON
tests/                     诊断脚本与自检工具
```

## 常见问题

**`python run_web.py` 敲下去没反应 / 立刻回到命令提示符**
多半是系统 Python 里没装 fastapi、uvicorn。先用 `启动网页版.bat` 跑一次（它会在项目目录建 `.venv` 装齐依赖），之后再用 `python run_web.py` 就不会有问题——程序会自动切到 `.venv`。想手动确认环境：`.venv\Scripts\python.exe -c "import fastapi, uvicorn; print('ok')"`。

**点了开始没反应 / 一直卡在「正在启动 ComfyUI」**
ComfyUI 没起来。先手动双击 `run_nvidia_gpu.bat`，等它打印出 `To see the GUI go to: http://127.0.0.1:8188` 再回网页点开始。首次加载模型 1–2 分钟属于正常。

**提示词生成报错 401 / 超时**
云端 API Key 没填对或额度用完；本地模型则是 `llama-server.exe` 没起。到「参数设置」点 `测试连接` 定位。

**出图报红 / 报找不到模型**
模型文件名和上表对不上。要么改成表里的名字，要么在「工作流节点映射」里把节点指向你实际的文件。

**换台电脑能用吗**
能，但对方也得装 ComfyUI + 模型 + LLM。网页只是壳，算力还是在本地显卡上。

## 说明

- 画面提示词生成遵循「场景优先、时代考据、五维度写全」的规则，详见 `使用说明.md`
- 依赖第三方 ComfyUI 工作流与模型，本仓库不含模型权重
- ffmpeg 通过 `imageio-ffmpeg` 获取，遵循其原始许可