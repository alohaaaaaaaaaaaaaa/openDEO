"""Read-only file inventory and explicit, bounded folder opening for a single project."""

from __future__ import annotations

from contextlib import suppress
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote
import uuid

from va.analysis.assets import kind_of
from va.creative import DRAFT_NAME
from va.media.ffmpeg import ffmpeg

_VERSION_FILES = {
    "creative": ("creative", DRAFT_NAME),
    "previews": ("m3", "animatic.mp4"),
    "exports": ("film.mp4",),
}
_EXPORT_NAMES = {
    "film.mp4": "成片.mp4",
    "captions.srt": "字幕.srt",
    "credits.txt": "素材署名.txt",
    "manifest.json": "交付清单.json",
    "qc.json": "质检.json",
    "timeline.json": "时间线.json",
}
_WORK_LABELS = ("分析记录", "脚本", "分镜", "画面", "声音", "审片记录")


def linked(path: Path):
    return path.is_symlink() or path.is_junction()


def _version(s):
    return isinstance(s, str) and bool(re.fullmatch("[0-9]{3,18}", s))


def _material_name(path):
    return not path.name.startswith(".") and path.name.casefold() not in ("desktop.ini", "thumbs.db")


def _supplements(project):
    base = project / "supplements"
    if base.is_dir() and not linked(base):
        for folder in base.iterdir():
            if re.fullmatch("[0-9a-f]{32}", folder.name) and not linked(folder) and folder.is_dir():
                yield folder


def _regular_files(project: Path):
    """Do not count shared directories reached via old links in runs/*/materials."""
    todo = [project]
    while todo:
        directory = todo.pop()
        if linked(directory):
            continue
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink() or entry.is_junction():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            todo.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            yield Path(entry.path), entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue  # an active render may just have replaced a file
        except OSError:
            continue


def _work_label(parts, path):
    """Describe files actually present, including in partially completed runs."""
    if parts[0] in ("cards", "thumbs", "work", "understanding.json", "report.html", "brief.json", "directions.json"):
        return "分析记录"
    if parts == ("m3", "story.json"):
        return "脚本"
    if parts == ("m3", "plan.json"):
        return "分镜"
    if parts[0] == "feedback" or (
        len(parts) > 1 and parts[0] == "m3"
        and parts[1] in ("review", "review.json", "review_questions.json", "qc.json", "revisions")
    ):
        return "审片记录"
    if parts[0] in ("m3", "inputs"):
        return {"image": "画面", "video": "画面", "audio": "声音"}.get(kind_of(path))
    return None


def storage(project: Path, name: str):
    labels = {"materials": "素材", "previews": "预览", "exports": "导出", "creative": "创意", "work": "制作文件"}
    groups = {k: {"key": k, "label": v, "count": 0, "bytes": 0, "items": []} for k, v in labels.items()}
    summaries = {}
    contents = {}
    for path, size in _regular_files(project):
        parts = path.relative_to(project).parts
        key, title, ver, url = "work", "项目记录", "", ""
        if len(parts) == 2 and parts[0] == "materials" and _material_name(path):
            key, title = "materials", path.name
            if kind_of(path) in ("image", "video", "audio"):
                url = f"/api/{project.name}/media?name=" + quote(path.name, safe="")
        elif len(parts) == 3 and parts[0] == "supplements" and _material_name(path):
            key, title = "materials", path.name
        elif len(parts) >= 3 and parts[0] == "runs" and _version(parts[1]):
            ver = parts[1]
            if parts[2:] == _VERSION_FILES["previews"]:
                key, title = "previews", f"预览 · 第 {int(ver)} 版.mp4"
                url = f"/p/{project.name}/runs/{ver}/m3/animatic.mp4"
            elif parts[2:] == _VERSION_FILES["creative"]:
                key, title = "creative", path.name
            elif label := _work_label(parts[2:], path):
                contents.setdefault(ver, set()).add(label)
        elif parts[0] == "exports":
            if len(parts) == 2 and path.suffix == ".zip" and _version(path.stem):
                ver = path.stem
                key, title = "exports", "完整工程.zip"
                url = f"/p/{project.name}/exports/{ver}.zip"
            elif len(parts) >= 3 and _version(parts[1]):
                key, ver = "exports", parts[1]
                if len(parts) == 3 and path.name in _EXPORT_NAMES:
                    title = _EXPORT_NAMES[path.name]
                    url = f"/p/{project.name}/exports/{ver}/{path.name}"
                else:
                    title = "工程打包素材"
        group = groups[key]
        group["count"] += 1
        group["bytes"] += size
        item = {"name": title, "version": ver, "bytes": size, "url": url}
        if key == "creative":
            item["reveal"] = {"kind": "creative", "version": ver}
        if key == "materials" and parts[0] == "supplements" and re.fullmatch("[0-9a-f]{32}", parts[1]):
            item["reveal"] = {"kind": "supplements", "token": parts[1]}
        if key == "work" or key == "exports" and not url:
            summary = (key, ver)
            if summary in summaries:
                summaries[summary]["bytes"] += size
                summaries[summary]["count"] += 1
                continue
            item["count"] = 1
            summaries[summary] = item
        group["items"].append(item)
    for item in groups["work"]["items"]:
        if version := item["version"]:
            found = contents.get(version, set())
            item["name"] = "、".join(label for label in _WORK_LABELS if label in found) or "制作记录"
    for group in groups.values():
        group["items"].sort(
            key=lambda x: (
                -int(x["version"] or 0),
                not x["url"].endswith("film.mp4"),
                not x["url"].endswith(".zip"),
                x["name"].casefold(),
            )
        )
    return {"name": name, "total": sum(g["bytes"] for g in groups.values()), "groups": list(groups.values())}


