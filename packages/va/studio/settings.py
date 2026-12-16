"""Single-library provider settings. Never put a credential in a project or browser response."""
from __future__ import annotations

import ctypes as ct
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import urllib.error
from urllib.parse import urlsplit
import urllib.request

from va.agent.llm import MINIMAX_MODEL, MINIMAX_REGIONS as _MINIMAX
from va.sourcing import DEFAULT_VISUAL_BUDGET_CNY

_DEFAULTS = dict(provider="minimax", region="cn", base_url="https://api.openai.com/v1",
                 model=MINIMAX_MODEL, fast_model="", voice_id="", limit_cny=DEFAULT_VISUAL_BUDGET_CNY, voice=True, asr=True)
_VARIABLES = ("VA_LLM_MODEL", "VA_LLM_FAST_MODEL", "VA_LLM_BASE_URL", "VA_LLM_API_KEY",
              "MINIMAX_BASE_URL", "MINIMAX_API_KEY", "VA_VOICE_ID", "VA_LLM_EFFORT", "VA_LLM_FAST_EFFORT")
_LOCK = threading.RLock()


class StorageUnavailable(ValueError):
    """Saving failed after validation. The caller can offer a temporary session."""

    def __init__(self):
        super().__init__("无法在这台电脑上保存密钥。选择「临时使用」后，退出工作台时会恢复原设置。")


def _keychain(account: bytes, action: str, value: bytes = b"") -> bytes:
    """Use the Keychain API directly so no secret appears in process arguments."""
    sec = ct.CDLL("/System/Library/Frameworks/Security.framework/Security")
    cf = ct.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, size, buf = ct.c_void_p, ct.c_uint32, ct.c_char_p
    service = b"openDEO"
    identifier = [None, len(service), service, len(account), account]
    signature = [ptr, size, buf, size, buf]
    item, content, length = ptr(), ptr(), size()
    find = sec.SecKeychainFindGenericPassword
    find.argtypes = [*signature, ct.POINTER(size), ct.POINTER(ptr), ct.POINTER(ptr)]
    if action == "read":
        status = find(*identifier, ct.byref(length), ct.byref(content), None)
        if status:
            raise OSError("Keychain unavailable")
        try:
            return ct.string_at(content, length.value)
        finally:
            sec.SecKeychainItemFreeContent(None, content)
    status = find(*identifier, None, None, ct.byref(item))
    if status == -25300:  # errSecItemNotFound
        if action == "delete":
            return b""
        add = sec.SecKeychainAddGenericPassword
        add.argtypes = [*signature, size, buf, ptr]
        status = add(*identifier, len(value), value, None)
    elif status == 0:
        try:
            if action == "delete":
                status = sec.SecKeychainItemDelete(item)
            else:
                update = sec.SecKeychainItemModifyAttributesAndData
                update.argtypes = [ptr, ptr, size, buf]
                status = update(item, None, len(value), value)
        finally:
            cf.CFRelease.restype = None
            cf.CFRelease(item)
    if status:
        raise OSError("Keychain unavailable")
    return b""


def _dpapi(account: bytes, value: bytes, *, protect: bool) -> bytes:
    """Windows user-scoped DPAPI. Bind the ciphertext to this particular library."""
    class Blob(ct.Structure):
        _fields_ = [("size", ct.c_uint32), ("data", ct.c_void_p)]

    def blob(data):
        return Blob(len(data), ct.cast(ct.c_char_p(data), ct.c_void_p))

    dll = ct.WinDLL("crypt32", use_last_error=True)
    operation = dll.CryptProtectData if protect else dll.CryptUnprotectData
    operation.argtypes = [ct.POINTER(Blob), ct.c_void_p, ct.POINTER(Blob), ct.c_void_p,
                          ct.c_void_p, ct.c_uint32, ct.POINTER(Blob)]
    result = Blob()
    # CRYPTPROTECT_UI_FORBIDDEN. Never use the machine-wide flag.
    if not operation(ct.byref(blob(value)), None, ct.byref(blob(account)), None, None, 1, ct.byref(result)):
        raise OSError("DPAPI unavailable")
    try:
        return ct.string_at(result.data, result.size)
    finally:
        ct.windll.kernel32.LocalFree(ct.c_void_p(result.data))


