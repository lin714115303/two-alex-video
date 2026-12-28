# two-alex-video 安装与使用指南

先读[素材与第三方来源清单](resources.md)。本指南里的安装命令由接收者按需选择，均非解压时自动执行的脚本。

**先确定目标。** 如果只想确认 Skill 是否生效，完成第一节就能询问用法。基础媒体处理再做第二、三节。没有准确字幕才装 WhisperX。制作六套动态预览或视频时再配置分镜技能和选定的渲染框架。无需飞书账号、下载器或台账。Skill 依赖 Codex 根据口播编写本期分镜和工程适配器，不提供对任意 MP4 一条命令全自动成片的程序。

## 1　放好 Skill

需要能使用本地文件和终端的 Codex。可直接使用[一句话安装](../README.md#一句话安装)。手动安装时，从 [GitHub 仓库](https://github.com/lin714115303/two-alex-video) 下载 ZIP 后解压，将含有 `SKILL.md` 的 `two-alex-video-main` 改名为 `two-alex-video`。若下载的是附带 SHA-256 的独立安装包，请先校验。以下按 [Codex 官方 Skill 目录](https://developers.openai.com/codex/skills/) 的用户级安装说明操作。

| 系统 | 安装后应存在的文件 | 图形界面操作 |
|---|---|---|
| macOS | `~/.agents/skills/two-alex-video/SKILL.md` | Finder 按 ⌘⇧G，输入 `~`，用 ⌘⇧. 显示隐藏项，缺少时新建 .agents 和 skills |
| Windows 原生 | `%USERPROFILE%\.agents\skills\two-alex-video\SKILL.md` | 资源管理器地址栏输入 `%USERPROFILE%`，建立 .agents 和 skills 子目录 |
| WSL | Linux 用户的 `~/.agents/skills/two-alex-video/SKILL.md` | 在 WSL 内解压、核对目录，并从该 Linux 环境运行 Codex |

复制整个 `two-alex-video` 文件夹。不要多套一层同名文件夹。旧宿主如果只读取 `$CODEX_HOME/skills` 或默认 `~/.codex/skills`，以当前宿主实际技能清单为准，只装一份。已有同名版本时先移到所有发现目录外备份并校验，勿合并覆盖。重开 Codex 新会话，在技能列表或 `$` 菜单查找。回滚时把新版本移出发现目录，再恢复原目录，旧工程不动。

[Codex 原生 Windows](https://developers.openai.com/codex/windows/) 可直接使用 PowerShell。**无需为此另装 WSL**。用 WSL 时，Windows 的 C 盘目录通常对应 `/mnt/c/...`，不要把 `C:\...`、Windows 的 python.exe、node.exe 或已建虚拟环境传给 Linux。建议把工程放在 Linux 用户目录。见 [Microsoft 文件系统说明](https://learn.microsoft.com/en-us/windows/wsl/filesystems)。

## 2　安装基础运行环境

推荐 64 位 Python 3.12。媒体脚本要求 3.11+。以下均在**本机终端**执行，若采用其他 Skill 目录，请改第一行。媒体、转写、网页工程分别存放，避免互相污染。已有可用环境可跳过创建和安装，直接调整解释器变量。若打开了新终端，需重新设置变量。不要把个人环境、字体、凭据、原片或生成物放在 Skill 目录内。

### Mac

- 从 [Python 官网](https://www.python.org/downloads/macos/) 安装适合本机的 Python 3.12。已有 Homebrew 时也可选 `brew install python@3.12 ffmpeg`。无 Homebrew 时按 [FFmpeg 下载页](https://www.ffmpeg.org/download.html) 配置含 ffmpeg 和 ffprobe 的完整版本，两项都要在 PATH 中。
- 下面是 zsh 命令。已有同名环境但来源不明，请改用新的空目录。`FONT` 示例按自己有权使用的真实中文字体修改。可将对应文件拖入终端取得路径。

```sh
cd "$HOME/.agents/skills/two-alex-video" || exit
V="$HOME/.venvs/alex-media"
python3.12 -m venv "$V"
PY="$V/bin/python"
"$PY" -m pip install -r requirements.txt
FONT="$HOME/Library/Fonts/你的中文字体.ttf"
"$PY" -V
command -v ffmpeg ffprobe
"$PY" scripts/check_environment.py --mode media --font "$FONT" --portrait
```

### Windows 原生

- 从 [Python 官网](https://www.python.org/downloads/windows/) 安装 64 位 Python 3.12 和 Python 启动器，运行 `py -3.12 -V`。如果没有 py，可用已确认版本的 python.exe 完整路径。按 [FFmpeg 官网所列 Windows 构建](https://www.ffmpeg.org/download.html) 选择 Gyan 或 BtbN，解压后把包含两个 exe 的 bin 目录加入当前用户 Path，重开 PowerShell 和 Codex。
- 以下使用 PowerShell。逐行执行，出错先停。使用调用运算符 `&` 和路径变量，不依赖激活脚本，无需放宽执行策略。字体示例仅在文件存在且本次使用获许可时使用。

```powershell
Set-Location -LiteralPath "$HOME\.agents\skills\two-alex-video" -ErrorAction Stop
$V = "$HOME\.venvs\alex-media"
py -3.12 -m venv "$V"
$py = "$V\Scripts\python.exe"
& $py -m pip install -r requirements.txt
$font = "$env:WINDIR\Fonts\msyh.ttc"
Get-Command ffmpeg.exe,ffprobe.exe
& $py scripts/check_environment.py --mode media --font "$font" --portrait
```

### WSL 可选路径

在独立的 Ubuntu 24.04 环境中可用 `sudo apt update` 和 `sudo apt install python3 python3-venv ffmpeg`，核对 `python3 -V` 后沿用 Mac 命令，把 python3.12 换成当前 Linux python3，字体换成实际 Linux 文件。Node 和浏览器也需装在 Linux 侧，Linux 自带仓库的 Node 可能偏旧。命令行预检不证明 WSLg、字体或无头 Chromium 能渲染。Windows 侧最终可见性另查。

## 3　验证基础环境

环境检查只读，指定 `--report` 或 `--smoke-out` 才写新文件。`checks_passed` 只说明**本次选项**通过。`needs_setup` 或非零退出码表示查看各项 detail 和 fix。不要把本机报告原样公开，报告可能含本地路径和媒体元数据。

```sh
# Mac 或 WSL，从第二节的 Skill 目录继续
"$PY" scripts/check_environment.py --mode media --font "$FONT" --portrait --smoke-out "$HOME/Alex 自检 01" --report "$HOME/alex-env-01.json"
"$PY" scripts/run_speech_pipeline.py --help
```

```powershell
# Windows 原生
& $py scripts/check_environment.py --mode media --font "$font" --portrait --smoke-out "$HOME\Alex 自检 01" --report "$HOME\alex-env-01.json"
& $py scripts/run_speech_pipeline.py --help
```

这一步产生合成图、中文叠字和测试音。检查报告中 smoke.status 为 passed、复跑命中缓存。打开测试成片，检查 2 秒、50 帧、单音轨、汉字无方框。重试换新目录与报告名。此项不验证人声、外部工具、漫画使用授权、浏览器渲染或平台发布。

## 首次使用自动检查与安装

**先检查，后按需安装。** 未获接收者明确同意不得下载软件、模型、浏览器或其他技能。先说明缺项、来源、用途、网络和磁盘影响。没有许可就保留待处理状态。已有依赖优先复用，保留工程锁文件，不对旧环境盲目升级。以下命令中的 `python` 代表上一步的 `"$PY"` 或 PowerShell 中的 `& $py`。所有安装都应由接收者在自己设备上执行或明确授权。

### 4　按任务补充

**无准确字幕时使用 WhisperX。** 与媒体环境分开。示例固定 [WhisperX 3.8.6](https://pypi.org/project/whisperx/3.8.6/)，要求 Python >=3.10 且 <3.14，建议 3.12。需要网络和较大模型缓存，先核对[模型与软件清单](resources.md)。默认单人中文，不启用说话人分离。先用有权使用的短语音试跑，首次会访问模型源，不能在仅检查环境时直接运行转写。

```sh
A="$HOME/.venvs/alex-asr"
python3.12 -m venv "$A"
"$A/bin/python" -m pip install "whisperx==3.8.6"
"$PY" scripts/check_environment.py --mode subtitles --asr-python "$A/bin/python"
"$A/bin/whisperx" --help
```

```powershell
$A = "$HOME\.venvs\alex-asr"
py -3.12 -m venv "$A"
& "$A\Scripts\python.exe" -m pip install "whisperx==3.8.6"
& $py scripts/check_environment.py --mode subtitles --asr-python "$A\Scripts\python.exe"
& "$A\Scripts\whisperx.exe" --help
```

批准模型下载后可给上述 whisperx 命令换上 `"原片路径" --language zh --device cpu --compute_type int8 --output_dir "新工程转写目录" --output_format all`。按实际版本核对选项、对齐模型、SRT 和 JSON 词时序。机器无合适 GPU 时先用 CPU。对齐失败不能编造时间点。已准确的同源 SRT 可以复用，但创作前须先实际听看原片。

**自动裁切。** 在媒体环境执行 `python -m pip install -r requirements-visual.txt`。接收者允许联网后执行 `python scripts/visual_recut.py setup` 下载 YuNet 和许可文件。已有可信模型可用 `--model "本地模型路径"`。执行 `python scripts/check_environment.py --mode media --font "真实字体路径" --visual`。扫描验证不确认身份，复核裁切和非人物片段后才可渲染。手工检查流程仍可用。

**降噪。** 原声与成片必须检查和实际听审。FFmpeg 与 NumPy 可做噪声候选检查。需要处理时从 [DeepFilterNet Releases](https://github.com/Rikorose/DeepFilterNet/releases) 选择匹配系统及架构的 CLI，放进 PATH 或以 `--binary` 指向具体文件。先 `python scripts/check_environment.py --mode media --font "真实字体路径" --denoise`，另测实际 WAV 和输出。无兼容版本则选本机经验证的替代处理并复听，未解决的噪声如实标明。不能拿文件哈希、波形或播放命令当听审。

**制作分镜前所需的四个说明入口。** 运行 `python scripts/bootstrap_skills.py`。仅检查，不带 `--install`。查找 gsap-core、gsap-timeline、hyperframes、remotion-best-practices。插件入口可重复传 `--skill-file "实际SKILL.md路径"`，其他目录用 `--skill-root`。检查缺项后可由接收者通过 Codex 的 skill-installer 从[清单](resources.md)中的上游仓库补齐。若本机有脚本对应的官方安装器，下列命令按内置提交号联网安装缺少项。安装完重新开会话和检查。无安装器或仓库快照失效时，手动核实仓库和名称，新建缺少的技能目录，不能强行覆盖。

```sh
"$PY" scripts/bootstrap_skills.py --install --skills-dir "$HOME/.agents/skills"
```

```powershell
& $py scripts/bootstrap_skills.py --install --skills-dir "$HOME\.agents\skills"
```

**动态预览与渲染。** 从 [Node.js](https://nodejs.org/en/download) 安装 Node 24 LTS 和附带的 npm、npx，核对 `node -v`。本版完整环境检查按 Node >=22.19 作为统一基线。安装本系统的 Chrome 或 Chromium。Windows 终端执行 npm 时建议用 npm.cmd。下面只在**新的独立视频工程目录**中执行，不在 Skill 目录执行。若已有工程，应按锁文件处理。

```sh
npm init -y
npm install --save-exact gsap@3 hyperframes@0.9.104
```

使用纯英文工程目录名可避免 npm init 自动生成无效包名。若仓库无法取得示例版本，先核实官方版本，再建新工程验证。按项目真实路径引用 GSAP 本地包，浏览器不会自动解析裸模块名。若选择 Remotion，保留 GSAP，将第二条命令换成 `npm install --save-exact gsap@3 react@19 react-dom@19 remotion@4 @remotion/cli@4`，确保 Remotion 各包同一精确版本。仅安装实际选用的运行库。浏览器文件存在、安装了说明技能或 npm 库均不证明视频可渲染。按所选框架官方指引配置浏览器，可能需要另下载系统库或浏览器，事前确认。

回到 Skill 目录，运行 `python scripts/check_environment.py --font "真实字体路径" --framework hyperframes --project "新工程绝对路径"`。Remotion 改传 `--framework remotion`。需要时加 `--browser "浏览器可执行文件"`。项目检查面向常规 npm node_modules 布局。务必实际打开预览、检查字体和播放暂停重播，用该框架渲染一段带图形与测试音的短片并完整解码。

**可选 uv 路线。** 常规 venv + pip 足够。若已装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，可用 `python scripts/setup_runtime.py` 代替基础环境安装，需要自动裁切才加 `--visual`。该命令会创建隔离环境并安装软件包，默认在用户缓存目录下。后续必须改用打印出的解释器，Windows 为 Scripts/python.exe，Mac 和 Linux 为 bin/python。不要重复安装两套。

## 5　如何用自然语言调用

在同一个 Codex 新会话附上视频或提供本机可访问的路径。也可以显式写技能名称。

- “使用 $two-alex-video，只检查环境和缺项，不联网、不安装、不剪片。告诉我实际用的是哪个 Python。”
- “给附件生成中文带时间码的 SRT，保存到视频旁边。不要剪辑。”
- “用真人模式做这条原声口播，竖版，先给我六套可以播放的动态 HTML 预览。我选好之前不出片。”
- “我选择第 3 套，先做 10 秒 Demo，保留原声和右上角人像。等我确认后再做全片。”
- “用本人漫画模式，先核对我提供的授权范围和本条原片，使用包内 Alex 漫画和署名，先看预览。” 缺少授权时不得执行漫画模式。
- “沿用确认的方案做完整版，逐句核对字幕、全片复听，引用素材静音，交付前检查文件管理器可见性。”

默认先真实听看、再用 SRT 校时，完成内容重点、分镜和六套预览，选择后做 Demo，确认后制作全片。已明确授权阶段按原规则处理。听看原片与审核成片分开记录，无法访问音画时停在待审。不要运行来源不明的项目配置，执行器会运行配置中的命令。

## 6　常见问题

| 现象 | 处理方式 |
|---|---|
| 找不到 Skill 或出现两份 | 核对当前用户、宿主、目录层级和文件名。移出重复副本后重开会话。Windows 与 WSL 分开查。 |
| pip 装好仍提示缺库、DLL 或架构错误 | 用实际解释器执行 `-m pip check`，在同一终端重跑检查。勿混用系统 Python 与 venv、Arm 与 x64。检查包是否提供本架构的 wheel，Windows 缺运行库时核对微软官方 VC++ 运行库。 |
| FFmpeg 无法运行或缺编码器 | 用 `command -v ffmpeg` 或 `Get-Command ffmpeg.exe -All` 查优先级。确保 ffprobe 可用，完整合成需要 libx264、aac、qtrle 等。 |
| Node 太旧、npx 找不到、脚本禁止执行 | 用 `Get-Command node.exe -All` 或 `type -a node` 查重，修正 PATH，重开 Codex。PowerShell 用 npm.cmd，执行器优先使用 node.exe 加真实 JS 入口。 |
| 字体加载失败、方框或字幕挤在一起 | 选择含中文且有授权的字体文件，不要只输入字体名称。核对真实字号和最大字宽，浏览器再验。字体不随包提供。 |
| Windows 路径错、占用、文件过长 | 用短的本地工作目录。JSON 用 UTF-8，Windows 路径可写 `D:/AlexWork/原片.mp4`。关闭占用成片的程序。避免 OneDrive 占位文件、软链接、保留名和尾点。不要覆盖旧工程。 |
| 缺少模型、NLTK punkt_tab 或网络受限 | 先核查本地模型、缓存和许可。经同意后在独立 ASR 环境运行 `python -m nltk.downloader punkt_tab` 或按官方说明准备离线模型。不要把凭据写入配置、命令或压缩包。 |
| 仍显示待审核或待交付 | 单独核实宿主能否实际理解音频、画面。完整复听、逐句检查、动态和平台遮挡模拟后，逐个在 Finder 或资源管理器普通列表确认最终文件。环境通过、脚本运行成功均不能替代这些检查。 |

排错先保留不含凭据的错误摘要。需要完整 Python 堆栈时设置 ALEX_DEBUG=1。自动测试可在媒体环境设置 ALEX_TEST_FONT 为中文字体路径并执行 `python -X utf8 -m unittest discover -s tests -v`。留意 skipped 项。测试使用临时合成样本，不能代替真实用户片验收。
