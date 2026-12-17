"""Use the OS file manager on the machine running openDEO."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

# Keep all user paths out of executable scripts. Both dialogs write nothing on Cancel.
_MAC_PICKER = """
try
    set destination to choose folder with prompt "为新项目选择保存位置"
    return POSIX path of destination
on error number -128
    return ""
end try
"""
_WINDOWS_PICKER = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[System.Windows.Forms.Application]::EnableVisualStyles()
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$owner = New-Object System.Windows.Forms.Form
try {
    $owner.TopMost = $true
    $dialog.Description = '为新项目选择保存位置'
    if ($dialog.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
        [Console]::Write($dialog.SelectedPath)
    }
} finally {
    $dialog.Dispose()
    $owner.Dispose()
}
"""
_picker_lock = threading.Lock()


def _picker_command() -> list[str] | None:
    if sys.platform == "darwin":
        return ["/usr/bin/osascript", "-e", _MAC_PICKER]
    if sys.platform == "win32":
        exe = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        if exe.is_file():
            return [str(exe), "-NoProfile", "-NonInteractive", "-STA", "-Command", _WINDOWS_PICKER]
    elif os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        if zenity := shutil.which("zenity"):
            return [zenity, "--file-selection", "--directory", "--title=为新项目选择保存位置"]
        if kdialog := shutil.which("kdialog"):
            return [kdialog, "--getexistingdirectory"]
    return None


def can_pick_folder() -> bool:
    return _picker_command() is not None


def pick_folder() -> str | None:
    """Choose an existing parent directory. Never create anything on cancel."""
    cmd = _picker_command()
    if cmd is None:
        raise ValueError("无法显示文件夹选择窗口，请直接输入文件夹路径。")
    if not _picker_lock.acquire(blocking=False):
        raise ValueError("请先完成已打开的文件夹选择。")
    try:
        result = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            timeout=600,
        )
        # zenity and kdialog signal cancellation with exit status 1.
        if result.returncode == 1 and sys.platform not in ("darwin", "win32"):
            return None
        result.check_returncode()
        selected = result.stdout.decode("utf-8-sig").removesuffix("\n")
        if not selected:
            return None
        path = Path(selected)
        if not path.is_absolute() or not path.is_dir():
            raise ValueError("所选文件夹不可用，请重新选择。")
        return str(path)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise ValueError("无法选择文件夹，请重试或直接输入路径。") from None
    finally:
        _picker_lock.release()


def open_folder(path: Path) -> None:
    """Open the active library, never an arbitrary file or URL."""
    try:
        if not path.is_absolute() or path.is_symlink() or path.is_junction() or not path.is_dir():
            raise ValueError("项目目录不可用，请检查硬盘连接或重新选择保存位置。")
        if sys.platform == "win32":
            os.startfile(str(path), "explore")
            return
        cmd = ["/usr/bin/open", "-a", "Finder"] if sys.platform == "darwin" else ["xdg-open"]
        subprocess.run(
            [*cmd, str(path)], check=True, timeout=10, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        raise ValueError("无法打开项目目录，请检查文件夹权限和硬盘连接。") from None