class _Store:
    def __init__(self, root: Path):
        self.path = root / ".opendeo-settings"
        self.account = hashlib.sha256(os.fsencode(os.path.normcase(str(root)))).hexdigest().encode("ascii")

    def read(self):
        if not self.path.exists():
            return None
        data = self.path.read_bytes()
        if sys.platform == "darwin" and data == b"keychain-v1":
            return json.loads(_keychain(self.account, "read"))
        if sys.platform == "win32" and data.startswith(b"dpapi-v1:"):
            return json.loads(_dpapi(self.account, data[9:], protect=False))
        raise OSError("Unknown or unavailable secure storage")

    def write(self, fields):
        content = json.dumps(fields, ensure_ascii=False).encode("utf-8")
        if sys.platform == "darwin":
            data = b"keychain-v1"
        elif sys.platform == "win32":
            data = b"dpapi-v1:" + _dpapi(self.account, content, protect=True)
        else:
            raise OSError("Secure storage unavailable")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
            temp = Path(f.name)
        try:
            temp.write_bytes(data)
            if sys.platform == "darwin":
                _keychain(self.account, "write", content)
            temp.replace(self.path)
        finally:
            temp.unlink(missing_ok=True)

    def clear(self):
        if self.path.exists():
            if self.path.read_bytes() == b"keychain-v1":
                if sys.platform != "darwin":
                    raise OSError("Keychain unavailable")
                _keychain(self.account, "delete")
            self.path.unlink()


def _address(raw: str) -> str:
    url = raw.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ValueError("请检查兼容服务的地址和端口。") from None
    local = host in ("localhost", "127.0.0.1", "::1")
    if (not host or (parts.scheme != "https" and not (local and parts.scheme == "http"))
            or (host != "::1" and not re.fullmatch(r"[a-z0-9.-]+", host))
            or parts.username is not None or port == 0 or parts.netloc.endswith(":")
            or not re.fullmatch(r"[/A-Za-z0-9._~-]*", parts.path)
            or re.search(r"[\s\\?#]", url) or len(url) > 512):
        raise ValueError("请填写 HTTPS 接口地址，可包含 /v1 路径。仅本机允许 HTTP，请勿在地址中填写密钥。")
    return url


def _text(value, *, key=False):
    if not isinstance(value, str):
        raise ValueError("请检查设置中的文字字段。")
    value = value.strip()
    if key:
        if not re.fullmatch(r"[\x21-\x7e]{0,4096}", value):
            raise ValueError("请检查密钥是否完整，去掉空格和换行。")
    elif len(value) > 200 or not value.isprintable():
        raise ValueError("模型或声音编号格式不正确。")
    return value