def reveal(project: Path, body: dict):
    if not isinstance(body, dict):
        raise ValueError("请从项目内选择要打开的文件夹。")
    kind, version = body.get("kind"), body.get("version", "")
    choices = {"project": (), "materials": ("materials",), "previews": ("runs",),
               "creative": ("runs",), "exports": ("exports",)}
    if kind == "supplements":
        if (set(body) != {"kind", "token"} or not isinstance(body["token"],str)
                or body["token"] not in {d.name for d in _supplements(project)}):
            raise ValueError("请选择本项目中的补充素材。")
        choices["supplements"] = ("supplements", body["token"])
    elif set(body) - {"kind", "version"}:
        raise ValueError("请从项目内选择要打开的文件夹。")
    if (
        not isinstance(kind, str)
        or kind not in choices
        or (kind == "creative" and not version)
        or (version != "" and (kind not in _VERSION_FILES or not _version(version)))
    ):
        raise ValueError("找不到指定的项目或版本。")
    parts = choices[kind]
    if kind == "materials":
        original = project / "materials"
        if not linked(original) and original.is_dir() and not any(
            _material_name(f) and not linked(f) and f.is_file() for f in original.iterdir()
        ):
            extra = list(_supplements(project))
            if extra:
                parts = ("supplements", extra[0].name) if len(extra) == 1 else ("supplements",)
    if version:
        parts += (version, *_VERSION_FILES[kind][:-1])
    target = project
    for part in parts:
        target /= part
        if linked(target) or not target.is_dir():
            raise ValueError("文件夹不存在或已移走。")
    if linked(project) or not target.resolve().is_relative_to(project.resolve()):
        raise ValueError("只能打开项目内的文件夹。")
    if version:
        required = target / _VERSION_FILES[kind][-1]
        if linked(required) or not required.is_file():
            if kind == "creative":
                raise ValueError("这个版本没有可打开的创意文档。")
            raise ValueError("这个版本还没有完成。")
    try:
        if sys.platform == "win32":
            os.startfile(str(target))
        else:
            program = "/usr/bin/open" if sys.platform == "darwin" else "xdg-open"
            subprocess.run(
                [program, str(target)],
                check=True,
                timeout=10,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    except (OSError, subprocess.SubprocessError):
        raise ValueError("无法打开文件夹，请检查本机文件管理器。") from None
    return {"opened": True}


def _cover_paths(project: Path, run: str, ordered: bool):
    # Prefer the selected cut, then an existing thumbnail, then an uploaded source.
    order = sorted if ordered else iter
    if _version(run):
        base = project / "runs" / run
        with suppress(OSError):
            if not linked(base.parent) and not linked(base):
                if not linked(base / "m3"):
                    yield base / "m3/animatic.mp4"
                thumbs = base / "thumbs"
                if not linked(thumbs):
                    yield from order(thumbs.glob("a*.jpg"))
    src = project / "materials"
    with suppress(OSError):
        if not linked(src) and src.is_dir():
            for f in order(src.iterdir()):
                if kind_of(f) in ("image", "video"):
                    yield f


def _candidates(project: Path, run: str, *, ordered=True):
    for src in _cover_paths(project, run, ordered):
        with suppress(OSError):  # Skip individual files that disappeared during a render.
            if not linked(src) and src.is_file() and src.resolve().is_relative_to(project):
                yield src


def has_cover(project: Path, run: str) -> bool:
    """Stop at the first eligible file without sorting or decoding media."""
    return next(_candidates(project, run, ordered=False), None) is not None


def cover(project: Path, run: str, cache: Path):
    """On-demand, local JPEGs in a temporary server cache. Never change a user project."""
    remaining = 4
    for src in _candidates(project, run):
        tmp = cache / (uuid.uuid4().hex + ".jpg")
        try:
            stat = src.stat()
            key = hashlib.sha256(
                f"{src}|{stat.st_mtime_ns}|{stat.st_size}|{stat.st_ino}".encode()
            ).hexdigest()
            dest = cache / (key + ".jpg")
            if dest.is_file():
                return dest
            ffmpeg(
                [
                    "-nostdin",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-i",
                    str(src),
                    "-frames:v",
                    "1",
                    "-vf",
                    ("fps=3:round=up,scale=480:300:force_original_aspect_ratio=decrease,thumbnail=12"
                     if kind_of(src) == "video" else "scale=480:300:force_original_aspect_ratio=decrease"),
                    "-q:v",
                    "4",
                    str(tmp),
                ],
                timeout=12,
            )
            if tmp.is_file() and tmp.stat().st_size:
                tmp.replace(dest)
                return dest
        except (RuntimeError, OSError, subprocess.SubprocessError):
            pass
        finally:
            tmp.unlink(missing_ok=True)
        remaining -= 1
        if remaining == 0:
            break
    return None
