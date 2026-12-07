#!/usr/bin/env python3
"""Fetch a site's live (or local) sitemap.xml into profiles/<site-id>/sitemap-links.json.

Keeps auto-crawled site URLs completely separate from human-curated profile.json.
profile_loader.py & profile_loader.mjs merge both automatically at runtime.
Enforces SSRF/origin validation on child sitemaps and preserves existing cache on error.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urljoin, urlparse
import urllib.request
import xml.etree.ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from net_safety import safe_urlopen, validate_http_url  # noqa: E402
from profile_loader import load_profile  # noqa: E402
from runtime_env import configure_utf8_stdio  # noqa: E402

configure_utf8_stdio()

ASSET_EXT_RE = re.compile(r"\.(?:png|jpe?g|webp|gif|svg|ico|pdf|xml|zip|css|js|woff2?)$", re.I)
DEFAULT_ARTICLE_SLUG_RE = re.compile(r"/(?:guides|news|blog|articles)/([a-z0-9][a-z0-9-]{1,120})/?$", re.I)
USER_AGENT = "Mozilla/5.0 (compatible; GeoArticleFactory/2.0; +https://github.com/yucben/geo-article-factory-skill)"


def _host_matches_origin(url: str, allowed_host: str) -> bool:
    if not allowed_host:
        return True
    h = (urlparse(url).hostname or "").lower()
    return bool(h) and (h == allowed_host or h.endswith("." + allowed_host))


def _fetch_xml(url: str, timeout: int, allow_private: bool = False) -> str:
    validate_http_url(url, allow_private=allow_private)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/xml,text/xml,*/*"})
    with safe_urlopen(req, timeout=timeout, allow_private=allow_private) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_sitemap_xml(
    xml_text: str,
    base_url: str = "",
    timeout: int = 20,
    depth: int = 0,
    allow_private: bool = False,
    allowed_host: str = "",
) -> list[str]:
    """Parse urlset or sitemapindex XML into a deduplicated list of page URLs.

    Raises RuntimeError if any child sitemap fails validation, fetch, or XML parsing.
    """
    root = ET.fromstring(xml_text)
    root_tag = root.tag.split("}")[-1].lower()
    origin_host = allowed_host.lower() if allowed_host else (
        (urlparse(base_url).hostname or "").lower() if base_url.startswith(("http://", "https://")) else ""
    )
    urls: list[str] = []

    if root_tag == "sitemapindex":
        if depth >= 2:
            raise RuntimeError("Sitemap index recursion depth exceeded (max 2)")
        child_locs: list[str] = []
        for elem in root.iter():
            if elem.tag.split("}")[-1].lower() == "loc" and elem.text:
                child_locs.append(elem.text.strip())
        if not child_locs:
            raise RuntimeError("Sitemap index contains no child <loc> entries")
        failures: list[str] = []
        for child_url in child_locs[:20]:
            try:
                validate_http_url(child_url, allow_private=allow_private)
                if origin_host and not _host_matches_origin(child_url, origin_host):
                    raise ValueError(f"Child sitemap '{child_url}' escapes origin host '{origin_host}'")
                child_xml = _fetch_xml(child_url, timeout, allow_private=allow_private)
                urls.extend(
                    parse_sitemap_xml(
                        child_xml,
                        child_url,
                        timeout=timeout,
                        depth=depth + 1,
                        allow_private=allow_private,
                        allowed_host=origin_host,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{child_url}: {exc}")
        if failures:
            raise RuntimeError("Failed to fetch/parse child sitemap(s): " + "; ".join(failures))
        return list(dict.fromkeys(urls))

    for elem in root.iter():
        if elem.tag.split("}")[-1].lower() == "loc" and elem.text:
            u = elem.text.strip()
            if u.startswith(("http://", "https://")):
                parsed = urlparse(u)
                if origin_host and not _host_matches_origin(u, origin_host):
                    continue
                if not ASSET_EXT_RE.search(parsed.path or ""):
                    urls.append(u)
    return list(dict.fromkeys(urls))


def extract_published_slugs(urls: list[str], profile: dict) -> list[str]:
    """Extract already-published article slugs using article_url_template or standard path heuristics."""
    templates = profile.get("article_url_template") or {}
    patterns: list[re.Pattern[str]] = []
    for tpl in templates.values():
        if "{slug}" in tpl:
            escaped = re.escape(tpl).replace(r"\{slug\}", r"([a-z0-9][a-z0-9-]{1,120})")
            patterns.append(re.compile(f"^{escaped}$", re.I))

    slugs: list[str] = []
    for u in urls:
        matched = False
        for pat in patterns:
            m = pat.match(u)
            if m:
                slugs.append(m.group(1).lower())
                matched = True
                break
        if not matched and not patterns:
            m2 = DEFAULT_ARTICLE_SLUG_RE.search(urlparse(u).path or "")
            if m2:
                slugs.append(m2.group(1).lower())
    return sorted(set(slugs))


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync live/local sitemap.xml into profiles/<site-id>/sitemap-links.json.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    parser.add_argument("--site", "--profile", dest="site", required=True, help="Site profile ID")
    parser.add_argument("--sitemap-url", default="", help="Override sitemap URL (defaults to <site_url>/sitemap.xml)")
    parser.add_argument("--sitemap-file", default="", help="Optional local sitemap.xml file (for offline sync/testing)")
    parser.add_argument("--allow-private-network", action="store_true", help="Allow fetching localhost/private network sitemaps")
    parser.add_argument("--timeout", type=int, default=20)
    args = parser.parse_args()

    ws = Path(args.workspace).expanduser().resolve()
    profile = load_profile(args.site.strip().lower(), workspace=ws)
    profile_dir = Path(profile["_meta"]["profile_dir"])
    if profile["_meta"]["scope"] == "builtin":
        # Never mutate built-in skill starter profiles; write workspace overlay into workspace/profiles/<id>/
        profile_dir = ws / "profiles" / profile["id"]
        profile_dir.mkdir(parents=True, exist_ok=True)

    primary_host = (urlparse(profile.get("site_url") or "").hostname or "").lower()

    try:
        if args.sitemap_file:
            src_path = Path(args.sitemap_file).expanduser().resolve()
            if not src_path.is_file():
                print(f"ERROR: Local sitemap file not found: {src_path}", file=sys.stderr)
                return 2
            source_label = str(src_path)
            xml_text = src_path.read_text(encoding="utf-8", errors="replace")
        else:
            sitemap_url = args.sitemap_url.strip()
            if not sitemap_url:
                site_url = (profile.get("site_url") or "").strip()
                if not site_url:
                    print("ERROR: Profile has no site_url; pass --sitemap-url or --sitemap-file.", file=sys.stderr)
                    return 2
                sitemap_url = urljoin(site_url.rstrip("/") + "/", "sitemap.xml")
            source_label = sitemap_url
            xml_text = _fetch_xml(sitemap_url, args.timeout, allow_private=args.allow_private_network)

        urls = parse_sitemap_xml(
            xml_text,
            base_url=source_label,
            timeout=args.timeout,
            allow_private=args.allow_private_network,
            allowed_host=primary_host,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: Sitemap sync failed (existing cache preserved): {exc}", file=sys.stderr)
        return 1

    published_slugs = extract_published_slugs(urls, profile)

    cache_path = profile_dir / "sitemap-links.json"
    payload = {
        "site_id": profile["id"],
        "synced_at": datetime.now().isoformat(timespec="seconds"),
        "source_url": source_label,
        "url_count": len(urls),
        "published_slug_count": len(published_slugs),
        "published_slugs": published_slugs,
        "urls": urls,
    }
    _atomic_write_json(cache_path, payload)
    print(json.dumps({
        "status": "ok",
        "site_id": profile["id"],
        "cache_path": str(cache_path),
        "source_url": source_label,
        "url_count": len(urls),
        "published_slug_count": len(published_slugs),
        "published_slugs": published_slugs[:30],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