def _draft(body, current):
    if not isinstance(body, dict):
        raise ValueError("请提交有效的模型设置。")
    if "limit" in body and "limit_cny" not in body:
        raise ValueError("预算已改用人民币，请刷新页面后重新设置。")
    cfg = {k: body.get(k, current[k]) for k in _DEFAULTS}
    if cfg["provider"] not in ("minimax", "compatible") or cfg["region"] not in ("cn", "global"):
        raise ValueError("请选择模型提供方和 MiniMax 地区。")
    for field in ("model", "fast_model", "voice_id"):
        cfg[field] = _text(cfg[field])
    if not cfg["model"]:
        raise ValueError("请填写主模型名称。")
    if not isinstance(cfg["base_url"], str):
        raise ValueError("请检查兼容服务地址。")
    cfg["base_url"] = _address(cfg["base_url"] or _DEFAULTS["base_url"])
    if any(type(cfg[k]) is not bool for k in ("voice", "asr")) or type(body.get("persist", True)) is not bool:
        raise ValueError("设置格式有误，请刷新页面后重试。")
    limit = cfg["limit_cny"]
    if type(limit) not in (int, float) or not 0 <= limit <= 1e9 or not math.isfinite(limit):
        raise ValueError("请填写有效的单次画面预算。")
    for key, endpoint in (("api_key", "base_url"), ("minimax_key", "region")):
        supplied = _text(body.get(key, ""), key=True)
        previous = current.get(key, "")
        if previous and cfg[endpoint] != current[endpoint] and (not supplied or supplied == previous):
            raise ValueError("服务地址或地区已更改，请重新填写对应的新密钥。")
        cfg[key] = supplied or previous
    if cfg["provider"] == "compatible" and not cfg["api_key"]:
        raise ValueError("请填写策划密钥，使用接口地址所属平台的 API Key。")
    if not cfg["minimax_key"]:
        if cfg["provider"] == "minimax":
            raise ValueError("请填写所选地区的 MiniMax 密钥。")
        # A planner-only connection has no provider for visual generation.
        # Require the media key whenever a positive budget is explicitly requested.
        if "limit_cny" not in body:
            cfg["limit_cny"] = 0.0
        if body.get("voice") or body.get("asr") or cfg["limit_cny"]:
            raise ValueError("请填写 MiniMax 制作密钥。只用自定义策划模型时，请关闭画面生成。")
    # Speech recognition and narration are automatic for connected media
    # accounts. Old disabled switches must not survive as invisible settings.
    cfg["voice"] = cfg["asr"] = bool(cfg["minimax_key"])

    return cfg


def _legacy(env):
    """The CLI has already loaded the optional .env. Never open or modify the file."""
    cfg = {**_DEFAULTS, "api_key": "", "minimax_key": ""}
    media_url = (env.get("MINIMAX_BASE_URL") or _MINIMAX["cn"]).rstrip("/")
    region = next((r for r, endpoint in _MINIMAX.items() if media_url == endpoint), None)
    base = env.get("VA_LLM_BASE_URL") or ""
    primary = env.get("VA_LLM_API_KEY") or ""
    if region:
        cfg.update(region=region, minimax_key=env.get("MINIMAX_API_KEY") or "")
    if primary or (base and base.rstrip("/") != media_url + "/v1"):
        # The built-in model name is only a default for MiniMax's own API.
        cfg.update(provider="compatible", model="")
        if not cfg["minimax_key"]:
            cfg.update(limit_cny=0.0, voice=False, asr=False)
        try:
            cfg.update(base_url=_address(base or cfg["base_url"]), api_key=primary)
        except ValueError:
            pass  # Never attach a key from an unsupported endpoint to a default endpoint.
    for name, variable in (("model", "VA_LLM_MODEL"), ("fast_model", "VA_LLM_FAST_MODEL"), ("voice_id", "VA_VOICE_ID")):
        if env.get(variable):
            cfg[name] = env[variable]
    return cfg


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _probe(cfg):
    compat = cfg["provider"] == "compatible"
    base = cfg["base_url"] if compat else _MINIMAX[cfg["region"]] + "/v1"
    key = cfg["api_key"] if compat else cfg["minimax_key"]
    body = {"model": cfg["model"], "messages": [{"role": "user", "content": "Reply OK."}], "max_tokens": 8}
    req = urllib.request.Request(base + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    req.add_unredirected_header("Authorization", "Bearer " + key)
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=20) as response:
            result = json.loads(response.read(65536))
        if (result.get("base_resp") or {}).get("status_code") not in (None, 0) or not result.get("choices"):
            raise ValueError
    except urllib.error.HTTPError as exc:
        raise ValueError(f"连接失败（HTTP {exc.code}）。请检查密钥和模型权限。") from None
    except Exception:
        raise ValueError("连接失败，请检查网络和模型设置。") from None
    return {"ok": True, "message": "文字对话已连通，其他功能尚未测试。"}


