#!/usr/bin/env python3
"""Silent, 24h-cached update checker for geo-article-factory-skill.

Pure Python 3.9+ stdlib, non-blocking option for workbench, offline-safe,
and automatically disabled in CI or when GEO_FACTORY_NO_UPDATE_CHECK=1.
"""
from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
sys.path.insert(0, str(SCRIPTS_DIR))

from runtime_env import configure_utf8_stdio  # noqa: E402

configure_utf8_stdio()

DEFAULT_REPO = "yucben/geo-article-factory-skill"
DEFAULT_REMOTE_URL = f"https://raw.githubusercontent.com/{DEFAULT_REPO}/main/skills/geo-article-factory/version.json"
DEFAULT_RELEASE_URL = f"https://github.com/{DEFAULT_REPO}/releases"
CACHE_FILENAME = ".geo-update-check.json"
DEFAULT_TTL_SEC = 86400
OFFLINE_TTL_SEC = 1800
DEFAULT_TIMEOUT_SEC = 2.0
MAX_RESPONSE_BYTES = 65536
MAX_REDIRECTS = 3
MAX_SEMVER_LEN = 64

# Strict SemVer 2.0.0 (optional leading 'v'): no leading zeros on numeric core or numeric prerelease identifiers
_NUM_ID = r"(?:0|[1-9][0-9]*)"
_PRE_ID = r"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
_BUILD_ID = r"[0-9A-Za-z-]+"
SEMVER_RE = re.compile(
    rf"^v?({_NUM_ID})\.({_NUM_ID})\.({_NUM_ID})(?:-({_PRE_ID}(?:\.{_PRE_ID})*))?(?:\+{_BUILD_ID}(?:\.{_BUILD_ID})*)?$",
    re.ASCII,
)

_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_KEYS: set[str] = set()


def parse_semver(version: str) -> tuple[int, int, int, int, tuple[tuple[int, Any], ...]] | None:
    """Parse strict SemVer 2.0.0 string into a sortable tuple where release > prerelease."""
    s = str(version or "").strip()
    if not s or len(s) > MAX_SEMVER_LEN:
        return None
    m = SEMVER_RE.fullmatch(s)
    if not m:
        return None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre = m.group(4)
    if not pre:
        return (major, minor, patch, 1, ())
    pre_parts: list[tuple[int, Any]] = []
    for part in pre.split("."):
        if part.isascii() and part.isdigit():
            pre_parts.append((0, int(part)))
        else:
            pre_parts.append((1, part))
    return (major, minor, patch, 0, tuple(pre_parts))


def is_newer_version(latest: str, current: str) -> bool:
    p_latest = parse_semver(latest)
    p_current = parse_semver(current)
    if p_latest is None or p_current is None:
        return False
    return p_latest > p_current


def _safe_https_url(raw: Any, fallback: str = DEFAULT_RELEASE_URL) -> str:
    s = str(raw or "").strip()
    if not s or any(ch.isspace() for ch in s):
        return fallback
    try:
        parsed = urlparse(s)
        _ = parsed.port  # trigger ValueError on malformed ports
    except ValueError:
        return fallback
    if parsed.scheme != "https" or not parsed.hostname:
        return fallback
    return s


