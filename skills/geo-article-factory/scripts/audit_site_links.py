#!/usr/bin/env python3
"""On-demand live site dead-link, image, anchor, and bilingual routing auditor.

Run manually after CMS deployment settles (not forced immediately after publishing):
- First-party broken pages/links/images, broken #anchors, and bilingual route leaks -> ERROR (exit 1).
- Third-party external broken outbound links -> WARNING (reported prominently, non-blocking).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
from urllib.parse import urljoin, urlparse
import urllib.error
import urllib.request

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from net_safety import safe_urlopen, validate_http_url  # noqa: E402
from profile_loader import load_profile  # noqa: E402
from runtime_env import configure_utf8_stdio  # noqa: E402

configure_utf8_stdio()
from sync_sitemap import parse_sitemap_xml  # noqa: E402

USER_AGENT = "Mozilla/5.0 (compatible; GeoSiteAudit/2.0; +https://github.com/yucben/geo-article-factory-skill)"


class PageLinkExtractor(HTMLParser):
    def __init__(self, page_url: str) -> None:
        super().__init__()
        self.page_url = page_url
        self.ids: set[str] = set()
        self.anchors: list[str] = []
        self.links: list[str] = []
        self.imgs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if a.get("id"):
            self.ids.add(a["id"])
        if t == "a":
            href = a.get("href", "").strip()
            if not href or href.startswith(("mailto:", "tel:", "javascript:")):
                return
            if href.startswith("#"):
                if len(href) > 1:
                    self.anchors.append(href[1:])
                return
            abs_u = urljoin(self.page_url, href).split("#", 1)[0]
            if abs_u.startswith(("http://", "https://")):
                self.links.append(abs_u)
        elif t == "img":
            src = a.get("src", "").strip()
            if not src or src.startswith("data:"):
                return
            abs_img = urljoin(self.page_url, src)
            if abs_img.startswith(("http://", "https://")):
                self.imgs.append(abs_img)


def _http_get(url: str, timeout: int, read_body: bool = True, allow_private: bool = False) -> tuple[int, str, str]:
    """Return (status_code, final_url, body_text_or_error)."""
    try:
        validate_http_url(url, allow_private=allow_private)
    except ValueError as exc:
        return 0, url, str(exc)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,*/*"})
    try:
        with safe_urlopen(req, timeout=timeout, allow_private=allow_private) as resp:
            status = int(getattr(resp, "status", 200))
            final_url = resp.geturl()
            body = resp.read().decode("utf-8", errors="replace") if read_body else ""
            return status, final_url, body
    except urllib.error.HTTPError as e:
        code = int(e.code)
        e.close()
        return code, url, f"HTTP {code}"
    except Exception as exc:  # noqa: BLE001
        return 0, url, str(exc)


def _http_probe(url: str, timeout: int, allow_private: bool = False) -> tuple[int, str]:
    """Check URL liveness using HEAD with GET fallback for servers disallowing HEAD."""
    try:
        validate_http_url(url, allow_private=allow_private)
    except ValueError as exc:
        return 0, str(exc)
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with safe_urlopen(req, timeout=timeout, allow_private=allow_private) as resp:
            return int(getattr(resp, "status", 200)), ""
    except urllib.error.HTTPError as e:
        code = int(e.code)
        e.close()
        if code in (403, 405, 501):
            st, _, err = _http_get(url, timeout, read_body=False, allow_private=allow_private)
            return st, err
        return code, f"HTTP {code}"
    except Exception:
        st, _, err = _http_get(url, timeout, read_body=False, allow_private=allow_private)
        return st, err


def _is_first_party(url: str, primary_host: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    if not host or not primary_host:
        return False
    return host == primary_host or host.endswith("." + primary_host)


def _infer_page_lang(page_url: str, explicit_lang: str, profile: dict) -> str:
    if explicit_lang:
        return explicit_lang
    path = urlparse(page_url).path or "/"
    rules = profile.get("lang_url_rules") or {}
    for lang, cfg in rules.items():
        req_p = cfg.get("require_path_prefix") or ""
        if req_p and path.startswith(req_p):
            return lang
    for lang, cfg in rules.items():
        forbid_p = cfg.get("forbid_path_prefix") or ""
        if forbid_p and not path.startswith(forbid_p):
            return lang
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="On-demand live site dead-link, image, anchor, and bilingual audit.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    parser.add_argument("--site", "--profile", dest="site", required=True, help="Site profile ID")
    parser.add_argument("--manifest", default="", help="Optional publish-manifest.json whose expected_url entries to audit")
    parser.add_argument("--expect-url", action="append", default=[], help="Explicit page URL to audit (repeatable)")
    parser.add_argument("--full-site", action="store_true", help="Also fetch and audit all pages from sitemap.xml")
    parser.add_argument("--sitemap-url", default="", help="Override sitemap URL when --full-site is used")
    parser.add_argument("--allow-private-network", action="store_true", help="Allow auditing localhost/private network targets")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--timeout", type=int, default=15)
    parser.add_argument("--no-save", action="store_true", help="Do not write JSON report into profiles/<site>/batches/")
    args = parser.parse_args()

    ws = Path(args.workspace).expanduser().resolve()
    profile = load_profile(args.site.strip().lower(), workspace=ws)
    primary_host = (urlparse(profile.get("site_url") or "").hostname or "").lower()

    target_pages: dict[str, str] = {}  # url -> explicit lang ("" if unknown)
    if args.manifest:
        mp = Path(args.manifest).expanduser().resolve()
        mdata = json.loads(mp.read_text(encoding="utf-8"))
        for item in mdata.get("articles") or []:
            u = str(item.get("expected_url") or "").strip()
            if u:
                target_pages[u] = str(item.get("lang") or "").strip()
    for u in args.expect_url:
        if u.strip():
            target_pages[u.strip()] = target_pages.get(u.strip(), "")

    if args.full_site or not target_pages:
        sm_url = args.sitemap_url.strip() or (urljoin(profile["site_url"].rstrip("/") + "/", "sitemap.xml") if profile.get("site_url") else "")
        if not sm_url:
            print("ERROR: No --manifest, --expect-url, or site_url available to audit.", file=sys.stderr)
            return 2
        st, _, xml_body = _http_get(sm_url, args.timeout, read_body=True, allow_private=args.allow_private_network)
        if st != 200:
            print(f"ERROR: Failed to fetch sitemap {sm_url} (status={st}, detail={xml_body})", file=sys.stderr)
            return 1
        try:
            sm_urls = parse_sitemap_xml(
                xml_body,
                base_url=sm_url,
                timeout=args.timeout,
                allow_private=args.allow_private_network,
                allowed_host=primary_host,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR: Sitemap parse/crawl failed: {exc}", file=sys.stderr)
            return 1
        for u in sm_urls:
            target_pages.setdefault(u, "")

    if not target_pages:
        print("ERROR: Audit resolved 0 target pages; refusing to report empty success.", file=sys.stderr)
        return 1

    # 1. Fetch all target pages concurrently
    page_results: dict[str, dict] = {}
    errors: list[dict] = []
    warnings: list[dict] = []
    probe_links: dict[str, set[str]] = {}  # target_url -> set of source pages
    probe_imgs: dict[str, set[str]] = {}

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = {ex.submit(_http_get, u, args.timeout, True, args.allow_private_network): u for u in target_pages}
        for fut in as_completed(futs):
            u = futs[fut]
            status, final_url, body = fut.result()
            page_results[u] = {"status": status, "final_url": final_url}
            if status != 200:
                errors.append({"type": "page_not_200", "url": u, "status": status, "detail": body})
                continue

            parser_obj = PageLinkExtractor(final_url)
            parser_obj.feed(body)
            parser_obj.close()

            broken_anchors = sorted({a for a in parser_obj.anchors if a not in parser_obj.ids})
            if broken_anchors:
                errors.append({"type": "broken_anchor", "page": u, "anchors": broken_anchors})

            # Bilingual route isolation on first-party links
            page_lang = _infer_page_lang(u, target_pages[u], profile)
            lang_rule = (profile.get("lang_url_rules") or {}).get(page_lang) if page_lang else None
            if lang_rule:
                req_p = lang_rule.get("require_path_prefix") or ""
                forbid_p = lang_rule.get("forbid_path_prefix") or ""
                exempt = set(lang_rule.get("exempt_hosts") or [])
                for lnk in sorted(set(parser_obj.links)):
                    host = (urlparse(lnk).hostname or "").lower()
                    if host in exempt or not _is_first_party(lnk, primary_host):
                        continue
                    lp = urlparse(lnk).path or "/"
                    if req_p and not lp.startswith(req_p):
                        errors.append({"type": "bilingual_route_leak", "page": u, "lang": page_lang, "link": lnk})
                    if forbid_p and lp.startswith(forbid_p):
                        errors.append({"type": "bilingual_route_leak", "page": u, "lang": page_lang, "link": lnk})

            for lnk in set(parser_obj.links):
                probe_links.setdefault(lnk, set()).add(u)
            for img in set(parser_obj.imgs):
                probe_imgs.setdefault(img, set()).add(u)

    # 2. Probe all unique links and images not already fetched as target pages
    urls_to_probe = (set(probe_links.keys()) | set(probe_imgs.keys())) - set(page_results.keys())
    probe_status: dict[str, tuple[int, str]] = {u: (v["status"], "") for u, v in page_results.items()}
    if urls_to_probe:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
            futs = {ex.submit(_http_probe, u, args.timeout, args.allow_private_network): u for u in urls_to_probe}
            for fut in as_completed(futs):
                u = futs[fut]
                probe_status[u] = fut.result()

    for img_u, sources in sorted(probe_imgs.items()):
        st, detail = probe_status.get(img_u, (0, "unknown"))
        if st != 200:
            errors.append({"type": "broken_image", "image": img_u, "status": st, "pages": sorted(sources), "detail": detail})

    for lnk_u, sources in sorted(probe_links.items()):
        st, detail = probe_status.get(lnk_u, (0, "unknown"))
        if st != 200:
            item = {"url": lnk_u, "status": st, "pages": sorted(sources), "detail": detail}
            if _is_first_party(lnk_u, primary_host):
                errors.append({"type": "broken_internal_link", **item})
            else:
                warnings.append({"type": "broken_external_link", **item})

    report = {
        "site_id": profile["id"],
        "audited_at": datetime.now().isoformat(timespec="seconds"),
        "pages_checked": len(target_pages),
        "unique_links_checked": len(probe_links),
        "unique_images_checked": len(probe_imgs),
        "all_passed": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }

    if not args.no_save and profile["_meta"]["scope"] != "builtin":
        batches_dir = Path(profile["_meta"]["profile_dir"]) / "batches"
        batches_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        rep_path = batches_dir / f"audit-{ts}.json"
        rep_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report["report_path"] = str(rep_path)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
