"""Assemble openDEO on Apple Silicon after building the web UI.

Prepare INPUTS/runtime by copying desktop/python there and running download.py,
assemble.py and verify.py from that directory. Put FFmpeg, ffprobe and their
licenses in INPUTS/tools/{mac,win} as listed in desktop/media/*/SOURCE.txt.
For Windows, install .NET SDK 8 and unpack Microsoft.NETFramework.ReferenceAssemblies.net48
1.0.3 and Microsoft.Web.WebView2 1.0.3537.50 to INPUTS/native/{net48,webview2}.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import tempfile
import tomllib
from xml.etree import ElementTree

from PIL import Image, ImageDraw

NATIVE = Path(__file__).resolve().parent
ROOT = NATIVE.parent
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
PLATFORMS = {"mac": "macOS-arm64", "win": "Windows-x64"}
NOTICES = {
    "mac": ("FFmpeg-LICENSE.md", "x264-COPYING.txt", "LAME-LICENSE.txt", "LAME-COPYING.txt"),
    "win": ("README-Gyan.txt",),
}


def file(base, name):
    """Only accept regular files under an absolute, resolved root."""
    path = base / name
    if not path.is_relative_to(base) or path.resolve() != path or not path.is_file():
        raise ValueError(f"文件缺失或路径无效 {path}")
    return path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_runtime(res, inputs, platform):
    """Use only files verified by desktop/python/verify.py."""
    runtime = inputs / "runtime"
    source = runtime / platform
    pins = json.loads(file(NATIVE, "python/sources.lock.json").read_bytes())
    sources = json.loads(file(source, "licenses/sources.json").read_bytes())
    if sources != {k: v for k, v in pins.items() if platform in v["dest"]}:
        raise ValueError("Python 版本或依赖与构建清单不符。")
    inventory = file(runtime, f"{platform}.manifest.sha256").read_text("utf-8")
    for row in inventory.splitlines():
        expected, name = row.split("  ", 1)
        src = file(runtime, name)
        rel = src.relative_to(source)
        if (src.name.startswith(".env") or src.name == ".DS_Store" or "__pycache__" in rel.parts
                or src.suffix in {".pyc", ".log"} or digest(src) != expected):
            raise ValueError(f"运行时文件校验失败 {name}")
        dest = res / "runtime" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dest)
    mac = platform == "mac"
    python = file(res, "runtime/bin/python3" if mac else "runtime/python.exe")
    if mac and not os.access(python, os.X_OK):
        raise ValueError("Python 缺少执行权限。")
    file(res, "runtime/licenses/sources.json")
    file(res, "runtime/lib/python3.12/LICENSE.txt" if mac else "runtime/LICENSE.txt")


def copy_tools(res, inputs, platform):
    media = NATIVE / "media" / platform
    source = inputs / "tools" / platform
    dest = res / "tools"
    dest.mkdir()
    for name in ("SOURCE.txt", "SHA256SUMS"):
        shutil.copyfile(file(media, name), dest / name)
    rows = (dest / "SHA256SUMS").read_text("ascii").splitlines()
    checksums = {name: checksum for checksum, name in (row.split() for row in rows)}
    for tool in ("ffmpeg", "ffprobe"):
        name = tool + (".exe" if platform == "win" else "")
        src = file(source, name)
        if digest(src) != checksums.get(name) or (platform == "mac" and not os.access(src, os.X_OK)):
            raise ValueError(f"媒体工具校验失败，请复核文件及执行权限 {name}")
        shutil.copy(src, dest)
    for name in ("LICENSE.txt", *NOTICES[platform]):
        shutil.copyfile(file(source, name), dest / name)


def copy_studio(res):
    """Copy only importable modules, editorial skills and current browser assets."""
    package = ROOT / "packages/va"
    studio = package / "studio"
    if not (studio / "index.html").is_file():
        raise ValueError("请先构建前端。")
    names = {Path(n) for n in ("__init__.py", "cli.py", "studio/desktop.py", "studio/server.py",
                                "studio/index.html", "studio/THIRD_PARTY.txt")}
    for path in [package, *(p.parent for p in package.glob("*/__init__.py"))]:
        names.update(p.relative_to(package) for p in path.glob("*.py") if not p.name.startswith("."))
    for skill in ("sequence", "type", "motion", "image", "video", "sound"):
        names.add(Path(f"skills/opendeo-{skill}/SKILL.md"))
    names.add(Path("skills/opendeo-motion/references/drawing.md"))
    for film in ("book", "bakery", "lamp"):
        names.add(Path(f"studio/examples/{film}.mp4"))

    public = ROOT / "frontend/public/assets"
    index = file(studio, "index.html").read_text("utf-8")
    assets = set(re.findall(r"""(?:src|href)=["']/assets/([^"'?#]+)""", index))
    if not {"studio.js", "mark.svg"} <= assets or not any(n.endswith(".css") for n in assets):
        raise ValueError("前端入口不完整，请重新构建。")
    if not all(re.fullmatch(r"[a-zA-Z0-9_-]+\.(?:js|css)|mark\.svg", n) for n in assets):
        raise ValueError("前端入口引用了未知资源。")
    assets.update(p.name for p in public.iterdir() if re.fullmatch(r"[a-z0-9-]+\.webp|voice-[a-z0-9-]+\.mp3", p.name))
    if not any(name.endswith(".mp3") for name in assets):
        raise ValueError("缺少旁白试听文件。")
    for name in assets:
        built = file(studio, f"assets/{name}")
        if built.suffix not in {".js", ".css"} and digest(built) != digest(file(public, name)):
            raise ValueError(f"前端资源未更新，请重新构建 {name}")
        names.add(built.relative_to(package))

    for name in sorted(names):
        target = res / "packages/va" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file(package, name), target)
    shutil.copyfile(file(ROOT, "LICENSE"), res / "LICENSE.txt")
    shutil.copyfile(file(NATIVE, "previous-library.txt"), res / "previous-library.txt")
    shutil.copyfile(file(NATIVE, "desktop.js"), res / "desktop.js")


