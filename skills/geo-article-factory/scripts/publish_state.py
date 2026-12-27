"""Shared article locking, atomic file writes and local publication records."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import urllib.parse

from audit_helpers import is_first_party_url, publish_url_key
from export_publish_bundle import article_profile_path, resolve_expected_url
from profile_loader import load_profile

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,95}$")

_ARTICLE_LOCKS_GUARD = threading.Lock()
_ARTICLE_LOCKS: dict[str, threading.Lock] = {}


@contextmanager
def _article_write_lock(article_dir: Path):
    """Serialize per-article optimistic-lock check + atomic write across threads and processes."""
    key = str(article_dir.resolve())
    with _ARTICLE_LOCKS_GUARD:
        tlock = _ARTICLE_LOCKS.setdefault(key, threading.Lock())
    lock_path = article_dir / ".article.lock"
    with tlock:
        fh = lock_path.open("a+b")
        locked_win = False
        locked_posix = False
        try:
            if os.name == "nt" and msvcrt is not None:
                fh.seek(0, os.SEEK_END)
                if fh.tell() == 0:
                    fh.write(b"0")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
                locked_win = True
            elif fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                locked_posix = True
            yield
        finally:
            try:
                if locked_win and msvcrt is not None:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                elif locked_posix and fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            finally:
                fh.close()


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def safe_resolve_child(base_dir: Path, *parts: str) -> Path:
    base = base_dir.resolve()
    target = (base.joinpath(*parts)).resolve()
    if target != base and not target.is_relative_to(base):
        raise ValueError("Path escapes allowed workspace sandbox")
    return target


def read_json_if_exists(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _validate_http_url(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        return ""
    parsed = urllib.parse.urlparse(u)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid live URL (expected http/https): {u!r}")
    return u


def update_article_publish_state(article_dir: Path, payload: dict, *, confirmation: dict | None = None) -> dict:
    """Safely record publishing status, locked live URLs, and notes in state.json['publish']."""
    state_path = article_dir / "state.json"
    state = read_json_if_exists(state_path, None)
    if not isinstance(state, dict):
        raise FileNotFoundError("state.json not found")

    status = str(payload.get("status") or "unpublished").strip()
    if status not in ("unpublished", "scheduled", "published", "needs_refresh"):
        raise ValueError("status must be unpublished, scheduled, published, or needs_refresh")

    live_urls_in = payload.get("live_urls")
    live_urls: dict[str, str] = {}
    if isinstance(live_urls_in, dict):
        for lang, raw_u in live_urls_in.items():
            lk = str(lang or "").strip()
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,16}", lk):
                continue
            cleaned = _validate_http_url(raw_u)
            if cleaned:
                live_urls[lk] = cleaned

    existing = state.get("publish") if isinstance(state.get("publish"), dict) else {}
    # Preserve existing published_at when editing notes/URLs on an already-published article
    explicit_pub_at = str(payload.get("published_at") or "").strip()
    if explicit_pub_at:
        pub_at = explicit_pub_at
    elif existing.get("published_at"):
        pub_at = str(existing["published_at"])
    elif status == "published":
        pub_at = now_iso()
    else:
        pub_at = ""

    slug = str(state.get("slug") or article_dir.name).strip().lower()
    profile = {}
    if status == "published":
        profile = load_profile(state.get("site") or state.get("profile_id"), workspace=article_dir.parent.parent,
                               profile_path=article_profile_path(state))
    langs = state.get("languages", profile.get("languages", list(live_urls)))
    url_keys = {publish_url_key(url) for url in live_urls.values()}
    computed_slug_verified = bool(slug and langs and set(live_urls) == set(langs)
                                  and "" not in url_keys and len(url_keys) == len(langs))
    if computed_slug_verified:
        for lang, url in live_urls.items():
            parsed = urllib.parse.urlsplit(url)
            expected = resolve_expected_url(state, profile, slug, lang)
            if (not parsed.hostname or parsed.username is not None
                    or (not expected and slug not in parsed.path.strip("/").lower().split("/"))
                    or (expected and expected != url)
                    or (not expected and profile.get("site_url") and not is_first_party_url(url, profile["site_url"]))):
                computed_slug_verified = False
                break
    if status == "published" and not computed_slug_verified:
        raise ValueError("Check the live URL for every article language and the locked slug.")

    # A manual change to the recorded release invalidates any prior CMS confirmation.
    if status != existing.get("status") or live_urls != existing.get("live_urls") or pub_at != existing.get("published_at"):
        existing.pop("confirmation", None)
    if confirmation is not None:
        existing["confirmation"] = confirmation

    state["publish"] = {
        **existing,
        "status": status,
        "live_urls": live_urls,
        "published_at": pub_at,
        "slug_verified": computed_slug_verified,
        "notes": str(payload.get("notes") or "").strip()[:1000],
        "updated_at": now_iso(),
    }
    atomic_write_text(state_path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    return state["publish"]
