#!/bin/zsh
# Start the copy beside this file, even if another va package is installed.
set -eu
cd -- "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
export PYTHONPATH="$PWD/packages"
export PYTHONUTF8=1
function opendeo_start_error {
  print -u2 -- "$1"
  if [[ -t 0 ]]; then read -r '?按回车关闭窗口。' || true; fi
  exit 1
}
if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
  opendeo_start_error "请安装 FFmpeg 并确认终端可用 ffmpeg 与 ffprobe。使用 Homebrew 时可运行 brew install ffmpeg"
fi
if [[ ! -f packages/va/studio/index.html || ! -f packages/va/studio/assets/studio.js ]]; then
  command -v npm >/dev/null || opendeo_start_error "首次启动需要 Node.js 和 npm。请先安装 Node.js 22.12 或更高版本。"
  print -- "正在安装依赖并构建工作台，首次启动需要联网。"
  (cd frontend && npm ci && npm run build) || opendeo_start_error "工作台构建失败，请检查网络和 Node.js 版本。"
fi
interpreter=""
for candidate in .venv/bin/python python3.12 python3.13 python3.14 python3; do
  if "$candidate" -c 'import sys; assert sys.version_info >= (3,12); import PIL, pypdf, pydantic, numpy, va.cli' >/dev/null 2>&1; then
    interpreter="$candidate"
    break
  fi
done
if [[ -z "$interpreter" ]]; then
  for candidate in python3.12 python3.13 python3.14 python3; do
    if "$candidate" -c 'import sys; assert sys.version_info >= (3,12)' >/dev/null 2>&1; then
      print -- "首次启动会在本目录创建 Python 环境并联网安装依赖。"
      "$candidate" -m venv .venv || opendeo_start_error "无法创建 Python 环境，请把文件夹放在可写的位置。"
      interpreter=.venv/bin/python
      "$interpreter" -m pip install --disable-pip-version-check -e . || opendeo_start_error "安装失败。请检查网络后重新打开。"
      break
    fi
  done
fi
[[ -n "$interpreter" ]] || opendeo_start_error "需要 Python 3.12 或更新版本。可安装 python.org 的 macOS 版本或运行 brew install python@3.12"
"$interpreter" -m va.cli studio --port 0 "$@" || opendeo_start_error "工作台启动失败。请检查上面的提示。"
