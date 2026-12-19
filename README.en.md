# openDEO

[简体中文](README.md) · **English**

**Drop in your footage or start with an idea.**

openDEO is a free, open-source AI video editor for beginners. Pick a way to tell your story and let AI draft the script, choose shots, and add narration and music. When you watch the preview, pause at any moment and tell the editor what you'd like to change.

[**Download for Windows or Mac**](https://github.com/alohaaaaaaaaaaaaaa/openDEO/releases/latest) · [Quick start](#quick-start) · [Sample films](#sample-films) · [Editing walkthrough](#from-five-files-to-a-short-film) · [AI costs and privacy](#ai-costs-and-privacy)

![In the preview, the editor pauses on a loaf in the oven at 00:10 and attaches the playback time to a note.](assets/readme/review.webp)

> Give it another second here. Let the bread rise before you cut.

Click the clock icon **附上播放时间** (Attach playback time) so the editor knows exactly where “here” is.

The app currently uses Simplified Chinese. This guide pairs the labels you'll see on screen with their English meanings.

## Quick start

1. [Download the desktop app](https://github.com/alohaaaaaaaaaaaaaa/openDEO/releases/latest) for Windows x64 or a Mac with Apple silicon running macOS 13 or later.
2. Extract the entire ZIP file. Double-click `openDEO.exe` or `openDEO.app`. To use the browser interface, double-click **打开网页版** (Open in browser) in the same folder.
3. Open a sample film on the home screen, or drag in your own photos and clips. You can try a local edit without an API key or connect an AI service for help with the story, shots, and sound.

**Try a local edit.** Add photos or videos and click **创建项目** (Create project). Before starting analysis, click the project name in the upper left and choose **更多工具** (More tools) → **本机快剪** (Local quick edit) → **准备分镜** (Prepare shots). Your files start in filename order. Adjust the sequence and timing, click **制作预览** (Make preview), then [save an MP4](#save-your-video).

**Use AI assistance.** Open **设置** (Settings) in the upper right. Choose the service region that matches your MiniMax account before pasting your key.

- **[MiniMax International](https://platform.minimax.io/)** — Open **高级设置** (Advanced settings) → **模型与连接** (Models and connections). Set **MiniMax 服务地区** (Service region) to **国际** (International).
- **[MiniMax China](https://platform.minimax.cn/console/keys)** — Keep the default region, **中国大陆** (Mainland China).

Paste your API key into **MiniMax 密钥** (MiniMax key) and click **保存设置** (Save settings). For help creating a key, click **如何获取** (How to get a key). [Online AI services charge by usage.](#ai-costs-and-privacy)

<p align="center">
  <img src="assets/readme/settings.webp" alt="Settings with the MiniMax API key field, project location, and advanced settings" width="580">
</p>

<details>
<summary>Preview voices or choose a different planning model</summary>

Under **高级设置** (Advanced settings) → **旁白声音** (Narrator voice), press play to hear a sample. Click a name to select a voice or keep **自动选择** (Auto).

<p align="center">
  <img src="assets/readme/voices.webp" alt="Narrator voice picker with search, categories, and audio samples" width="540">
</p>

Under **模型与连接** (Models and connections), you can use a planning model compatible with the OpenAI Chat Completions API. It must support image input, tool calls, and JSON output. Transcription, voiceover, and image and video generation still use MiniMax.

</details>

## Sample films

Click a cover on the home screen to watch a film, or download an MP4 below.

![The openDEO home screen with buttons to add media or describe an idea and three sample films below.](assets/readme/home.webp)

| Download MP4 | Format | What to watch for |
| --- | --- | --- |
| [A Week at the Little Library](packages/va/studio/examples/book.mp4?raw=true) | Portrait · 15 s | Readers borrowed 120 books this week. How many went out on Sunday? Watch the spines turn into a chart. |
| [The Light on the Corner](packages/va/studio/examples/bakery.mp4?raw=true) | Landscape · 21 s | The same window appears twice. Why does it feel warmer the second time? |
| [Light Through Paper](packages/va/studio/examples/lamp.mp4?raw=true) | Landscape · 15 s | How much dimmer does the desk get when you add a layer of paper to the lampshade? |

After watching a sample, click **我也有想法开始** (Start with my own idea) to open a blank project. Add your own media or describe what you have in mind.

## From five files to a short film

*The Light on the Corner* (街角的灯) started with two photos, three clips, and a short brief.

> Make a 20-second film about the bakery on the corner. I want someone who just woke up to smell the bread through the screen. Go easy on the narration and keep the music quiet.

Click **创建项目** (Create project) to save the files and brief locally. You can add or remove clips before clicking **开始分析** (Start analysis).

![The brief and five files showing the street corner, falling flour, the oven, freshly baked loaves, and a sliced loaf.](assets/readme/materials.webp)

If you only have footage, AI can review it and suggest ways to tell the story. If you only have an idea, it can look for footage, create animations, or generate images and video as needed.

### Which shot goes first?

![Two possible openings. A single window lights up a wet street on the left. Flour falls onto a wooden worktop on the right.](assets/readme/openings.webp)

Open on the window and the viewer wonders who's up so early. Open on the flour and they're already inside the bakery.

In **看看怎么剪** (Explore edits), switch between the proposed edits to compare opening lines. Click **剧本安排** (Story outline) to see what comes next.

![Three proposed edits. The selected one opens with the line “On the corner, one light is already awake.”](assets/readme/directions.webp)

### Give the bread five seconds

The chosen edit, *Cold Street, Warm Oven* (冷巷暖炉), has six shots and just two lines of narration. For five full seconds, you can watch the dough rise and the crust split.

![The storyboard moves from the cool blue street to golden bread, with a button to make a preview.](assets/readme/storyboard.webp)

Click **制作预览** (Make preview) and confirm to watch the first cut. For more control, choose **调整镜头** (Edit shots) to swap a visual, change a shot's duration, or rewrite a single line of narration.

<details>
<summary>See all six shots in the 21-second film</summary>

![Six shots in order. The street, falling flour, the oven, fresh loaves, a sliced loaf, and the street again.](assets/readme/shots.webp)

</details>

### Return to the light

The first time you see that window, all you know is that someone is awake. The second time, you can almost smell the bread.

Once you've confirmed a direction, you can open **剪辑师** (Editor) in the upper right. Attach a playback time to a note while watching the preview. If a task is still running, leave a note and confirm the changes when it finishes.

![The preview is paused at 00:20 with the note “End on this light and let the music fade out.”](assets/readme/feedback.webp)

### Save your video

Click **导出交付包** (Export package), then **保存成片** (Save video) to download the MP4. Expand **工程、字幕与技术信息** (Project, subtitles, and technical details) for the full project ZIP, SRT subtitles, media credits, and quality report.

![Export screen showing the finished video and downloads for the project, subtitles, credits, and quality report.](assets/readme/export.webp)

## AI costs and privacy

**Editing, rendering, and exporting are free and run on your computer.**

**Who bills me for AI services?** When you use your MiniMax key, MiniMax charges for services such as scriptwriting, voiceover, and media generation. You can check usage in your MiniMax account. If you choose a different planning provider, that provider bills you for planning.

<details>
<summary>What does the visual budget cover?</summary>

**画面预算** (Visual budget) limits spending on MiniMax image and video generation. Estimates are shown in Chinese yuan (CNY). Setting a budget costs nothing. Before making a preview, you can review the estimate, change your budget, or ask AI to revise the shot plan.

Set the budget to **0** to turn off paid image and video generation. Services such as scriptwriting and voiceover are still billed separately.

</details>

**What gets sent to AI providers?** When you confirm online analysis, your chosen service may receive your instructions, filenames, document excerpts, thumbnails, and audio as needed. Online chat with the editor also sends conversation history and media summaries.

**Where are my API keys stored?** On macOS, openDEO uses Keychain. On Windows, it encrypts your keys using your Windows account. If secure storage is unavailable, choose **临时使用** (Use for this session).

**Where are my projects saved?** Under **设置** (Settings) → **项目保存位置** (Project location), choose an existing folder or type its path, then click **保存** (Save). The change applies to new projects. Existing projects stay in place and remain accessible from **我的项目** (My projects).

<details>
<summary>Default project folders and an example using a Windows D drive</summary>

Choose an existing folder such as `D:\Videos` and openDEO will save new projects in `D:\Videos\openDEO`. Your settings and project index stay in their original location. If you use an external drive, keep it connected while editing.

- Mac desktop app · `~/Library/Application Support/openDEO/projects`
- Windows desktop app · `%LOCALAPPDATA%\openDEO\projects`
- Running from source · `out/studio/` under the repository root

A full project ZIP includes the timeline and the media used in the edit. Check the contents and sharing rights before sending it to anyone.

</details>

## Developer guide

| Area | Start here |
| --- | --- |
| Editing workspace | [React UI](frontend/src/) · [Local server](packages/va/studio/) |
| Media analysis, scripts, and storyboards | [Media analysis](packages/va/analysis/) · [Editing agent](packages/va/agent/) |
| Pacing, motion, images, and sound | [Creative skills](packages/va/skills/) · [Media sourcing and animation](packages/va/sourcing/) |
| Rendering and export | [Media processing](packages/va/media/) · [Quality checks](packages/va/qc/) · [Export packaging](packages/va/delivery.py) |

<details>
<summary>Run from source on macOS, Windows, or Linux</summary>

Install Python 3.12+, Node.js 22.12+ or 24 LTS, npm, and FFmpeg. Make sure `ffmpeg` and `ffprobe` are on your PATH. To render Chinese text, install a font with Chinese characters.

```sh
git clone https://github.com/alohaaaaaaaaaaaaaa/openDEO.git
cd openDEO
```

On **macOS**, you can double-click [openDEO.command](openDEO.command). On the first run, it downloads dependencies, builds the workspace, and opens your browser.

**Windows · PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
npm --prefix frontend ci
npm --prefix frontend run build
.\.venv\Scripts\opendeo.exe studio
```

**Linux and macOS · Terminal**

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/opendeo studio
```

For subsequent launches, run the last line for your platform. The default address is [127.0.0.1:8765](http://127.0.0.1:8765/). Add `--port 0` to choose an available port or `--root "/path/to/library"` to use a different project library.

</details>

<details>
<summary>Build the frontend and desktop apps</summary>

After changing the frontend, run `npm --prefix frontend run build`. See [config.example.env](config.example.env) for command-line model settings.

The [desktop directory](desktop/) contains the macOS and Windows build tools. Run `python desktop/build.py --help` to check the build requirements.

</details>

## Author and license

[Elton Pang](https://github.com/alohaaaaaaaaaaaaaa) · [pangguofeng2013@gmail.com](mailto:pangguofeng2013@gmail.com)

The openDEO source code and accompanying documentation are available under the [MIT License](LICENSE). You may use, modify, distribute, and sell copies. Include the copyright and license notices in all copies or substantial portions of the software.

Third-party components have their own licenses. See [THIRD_PARTY.txt](packages/va/studio/THIRD_PARTY.txt) for frontend dependency notices. Sample films, images, and voice previews are subject to their respective usage terms.
