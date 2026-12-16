# openDEO

openDEO 是一款在本机运行的 AI 视频剪辑工具。可以导入素材、写下想法，或把两者结合起来。选好方向后，可调整分镜、预览成片和导出视频。

## 从源码启动

准备 Python 3.12 或更高版本、Node.js 22.12+ 或 24 LTS、npm 和 FFmpeg。请确保终端能找到 `ffmpeg` 和 `ffprobe`。处理中文视频时需要安装中文字体。

在项目根目录创建并激活 Python 虚拟环境。

```sh
python3.12 -m venv .venv
source .venv/bin/activate
```

使用 Windows PowerShell 时，改用以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

然后构建界面、安装应用并启动工作台。

```sh
cd frontend
npm ci
npm run build
cd ..
python -m pip install -e .
opendeo studio
```

工作台会在浏览器中打开 [127.0.0.1:8765](http://127.0.0.1:8765/)。macOS 用户也可以运行根目录的 `openDEO.command`，首次启动时会自动安装缺少的依赖、构建界面并选用可用端口。

在「设置」中填写 MiniMax 密钥即可启用在线服务。分析素材和生成内容时，相关文字、画面或音频会发送给服务商，可能产生费用。命令行配置可参考 [config.example.env](config.example.env)。

源码版默认将项目保存在 `out/studio/`。用 `opendeo studio --root "项目库路径"` 指定其他位置。请将密钥、个人素材和项目库保存在版本控制之外。

## 构建

修改前端后，在 `frontend/` 运行 `npm run build` 更新工作台。安装了 Make 的环境也可以从根目录运行 `make frontend` 和 `make studio`。

桌面端源码和构建工具在 [desktop/](desktop/)。运行 `python desktop/build.py --help` 查看 macOS 和 Windows 的构建依赖。前端第三方许可见 [THIRD_PARTY.txt](packages/va/studio/THIRD_PARTY.txt)。
