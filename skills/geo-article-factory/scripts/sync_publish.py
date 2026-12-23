#!/usr/bin/env python3
"""Check an exported publication plan, or record one confirmed CMS release locally."""
from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

from audit_helpers import publish_url_key, sha256_file
from export_publish_bundle import build_publish_manifest_entries, publish_groups
from workbench import SLUG_RE, _article_write_lock, safe_resolve_child
from workbench_planner import _validate_http_url, update_article_publish_state


def check_plan(workspace: Path, path: Path) -> dict:
    """Recheck the live workspace and the copied bytes before any CMS action."""
    raw = path.read_bytes()
    manifest = json.loads(raw)
    if manifest.get("unreviewed_override") is not False:
        raise ValueError("Only reviewed exports can be published.")
    articles = manifest.get("articles")
    if not articles or not isinstance(articles, list) or len(articles) != manifest.get("article_count"):
        raise ValueError("Incomplete publish manifest.")
    slugs = {item["slug"] for item in articles}
    if not all(SLUG_RE.fullmatch(slug) for slug in slugs):
        raise ValueError("Invalid article slug.")
    for slug in slugs:
        safe_resolve_child(workspace, "articles", slug, "state.json")
    warnings = []
    items, _, errors = build_publish_manifest_entries(
        workspace, site_filter=manifest["site_filter"], slug_filter=slugs, warnings=warnings,
    )
    if errors:
        raise ValueError(" | ".join(errors))
    if [entry for _, _, entry in items] != articles:
        raise ValueError("Article content, selection, or order changed. Export a fresh bundle.")
    seen_urls = set()
    for name, _, item in items:
        if sha256_file(safe_resolve_child(path.parent, name)) != item["html_sha256"]:
            raise ValueError(f"Missing or changed exported HTML: {name}")
        url = _validate_http_url(item["expected_url"])
        if not url:
            raise ValueError(f"Missing live URL for {name}. Set article_url_template.{item['lang']} "
                             f"in the {item['site_id']} profile and export again.")
        parsed = urlsplit(url)
        key = publish_url_key(url)
        if not key or not parsed.hostname or parsed.username is not None or key in seen_urls:
            raise ValueError(f"Invalid or duplicate live URL for {name}.")
        seen_urls.add(key)
    groups = publish_groups(articles)
    if groups != manifest.get("publish_groups"):
        raise ValueError("Publish groups do not match the article manifest.")
    for group in groups:
        state = json.loads((workspace / "articles" / group["slug"] / "state.json").read_text(encoding="utf-8"))
        group["local_status"] = (state.get("publish") or {}).get("status", "unpublished")
    return {"manifest_sha256": sha256(raw).hexdigest(), "publish_groups": groups,
            "articles": articles, "warnings": warnings}


def record_release(workspace: Path, path: Path, receipt: dict, *, apply: bool = False) -> dict:
    """One confirmed group at a time. Retries never submit CMS requests or overwrite a conflict."""
    slug = receipt["slug"]
    if not SLUG_RE.fullmatch(slug):
        raise ValueError("Invalid article slug.")
    article = safe_resolve_child(workspace, "articles", slug)
    if not article.is_dir() or article != workspace / "articles" / slug:
        raise ValueError("Unknown article directory.")
    with _article_write_lock(article):
        plan = check_plan(workspace, path)
        if receipt["manifest_sha256"] != plan["manifest_sha256"]:
            raise ValueError("Receipt belongs to a different export.")
        rows = [a for a in plan["articles"] if (a["site_id"], a["slug"]) == (receipt["site_id"], slug)]
        urls = {a["lang"]: a["expected_url"] for a in rows}
        if not urls or urls != receipt["live_urls"]:
            raise ValueError("CMS did not confirm every expected URL in the correct language.")
        if receipt.get("confirmed_titles") != {a["lang"]: a["title"] for a in rows}:
            raise ValueError("Confirmed CMS titles differ from the selected languages.")
        hashes = {a["lang"]: a["html_sha256"] for a in rows}
        if "confirmed_html_sha256" in receipt:
            if receipt["confirmed_html_sha256"] != hashes:
                raise ValueError("CMS source HTML differs from the selected version.")
        elif any((receipt.get("body_matches") or {}).get(lang) is not True for lang in urls):
            raise ValueError("Confirm each published body against the selected HTML after CMS processing.")
        release = receipt["confirmed_release_id"]
        if receipt["status"] != "published" or not isinstance(release, str) or not release.strip():
            raise ValueError("CMS has not confirmed this release.")
        timestamp = receipt["published_at"]
        if datetime.fromisoformat(timestamp.replace("Z", "+00:00")).tzinfo is None:
            raise ValueError("Provide the actual publication timestamp with its UTC offset.")
        state = json.loads((article / "state.json").read_text(encoding="utf-8"))
        if (state.get("site") or state.get("profile_id")) != receipt["site_id"] or state.get("slug") != slug:
            raise ValueError("Article identity does not match the confirmed site and slug.")
        existing = state.get("publish") or {}
        confirmation = {"manifest_sha256": plan["manifest_sha256"], "release_id": release,
                        "content_check": "source_sha256" if "confirmed_html_sha256" in receipt else "publisher_readback"}
        if existing.get("status") == "published":
            old = existing.get("confirmation") or {}
            if (old.get("manifest_sha256") == confirmation["manifest_sha256"] and old.get("release_id") == release
                    and existing.get("live_urls") == urls
                    and existing.get("published_at") == timestamp):
                return {"slug": slug, "action": "unchanged", "warnings": plan["warnings"]}
            raise ValueError("Conflicting local publication. Reconcile the saved release first.")
        if any(urls.get(lang) != url for lang, url in (existing.get("live_urls") or {}).items()):
            raise ValueError("Conflicting saved URL. Reconcile the saved release first.")
        if existing.get("status") == "needs_refresh":
            raise ValueError("Article marked for refresh. Reconcile the saved release first.")
        if apply:
            update_article_publish_state(article, {
                "status": "published", "live_urls": urls, "published_at": timestamp,
                "notes": existing.get("notes", ""),
            }, confirmation=confirmation)
        return {"slug": slug, "action": "recorded" if apply else "preview", "live_urls": urls,
                "warnings": plan["warnings"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--receipt", type=Path, help="One CMS-confirmed group in JSON")
    parser.add_argument("--apply", action="store_true", help="Write the checked receipt to the local workbench")
    args = parser.parse_args()
    if args.apply and not args.receipt:
        parser.error("--apply requires --receipt")
    try:
        workspace = args.workspace.expanduser().resolve()
        if args.receipt:
            receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
            result = record_release(workspace, args.manifest, receipt, apply=args.apply)
        else:
            result = check_plan(workspace, args.manifest)
            result.pop("articles")
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        print(f"Publication check failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