def _is_disallowed_ip_literal(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _is_loopback_http_url(url: str) -> bool:
    s = str(url or "").strip()
    if not s or any(ch.isspace() for ch in s):
        return False
    try:
        parsed = urlparse(s)
        _ = parsed.port
    except ValueError:
        return False
    return parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")


def _is_allowed_fetch_url(url: str, *, allow_loopback: bool = False) -> bool:
    s = str(url or "").strip()
    if not s or any(ch.isspace() for ch in s):
        return False
    try:
        parsed = urlparse(s)
        _ = parsed.port
    except ValueError:
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False
    if parsed.scheme == "http":
        return allow_loopback and host in ("127.0.0.1", "localhost")
    if parsed.scheme == "https":
        if host in ("localhost",) or host.endswith(".local") or _is_disallowed_ip_literal(host):
            return False
        return True
    return False


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every redirect hop against the fetch URL policy and cap hops."""

    def __init__(self, *, allow_loopback: bool = False, max_redirects: int = MAX_REDIRECTS) -> None:
        super().__init__()
        self._allow_loopback = allow_loopback
        self._max_redirects = max_redirects
        self._hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        self._hops += 1
        if self._hops > self._max_redirects:
            raise urllib.error.URLError("Too many redirects")
        resolved = urljoin(req.full_url, str(newurl or "").strip())
        if not _is_allowed_fetch_url(resolved, allow_loopback=self._allow_loopback):
            raise urllib.error.URLError("Blocked redirect to disallowed URL")
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _sanitize_highlights(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        cleaned = " ".join(item.split()).strip()
        if cleaned:
            out.append(cleaned[:160])
        if len(out) >= 5:
            break
    return out


def _sanitize_repo(raw: Any) -> str:
    s = str(raw or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", s):
        return s
    return DEFAULT_REPO


def _build_update_commands(repo: str, latest: str, current: str) -> dict[str, str]:
    if not is_newer_version(latest, current):
        return {}
    return {
        "npx_skills": f"npx skills add {repo}\nnpx skills add yucben/anti-defensive-copy-skill",
        "agent_prompt": (
            f"请帮我把 geo-article-factory Skill 从 v{current} 安全升级到 v{latest}"
            f"（仓库 https://github.com/{repo}）。先核对本地改动，更新或补齐 "
            "skills/setup-geo-factory-skill、skills/geo-article-factory、"
            "skills/geo-topic-planner、skills/geo-cms-publisher 目录；"
            "若已使用本地工作台，同步迁移或更新同级的 skills/geo-workbench 目录。"
            "保留本地定制、profiles/、articles/、knowledge-bases/ 和 .geo-factory-local.json。"
            "同时从 https://github.com/yucben/anti-defensive-copy-skill 安装或更新同级的 "
            "anti-defensive-copy。运行 doctor.py --offline，确认 installation_complete=true。"
        ),
    }


def read_local_version(skill_dir: Path | None = None) -> dict[str, Any]:
    sdir = (skill_dir or SKILL_DIR).resolve()
    version_file = sdir / "version.json"
    if version_file.is_file():
        try:
            data = json.loads(version_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and parse_semver(str(data.get("version") or "")):
                repo = _sanitize_repo(data.get("repo"))
                return {
                    "version": str(data["version"]).strip().lstrip("v"),
                    "released_at": str(data.get("released_at") or "").strip(),
                    "repo": repo,
                    "release_url": _safe_https_url(data.get("release_url"), f"https://github.com/{repo}/releases"),
                    "highlights": _sanitize_highlights(data.get("highlights")),
                }
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass

    pkg_file = sdir / "package.json"
    if pkg_file.is_file():
        try:
            pkg = json.loads(pkg_file.read_text(encoding="utf-8"))
            if isinstance(pkg, dict) and parse_semver(str(pkg.get("version") or "")):
                return {
                    "version": str(pkg["version"]).strip().lstrip("v"),
                    "released_at": "",
                    "repo": DEFAULT_REPO,
                    "release_url": DEFAULT_RELEASE_URL,
                    "highlights": [],
                }
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass

    return {
        "version": "0.0.0",
        "released_at": "",
        "repo": DEFAULT_REPO,
        "release_url": DEFAULT_RELEASE_URL,
        "highlights": [],
    }


def _network_disabled_by_env(explicit_remote_url: str) -> bool:
    opt_out = os.environ.get("GEO_FACTORY_NO_UPDATE_CHECK", "").strip().lower()
    if opt_out in ("1", "true", "yes", "on"):
        return True
    if explicit_remote_url or os.environ.get("GEO_FACTORY_VERSION_URL", "").strip():
        return False
    ci_val = os.environ.get("CI", "").strip().lower()
    gha_val = os.environ.get("GITHUB_ACTIONS", "").strip().lower()
    return ci_val in ("1", "true", "yes") or gha_val == "true"


def _read_cache(cache_path: Path) -> dict[str, Any] | None:
    if not cache_path.is_file():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    return None


def _write_cache_atomic(cache_path: Path, payload: dict[str, Any]) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(prefix=".geo-update-", suffix=".tmp", dir=str(cache_path.parent))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
                f.flush()
            os.replace(tmp_name, cache_path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    except OSError:
        pass


def _fetch_remote_manifest(url: str, timeout_sec: float = DEFAULT_TIMEOUT_SEC) -> dict[str, Any] | None:
    allow_loopback = _is_loopback_http_url(url)
    if not _is_allowed_fetch_url(url, allow_loopback=allow_loopback):
        return None
    budget = max(0.2, float(timeout_sec))
    deadline = time.monotonic() + budget
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "geo-article-factory-version-check/1.0",
                "Accept": "application/json",
            },
            method="GET",
        )
        opener = urllib.request.build_opener(_SafeRedirectHandler(allow_loopback=allow_loopback))
        with opener.open(req, timeout=budget) as resp:
            status = getattr(resp, "status", 200)
            if status != 200:
                return None
            chunks: list[bytes] = []
            total = 0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                raw_sock = getattr(getattr(resp, "fp", None), "raw", None)
                sock = getattr(raw_sock, "_sock", None)
                if sock is not None and hasattr(sock, "settimeout"):
                    try:
                        sock.settimeout(remaining)
                    except OSError:
                        pass
                chunk = resp.read(min(8192, MAX_RESPONSE_BYTES - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_RESPONSE_BYTES:
                    return None
                chunks.append(chunk)
            data = json.loads(b"".join(chunks).decode("utf-8", errors="replace"))
    except (OSError, urllib.error.URLError, http.client.HTTPException, ValueError, TypeError, json.JSONDecodeError):
        return None

    if not isinstance(data, dict):
        return None
    latest = str(data.get("version") or "").strip().lstrip("v")
    if not parse_semver(latest):
        return None
    repo = _sanitize_repo(data.get("repo"))
    return {
        "latest": latest,
        "released_at": str(data.get("released_at") or "").strip()[:32],
        "repo": repo,
        "release_url": _safe_https_url(data.get("release_url"), f"https://github.com/{repo}/releases"),
        "highlights": _sanitize_highlights(data.get("highlights")),
    }


def _iso_utc_now(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _refresh_cache_sync(cache_path: Path, url: str, timeout_sec: float) -> dict[str, Any] | None:
    now = time.time()
    remote = _fetch_remote_manifest(url, timeout_sec=timeout_sec)
    if remote is not None:
        entry = {
            **remote,
            "remote_url": url,
            "checked_at": _iso_utc_now(now),
            "checked_at_ts": now,
            "status": "ok",
        }
        _write_cache_atomic(cache_path, entry)
        return entry

    # Preserve previous known latest for the same remote URL if offline, with shorter backoff
    prev_raw = _read_cache(cache_path) or {}
    prev = prev_raw if str(prev_raw.get("remote_url") or "") == url else {}
    prev_latest = str(prev.get("latest") or "").strip().lstrip("v")
    if not parse_semver(prev_latest):
        prev_latest = ""
    fallback_entry = {
        "latest": prev_latest,
        "released_at": str(prev.get("released_at") or "").strip()[:32],
        "repo": _sanitize_repo(prev.get("repo")),
        "release_url": _safe_https_url(prev.get("release_url")),
        "highlights": _sanitize_highlights(prev.get("highlights")),
        "remote_url": url,
        "checked_at": _iso_utc_now(now),
        "checked_at_ts": now,
        "status": "offline",
    }
    _write_cache_atomic(cache_path, fallback_entry)
    return None


def _spawn_background_refresh(cache_path: Path, url: str, timeout_sec: float) -> bool:
    key = f"{cache_path.resolve()}::{url}"
    with _INFLIGHT_LOCK:
        if key in _INFLIGHT_KEYS:
            return True
        _INFLIGHT_KEYS.add(key)

    def _worker() -> None:
        try:
            _refresh_cache_sync(cache_path, url, timeout_sec)
        finally:
            with _INFLIGHT_LOCK:
                _INFLIGHT_KEYS.discard(key)

    t = threading.Thread(target=_worker, name="geo-version-check", daemon=True)
    t.start()
    return True


def _build_result(
    local: dict[str, Any],
    cache_entry: dict[str, Any] | None,
    *,
    from_cache: bool,
    checking: bool,
    disabled: bool,
    status_override: str | None = None,
) -> dict[str, Any]:
    current = local["version"]
    entry = cache_entry if isinstance(cache_entry, dict) else {}
    repo = _sanitize_repo(entry.get("repo") or local.get("repo"))
    latest_raw = str(entry.get("latest") or "").strip().lstrip("v")
    has_known_latest = parse_semver(latest_raw) is not None
    latest = latest_raw if has_known_latest else current
    has_update = is_newer_version(latest, current) if has_known_latest else False
    release_url = _safe_https_url(
        entry.get("release_url") or local.get("release_url"),
        f"https://github.com/{repo}/releases",
    )
    highlights = _sanitize_highlights(entry.get("highlights")) if has_update else []
    released_at = str(entry.get("released_at") or "").strip() if has_update else str(local.get("released_at") or "")
    entry_status = str(entry.get("status") or "").strip()
    if status_override is not None:
        status = status_override
    elif checking:
        status = "checking"
    elif disabled:
        status = "ok" if (has_known_latest and entry_status == "ok") else "disabled"
    elif has_known_latest and entry_status == "ok":
        status = "ok"
    else:
        status = "offline"

    return {
        "current": current,
        "latest": latest,
        "has_update": has_update,
        "status": status,
        "released_at": released_at,
        "repo": repo,
        "release_url": release_url,
        "highlights": highlights,
        "checked_at": str(entry.get("checked_at") or ""),
        "from_cache": from_cache,
        "checking": checking,
        "disabled": disabled,
        "update_commands": _build_update_commands(repo, latest, current),
    }


def check_for_update(
    workspace: Path,
    *,
    allow_network: bool = True,
    background: bool = False,
    force: bool = False,
    remote_url: str = "",
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    ttl_sec: int = DEFAULT_TTL_SEC,
    skill_dir: Path | None = None,
) -> dict[str, Any]:
    local = read_local_version(skill_dir=skill_dir)
    try:
        ws = workspace.expanduser().resolve()
        cache_path = ws / CACHE_FILENAME
        effective_url = (remote_url or os.environ.get("GEO_FACTORY_VERSION_URL") or DEFAULT_REMOTE_URL).strip()
        disabled = (not allow_network) or _network_disabled_by_env(remote_url)

        cached = _read_cache(cache_path)
        matching_cached = cached if (cached and str(cached.get("remote_url") or "") == effective_url) else None
        now = time.time()
        cache_fresh = False
        if matching_cached and not force:
            try:
                checked_ts = float(matching_cached.get("checked_at_ts") or 0)
            except (TypeError, ValueError):
                checked_ts = 0.0
            age = now - checked_ts
            effective_ttl = (
                min(max(1, int(ttl_sec)), OFFLINE_TTL_SEC)
                if matching_cached.get("status") == "offline"
                else max(1, int(ttl_sec))
            )
            cache_fresh = math.isfinite(checked_ts) and checked_ts > 0 and 0.0 <= age < effective_ttl

        if cache_fresh:
            return _build_result(local, matching_cached, from_cache=True, checking=False, disabled=disabled)

        if disabled:
            return _build_result(
                local,
                matching_cached,
                from_cache=bool(matching_cached),
                checking=False,
                disabled=True,
            )

        if background:
            _spawn_background_refresh(cache_path, effective_url, timeout_sec)
            return _build_result(
                local,
                matching_cached,
                from_cache=bool(matching_cached),
                checking=True,
                disabled=False,
                status_override="checking",
            )

        fresh = _refresh_cache_sync(cache_path, effective_url, timeout_sec)
        if fresh is not None:
            return _build_result(local, fresh, from_cache=False, checking=False, disabled=False, status_override="ok")
        return _build_result(
            local,
            matching_cached,
            from_cache=bool(matching_cached),
            checking=False,
            disabled=False,
            status_override="offline",
        )
    except Exception:  # noqa: BLE001 — update check must never abort doctor or workbench
        return _build_result(
            local,
            None,
            from_cache=False,
            checking=False,
            disabled=not allow_network,
            status_override="offline",
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Check if a newer version of geo-article-factory-skill is available.")
    parser.add_argument("--workspace", default=".", help="Workspace directory for 24h cache file")
    parser.add_argument("--force", action="store_true", help="Bypass 24h cache and check immediately")
    parser.add_argument("--offline", action="store_true", help="Do not perform network requests; return local/cached info only")
    parser.add_argument("--remote-url", default="", help="Override version.json URL (https:// or local loopback for testing)")
    args = parser.parse_args()

    result = check_for_update(
        Path(args.workspace),
        allow_network=not args.offline,
        force=args.force,
        remote_url=args.remote_url,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
