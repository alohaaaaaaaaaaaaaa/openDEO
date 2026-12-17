"""Remember where *new* projects go without relocating existing media or credentials."""

from __future__ import annotations

from contextlib import suppress
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import uuid

from va.studio.library import linked

_OFFLINE = "项目目录不可用。请接回原来的硬盘，或在设置里选择其他保存位置。"
_INVALID = "请选择本机已有的文件夹，或输入完整的文件夹路径。"


def _absolute(value: str) -> Path:
    if (not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value)
            or value.startswith(("//", "\\\\"))):
        raise ValueError(_INVALID)
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(_INVALID)
    if os.name == "nt":
        if not re.fullmatch("[A-Za-z]:", path.drive):
            raise ValueError(_INVALID)
        for part in path.parts[1:]:
            reserved = os.path.isreserved(part) if hasattr(os.path, "isreserved") else Path(part).is_reserved()
            if reserved or re.search(r'[<>:"|?*]', part) or part.endswith((".", " ")):
                raise ValueError(_INVALID)
    return path


def _directory(path: Path) -> bool:
    return not linked(path) and path.is_dir() and path.resolve(strict=True) == path


class ProjectLocations:
    """Keep the project index in the original, locked library.

    Only IDs created here are valid in secondary folders. Never scan arbitrary
    project.json files on a selected drive, even if they look like projects.
    Call mutating methods under the workspace lock.
    """

    def __init__(self, default: Path):
        self.default = self.current = default
        self.index = default / ".opendeo-projects.json"
        self.external: dict[str, Path] = {}
        owner = uuid.uuid4().hex
        if linked(self.index):
            raise ValueError("无法安全读取项目保存位置。")
        if self.index.exists():
            try:
                data = json.loads(self.index.read_text(encoding="utf-8"))
                owner = data["owner"]
                if not re.fullmatch("[a-f0-9]{32}", owner):
                    raise ValueError
                self.current = default if data["current"] == "" else _absolute(data["current"])
                for pid, root in data["projects"].items():
                    if not re.fullmatch("[a-f0-9]{12}", pid):
                        raise ValueError
                    self.external[pid] = _absolute(root)
            except (ValueError, KeyError, AttributeError, TypeError, OSError):
                raise ValueError("无法读取项目保存位置，请检查项目库中的 .opendeo-projects.json。") from None
        self.owner = owner

    def _save(self, current: Path, external: dict[str, Path]):
        data = {"owner": self.owner, "current": "" if current == self.default else str(current),
                "projects": {pid: str(root) for pid, root in external.items()}}
        # An interrupted write must not lose the locations of earlier projects.
        if linked(self.index):
            raise ValueError("无法安全保存项目位置。")
        temp = NamedTemporaryFile(dir=self.default, mode="w", encoding="utf-8", delete=False)
        try:
            with temp:
                json.dump(data, temp, ensure_ascii=False)
            os.replace(temp.name, self.index)
        finally:
            Path(temp.name).unlink(missing_ok=True)
        self.current, self.external = current, external

    def checked(self, root: Path) -> Path:
        """A removed drive may come back with its letter assigned to another disk."""
        try:
            if _directory(root):
                if root == self.default:
                    return root
                marker = root / ".opendeo-library"
                if not linked(marker) and marker.is_file() and marker.stat().st_size == 32:
                    if marker.read_bytes() == self.owner.encode("ascii"):
                        return root
        except (OSError, RuntimeError):
            pass
        raise ValueError(_OFFLINE)

    def choose(self, value: str):
        selected = self.default if value == "" else _absolute(value)
        target = selected if selected == self.default or selected.name.casefold() == "opendeo" else selected / "openDEO"
        marker = target / ".opendeo-library"
        created = claimed = False
        try:
            if not _directory(selected) or linked(target) or linked(marker):
                raise ValueError(_INVALID)
            known = {self.default, self.current, *self.external.values()}
            if target in known:
                self.checked(target)
            else:
                # Deleting a project must never take another project library with it.
                if any(target.is_relative_to(root) or root.is_relative_to(target) for root in known):
                    raise ValueError("请在现有项目库之外选择一个独立文件夹。")
                # Only create the app's child, never a missing parent or mount point.
                if not target.exists():
                    target.mkdir()
                    created = True
                if not _directory(target):
                    raise ValueError(_INVALID)
                if marker.exists():
                    try:
                        self.checked(target)
                    except ValueError:
                        raise ValueError("这个目录已被其他项目库使用，请选择其他文件夹。") from None
                else:
                    with marker.open("xb") as f:
                        claimed = True
                        f.write(self.owner.encode("ascii"))
            with NamedTemporaryFile(dir=target):
                pass  # Probe writability even for a previously used directory.
            self._save(target, self.external)
        except (OSError, RuntimeError, ValueError) as exc:
            with suppress(OSError):
                if claimed:
                    marker.unlink(missing_ok=True)
                if created:
                    target.rmdir()
            if isinstance(exc, ValueError):
                raise
            raise ValueError("无法写入所选文件夹。请检查硬盘和写入权限，或换一个位置。") from None

    def register(self, pid: str):
        if self.current != self.default:
            self._save(self.current, {**self.external, pid: self.current})

    def forget(self, pid: str):
        if pid in self.external:
            remaining = self.external.copy()
            del remaining[pid]
            self._save(self.current, remaining)
