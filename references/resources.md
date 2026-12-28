# 素材与依赖清单

## 内含素材

| 路径 | 内容 | 使用说明 |
| --- | --- | --- |
| [alex.png](../assets/portrait/alex.png) | 1190 × 1322 彩色漫画头像 | 仅用于经授权的 Alex 本人漫画模式 |
| [nameplate.png](../assets/portrait/nameplate.png) | 692 × 116 透明署名条 | 漫画模式下可选，真人模式不添加 |
| [stickers](../assets/stickers) | 21 个 SVG 图标 | 可按场景选择电池、书本、日历、聊天、齿轮等图标 |

全部 23 个文件的校验值见 [SHA-256 清单](../assets/sha256.json)。校验值用于确认文件完整性。仓库公开提供这两张 PNG，不代表 Alex 为任何作品、产品或服务背书。请按[人像模式](portrait-modes.md)核实本次形象、原声与发布范围的授权，授权凭据留在私有工程中。

默认漫画头像为静态插画。动态口型需要另备与本条原声同步的授权素材。音乐、音效、字体、视频和配套模型均需另备，请按实际用途核对相应许可。

## 外部依赖与来源

版本为本修订的约束、示例或本机记录，并非全平台锁版本。软件、模型、授权和浏览器均不随包。用接收端可用的同架构构建，按其上游条款使用。只在明确许可后联网。

| 场景 | 版本与来源 | 核对要点 |
|---|---|---|
| 宿主 | [Codex Skills](https://developers.openai.com/codex/skills/) | 需本地读写与执行权限。音画理解入口须能实际听到并看到媒体。若无此能力不自动放行 |
| 媒体处理 | [Python](https://www.python.org/downloads/) 3.11+，推荐 3.12；[FFmpeg 与 ffprobe](https://www.ffmpeg.org/download.html)，本机实测 9.0.2 | 完整构建，按脚本检查编码器和滤镜。扫描要支持 -fps_mode |
| 媒体 Python 库 | [Pillow](https://pypi.org/project/Pillow/) >=11,<14；[NumPy](https://pypi.org/project/numpy/) >=1.26,<3 | 见 requirements.txt。另备项目中文字体。普通 venv、pip 足够，setup_runtime.py 路线额外需要 [uv](https://docs.astral.sh/uv/) |
| 有人像自动检测需求 | [opencv-python-headless](https://pypi.org/project/opencv-python-headless/) >=4.8,<6；[OpenCV Zoo YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) | 只用 `face_detection_yunet_2023mar.onnx`，SHA-256 为 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`。本地保留上游 LICENSE。不要混装多个提供 cv2 的包 |
| 噪声处理 | [DeepFilterNet](https://github.com/Rikorose/DeepFilterNet/releases/tag/v0.5.6) 独立 CLI，本机为 0.5.6 | 仅推理处理可选，检查和全片复听必做。Windows 需匹配的 deep-filter.exe，未验证每种架构都有可用二进制 |
| 缺少可靠 SRT 或需强制对齐 | [WhisperX 3.8.6](https://pypi.org/project/whisperx/3.8.6/)；[上游用法](https://github.com/m-bain/whisperX)；[PyTorch](https://pytorch.org/get-started/locally/) | 独立 Python 3.12。依赖由 pip 按指定版本元数据解析，包括 torch、torchaudio、torchvision、条件依赖 torchcodec、pyannote.audio、faster-whisper、CTranslate2、Transformers、NLTK 等。CPU 与 CUDA 平台分别验证 |
| ASR 和对齐权重 | 已有环境例子为 [faster-whisper large-v3-turbo](https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo) 与 [中文 wav2vec2](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-chinese-zh-cn) | 示例非强制默认。模型、VAD、分词数据与库分开。逐项核实仓库、修订、许可和离线缓存，使用实际语言对应的模型 |
| 预览与合成 | [Node.js](https://nodejs.org/en/download) 22.19+，推荐 24；npm、npx；[GSAP 3](https://gsap.com/docs/v3/Installation/)；[Chrome](https://www.google.com/chrome/) 或相容浏览器 | GSAP 库与说明技能是两项。浏览器依赖由项目按本机配置，不能依赖远程脚本热链 |
| 选择一个主框架 | [HyperFrames](https://github.com/heygen-com/hyperframes) 本机缓存示例 0.9.104；另选 [Remotion 4](https://www.remotion.dev/docs/brownfield) 配套 @remotion/cli、React、React DOM | 完整安装与渲染按上游适配，保存工程锁文件，核实商用条款。未验证示例版本在所有镜像可取 |
| 其他可选外部集成 | 仅接收者主动要求和提供配置时使用 | 不提供下载服务账号、飞书凭据、批量调度器、发布或付费服务。单视频制作无需这些集成 |

## 分镜前的说明技能

以下是 `scripts/bootstrap_skills.py` 原有固定来源，版本是脚本所记的 Git 提交号。本机仅检查已存在的入口，未下载或复验远端快照。这些说明技能和运行库均须另行配置。使用 [Codex skill-installer](https://github.com/openai/skills/tree/main/skills/.system/skill-installer) 或现有插件时，先核对清单和发布者。

| 需预读的入口 | 上游仓库 | 固定引用 |
|---|---|---|
| gsap-core、gsap-timeline | [greensock/gsap-skills](https://github.com/greensock/gsap-skills) | `aed9cfd3277740755f6bfc1155c7aa645403b760` |
| hyperframes | [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes) | `1ec03c4e190fb7262c8ad65884dfd576a81f1ebd` |
| remotion-best-practices | [remotion-dev/skills](https://github.com/remotion-dev/skills) | `7e541aa4d7361dfaca0780a565a47307eb7bdfbb` |

其他辅助说明按需读取。没有已确认来源时先报告，不自动更换仓库，不下载未核实的第三方脚本。
