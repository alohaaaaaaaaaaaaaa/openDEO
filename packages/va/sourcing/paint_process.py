"""Run a drawing in a short-lived, bounded worker. The model supplies data to
the expression interpreter, never module names, shell commands or paths.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Timer

from PIL import Image

_SLOTS = BoundedSemaphore(2)
_MAX_SOURCE = 32_000
_MAX_FRAMES = 3000
_MAX_PIXELS = 16_777_216


def prepare(raw: dict) -> dict:
    if not isinstance(raw, dict) or raw.keys() - {"program", "shot", "shots", "illustrative"}:
        raise ValueError("程序画稿只能包含 program、shot 和 shots。")
    source = raw.get("program")
    shot, shots = raw.get("shot", 1), raw.get("shots", 1)
    if (not isinstance(source, str) or not 0 < len(source) <= _MAX_SOURCE or "\0" in source
            or not source.strip() or type(shot) is not int or type(shots) is not int or not 1 <= shot <= shots <= 12):
        raise ValueError("程序为空、超过 32000 字或镜号不在本组内。")
    return {"program": source, "shot": shot, "shots": shots}


def _settings(size, times):
    if (len(size) != 2 or any(type(x) is not int or not 1 <= x <= 8192 for x in size)
            or size[0] * size[1] > _MAX_PIXELS or not 1 <= len(times) <= _MAX_FRAMES
            or any(type(t) not in (int, float) or not 0 <= t <= 1 for t in times)):
        raise ValueError("程序画幅或采样时间超出范围。")


def _worker() -> None:
    """Exactly one job per process. Only a trusted launcher imports packages."""
    from va.sourcing.paint_canvas import Canvas, NAMES
    from va.sourcing.paint_vm import Program

    stream, sink = sys.stdin.buffer, sys.stdout.buffer
    try:
        data = json.loads(stream.readline(512_000))
        params = prepare(data["params"])
        size, times = tuple(data["size"]), data["times"]
        _settings(size, times)
        mode = data["plate"]
        plate = Image.frombytes(mode, size, stream.read(math.prod(size)*len(mode))) if mode else None
        program = Program(params["program"], set(NAMES) | {"check"})
        for i, t in enumerate(times):
            canvas = Canvas(size, plate=plate)
            values = dict(t=t, W=canvas.width, H=canvas.height, shot=params["shot"], shots=params["shots"])
            checks = 0

            def check(condition, message):
                nonlocal checks
                if type(condition) is not bool or not isinstance(message, str):
                    raise ValueError("check 需要布尔条件和文字说明")
                if not condition:
                    raise ValueError("画面约束不成立 " + message[:140])
                checks += 1

            try:
                program.run(values, {**canvas.functions(), "check": check})
                image = canvas.finish()
            except ValueError as exc:
                raise ValueError(f"镜{params['shot']} t={t:.5f} {exc}") from exc
            sink.write(f"{checks}\n".encode("ascii"))
            sink.write(image.tobytes())
            del image, canvas
    except Exception as exc:
        message = str(exc)[:320] if isinstance(exc, ValueError) else type(exc).__name__
        sink.write(("!" + json.dumps(message) + "\n").encode("ascii"))


@contextmanager
def frames(raw: dict, size: tuple[int, int], times: Sequence[float], *,
           plate: Image.Image | None = None) -> Iterator[Iterator[tuple[Image.Image, int]]]:
    """Stream full RGB frames and the number of checked relations in each frame."""
    params = prepare(raw)
    _settings(size, times)
    mode = ("RGBA" if plate.mode == "RGBA" else "RGB") if plate is not None else None
    data = dict(params=params, size=size, times=list(times), plate=mode)
    # Isolated Python ignores user-site packages and inherited PYTHONPATH. The
    # app's own package root also works in the embedded desktop runtime.
    root = str(Path(__file__).resolve().parents[2])
    launcher = ("import sys; sys.path.insert(0,sys.argv[1]); "
                "from va.sourcing.paint_process import _worker; _worker()")
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", VECLIB_MAXIMUM_THREADS="1")
    with _SLOTS, TemporaryDirectory(prefix="opendeo-drawing-") as folder:
        child = subprocess.Popen([sys.executable, "-I", "-B", "-u", "-c", launcher, root],
                                 cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, close_fds=True)
        timer = Timer(min(360, 12 + len(times) * 1.5), child.kill)
        timer.daemon = True
        timer.start()
        try:
            with child.stdin as pipe:
                pipe.write(json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n")
                if plate is not None:
                    pipe.write(plate.convert(mode).resize(size, Image.Resampling.LANCZOS).tobytes())

            def receive():
                length = math.prod(size) * 3
                for _ in times:
                    line = child.stdout.readline(4096)
                    if line.startswith(b"!"):
                        raise ValueError(json.loads(line[1:]))
                    if not line.strip().isdigit():
                        raise ValueError("绘图进程未完成，检查运行时间和复杂度。")
                    buf = child.stdout.read(length)
                    if len(buf) != length:
                        raise ValueError("绘图进程未返回完整画面。")
                    yield Image.frombytes("RGB", size, buf), int(line)
                if child.wait() != 0:
                    raise ValueError("绘图进程异常结束。")

            yield receive()
        finally:
            timer.cancel()
            if child.poll() is None:
                child.kill()
            child.stdout.close()
            child.wait()


def still(raw: dict, size: tuple[int, int], t: float, *, plate: Image.Image | None = None) -> Image.Image:
    with frames(raw, size, [t], plate=plate) as stream:
        return next(stream)[0]
