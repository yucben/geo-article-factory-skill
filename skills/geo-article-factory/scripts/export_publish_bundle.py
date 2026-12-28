#!/usr/bin/env python3
"""Export compiled formal HTML files plus a verbatim publish-manifest.json for geo-cms-publisher."""
from __future__ import annotations

import argparse
from datetime import datetime
from graphlib import CycleError, TopologicalSorter
import heapq
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import sys
from urllib.parse import urljoin

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from audit_helpers import publish_url_key, review_title, sha256_file  # noqa: E402
from pre_review_lint import _load_cluster_config, audit_copy  # noqa: E402
from profile_loader import load_profile, resolve_site_local_hooks  # noqa: E402
from runtime_env import configure_utf8_stdio  # noqa: E402

configure_utf8_stdio()
from verify_html import audit_build_provenance, audit_review_gate  # noqa: E402

def article_profile_path(state: dict) -> Path | None:
    path = state.get("profile_path")
    return Path(path) if path and Path(path).is_file() else None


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
    except (OSError, ValueError):
        return f"{article_dir.name} ({lang}): unreadable dist/verify-report.json"
    if not isinstance(vdata, dict) or vdata.get("all_passed") is not True:
        return f"{article_dir.name} ({lang}): verify-report.json did not pass"
    reports = vdata.get("reports")
    # Legacy reports omitted completed. Only an absent field can use that fallback.
    if not isinstance(vdata.get("completed", False), bool) or not isinstance(reports, list):
        return f"{article_dir.name} ({lang}): invalid dist/verify-report.json"
    matches = []
    for row in reports:
        if not isinstance(row, dict) or row.get("passed") is not True or not isinstance(row.get("file"), str):
            return f"{article_dir.name} ({lang}): invalid dist/verify-report.json"
        if Path(row["file"]).name == html_file.name:
            matches.append(row)
    if len(matches) != 1:
        return f"{article_dir.name} ({lang}): HTML file not verified in verify-report.json"
    if "html_sha256" in matches[0] and matches[0]["html_sha256"] != sha256_file(html_file):
        return f"{article_dir.name} ({lang}): HTML changed after verify_html.py (stale dist artifact)"
    state_obj = None
    sp = article_dir / "state.json"
    if sp.is_file():
        try:
            state_obj = json.loads(sp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            state_obj = None
    if isinstance(state_obj, dict) and state_obj.get("phase") == "pending_verification":
        return f"{article_dir.name} ({lang}): stale verify-report.json. Run verify_html.py --require-review-gate."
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
    if require_review_gate and vdata.get("completed") is False:
        return f"{article_dir.name} ({lang}): preview only. Run verify_html.py --require-review-gate."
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


class _AnchorHrefParser(HTMLParser):
    """Collect parsed <a href> values from compiled formal HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        href = attr_map.get("href", "").strip()
        if href:
            self.hrefs.append(href)


def publish_groups(articles: list[dict]) -> list[dict]:
    groups = []
    for item in articles:
        if not groups or (groups[-1]["site_id"], groups[-1]["slug"]) != (item["site_id"], item["slug"]):
            groups.append({k: item[k] for k in ("site_id", "slug", "publish_date")})
            groups[-1]["languages"] = []
        groups[-1]["languages"].append(item["lang"])
    return groups


def _order_groups(workspace: Path, groups: dict, states: dict, profiles: dict) -> list:
    """Order by date, breaking ties with actual links between language peers."""
    targets = {}
    dates = {}
    seen_clusters = set()

    def register(site, slug, lang, url):
        key = (site, lang, publish_url_key(url))
        if key[-1] and targets.setdefault(key, slug) != slug:
            raise ValueError(f"Ambiguous publication URL: {url}")

    # Unselected articles may still be linked, including articles from another batch.
    selected_sites = {site for site, _ in groups}
    for (site, slug), state in states.items():
        if site not in selected_sites:
            continue
        for lang, url in (state.get("expected_urls") or {}).items():
            register(site, slug, lang, url)
        if (site, slug) not in groups:
            try:
                profile_key = (site, article_profile_path(state))
                if profile_key not in profiles:
                    profiles[profile_key] = load_profile(site, workspace=workspace, profile_path=profile_key[1])
                profile = profiles[profile_key]
            except FileNotFoundError:
                continue
            for lang in state.get("languages") or profile["languages"]:
                register(site, slug, lang, resolve_expected_url(state, profile, slug, lang))

    for (site, slug), items in groups.items():
        dates[site, slug] = items[0][2]["publish_date"]
        for _, _, item in items:
            register(site, slug, item["lang"], item["expected_url"])
        cluster = states[site, slug].get("cluster_links_path")
        if cluster:
            path = workspace / cluster
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if data.get("site_id", site) != site:
                    raise ValueError(f"Wrong site in batch for {slug}")
                if data.get("cluster_type") == "weekly-5":
                    current_langs = states[site, slug].get("languages") or profiles[(site, article_profile_path(states[site, slug]))]["languages"]
                    stale = [
                        peer.get("slug")
                        for peer in data.get("articles", [])
                        if any(not (peer.get("urls") or {}).get(lang) for lang in current_langs)
                    ]
                    if stale:
                        raise ValueError(f"STALE_WEEKLY_CLUSTER_LANGUAGE: {slug} requires URL entries for {current_langs}; missing in {stale}")
                if cluster not in seen_clusters:
                    seen_clusters.add(cluster)
                    if data.get("strict_siblings") and len(data.get("articles", [])) > 1:
                        for peer in data["articles"]:
                            if not all((peer.get("urls") or {}).get(row["lang"]) for _, _, row in items):
                                raise ValueError(f"Missing strict batch URL for {peer['slug']}. Reconcile the batch links.")
                    for sibling in data.get("articles", []):
                        for lang, url in sibling.get("urls", {}).items():
                            register(site, sibling["slug"], lang, url)

    graph = TopologicalSorter()
    for source, items in groups.items():
        site, slug = source
        graph.add(source)
        for _, path, item in items:
            parser = _AnchorHrefParser()
            parser.feed(path.read_text(encoding="utf-8"))
            parser.close()
            lang = item["lang"]
            cluster = states[source].get("cluster_links_path")
            if cluster:
                _, required, forbidden = _load_cluster_config(str(workspace / cluster), slug, lang)
                linked = {publish_url_key(urljoin(item["expected_url"], h)) for h in parser.hrefs}
                for url in required:
                    if publish_url_key(url) not in linked:
                        raise ValueError(f"MISSING_REQUIRED_LINK: {slug} ({lang}) needs {url}")
                for url in forbidden:
                    if publish_url_key(url) in linked:
                        raise ValueError(f"FORBIDDEN_LINK: {slug} ({lang}) links to {url}")
            for href in parser.hrefs:
                absolute = urljoin(item["expected_url"], href)
                key = publish_url_key(absolute)
                target = targets.get((site, lang, key))
                if not target or target == slug:
                    continue
                dest = (site, target)
                if dest not in groups:
                    pub = states.get(dest, {}).get("publish") or {}
                    live = (pub.get("live_urls") or {}).get(lang, "")
                    if pub.get("status") != "published" or publish_url_key(live) != key:
                        raise ValueError(f"UNCONFIRMED_LIVE_TARGET: {slug} ({lang}) links to {target}. "
                                         "Include that article or confirm its live URL.")
                elif not any(row["lang"] == lang and publish_url_key(row["expected_url"]) == key
                             for _, _, row in groups[dest]):
                    raise ValueError(f"MISSING_LINK_TARGET: {slug} ({lang}) links to unavailable {href}")
                elif dates[dest] > dates[source]:
                    raise ValueError(f"DEPENDENCY_DATE_CONFLICT: {slug} links to later article {target}")
                elif (
                    dates[source]
                    and dates[dest] == dates[source]
                    and states[source].get("cluster_type") == "weekly-5"
                    and states[dest].get("cluster_type") == "weekly-5"
                    and states[source].get("cluster_id")
                    and states[source].get("cluster_id") == states[dest].get("cluster_id")
                ):
                    # A declared weekly cluster is one same-day publication group. Its
                    # mutual editorial links do not create upload ordering dependencies.
                    continue
                else:
                    graph.add(source, dest)
    try:
        graph.prepare()
    except CycleError as exc:
        raise ValueError(f"DEPENDENCY_CYCLE: {exc.args[1]}") from exc
    ready = []
    ordered = []
    while graph.is_active():
        for group in graph.get_ready():
            group_state = states.get(group, {})
            role_rank = 0 if (
                group_state.get("cluster_type") == "weekly-5"
                and group_state.get("cluster_role") == "pillar"
            ) else 1
            heapq.heappush(ready, (dates[group], role_rank, group))
        _, _, group = heapq.heappop(ready)
        ordered.extend(groups[group])
        graph.done(group)
    return ordered


def build_publish_manifest_entries(
    workspace: Path,
    site_filter: str = "all",
    slug_filter: set[str] | None = None,
    allow_unverified: bool = False,
    allow_unreviewed: bool = False,
    *,
    warnings: list[str] | None = None,
) -> tuple[list[tuple[str, Path, dict]], dict, list[str]]:
    """Validate the declared delivery set before writing any files."""
    ws = workspace.expanduser().resolve()
    groups, states, profiles, guides = {}, {}, {}, {}
    names = set()
    errors = []
    missing = set(slug_filter or ())
    for state_path in sorted((ws / "articles").glob("*/state.json")):
        folder = state_path.parent
        state = json.loads(state_path.read_text(encoding="utf-8"))
        site = state.get("site") or state.get("profile_id") or ""
        slug = state.get("slug") or folder.name
        if site_filter != "all" and site != site_filter:
            continue
        if (site, slug) in states:
            raise ValueError(f"DUPLICATE_ARTICLE_LANG_PAIR: duplicate slug {slug} for {site}")
        states[site, slug] = state
        if slug_filter and slug not in slug_filter:
            continue
        missing.discard(slug)
        if folder.name != slug or folder.is_symlink() or state_path.is_symlink():
            errors.append(f"Article directory does not match slug: {slug}")
            continue
        dist = folder / "dist"
        if not any(dist.glob("*.html")):
            if slug_filter or state.get("phase") == "completed":
                errors.append(f"MISSING_DIST: {slug} has no compiled HTML")
            continue
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
            raise ValueError(f"Invalid article slug: {slug}")
        profile_key = (site, article_profile_path(state))
        if profile_key not in profiles:
            profiles[profile_key] = load_profile(site, workspace=ws, profile_path=profile_key[1])
        profile = profiles[profile_key]
        guide = profile.get("_meta", {}).get("publish_guide_path")
        if guide:
            guides[site] = guide
        langs = state.get("languages", profile["languages"])
        if not langs or not isinstance(langs, list) or not set(langs) <= {"en", "zh"} or len(set(langs)) != len(langs):
            raise ValueError(f"Invalid or duplicate languages for {slug}")
        date = state.get("publish_date") or ""
        if date and datetime.strptime(date, "%Y-%m-%d").strftime("%Y-%m-%d") != date:
            raise ValueError(f"Invalid publish date for {slug}")
        for lang in langs:
            hf = dist / f"{slug}-{lang}.html"
            if not hf.is_file():
                errors.append(f"INCOMPLETE_DIST: missing {slug} ({lang})")
                continue
            digest = sha256_file(hf)
            if not allow_unverified:
                error = _check_verified_and_fresh(folder, hf, lang, require_review_gate=not allow_unreviewed)
                if error:
                    errors.append(error)
                    continue
            # Old reports may predate copy checks. Even overrides must check the current
            # draft, plus the exported HTML when its build provenance is not enforced.
            draft = folder / f"draft.{lang}.md"
            copy_errors, copy_warnings, _ = audit_copy(draft, ws)
            if allow_unverified and not copy_errors:
                copy_errors, html_warnings, _ = audit_copy(hf, ws)
                copy_warnings.extend(html_warnings)
            if warnings is not None:
                warnings.extend(f"{slug} ({lang}): {w}" for w in copy_warnings)
            if copy_errors:
                errors.extend(f"{slug} ({lang}): {e}" for e in copy_errors)
                continue
            title = review_title(state, lang, draft.read_text(encoding="utf-8"))
            if not title:
                errors.append(f"{slug} ({lang}): Missing English title. Set --en-title or start draft.en.md with # Title.")
                continue
            name = f"{date}_{hf.name}" if date else hf.name
            if name in names:
                raise ValueError(f"DUPLICATE_OUTPUT_NAME: {name}")
            names.add(name)
            entry = {
                "site_id": site, "slug": slug, "lang": lang,
                "title": title,
                "meta_description": _extract_meta_description(folder, hf, lang, state),
                "publish_date": date,
                "expected_url": resolve_expected_url(state, profile, slug, lang),
                "html_file": name, "html_sha256": digest,
            }
            groups.setdefault((site, slug), []).append((name, hf, entry))
    if missing:
        errors.append(f"MISSING_REQUESTED_SLUG: {sorted(missing)}")
    if errors:
        return [], guides, errors
    return _order_groups(ws, groups, states, profiles), guides, []


def _check_destination(dest_dir: Path, planned: dict[str, dict]) -> None:
    """Only refresh a previous bundle if its entire delivery selection matches."""
    if not dest_dir.is_dir():
        return
    manifest = dest_dir / "publish-manifest.json"
    has_manifest = manifest.is_file()
    hint = "Choose an empty --out-dir. Existing files were preserved."
    extra = []
    for path in dest_dir.iterdir():
        if path.name in planned or path.name == manifest.name:
            if path.is_symlink() or not path.is_file() or path.stat().st_nlink > 1:
                raise ValueError(f"Cannot replace linked or non-file output {path.name}. {hint}")
            if not has_manifest:
                raise ValueError(f"Cannot replace {path.name} without {manifest.name}. {hint}")
        elif path.suffix.lower() == ".html" or path.name.lower() == manifest.name:
            extra.append(path.name)
    if extra:
        raise ValueError(f"Files outside this selection: {', '.join(sorted(extra))}. {hint}")

    # Other sites can use identical filenames. Check the delivery record even if the HTML was moved.
    if has_manifest:
        def identity(row: dict) -> tuple[str, str, str, str]:
            return row["html_file"], row["site_id"], row["slug"], row["lang"]

        try:
            rows = json.loads(manifest.read_text(encoding="utf-8-sig"))["articles"]
            matches = (
                isinstance(rows, list) and len(rows) == len(planned)
                and {identity(row) for row in rows} == {identity(entry) for entry in planned.values()}
            )
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ValueError(f"Cannot read existing {manifest.name}. {hint}") from exc
        if not matches:
            raise ValueError(f"Existing {manifest.name} does not match this selection. {hint}")


def export_bundle(
    workspace: Path,
    dest_dir: Path,
    site_filter: str = "all",
    slug_filter: set[str] | None = None,
    allow_unverified: bool = False,
    allow_unreviewed: bool = False,
) -> dict:
    warnings = []
    items, publish_guides, skipped_reasons = build_publish_manifest_entries(
        workspace,
        site_filter,
        slug_filter,
        allow_unverified=allow_unverified,
        allow_unreviewed=allow_unreviewed,
        warnings=warnings,
    )
    if skipped_reasons:
        detail = skipped_reasons + [f"WARNING: {w}" for w in warnings]
        raise ValueError("Blocked unverified or stale dist HTML(s): " + " | ".join(detail))
    if not items:
        raise ValueError("No verified dist/*.html files matched the requested filter.")

    _check_destination(dest_dir, {name: entry for name, _, entry in items})
    dest_dir.mkdir(parents=True, exist_ok=True)
    manifest_articles: list[dict] = []
    copied_htmls: list[str] = []
    for safe_out_name, src_html, entry in items:
        shutil.copy2(src_html, dest_dir / safe_out_name)
        if sha256_file(dest_dir / safe_out_name) != entry["html_sha256"]:
            raise ValueError(f"HTML changed during export: {safe_out_name}")
        copied_htmls.append(safe_out_name)
        manifest_articles.append(entry)

    plan = publish_groups(manifest_articles)
    manifest = {
        "schema_version": 1,
        "site_filter": site_filter,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "unreviewed_override": bool(allow_unreviewed or allow_unverified),
        "publish_guides": publish_guides,
        "article_count": len(manifest_articles),
        "articles": manifest_articles,
        "publish_groups": plan,
    }
    manifest_path = dest_dir / "publish-manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "status": "ok",
        "folder": str(dest_dir),
        "manifest_path": str(manifest_path),
        "count": len(copied_htmls),
        "files": copied_htmls,
        "warnings": warnings,
        "publish_guides": publish_guides,
        "publish_groups": plan,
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
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
