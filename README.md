# openDEO

**简体中文** · [English](README.en.md)

**把素材拖进来，或者只写下一个想法。**

openDEO 是一款在本机运行的免费开源 AI 视频剪辑工具。你选一个喜欢的方向，AI 帮你写剧本、挑镜头、配旁白和音乐。看预览时，想改哪儿就停在哪儿，直接告诉剪辑师。

[**下载桌面版**](https://github.com/alohaaaaaaaaaaaaaa/openDEO/releases/latest) · [看样片](#短片放映) · [怎么剪](#从五份素材到一支短片) · [AI 服务与隐私](#ai-服务与隐私)

![在《街角的灯》第 10 秒暂停，打开剪辑师，附上播放时间，输入“这儿多留一秒，等面包鼓起来再切。”](assets/readme/review.webp)

> 这儿多留一秒，等面包鼓起来再切。

点一下「附上播放时间」，剪辑师就知道你说的「这儿」是哪一秒。

## 短片放映

在首页点开封面，看看三种不同的剪法。一本书可以变成图表，一盏灯可以串起一家店的清晨，一张纸也能让人看见光的变化。

![openDEO 首页，可以选择素材、写下想法，或点开下方的三支参考片](assets/readme/home.webp)

| 下载 MP4 | 看点 |
| --- | --- |
| [小书房这一周](packages/va/studio/examples/book.mp4?raw=true) | 竖屏 · 15 秒　这周借出了 120 本书，猜猜周日借走了几本？ |
| [街角的灯](packages/va/studio/examples/bakery.mp4?raw=true) | 横屏 · 21 秒　同一扇窗出现了两次，为什么第二次看起来更暖？ |
| [折光之间](packages/va/studio/examples/lamp.mp4?raw=true) | 横屏 · 15 秒　灯罩多一层纸，桌面会暗多少？ |

看完想自己试试，点「我也有想法开始」进入空白的「新建项目」页。拖入自己的素材，或写下想法。

## 从五份素材到一支短片

拿《街角的灯》举个例子。手里有两张照片、三段视频，想剪出这样的感觉。

> 给街角的面包店剪一条 20 秒左右的短片。想让刚起床的人隔着屏幕闻到面包香。旁白少一点，配乐轻一点。

点「创建项目」会先保存素材和想法。还想补一段视频，或者刚才选错了，都可以在「开始分析」之前改好。

![确认剪辑时，街角、落粉、烤箱、出炉和切面五份素材与剪辑要求放在一起](assets/readme/materials.webp)

只有素材，可以让 AI 先看完再推荐剪法。只有想法，AI 也可以按需查找素材、绘制动画，或生成图片和视频。

### 第一镜，先看街角还是先看面粉？

![两种开场放在一起比较，左边是雨后街角亮着灯的窗，右边是面粉落在木台上](assets/readme/openings.webp)

从街角那盏灯开始，观众会好奇，谁起得这么早？从面粉落下开始，观众马上就知道店里在做什么。

在「看看怎么剪」里切换方向，就能比较开场白。想知道后面怎么接，点旁边的「剧本安排」。

![三个剪辑方向中选中了冷巷暖炉，开场白是“清晨的街角，已经有一盏灯先醒了。”](assets/readme/directions.webp)

### 给面包留五秒

《街角的灯》选了「冷巷暖炉」。全片六个镜头，旁白只说两句。中间留了整整五秒，看面包在烤箱里鼓起来，表皮慢慢裂开。

![冷巷暖炉的分镜概览，从清冷的街角到金黄的面包，可以直接制作预览](assets/readme/storyboard.webp)

点「制作预览」，确认后就能先看一版。想自己把握节奏，也可以点「调整镜头」，换画面、改时长，或只改一句旁白。

<details>
<summary>展开看这 21 秒的六个镜头</summary>

![六个镜头依次是街角、落粉、烤箱、出炉、切面，最后回到街角](assets/readme/shots.webp)

</details>

### 最后，回到开头那盏灯

第一次看到这扇窗，只知道有人醒了。再看到它时，仿佛已经闻到了面包香。

确认方向后，随时可以打开右上角的「剪辑师」。看片时可以附上播放时间，制作中也可以先留言，等当前任务完成后再确认修改。

![预览停在第 20 秒，给剪辑师留言“最后就停在这盏灯上，音乐慢慢淡出去。”](assets/readme/feedback.webp)

### 保存成片

预览满意后，点「导出交付包」。选「保存成片」就能拿到 MP4。需要 SRT 字幕或完整工程，展开「工程、字幕与技术信息」。

![成片已保存，可下载 MP4、完整工程 ZIP、字幕、素材署名和质检记录](assets/readme/export.webp)

## 快速开始

1. [下载桌面版](https://github.com/alohaaaaaaaaaaaaaa/openDEO/releases/latest)，选择 Mac（Apple 芯片）或 Windows（64 位）。
2. 完整解压，双击 `openDEO.app` 或 `openDEO.exe`。也可以双击「打开网页版」。
3. 在右上角「设置」里填入自己的 [MiniMax API Key](https://platform.minimax.cn/console/keys) 并保存。也可以点「如何获取」查看步骤。

<p align="center">
  <img src="assets/readme/settings.webp" alt="在设置中填写 MiniMax 官网密钥，也可更改新项目的保存位置" width="580">
</p>

<details>
<summary>试听旁白，或更换策划模型</summary>

在「高级设置 → 旁白声音」里，点播放键试听，点名字选用。也可以保留「自动选择」。

<p align="center">
  <img src="assets/readme/voices.webp" alt="旁白声音选择器，支持搜索、分类和试听" width="540">
</p>

「高级设置 → 模型与连接」可以接入兼容 OpenAI Chat Completions 的策划模型。模型需要支持图片输入、工具调用和 JSON 输出。转写、配音和生成画面仍使用 MiniMax。

</details>

## AI 服务与隐私

**openDEO 免费开源，剪辑和导出都不收费。**

**谁收取 AI 服务费？** 使用自己的 MiniMax 密钥时，编剧、配音和生成画面等费用由 **MiniMax** 按用量收取。你可以在 MiniMax 官网查看账单。若单独更换了策划模型，策划费用由你选择的服务商收取。

<details>
<summary>为什么制作预览前会看到「画面预算」？</summary>

「画面预算」是你给 MiniMax 生成图片和视频设的用量限制。填写预算不会扣款。制作预览前，你可以看估价、调整预算，或让 AI 重新安排镜头。

填 0 可关闭付费图片和视频生成。编剧和配音等服务仍由对应的 AI 服务商按用量计费。

</details>

**哪些内容会发给 AI？** 工作台和视频渲染在本机运行。确认在线分析后，所选服务会按需收到剪辑要求、文件名、文稿节选、画面缩略图和音频。与剪辑师对话时，也会发送对话历史和素材摘要。

**密钥保存在哪里？** macOS 使用系统钥匙串，Windows 使用当前用户的系统加密保护。系统无法安全保存时，可以选「临时使用」。

**文件存在哪儿？** 在「设置 → 项目保存位置」选择已有文件夹或直接编辑路径，点「保存」后对新项目生效。已有项目留在原处，仍可从「我的项目」打开。

<details>
<summary>在 Windows 上使用 D 盘，或查看默认项目位置</summary>

例如，选择已有的 `D:\视频` 文件夹，openDEO 会把新项目放在 `D:\视频\openDEO`。设置和项目索引仍保存在原来的位置。使用外接硬盘时，请在剪辑期间保持连接。

- Mac 桌面版　`~/Library/Application Support/openDEO/projects`
- Windows 桌面版　`%LOCALAPPDATA%\openDEO\projects`
- 从源码启动　项目根目录下的 `out/studio/`

完整工程 ZIP 包含时间线和用到的素材，分享前请核对内容和授权。

</details>

## 开发指南

| 想改进的部分 | 从这里读起 |
| --- | --- |
| 工作台和剪辑交互 | [React 界面](frontend/src/) · [本机服务](packages/va/studio/) |
| 素材理解、剧本和分镜 | [素材分析](packages/va/analysis/) · [剪辑 Agent](packages/va/agent/) |
| 镜头节奏、动效、图像和声音 | [创作技能](packages/va/skills/) · [素材与动画](packages/va/sourcing/) |
| 成片渲染和导出 | [音视频处理](packages/va/media/) · [质量检查](packages/va/qc/) · [交付包](packages/va/delivery.py) |

<details>
<summary>从源码运行 · macOS、Windows 和 Linux</summary>

准备 Python 3.12+、Node.js 22.12+ 或 24 LTS、npm 和 FFmpeg。确保终端能运行 `ffmpeg`、`ffprobe`，制作中文视频还需中文字体。

```sh
git clone https://github.com/alohaaaaaaaaaaaaaa/openDEO.git
cd openDEO
```

**macOS** 可直接双击 [openDEO.command](openDEO.command)，首次运行会联网安装依赖、构建工作台并打开浏览器。

**Windows · PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
npm --prefix frontend ci
npm --prefix frontend run build
.\.venv\Scripts\opendeo.exe studio
```

**Linux 和 macOS · 终端**

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/opendeo studio
```

以后只需运行对应的最后一行。默认地址为 [127.0.0.1:8765](http://127.0.0.1:8765/)，端口被占用可加 `--port 0`，更换项目库可加 `--root "项目库路径"`。按 `Ctrl+C` 退出。

</details>

<details>
<summary>构建前端和桌面版</summary>

修改前端后运行 `npm --prefix frontend run build`。命令行模型配置见 [config.example.env](config.example.env)。

[桌面端](desktop/) 包含 macOS 和 Windows 的构建工具。运行 `python desktop/build.py --help` 查看构建要求。

</details>

## 作者与许可

[Elton Pang](https://github.com/alohaaaaaaaaaaaaaa) · [2657856050@qq.com](mailto:2657856050@qq.com)

openDEO 的源代码和配套文档采用 [MIT 许可证](LICENSE)。你可以使用、修改、分发和商用。分发软件副本或其中的实质性部分时，请保留版权声明和许可声明。

第三方组件遵循各自的许可证，前端依赖的许可声明见 [THIRD_PARTY.txt](packages/va/studio/THIRD_PARTY.txt)。样片、图片和试听音频的使用需遵守相应的授权条款。
