#!/usr/bin/env python3
"""Export compiled formal HTML files plus a verbatim publish-manifest.json for geo-cms-publisher."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from profile_loader import load_profile, resolve_site_local_hooks  # noqa: E402


def resolve_expected_url(state: dict, profile: dict | None, slug: str, lang: str) -> str:
    exp = state.get("expected_urls")
    if isinstance(exp, dict) and exp.get(lang):
        return str(exp[lang]).strip()
    if profile:
        tpl = (profile.get("article_url_template") or {}).get(lang) or ""
        if tpl and "{slug}" in tpl:
            return tpl.replace("{slug}", slug)
    return ""


def build_publish_manifest_entries(
    workspace: Path,
    site_filter: str = "all",
    slug_filter: set[str] | None = None,
) -> tuple[list[tuple[str, Path, dict]], dict]:
    """Collect compiled dist/*.html files and construct verbatim publish-manifest entries."""
    ws = workspace.expanduser().resolve()
    articles_root = ws / "articles"
    items: list[tuple[str, Path, dict]] = []
    profile_cache: dict[str, dict | None] = {}

    if not articles_root.is_dir():
        return [], {}

    for p in sorted(articles_root.iterdir()):
        if not p.is_dir() or not (p / "state.json").is_file():
            continue
        st = json.loads((p / "state.json").read_text(encoding="utf-8"))
        slug = str(st.get("slug") or p.name)
        art_site = str(st.get("site") or st.get("profile_id") or "")
        if site_filter != "all" and art_site != site_filter:
            continue
        if slug_filter and slug not in slug_filter:
            continue
        dist_dir = p / "dist"
        if not dist_dir.is_dir():
            continue

        if art_site not in profile_cache:
            try:
                profile_cache[art_site] = load_profile(art_site, workspace=ws)
            except Exception:
                profile_cache[art_site] = None
        prof = profile_cache[art_site]
        pub_date = re.sub(r"[^0-9-]", "", str(st.get("publish_date") or ""))
        titles = st.get("titles") or {}

        for hf in sorted(dist_dir.glob("*.html")):
            if not hf.is_file():
                continue
            m = re.search(r"-(zh|en)\.html$", hf.name)
            lang = m.group(1) if m else (st.get("languages") or ["zh"])[0]
            raw_out_name = f"{pub_date}_{hf.name}" if pub_date else hf.name
            safe_out_name = re.sub(r"[^a-zA-Z0-9._-]", "-", Path(raw_out_name).name)
            entry = {
                "site_id": art_site,
                "slug": slug,
                "lang": lang,
                "title": str(titles.get(lang) or titles.get("zh") or titles.get("en") or slug),
                "publish_date": str(st.get("publish_date") or ""),
                "expected_url": resolve_expected_url(st, prof, slug, lang),
                "html_file": safe_out_name,
            }
            items.append((safe_out_name, hf, entry))

    publish_guides = {}
    for sid, prof in profile_cache.items():
        if prof and prof.get("_meta", {}).get("publish_guide_path"):
            publish_guides[sid] = prof["_meta"]["publish_guide_path"]

    return items, publish_guides


def export_bundle(
    workspace: Path,
    dest_dir: Path,
    site_filter: str = "all",
    slug_filter: set[str] | None = None,
) -> dict:
    items, publish_guides = build_publish_manifest_entries(workspace, site_filter, slug_filter)
    if not items:
        raise ValueError("No compiled dist/*.html files matched the requested filter.")

    dest_dir.mkdir(parents=True, exist_ok=True)
    manifest_articles: list[dict] = []
    copied_htmls: list[str] = []
    for safe_out_name, src_html, entry in items:
        shutil.copy2(src_html, dest_dir / safe_out_name)
        copied_htmls.append(safe_out_name)
        manifest_articles.append(entry)

    manifest = {
        "schema_version": 1,
        "site_filter": site_filter,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "publish_guides": publish_guides,
        "article_count": len(manifest_articles),
        "articles": manifest_articles,
    }
    manifest_path = dest_dir / "publish-manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "status": "ok",
        "folder": str(dest_dir),
        "manifest_path": str(manifest_path),
        "count": len(copied_htmls),
        "files": copied_htmls,
        "publish_guides": publish_guides,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export compiled HTML files + publish-manifest.json for geo-cms-publisher.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    parser.add_argument("--site", default="all", help="Site profile ID or 'all'")
    parser.add_argument("--slugs", nargs="*", default=[], help="Optional specific article slugs to export")
    parser.add_argument("--out-dir", default="", help="Optional exact output folder path")
    args = parser.parse_args()

    ws = Path(args.workspace).expanduser().resolve()
    site_id = args.site.strip()
    if args.out_dir.strip():
        dest_dir = Path(args.out_dir.strip()).expanduser().resolve()
    else:
        local_export = resolve_site_local_hooks(ws, "" if site_id == "all" else site_id).get("export_dir", "")
        base = Path(local_export).expanduser().resolve() if local_export else (ws / "exports").resolve()
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest_dir = base / f"geo-html-{site_id}-{ts}"

    slug_set = {s.strip() for s in args.slugs if s.strip()} or None
    result = export_bundle(ws, dest_dir, site_filter=site_id, slug_filter=slug_set)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