def run(*args):
    subprocess.run([str(a) for a in args], check=True)


def icon_art(image, *, mac):
    """Place the editor's black mark on a white tile with a subtle grey edge."""
    art = Image.new("RGBA", (2048, 2048))
    # The 824 px macOS tile has an outer margin of 100 px at 1024 px.
    # Windows uses larger artwork within the ICO so it stays legible at 16 px.
    margin = 200 if mac else 64
    edge = art.width - margin - 1
    ImageDraw.Draw(art).rounded_rectangle(
        (margin, margin, edge, edge), radius=382 if mac else 430, fill="#ffffff",
        outline="#dcdcdc", width=8,
    )
    alpha = image.convert("RGBA").getchannel("A")
    bounds = alpha.getbbox()
    if not bounds:
        raise ValueError("应用标志没有可见内容。")
    mark = Image.new("RGBA", alpha.size, "#171717")
    mark.putalpha(alpha)
    mark = mark.crop(bounds)
    limit = 1136 if mac else 1336
    scale = limit / max(mark.size)
    glyph = mark.resize(tuple(max(1, round(n * scale)) for n in mark.size), Image.Resampling.LANCZOS)
    art.alpha_composite(glyph, ((art.width - glyph.width) // 2, (art.height - glyph.height) // 2))
    return art.resize((1024, 1024), Image.Resampling.LANCZOS)


def icon(path):
    """Rasterize the same SVG as the editor. Set intrinsic size before sips draws it."""
    with tempfile.TemporaryDirectory() as temp:
        svg = Path(temp) / "icon.svg"
        png = Path(temp) / "icon.png"
        tree = ElementTree.parse(file(ROOT, "frontend/public/assets/mark.svg"))
        ElementTree.register_namespace("", "http://www.w3.org/2000/svg")
        tree.getroot().attrib.update(width="2048", height="2048")
        tree.write(svg, encoding="utf-8")
        run("sips", "-s", "format", "png", svg, "--out", png)
        with Image.open(png) as raw:
            if raw.size != (2048, 2048):
                raise ValueError("图标转换尺寸不符。")
            icon_art(raw, mac=path.suffix == ".icns").save(path)


def native(studio, inputs, platform, scratch):
    mac = platform == "mac"
    res = studio / ("openDEO.app/Contents/Resources" if mac else "openDEOData")
    res.mkdir(parents=True)
    copy_studio(res)
    copy_runtime(res, inputs, platform)
    copy_tools(res, inputs, platform)
    if not mac:
        cmd = file(NATIVE, "web.cmd").read_text("ascii")
        (studio / "打开网页版.cmd").write_text(cmd, encoding="ascii", newline="\r\n")
        ico = scratch / "openDEO.ico"
        icon(ico)
        run(file(NATIVE, "build-windows.sh"), inputs / "native", studio, ico)
        return
    shutil.copy(file(NATIVE, "web.command"), studio / "打开网页版.command")
    icon(res / "openDEO.icns")
    info = dict(
        CFBundleIdentifier="local.opendeo.studio",
        CFBundleName="openDEO",
        CFBundleExecutable="openDEO",
        CFBundlePackageType="APPL",
        CFBundleShortVersionString=VERSION,
        CFBundleVersion=VERSION,
        CFBundleIconFile="openDEO.icns",
        LSMinimumSystemVersion="13.0",
        NSHighResolutionCapable=True,
        NSPrincipalClass="NSApplication",
        NSHumanReadableCopyright="openDEO",
    )
    (res.parent / "Info.plist").write_bytes(plistlib.dumps(info))
    binary = res.parent / "MacOS/openDEO"
    binary.parent.mkdir()
    run(
        "swiftc",
        "-swift-version",
        "5",
        "-target",
        "arm64-apple-macos13.0",
        "-O",
        file(NATIVE, "Mac.swift"),
        "-o",
        binary,
    )
    run("codesign", "--force", "--sign", "-", "--timestamp=none", studio / "openDEO.app")
    run("codesign", "--verify", "--deep", "--strict", studio / "openDEO.app")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("inputs", type=Path, metavar="INPUTS", help="prepared runtime/, tools/ and native/ parent")
    parser.add_argument("--platform", choices=["both", *PLATFORMS], default="both")
    parser.add_argument("--output", type=Path, default=ROOT / "dist", help="output directory (default: dist)")
    args = parser.parse_args()
    if not args.inputs.is_dir():
        parser.error("请提供包含运行时和媒体工具的构建依赖目录。")
    out = args.output.resolve()
    targets = {key: out / f"openDEO-{VERSION}-{label}" for key, label in PLATFORMS.items()
               if args.platform in ("both", key)}
    for target in targets.values():
        if target.exists() or target.is_symlink():
            parser.error(f"已存在 {target}，请用 --output 指定其他目录。")
    out.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            for platform, target in targets.items():
                native(Path(tmp) / target.name, args.inputs.resolve(), platform, Path(tmp))
            for target in targets.values():
                (Path(tmp) / target.name).rename(target)
                print(target)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
