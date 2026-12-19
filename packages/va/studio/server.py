"""Single-user browser UI. Media stays under the selected workspace on loopback."""
from __future__ import annotations

import json
import mimetypes
import os
import re
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from va.analysis.assets import kind_of
from va.studio import folder_picker
from va.studio.projects import Workspace, load, save
from va.studio.report import report_parts
from va.studio.settings import Settings, StorageUnavailable

_PAGE = Path(__file__).with_name("index.html")
_ASSETS = _PAGE.parent / "assets"
_EXAMPLES = _PAGE.parent / "examples"


def examples() -> dict[str, Path]:
    """Expose only the reference films bundled with the studio."""
    if _EXAMPLES.is_symlink() or _EXAMPLES.is_junction():
        return {}
    return {
        key: path for key in ("book", "bakery", "lamp")
        if (path := _EXAMPLES / f"{key}.mp4").is_file() and not path.is_symlink()
    }


_PUBLIC = re.compile(r"/p/([a-f0-9]{12})/(runs/\d+/(?:report\.html|thumbs/a\d+\.jpg|m3/(?:index\.html|"
                     r"animatic\.mp4|credits\.txt|qc\.json))|exports/\d+(?:\.zip|/(?:film\.mp4|captions\.srt|"
                     r"credits\.txt|manifest\.json|qc\.json|timeline\.json)))")