class Settings:
    """One active studio per process. Offline CLI children inherit the same paired values."""
    _owner = None

    def __init__(self, root):
        self._store = _Store(Path(root).resolve())
        with _LOCK:
            if Settings._owner is not None:
                Settings._owner.close()
            self._baseline = {k: os.environ.get(k) for k in _VARIABLES}
            self._overrides = set()
            Settings._owner = self
            self._reset()
            try:
                saved = self._store.read()
                if saved is not None:
                    # Never interpret an old USD amount as a yuan amount. Keep a
                    # disabled preference and let the user choose a new CNY cap.
                    old_budget = "limit" in saved and "limit_cny" not in saved
                    if old_budget:
                        saved["limit_cny"] = 0
                    self._apply(_draft(saved, _DEFAULTS), "saved")
                    if old_budget and saved["limit"]:
                        self._warning = "预算已改用人民币，请在「高级设置」重新开启画面生成。"

            except Exception:
                self._warning = "无法读取已保存的设置。请解锁电脑后重新打开工作台。"

    def _reset(self):
        self._cfg = _legacy(self._baseline)
        self._source = "environment" if any(self._baseline.values()) else "none"
        self._warning = ""
        # The chat panel and the CLI jobs both read the model from this process.
        # Only infer it for a recognized MiniMax region with no other provider.
        if (self._cfg["provider"] == "minimax" and self._cfg["minimax_key"]
                and not self._baseline["VA_LLM_MODEL"]):
            self._override(VA_LLM_MODEL=self._cfg["model"])

    def _require_active(self):
        if Settings._owner is not self:
            raise ValueError("此工作台已关闭，请重新打开。")

    def _override(self, **values):
        self._overrides.update(values)
        os.environ.update(values)

    def _apply(self, cfg, source):
        compat = cfg["provider"] == "compatible"
        # Explicit empty values prevent a child CLI's setdefault-based .env
        # fallback from pairing an old key with a newly configured service.
        self._override(VA_LLM_MODEL=cfg["model"], VA_LLM_FAST_MODEL=cfg["fast_model"],
                       VA_LLM_EFFORT="", VA_LLM_FAST_EFFORT="",
                       VA_LLM_BASE_URL=cfg["base_url"] if compat else "",
                       VA_LLM_API_KEY=cfg["api_key"] if compat else "",
                       MINIMAX_BASE_URL=_MINIMAX[cfg["region"]], MINIMAX_API_KEY=cfg["minimax_key"],
                       VA_VOICE_ID=cfg["voice_id"])
        self._cfg, self._source, self._warning = cfg, source, ""

    def read(self):
        with _LOCK:
            public = {k: self._cfg[k] for k in _DEFAULTS}
            keys = [self._cfg["api_key"], self._cfg["minimax_key"]]
            for name in ("model", "fast_model", "voice_id", "base_url"):
                if any(key and key in public[name] for key in keys):
                    public[name] = ""
            key = keys[0] if public["provider"] == "compatible" else keys[1]
            configured = bool(key and self._cfg["model"])
            return dict(public, has_api_key=bool(keys[0]), has_minimax_key=bool(keys[1]),
                        configured=configured, source=self._source, warning=self._warning)

    def save(self, body):
        with _LOCK:
            self._require_active()
            cfg = _draft(body, self._cfg)
            persist = body.get("persist", True)
            if persist:
                try:
                    self._store.write(cfg)
                except Exception:
                    raise StorageUnavailable() from None
            self._apply(cfg, "saved" if persist else "session")
            return self.read()

    def test(self, body=None):
        with _LOCK:
            self._require_active()
            cfg = _draft({} if body is None else body, self._cfg)
        return _probe(cfg)

    def clear(self):
        with _LOCK:
            self._require_active()
            try:
                self._store.clear()
            except Exception:
                raise ValueError("清除失败，请解锁系统账户后重试。") from None
            self._restore()
            self._reset()
            return self.read()

    def _restore(self):
        for k in self._overrides:
            v = self._baseline[k]
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._overrides.clear()

    def close(self):
        with _LOCK:
            if Settings._owner is self:
                self._restore()
                Settings._owner = None
