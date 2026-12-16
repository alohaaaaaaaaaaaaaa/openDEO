"""Thin, testable wrapper around the ffmpeg/ffprobe binaries."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


class FFmpegError(RuntimeError):
    def __init__(self, cmd: list[str], returncode: int, stderr: str):
        tail = "\n".join(stderr.strip().splitlines()[-12:])
        super().__init__(f"ffmpeg failed ({returncode}): {' '.join(cmd[:4])} ...\n{tail}")
        self.cmd = cmd
        self.returncode = returncode
        self.stderr = stderr


@dataclass
class CmdResult:
    returncode: int
    stdout: str
    stderr: str
    elapsed_s: float


def which(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"{name} not found on PATH")
    return path


def capture_text(cmd: list[str], timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    """Read FFmpeg metadata and diagnostics as UTF-8, regardless of the OS code page."""
    return subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                          timeout=timeout, check=False)


def run(cmd: list[str], timeout: int = 1800) -> CmdResult:
    started = time.time()
    proc = capture_text(cmd, timeout)
    elapsed = time.time() - started
    if proc.returncode != 0:
        raise FFmpegError(cmd, proc.returncode, proc.stderr)
    return CmdResult(proc.returncode, proc.stdout, proc.stderr, elapsed)


def ffmpeg(args: list[str], bin_path: str | None = None, timeout: int = 1800) -> CmdResult:
    exe = bin_path or which("ffmpeg")
    return run([exe, "-hide_banner", "-y", *args], timeout=timeout)


def ffprobe_json(path: str | Path, bin_path: str | None = None) -> dict:
    exe = bin_path or which("ffprobe")
    res = run(
        [
            exe,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        timeout=120,
    )
    return json.loads(res.stdout)
