# two-alex-video

用 Codex 把一条已有的口播视频剪成带字幕和动效的短片，保留讲述者的原声。适合课程讲解、访谈切片和带录屏的教程。你可以先看六套可播放的动效方案，选定一套做 **8–12 秒样片**，看过样片再决定是否做完整视频。

[安装指南](references/installation.md) · [素材与依赖](references/resources.md) · [制作流程](references/speech-graphics.md) · [验收清单](references/content-quality.md)

## 一句话安装

把下面这句话发给能读写本地文件、执行命令的 Codex。

```text
请用 $skill-installer 从 https://github.com/lin714115303/two-alex-video 安装仓库根目录的 Skill，参数为 --repo lin714115303/two-alex-video --path . --name two-alex-video。若已安装请勿覆盖。安装后只检查环境，先不要下载模型或安装额外依赖。
```

也可以[下载 ZIP](https://github.com/lin714115303/two-alex-video/archive/refs/heads/main.zip)，解压后将含有 `SKILL.md` 的整个文件夹改名为 `two-alex-video`，按[对应系统的说明](references/installation.md)放到技能目录。安装后开启新会话，输入 `$two-alex-video` 查看。

## 第一次做视频

附上一段你有权使用的原声视频。有校准过的 SRT 可以一起附上。下面三句话可以分三次发给 Codex。

| 阶段 | 可以这样说 | 预期结果 |
| --- | --- | --- |
| 选风格 | 使用 `$two-alex-video` 处理附件，做竖版。完整保留原声、顺序和停顿，先给我六套动态预览。 | 带时间码的分镜、剪辑建议和六套可暂停、重播的 HTML 预览 |
| 看样片 | 选第二套。用讲到关键步骤的那段做 10 秒样片，保留屏幕操作，字幕别挡按钮。 | 可播放的 MP4 和可编辑工程 |
| 做全片 | 样片通过，按这个风格做全片。检查人声、字幕和画面同步，告诉我哪些地方还需要复核。 | 完整 MP4 和实际验收状态 |

只想做字幕也可以直接说「使用 `$two-alex-video` 校对这条视频的 SRT，不剪片」。已有工程可按[执行与恢复说明](references/speech-execution.md)续做。原片和历史版本保留，工程与成片分开存放。

## 开始前需要什么

- **听看原片**　完整制作需要能理解原片音频和画面的工具。只有文字转写时，可以先整理字幕。无法听看时会标明待审核的部分。
- **处理媒体**　需要 Python 3.11+、FFmpeg、ffprobe、项目字体和 [Python 依赖](requirements.txt)。没有可靠字幕时再配置 WhisperX 和对应语言模型。
- **制作动效**　Codex 按内容编写分镜和动画工程。常用 GSAP 与 HyperFrames，已有 Remotion 工程也可以沿用。浏览器、模型和渲染框架按需安装。
- **使用素材**　默认使用原片中的真人。包内附 21 个 SVG 图标、Alex 漫画头像和署名条。使用 Alex 形象前请核实本次用途的授权，详见[人像模式](references/portrait-modes.md)。普通视频无需 Alex 出镜。

这是单条视频的制作工具。无需登录飞书，不含批量调度技能、个人工程或账号凭据。安装 Skill 不会自动下载模型、上传视频或发布作品。工程配置可以运行本地命令，请只运行自己信任的配置。

## 本地验证

配置好媒体环境后，从仓库根目录运行以下命令。中文字体可通过环境变量 `ALEX_TEST_FONT` 指定。

```sh
python -X utf8 -m unittest discover -s tests -v
python scripts/check_environment.py --mode media --font "你的中文字体文件路径" --portrait
```

测试使用合成素材。真实视频的字幕准确性、听感和画面遮挡仍需逐条检查。
