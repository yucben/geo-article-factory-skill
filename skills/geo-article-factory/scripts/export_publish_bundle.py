#!/usr/bin/env python3
"""Export compiled formal HTML files plus a verbatim publish-manifest.json for geo-cms-publisher."""
from __future__ import annotations

import argparse
from datetime import datetime
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from audit_helpers import sha256_file  # noqa: E402
from profile_loader import load_profile, resolve_site_local_hooks  # noqa: E402
from runtime_env import configure_utf8_stdio  # noqa: E402

configure_utf8_stdio()
from verify_html import audit_build_provenance, audit_review_gate  # noqa: E402


def resolve_expected_url(state: dict, profile: dict | None, slug: str, lang: str) -> str:
    exp = state.get("expected_urls")
    if isinstance(exp, dict) and exp.get(lang):
        return str(exp[lang]).strip()
    if profile:
        tpl = (profile.get("article_url_template") or {}).get(lang) or ""
        if tpl and "{slug}" in tpl:
            return tpl.replace("{slug}", slug)
    return ""


def _check_verified_and_fresh(
    article_dir: Path,
    html_file: Path,
    lang: str,
    require_review_gate: bool = True,
) -> str | None:
    """Return None if dist HTML is verified, matches build inputs, and passes review gate."""
    vpath = article_dir / "dist" / "verify-report.json"
    if not vpath.is_file():
        return f"{article_dir.name} ({lang}): missing dist/verify-report.json (run verify_html.py first)"
    try:
        vdata = json.loads(vpath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return f"{article_dir.name} ({lang}): unreadable dist/verify-report.json"
    if not vdata.get("all_passed"):
        return f"{article_dir.name} ({lang}): verify-report.json did not pass"
    reports = vdata.get("reports") or []
    matched = next(
        (r for r in reports if isinstance(r, dict) and Path(str(r.get("file") or "")).name == html_file.name),
        None,
    )
    if not matched or not matched.get("passed"):
        return f"{article_dir.name} ({lang}): HTML file not verified in verify-report.json"
    rec_sha = matched.get("html_sha256")
    if rec_sha and rec_sha != sha256_file(html_file):
        return f"{article_dir.name} ({lang}): HTML changed after verify_html.py (stale dist artifact)"
    state_obj = None
    sp = article_dir / "state.json"
    if sp.is_file():
        try:
            state_obj = json.loads(sp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            state_obj = None
    bp_errors = audit_build_provenance(article_dir, html_file, lang, state=state_obj)
    if bp_errors:
        return f"{article_dir.name} ({lang}): {'; '.join(bp_errors)}"
    rg_errors, _, _ = audit_review_gate(
        article_dir,
        lang,
        require_review_gate=require_review_gate,
        skip_review_gate=False,
    )
    if rg_errors:
        return f"{article_dir.name} ({lang}): {'; '.join(rg_errors)}"
    return None


class _MetaDescriptionParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta_description = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.meta_description or tag.lower() != "meta":
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if attr_map.get("name", "").strip().lower() == "description":
            val = attr_map.get("content", "").strip()
            if val:
                self.meta_description = val


def _extract_meta_description_from_html(html_text: str) -> str:
    parser = _MetaDescriptionParser()
    parser.feed(html_text)
    parser.close()
    return parser.meta_description


def _extract_meta_description(article_dir: Path, html_file: Path, lang: str, state: dict) -> str:
    """Resolve clean meta_description from dist/build-manifest.json, state.meta_descriptions, or HTML <meta>."""
    bm_path = article_dir / "dist" / "build-manifest.json"
    if bm_path.is_file():
        try:
            bm = json.loads(bm_path.read_text(encoding="utf-8"))
            for item in bm.get("outputs") or []:
                if isinstance(item, dict) and item.get("lang") == lang and str(item.get("meta_description") or "").strip():
                    return str(item["meta_description"]).strip()
        except (OSError, json.JSONDecodeError):
            pass
    st_meta = state.get("meta_descriptions")
    if isinstance(st_meta, dict) and str(st_meta.get(lang) or "").strip():
        return str(st_meta[lang]).strip()
    try:
        head = html_file.read_text(encoding="utf-8", errors="replace")[:8192]
        return _extract_meta_description_from_html(head)
    except OSError:
        pass
    return ""


def build_publish_manifest_entries(
    workspace: Path,
    site_filter: str = "all",
    slug_filter: set[str] | None = None,
    allow_unverified: bool = False,
    allow_unreviewed: bool = False,
) -> tuple[list[tuple[str, Path, dict]], dict, list[str]]:
    """Collect verified dist/*.html files and construct verbatim publish-manifest entries."""
    ws = workspace.expanduser().resolve()
    articles_root = ws / "articles"
    items: list[tuple[str, Path, dict]] = []
    skipped_reasons: list[str] = []
    profile_cache: dict[str, dict | None] = {}

    if not articles_root.is_dir():
        return [], {}, []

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
            if not allow_unverified:
                err = _check_verified_and_fresh(p, hf, lang, require_review_gate=not allow_unreviewed)
                if err:
                    skipped_reasons.append(err)
                    continue
            raw_out_name = f"{pub_date}_{hf.name}" if pub_date else hf.name
            safe_out_name = re.sub(r"[^a-zA-Z0-9._-]", "-", Path(raw_out_name).name)
            entry = {
                "site_id": art_site,
                "slug": slug,
                "lang": lang,
                "title": str(titles.get(lang) or titles.get("zh") or titles.get("en") or slug),
                "meta_description": _extract_meta_description(p, hf, lang, st),
                "publish_date": str(st.get("publish_date") or ""),
                "expected_url": resolve_expected_url(st, prof, slug, lang),
                "html_file": safe_out_name,
            }
            items.append((safe_out_name, hf, entry))

    publish_guides = {}
    for sid, prof in profile_cache.items():
        if prof and prof.get("_meta", {}).get("publish_guide_path"):
            publish_guides[sid] = prof["_meta"]["publish_guide_path"]

    return items, publish_guides, skipped_reasons


def export_bundle(
    workspace: Path,
    dest_dir: Path,
    site_filter: str = "all",
    slug_filter: set[str] | None = None,
    allow_unverified: bool = False,
    allow_unreviewed: bool = False,
) -> dict:
    items, publish_guides, skipped_reasons = build_publish_manifest_entries(
        workspace,
        site_filter,
        slug_filter,
        allow_unverified=allow_unverified,
        allow_unreviewed=allow_unreviewed,
    )
    if skipped_reasons and not allow_unverified:
        raise ValueError("Blocked unverified or stale dist HTML(s): " + " | ".join(skipped_reasons))
    if not items:
        raise ValueError("No verified dist/*.html files matched the requested filter.")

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
        "unreviewed_override": bool(allow_unreviewed or allow_unverified),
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
    parser.add_argument("--allow-unverified", action="store_true", help="Allow exporting unverified/stale dist HTMLs")
    parser.add_argument("--allow-unreviewed", action="store_true", help="Allow exporting verified HTMLs without blind review history (records unreviewed_override in manifest)")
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
    try:
        result = export_bundle(
            ws,
            dest_dir,
            site_filter=site_id,
            slug_filter=slug_set,
            allow_unverified=args.allow_unverified,
            allow_unreviewed=args.allow_unreviewed,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