class StudioServer(ThreadingHTTPServer):
    # Browsers fetch the app shell and multiple covers in parallel on launch.
    request_queue_size = 64

    def __init__(self, root, port=0):
        super().__init__(("127.0.0.1", port), Handler)
        self.workspace = Workspace(root)
        self.settings = Settings(self.workspace.root)
        self.examples = examples()
        self.discussions = 0
        self.address = f"127.0.0.1:{self.server_port}"

    def server_close(self):
        super().server_close()
        if hasattr(self, "settings"):
            self.settings.close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _headers(self, status, mime, size):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; "
                         "media-src 'self' blob:; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                         "frame-ancestors 'self'; object-src 'none'; base-uri 'none'")

    def _reply(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()
        self._headers(code, "application/json; charset=utf-8", len(data))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _file(self, path, *, report=False):
        if not path.is_file():
            return self.send_error(404)
        with path.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            prefix, offset, stop, suffix = report_parts(path.parent, stream, size) if report else (b"", 0, size, b"")
            suffix_start = len(prefix) + stop - offset
            size = suffix_start + len(suffix)
            start, end = 0, size - 1
            partial = self.headers.get("Range")
            if partial:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", partial)
                if not match or not any(match.groups()):
                    return self.send_error(416)
                left, right = match.groups()
                if left:
                    start = int(left)
                    if right:
                        end = min(end, int(right))
                else:
                    start = max(0, size-int(right))
                if start > end:
                    return self.send_error(416)
            remaining = end-start+1
            mime = {".js": "application/javascript", ".css": "text/css", ".webp": "image/webp",
                    ".svg": "image/svg+xml", ".mp4": "video/mp4", ".mp3": "audio/mpeg"}.get(path.suffix.lower())
            mime = mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self._headers(206 if partial else 200, mime, remaining)
            self.send_header("Accept-Ranges", "bytes")
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if self.command == "HEAD":
                return
            if start < len(prefix):
                self.wfile.write(prefix[start:end+1])
                start = len(prefix)
            remaining = min(end + 1, suffix_start) - start
            if remaining > 0:
                stream.seek(offset + start - len(prefix))
            while remaining > 0:
                data = stream.read(min(remaining, 512*1024))
                if not data:
                    return
                self.wfile.write(data)
                remaining -= len(data)
            if end >= suffix_start:
                self.wfile.write(suffix[max(0, start - suffix_start):end + 1 - suffix_start])

    def _storage_info(self):
        locations = self.server.workspace.locations
        return {"root": str(locations.current), "defaultRoot": str(locations.default),
                "canPick": folder_picker.can_pick_folder()}

    def _dispatch(self):
        ws = self.server.workspace
        if self.headers.get("Host") != self.server.address:
            return self.send_error(403)
        req = urlsplit(self.path)
        path = req.path
        if self.command in ("GET", "HEAD"):
            if path == "/":
                return self._file(_PAGE)
            if match := re.fullmatch(r"/assets/([a-zA-Z0-9_.-]+\.(?:js|css|webp|svg)|voice-[a-z0-9-]+\.mp3)", path):
                asset = _ASSETS / match[1]
                if _ASSETS.is_symlink() or _ASSETS.is_junction() or asset.is_symlink():
                    return self.send_error(404)
                return self._file(asset)
            if match := re.fullmatch(r"/examples/([a-z]+)\.mp4", path):
                if match[1] in self.server.examples:
                    return self._file(self.server.examples[match[1]])
                return self.send_error(404)
            if path == "/api/storage":
                return self._reply(self._storage_info())
            if path == "/api/settings":
                return self._reply(self.server.settings.read())
            if path == "/api/projects":
                from va.agent.llm import OpenAICompatLLM
                model = os.environ.get("VA_LLM_MODEL")
                configured = bool(model and OpenAICompatLLM(model).api_key)
                return self._reply({**ws.library_summary(), "configured": configured,
                                    "examples": list(self.server.examples)})
            if match := re.fullmatch(r"/api/([a-f0-9]{12})/board/([0-9]{3,18})/([a-zA-Z0-9_-]{1,128})\.jpg", path):
                from va.studio.board_still import board_still

                jpeg = board_still(ws, *match.groups(), study=parse_qs(req.query).get("study") == ["1"])
                if jpeg is None:
                    return self.send_error(404)
                self._headers(200, "image/jpeg", len(jpeg))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(jpeg)
                return
            if match := re.fullmatch(r"/api/([a-f0-9]{12})/media", path):
                name = parse_qs(req.query).get("name", [""])[0]
                base = ws.project(match[1]) / "materials"
                target = base / name
                if (name and name == Path(name).name and not name.startswith(".")
                        and kind_of(target) in ("image", "video", "audio")
                        and target.resolve().parent == base.resolve() and not target.is_symlink()):
                    return self._file(target)
                return self.send_error(404)
            if match := re.fullmatch(r"/api/([0-9a-f]{12})", path):
                return self._reply(ws.state(match[1]))
            if match := re.fullmatch(r"/api/([0-9a-f]{12})/activity", path):
                return self._reply(ws.activity(match[1]))
            if match := re.fullmatch(r"/api/([a-f0-9]{12})/(storage|cover)", path):
                if match[2] == "storage":
                    return self._reply(ws.storage(match[1]))
                cover = ws.cover(match[1])
                if cover:
                    return self._file(cover)
                self._headers(204, "image/jpeg", 0)
                self.end_headers()
                return
            if path == "/favicon.ico":
                self._headers(204, "image/x-icon", 0)
                return self.end_headers()
            if match := re.fullmatch(r"/p/([a-f0-9]{12})/runs/(\d+)/source/(a\d+)", path):
                return self._file(ws.source(*match.groups()))
            if match := _PUBLIC.fullmatch(path):
                folder = ws.project(match[1])
                requested = folder / match[2]
                target = requested.resolve()
                if target.is_relative_to(folder):
                    return self._file(target, report=requested == target and target.name == "report.html")
            return self.send_error(404)
        origin = self.headers.get("Origin")
        if (self.headers.get("X-openDEO") != "1"
                or origin and origin != f"http://{self.server.address}"):
            return self.send_error(403)
        length = int(self.headers.get("Content-Length", "0"))
        if match := re.fullmatch(r"/api/([0-9a-f]{12})/supplement/(\d+)", path):
            name = parse_qs(req.query)["name"][0]
            return self._reply(ws.upload(match[1], name, self.rfile, length, version=match[2]))
        if match := re.fullmatch(r"/api/([0-9a-f]{12})/upload", path):
            params = parse_qs(req.query, keep_blank_values=True)
            name = params["name"][0]
            batch = params.get("batch", [None])[0]
            return self._reply(ws.upload(match[1], name, self.rfile, length, batch=batch))
        if not 0 <= length <= 4*1024*1024:
            return self.send_error(413)
        body = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(body, dict):
            raise ValueError("请求内容须为 JSON 对象。")
        if path == "/api/storage":
            if set(body) != {"path"} or not isinstance(body["path"], str):
                raise ValueError("请选择项目保存位置。")
            with ws.lock:
                ws.locations.choose(body["path"])
                info = self._storage_info()
            return self._reply(info)
        if path in ("/api/storage/pick", "/api/storage/open"):
            if body:
                raise ValueError("请在设置中选择项目保存位置。")
            if path.endswith("/pick"):
                return self._reply({"path": folder_picker.pick_folder()})
            folder_picker.open_folder(ws.locations.checked(ws.locations.current))
            return self._reply({"opened": True})
        if path == "/api/settings/test":
            return self._reply(self.server.settings.test(body))
        if path in ("/api/settings/save", "/api/settings/clear"):
            with ws.lock:
                if ws.active or self.server.discussions:
                    raise ValueError("请等当前制作或对话完成，再更改服务设置。")
                result = (self.server.settings.save(body) if path.endswith("/save")
                          else self.server.settings.clear())
            return self._reply(result)
        if path == "/api/create":
            return self._reply(ws.create(body.get("name", ""), body.get("options")))
        if match := re.fullmatch(r"/api/([0-9a-f]{12})/([a-z]+)", path):
            if match[2] == "beginimport":
                return self._reply(ws.begin_import(match[1], body))
            if match[2] == "dismissimport":
                return self._reply(ws.dismiss_import(match[1], body))
            if match[2] == "reveal":
                return self._reply(ws.reveal(match[1], body))
            if match[2] == "archive":
                return self._reply(ws.archive(match[1], body))
            if match[2] == "delete":
                return self._reply(ws.delete(match[1], body))
            if match[2] == "brief":
                return self._reply(ws.save_brief(match[1], body))
            if match[2] == "estimate":
                return self._reply(ws.estimate(match[1], body))
            if match[2] == "chat":
                with ws.lock:
                    self.server.discussions += 1
                try:
                    result = ws.chat(match[1], body, editor_only=True)
                finally:
                    with ws.lock:
                        self.server.discussions -= 1
                return self._reply(result)
            if match[2] == "rename":
                name = body.get("name")
                if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
                    raise ValueError("请填写不超过 100 字的项目名。")
                with ws.lock:
                    if match[1] in ws.active:
                        raise ValueError("请等本次操作完成后再改名。")
                    project = ws.project(match[1]) / "project.json"
                    info = load(project)
                    if info.get("archived"):
                        raise ValueError("请先恢复项目再修改名称。")
                    info["name"] = name.strip()
                    save(project, info)
                return self._reply(info)
            if match[2] == "remove":
                return self._reply(ws.remove(match[1], body["name"]))
            return self._reply(ws.start(match[1], match[2], body), 202)
        self.send_error(404)

    def do_GET(self):
        try:
            self._dispatch()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the viewer scrubbed to another timestamp
        except StorageUnavailable as exc:
            self._reply({"error": str(exc), "code": "storage_unavailable"}, 400)
        except (ValueError, TypeError, KeyError, OSError) as exc:
            self._reply({"error": str(exc)}, 400)

    do_POST = do_HEAD = do_GET


def _lock_library(lease):
    """Hold until close. Do not lock the bytes read by a second launcher."""
    if os.name == "nt":
        import msvcrt

        lease.seek(16)  # Windows byte range locks may extend past EOF.
        try:
            msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
        except PermissionError as exc:
            raise BlockingIOError from exc
        finally:
            lease.seek(0)
    else:
        import fcntl

        fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def serve(root: Path, port: int, auto_open: bool, *, desktop=False) -> int:
    # A second Finder launch must not reset running jobs. Keep the same
    # browser origin between launches when the previous port is available.
    import time
    from contextlib import suppress

    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".studio-port").open("a+", encoding="ascii") as lease:
        def previous():
            lease.seek(0)
            value = lease.read().strip()
            return int(value) if value.isdecimal() and 1024 <= int(value) <= 65535 else 0

        try:
            _lock_library(lease)
        except BlockingIOError:
            last = previous()
            if not last:
                time.sleep(.3)
                last = previous()
            if not last:
                print("已有工作台正在启动。")
                return 1
            url = f"http://127.0.0.1:{last}/"
            print(f"REUSE {url}" if desktop else f"工作台已在运行  {url}", flush=True)
            if auto_open:
                webbrowser.open(url)
            return 0
        port_hint = port or previous()
        try:
            httpd = StudioServer(root, port_hint)
        except OSError:
            if port or not port_hint:
                print("工作台端口不可用。可以用 --port 0 自动选择端口。")
                return 1
            httpd = StudioServer(root, 0)
        with httpd:
            lease.seek(0)
            lease.truncate(0)
            lease.write(str(httpd.server_port))
            lease.flush()
            url = f"http://{httpd.address}/"
            if desktop:
                import sys

                # The native window owns the writing end of this pipe. EOF also
                # handles a crashed launcher. No shutdown route is exposed over HTTP.
                def on_close():
                    try:
                        while sys.stdin.buffer.read(1):
                            pass
                    finally:
                        httpd.shutdown()

                threading.Thread(target=on_close, daemon=True).start()
                print(f"READY {url}", flush=True)
            else:
                print(f"openDEO 工作台  {url}\n项目保存在 {httpd.workspace.locations.current}\n按 Ctrl+C 关闭", flush=True)
            if auto_open:
                threading.Timer(.3, webbrowser.open, args=(url,)).start()
            with suppress(KeyboardInterrupt):
                httpd.serve_forever()
            if httpd.workspace.active:
                if not desktop:
                    print("等待当前任务收尾。再按一次 Ctrl+C 将中断任务。", flush=True)
                try:
                    while httpd.workspace.active:
                        time.sleep(.25)
                except KeyboardInterrupt:
                    with httpd.workspace.lock:
                        for child in httpd.workspace.processes.values():
                            with suppress(OSError):
                                child.terminate()
    return 0
