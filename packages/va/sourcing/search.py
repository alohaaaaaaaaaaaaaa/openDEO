"""Retrieve freely licensed images and video clips.

Sources: Wikimedia Commons (images + video) and Openverse (images). Every
candidate carries its license, author and source page so the film can show
attribution. Only licenses that allow editing and commercial use are kept;
ND (no derivatives) and NC (non-commercial) are dropped, because cutting a
clip into a video is a derivative and a published video may be monetized.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

UA = "openDEO/0.4 (media search)"

# Normalized license -> attribution required. Anything else is rejected.
ALLOWED = {
    "cc0": False,
    "pdm": False,           # public domain mark
    "public domain": False,
    "cc by": True,
    "cc by-sa": True,
}


@dataclass
class Candidate:
    source: str            # commons | openverse
    kind: str              # image | video
    title: str
    url: str               # direct media URL (or a sized thumbnail for images)
    page: str              # human-readable source page
    license: str           # normalized, e.g. "cc by-sa"
    license_version: str
    author: str
    width: int = 0
    height: int = 0
    duration_s: float = 0.0
    preview: str = ""      # small image for ranking (Commons: standard 500px thumbnail)
    score: float = 0.0     # relevance, filled by rank()
    extra: dict = field(default_factory=dict)

    @property
    def needs_attribution(self) -> bool:
        return ALLOWED.get(self.license, True)

    def attribution(self) -> str:
        """Short credit line for the on-screen source chip."""
        if not self.needs_attribution:
            return f"{self.author or '佚名'} · 公有领域" if self.author else "公有领域"
        ver = f" {self.license_version}" if self.license_version else ""
        return f"{self.author or '佚名'} · {self.license.upper()}{ver}"

    def to_dict(self) -> dict:
        return asdict(self) | {"attribution": self.attribution()}


def normalize_license(raw: str) -> tuple[str, str] | None:
    """'CC BY-SA 4.0' / 'by-sa' / 'Public domain' -> ('cc by-sa', '4.0'); None if not allowed."""
    text = (raw or "").strip().lower().replace("_", " ")
    if not text:
        return None
    if "nc" in re.split(r"[\s\-]+", text) or "nd" in re.split(r"[\s\-]+", text):
        return None
    found = re.search(r"\d\.\d", text)
    version = found.group(0) if found else ""
    if text in ("cc0", "cc-zero", "cc zero") or text.startswith("cc0"):
        return "cc0", ""
    if text.startswith(("pd", "public domain")) or "public domain" in text:
        return "public domain", ""
    core = re.sub(r"\d\.\d.*$", "", text).replace("cc ", "").replace("cc-", "").strip(" -")
    core = core.replace(" ", "-")
    if core in ("by", "by-sa"):
        return f"cc {core}", version
    return None


# A source that cannot be reached (DNS failure, connect timeout) is paused after a
# couple of failures, so one blocked host does not cost minutes on every search. The
# pause expires: a host that was down for a minute is tried again later in the same
# run. Rate limits (429/503) are not counted: those recover on their own.
_DOWN: dict[str, int] = {}
_DOWN_SINCE: dict[str, float] = {}
DOWN_AFTER = 2
DOWN_COOLDOWN_SEC = 120


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc


def source_down(url: str) -> bool:
    host = _host(url)
    if _DOWN.get(host, 0) < DOWN_AFTER:
        return False
    if time.time() - _DOWN_SINCE.get(host, 0) > DOWN_COOLDOWN_SEC:
        _DOWN[host] = DOWN_AFTER - 1  # one more failure pauses it again; a success clears it
        return False
    return True


def unreachable() -> list[str]:
    """Hosts paused right now (for telling an agent not to plan on them)."""
    return sorted(h for h, n in _DOWN.items() if n >= DOWN_AFTER
                  and time.time() - _DOWN_SINCE.get(h, 0) <= DOWN_COOLDOWN_SEC)


def _get(url: str, timeout: int = 15) -> dict:
    if source_down(url):
        raise RuntimeError(f"search failed: {_host(url)} unreachable earlier in this run, skipped")
    last: Exception | None = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            _DOWN.pop(_host(url), None)
            return data
        except urllib.error.HTTPError as exc:
            last = exc
            retry = exc.headers.get("Retry-After") if exc.code in (429, 503) else None
            time.sleep(float(retry) if retry and retry.isdigit() else 3 * 2 ** attempt)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last = exc
            if not isinstance(exc, json.JSONDecodeError):
                _DOWN[_host(url)] = _DOWN.get(_host(url), 0) + 1
                _DOWN_SINCE[_host(url)] = time.time()
                if source_down(url):
                    break  # unreachable: stop retrying now, and skip this host from here on
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"search failed: {last}")


def _strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text or "")).strip()


def search_commons(query: str, kind: str = "image", limit: int = 10, min_width: int = 1000) -> list[Candidate]:
    filetype = "bitmap" if kind == "image" else "video"
    params = {
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": "6",
        "gsrsearch": f"{query} filetype:{filetype}", "gsrlimit": str(min(50, limit * 3)),
        "prop": "imageinfo", "iiprop": "url|extmetadata|size|mime",
        "iiurlwidth": "1920" if kind == "image" else "500",  # videos: a 500px poster frame for ranking
        # Commons only serves standard thumbnail widths (500, 960, 1920 ...); others are rejected
    }
    data = _get("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(params))
    pages = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    out: list[Candidate] = []
    for p in pages:
        ii = (p.get("imageinfo") or [{}])[0]
        meta = ii.get("extmetadata") or {}
        lic = normalize_license((meta.get("LicenseShortName") or {}).get("value", ""))
        if lic is None:
            continue
        width = int(ii.get("width") or 0)
        if width and width < min_width:
            continue
        mime = ii.get("mime") or ""
        if kind == "image" and mime not in ("image/jpeg", "image/png"):
            continue
        if kind == "video" and not mime.startswith("video/"):
            continue
        out.append(Candidate(
            source="commons", kind=kind, title=p["title"].removeprefix("File:"),
            url=(ii.get("thumburl") if kind == "image" else None) or ii.get("url", ""),
            page=ii.get("descriptionurl", ""), license=lic[0], license_version=lic[1],
            author=_strip_html((meta.get("Artist") or {}).get("value", ""))[:80],
            width=width, height=int(ii.get("height") or 0),
            duration_s=float(ii.get("duration") or 0),
            preview=_commons_thumb(ii.get("thumburl") or "", 500) if kind == "image" else (ii.get("thumburl") or ""),
            extra={"description": _strip_html((meta.get("ImageDescription") or {}).get("value", ""))[:300]},
        ))
        if len(out) >= limit:
            break
    return out


def _commons_thumb(thumburl: str, width: int) -> str:
    """Rewrite a Commons thumbnail URL ('.../1920px-Name.jpg') to another standard width."""
    return re.sub(r"/(\d+)px-", f"/{width}px-", thumburl, count=1) if thumburl else ""


def fetch(url: str, timeout: int = 120) -> bytes:
    """GET with a polite User-Agent; on 429/503 wait and retry (Wikimedia rate-limits bursts)."""
    last: Exception | None = None
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code not in (429, 503):
                raise
            retry = exc.headers.get("Retry-After")
            time.sleep(float(retry) if retry and retry.isdigit() else 5 * 2 ** attempt)
        except (urllib.error.URLError, TimeoutError) as exc:
            last = exc
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"download failed: {last}")


def search_openverse(query: str, limit: int = 10, min_width: int = 1000) -> list[Candidate]:
    params = {"q": query, "license_type": "commercial,modification", "page_size": str(min(20, limit * 2))}
    data = _get("https://api.openverse.org/v1/images/?" + urllib.parse.urlencode(params))
    out: list[Candidate] = []
    for r in data.get("results") or []:
        lic = normalize_license(f"{r.get('license', '')} {r.get('license_version', '')}")
        if lic is None or int(r.get("width") or 0) < min_width:
            continue
        out.append(Candidate(
            source="openverse", kind="image", title=r.get("title") or "",
            url=r.get("url") or "", page=r.get("foreign_landing_url") or "",
            license=lic[0], license_version=lic[1], author=(r.get("creator") or "")[:80],
            width=int(r.get("width") or 0), height=int(r.get("height") or 0),
            preview=r.get("thumbnail") or "",
            extra={"provider": r.get("provider"), "tags": [t.get("name") for t in r.get("tags") or []][:10]},
        ))
        if len(out) >= limit:
            break
    return out


def search(query: str, kind: str = "image", limit: int = 10, errors: list[str] | None = None) -> list[Candidate]:
    """Commons first (has both images and video); Openverse adds more images.

    A source that fails (rate limit, network) is skipped, and the reason is
    appended to `errors` so callers can tell "nothing exists" from "search broke"."""
    found: list[Candidate] = []
    sources = [("commons", lambda: search_commons(query, kind, limit))]
    if kind == "image":
        sources.append(("openverse", lambda: search_openverse(query, limit)))
    for name, fn in sources:
        try:
            found += fn()
        except RuntimeError as exc:
            if errors is not None:
                errors.append(f"{name}: {exc}"[:160])
    seen, unique = set(), []
    for c in found:
        key = c.url.split("?")[0]
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique[: limit * 2]


MIN_VIDEO_SEC = 1.0


def download(c: Candidate, out_dir: Path, max_video_sec: float = 30.0) -> Path:
    """Download a candidate. Videos are trimmed to `max_video_sec` and re-encoded to mp4."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w.-]+", "_", c.title)[:60].rsplit(".", 1)[0] or "asset"
    raw = out_dir / f"{stem}.download"
    raw.write_bytes(fetch(c.url, timeout=300))
    if c.kind == "image":
        target = out_dir / f"{stem}.jpg"
        from PIL import Image

        with Image.open(raw) as img:
            img.convert("RGB").save(target, "JPEG", quality=90)
    else:
        from va.media.ffmpeg import ffmpeg

        target = out_dir / f"{stem}.mp4"
        ffmpeg(["-i", str(raw), "-t", f"{max_video_sec:.1f}", "-vf", "scale='min(1920,iw)':-2", "-an",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", str(target)])
        from va.media.probe import probe

        seconds = probe(target).duration_ticks / 90_000
        if seconds < MIN_VIDEO_SEC:
            # seen on Commons: a webm that decodes to one frame; treat it as a failed download
            raw.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            raise ValueError(f"downloaded video is {seconds:.2f}s long; skipped")
    raw.unlink(missing_ok=True)
    (out_dir / f"{stem}.rights.json").write_text(json.dumps(c.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return target
