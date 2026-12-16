"""Local service for the signed or portable launchers. The parent sets cwd to user data."""
from pathlib import Path

from va.cli import _load_env
from va.media.ffmpeg import which
from va.studio.server import serve


def main():
    for program in ("ffmpeg", "ffprobe"):
        which(program)
    _load_env(str(Path.cwd() / ".env"))
    return serve(Path.cwd() / "projects", 0, False, desktop=True)


if __name__ == "__main__":
    raise SystemExit(main())
