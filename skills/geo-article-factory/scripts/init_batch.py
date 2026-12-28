#!/usr/bin/env python3
"""Initialize a multi-article GEO batch with zero-404 interlinking contracts.

Link modes:
  - auto (default): selects 'same_day_mesh' when all articles share one publish date,
    or 'staggered_dag' when dates span multiple days (forbidding links to future unpublished posts).
  - same_day_mesh: allow same-day siblings, recommend earlier entries for sequential release.
  - staggered_dag: each article may only link to siblings with date <= its own publish date.
  - weekly-5: require one pillar and four same-day child articles. The default hub-and-spoke
    contract requires pillar <-> child links while keeping child-to-child links optional.

Sibling links are soft recommendations by default (articles may link freely to live site pages/products/older guides);
pass --strict-siblings to require all recommended earlier links.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from audit_helpers import sha256_file  # noqa: E402
from init_article import validate_date, validate_slug  # noqa: E402
from profile_loader import load_profile  # noqa: E402
from runtime_env import configure_utf8_stdio, run_utf8  # noqa: E402

configure_utf8_stdio()

BATCH_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
INITIAL_ARTICLE_FILES = ("state.json", "brief.md", "fact-sheet.md", "assets/manifest.json")


def _initial_files(article_dir: Path) -> dict[str, str | None]:
    """Track the files init_article.py would replace during a weekly rebuild."""
    return {name: sha256_file(article_dir / name) for name in INITIAL_ARTICLE_FILES}


def _check_weekly_rebuild(cluster_path: Path, article_root: Path, slugs: set[str]) -> None:
    """Check the whole batch before any article is reinitialized, including removed siblings."""
    baseline = {}
    if cluster_path.exists():
        old = json.loads(cluster_path.read_text(encoding="utf-8"))
        baseline = old.get("initial_files") if isinstance(old, dict) else None
        if not isinstance(baseline, dict) or not baseline:
            raise ValueError(f"No initial file hashes in {cluster_path.name} for {', '.join(sorted(slugs))}.")

    conflicts = []
    for slug in sorted(slugs | {validate_slug(key) for key in baseline}):
        article_dir = article_root / slug
        if not article_dir.exists():
            continue
        expected = baseline.get(slug)
        if not isinstance(expected, dict):
            conflicts.append(f"{slug} (no initial file hashes)")
            continue
        changed = [
            name for name, digest in _initial_files(article_dir).items()
            if not digest or digest != expected.get(name)
        ]
        changed.extend(sorted(p.name for p in article_dir.glob("draft.*.md")))
        if changed:
            conflicts.append(f"{slug} ({', '.join(changed)})")
    if conflicts:
        raise ValueError("Edited or unverified articles: " + ", ".join(conflicts) + ".")


def _build_article_urls(slug: str, langs: list[str], templates: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for lang in langs:
        tpl = (templates.get(lang) or "").strip()
        if tpl and "{slug}" in tpl:
            out[lang] = tpl.replace("{slug}", slug)
    return out


def _append_batch_links_to_fact_sheet(
    fact_sheet_path: Path,
    urls: list[str],
    link_mode: str,
    *,
    required: bool = False,
    strategy: str = "",
) -> None:
    if not fact_sheet_path.is_file() or not urls:
        return
    text = fact_sheet_path.read_text(encoding="utf-8")
    marker = "## Batch Sibling URLs"
    if marker in text:
        return
    if required and strategy == "dense_mesh":
        link_label = "required same-day sibling links"
    elif required:
        link_label = "required hub links"
    else:
        link_label = "optional contextual links"
    strategy_label = f", {strategy}" if strategy else ""
    block = (
        f"\n{marker} ({link_mode}{strategy_label}, {link_label})\n\n"
        + "\n".join(f"- `{u}`" for u in urls)
        + "\n"
    )
    fact_sheet_path.write_text(text.rstrip() + "\n" + block, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Initialize a batch of GEO articles with zero-404 link rules.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    parser.add_argument("--site", "--profile", dest="site", required=True, help="Site profile ID")
    parser.add_argument("--spec", required=True, help="Path to batch JSON file (list of items or {batch_id, articles})")
    parser.add_argument("--batch-id", default="", help="Override batch ID (default: batch-YYYYMMDD-HHMMSS)")
    parser.add_argument("--link-mode", default="auto", choices=["auto", "same_day_mesh", "staggered_dag"])
    parser.add_argument("--strict-siblings", action="store_true", help="Require every eligible sibling URL in pre_review_lint")
    parser.add_argument("--force", action="store_true", help="Reinitialize existing articles. Weekly batches require unchanged files and no drafts.")
    parser.add_argument("--weekly-cluster", action="store_true", help="Require exactly five same-day articles with one pillar and four children")
    parser.add_argument("--cluster-link-strategy", choices=["selective_sibling", "dense_mesh", "hub_and_spoke"], default="", help="Link contract for a weekly cluster")
    args = parser.parse_args()

    ws = Path(args.workspace).expanduser().resolve()
    profile = load_profile(args.site.strip().lower(), workspace=ws)
    langs = list(profile["languages"])
    templates = profile.get("article_url_template") or {}

    spec_path = Path(args.spec).expanduser().resolve()
    raw_spec = json.loads(spec_path.read_text(encoding="utf-8"))
    spec_cluster_type = ""
    spec_cluster_strategy = ""
    if isinstance(raw_spec, list):
        items = raw_spec
        spec_batch_id = ""
    elif isinstance(raw_spec, dict) and isinstance(raw_spec.get("articles"), list):
        items = raw_spec["articles"]
        spec_batch_id = str(raw_spec.get("batch_id") or "").strip()
        spec_cluster_type = str(raw_spec.get("cluster_type") or "").strip().lower()
        spec_cluster_strategy = str(raw_spec.get("cluster_link_strategy") or "").strip().lower()
    else:
        print("ERROR: Batch spec must be a JSON array or object with 'articles' list.", file=sys.stderr)
        return 2

    if not items:
        print("ERROR: Batch spec contains no articles.", file=sys.stderr)
        return 2
    if any(not isinstance(item, dict) for item in items):
        print("ERROR: Every batch item must be a JSON object.", file=sys.stderr)
        return 2

    def _first_value(item: dict, *keys: str) -> str:
        for key in keys:
            value = str(item.get(key) or "").strip()
            if value:
                return value
        return ""

    weekly_cluster = bool(args.weekly_cluster or spec_cluster_type == "weekly-5" or (isinstance(raw_spec, dict) and raw_spec.get("weekly_cluster")))
    cluster_strategy = args.cluster_link_strategy or spec_cluster_strategy or "hub_and_spoke"
    if cluster_strategy == "selective_sibling":
        cluster_strategy = "hub_and_spoke"
    if cluster_strategy not in {"hub_and_spoke", "dense_mesh"}:
        print(f"ERROR: Unknown cluster link strategy '{cluster_strategy}'.", file=sys.stderr)
        return 2
    if weekly_cluster:
        if len(items) != 5:
            print(f"ERROR: Weekly cluster requires exactly 5 articles, got {len(items)}.", file=sys.stderr)
            return 2
        roles = [_first_value(it, "cluster_role", "role").lower() for it in items]
        if roles.count("pillar") != 1 or roles.count("child") != 4:
            print("ERROR: Weekly cluster requires exactly one cluster_role=pillar and four cluster_role=child items.", file=sys.stderr)
            return 2
        required_fields = ("main_question", "ai_citation_angle", "conversion_intent", "kb_evidence", "exclusion_boundary")
        def _cluster_value(item: dict, key: str) -> str:
            aliases = {
                "main_question": ("main_question", "source_question", "question"),
                "kb_evidence": ("kb_evidence", "kb_evidence_anchor"),
                "exclusion_boundary": ("exclusion_boundary", "exclusion_boundaries", "exclusions"),
            }
            for candidate in aliases.get(key, (key,)):
                value = str(item.get(candidate) or "").strip()
                if value:
                    return value
            return ""
        incomplete = [str(it.get("slug") or idx + 1) for idx, it in enumerate(items) if any(not _cluster_value(it, key) for key in required_fields)]
        if incomplete:
            print(f"ERROR: Weekly cluster metadata incomplete for: {', '.join(incomplete)}.", file=sys.stderr)
            return 2
    try:
        dates = [validate_date(str(it.get("date") or "")) for it in items]
    except ValueError as exc:
        parser.error(str(exc))
    unique_dates = {d for d in dates if d}
    if weekly_cluster and len(unique_dates) != 1:
        print("ERROR: Weekly cluster requires all five articles to use the same publish date.", file=sys.stderr)
        return 2
    if weekly_cluster and any(not (templates.get(lang) or "").strip() or "{slug}" not in str(templates.get(lang) or "") for lang in langs):
        parser.error("--weekly-cluster requires article_url_template for every profile language")
    link_mode = args.link_mode
    if link_mode == "auto":
        link_mode = "same_day_mesh" if len(unique_dates) <= 1 else "staggered_dag"
    if weekly_cluster and link_mode != "same_day_mesh":
        print("ERROR: Weekly cluster requires link_mode=same_day_mesh.", file=sys.stderr)
        return 2

    explicit_batch_id = args.batch_id.strip() or spec_batch_id
    if explicit_batch_id:
        batch_id = explicit_batch_id
    elif weekly_cluster:
        # Keep the factory's implicit weekly ID identical to export_batch_plan.py.
        batch_id = f"weekly-{next(iter(unique_dates))}"
    else:
        batch_id = f"batch-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    if not BATCH_ID_RE.fullmatch(batch_id) or ".." in batch_id:
        print(f"ERROR: Invalid batch_id '{batch_id}'. Use a single safe name (letters, digits, '.', '_', '-').", file=sys.stderr)
        return 2
    if not weekly_cluster and not explicit_batch_id:
        default_batch_id = batch_id
        profile_dir_for_id = Path(profile["_meta"]["profile_dir"])
        if profile["_meta"]["scope"] == "builtin":
            profile_dir_for_id = ws / "profiles" / profile["id"]
        batches_dir_for_id = profile_dir_for_id / "batches"
        suffix = 2
        while (batches_dir_for_id / batch_id / "cluster-links.json").is_file():
            batch_id = f"{default_batch_id}-{suffix}"
            suffix += 1

    # Build expected URLs per article
    article_records: list[dict] = []
    seen_slugs: set[str] = set()

    for it, pub_date in zip(items, dates):
        slug = str(it.get("slug") or "").strip().lower()
        if not slug or not pub_date or not str(it.get("title") or "").strip():
            print(f"ERROR: Each batch item requires 'slug', 'title', and 'date': {it}", file=sys.stderr)
            return 2
        try:
            slug = validate_slug(slug)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        if slug in seen_slugs:
            print(f"ERROR: Duplicate slug in batch spec: '{slug}'.", file=sys.stderr)
            return 2
        seen_slugs.add(slug)
        raw_kb = it.get("kb")
        if isinstance(raw_kb, list):
            kb_list = [str(x).strip() for x in raw_kb if str(x).strip()]
        elif isinstance(raw_kb, str) and raw_kb.strip():
            kb_list = [raw_kb.strip()]
        else:
            kb_list = []
        article_records.append({
            "slug": slug,
            "date": pub_date,
            "title": str(it["title"]).strip(),
            "en_title": str(it.get("en_title") or "").strip(),
            "purpose": str(it.get("purpose") or "GEO authority article").strip(),
            "kb": kb_list,
            "cluster_role": _first_value(it, "cluster_role", "role").lower(),
            "main_question": _first_value(it, "main_question", "source_question", "question"),
            "ai_citation_angle": str(it.get("ai_citation_angle") or "").strip(),
            "conversion_intent": str(it.get("conversion_intent") or "").strip(),
            "kb_evidence": _first_value(it, "kb_evidence", "kb_evidence_anchor"),
            "exclusion_boundary": _first_value(it, "exclusion_boundary", "exclusion_boundaries", "exclusions"),
            "interlink_relationships": it.get("interlink_relationships") or it.get("interlink_relation") or it.get("link_relationships") or [],
            "urls": _build_article_urls(slug, langs, templates),
        })

    if weekly_cluster:
        for record in article_records:
            record["cluster_id"] = batch_id

    if args.strict_siblings and len(article_records) > 1:
        for lang in langs:
            if any(not item["urls"].get(lang) for item in article_records):
                parser.error(f"--strict-siblings requires article_url_template.{lang} before initialization")

    # Complete the checks that init_article.py would perform for every item before
    # creating any article or batch directory. This keeps a bad weekly spec
    # transactional instead of leaving earlier article workspaces behind.
    article_root = ws / "articles"
    for rec in article_records:
        kb_items = rec["kb"] or ([str(profile.get("default_kb"))] if profile.get("default_kb") else [])
        if not kb_items:
            print(f"ERROR: Article '{rec['slug']}' has no knowledge base. Add 'kb' or configure profile.default_kb.", file=sys.stderr)
            return 2
        missing_kb = [p for p in kb_items if not Path(p).expanduser().is_file()]
        if missing_kb:
            print(f"ERROR: Knowledge base file not found for '{rec['slug']}': {missing_kb[0]}", file=sys.stderr)
            return 2
        article_dir = article_root / rec["slug"]
        if article_dir.exists() and not args.force:
            print(f"ERROR: Article workspace already exists: {article_dir} (pass --force to reinitialize)", file=sys.stderr)
            return 1

    profile_dir = Path(profile["_meta"]["profile_dir"])
    if profile["_meta"]["scope"] == "builtin":
        profile_dir = ws / "profiles" / profile["id"]
    batches_root = (profile_dir / "batches").resolve()
    batch_dir = (batches_root / batch_id).resolve()
    if batch_dir == batches_root or not batch_dir.is_relative_to(batches_root):
        print(f"ERROR: batch_id '{batch_id}' escapes batches directory.", file=sys.stderr)
        return 2
    cluster_path = batch_dir / "cluster-links.json"
    if cluster_path.exists() and not args.force:
        print(f"ERROR: Batch '{batch_id}' already exists. Pass --force to replace its cluster contract.", file=sys.stderr)
        return 1
    if weekly_cluster and args.force:
        try:
            _check_weekly_rebuild(cluster_path, article_root, seen_slugs)
        except (OSError, ValueError) as exc:
            print(
                f"ERROR: Weekly rebuild stopped before writing articles. {exc}\n"
                "Review the existing files or export a separate plan without --init-batch.",
                file=sys.stderr,
            )
            return 1

    # Compute per-article allowed, recommended & forbidden sibling URLs
    allowed_by_slug: dict[str, dict[str, list[str]]] = {}
    recommended_by_slug: dict[str, dict[str, list[str]]] = {}
    forbidden_by_slug: dict[str, dict[str, list[str]]] = {}
    required_by_slug: dict[str, dict[str, list[str]]] = {}

    for index, rec in enumerate(article_records):
        slug = rec["slug"]
        allowed_lang: dict[str, list[str]] = {l: [] for l in langs}
        rec_lang: dict[str, list[str]] = {l: [] for l in langs}
        forb_lang: dict[str, list[str]] = {l: [] for l in langs}
        for other_index, other in enumerate(article_records):
            if other["slug"] == slug:
                continue
            earlier = (other["date"], other_index) < (rec["date"], index)
            if weekly_cluster:
                is_hub_edge = rec.get("cluster_role") == "pillar" or other.get("cluster_role") == "pillar"
                recommend = is_hub_edge if cluster_strategy == "hub_and_spoke" else True
            else:
                recommend = earlier
            forbid_optional = args.strict_siblings and not weekly_cluster and not earlier
            if other["date"] > rec["date"] or forbid_optional:
                # Explicitly forbid links to future-dated unpublished articles (even if allow_any_links=True)
                for l in langs:
                    u = other["urls"].get(l)
                    if u:
                        forb_lang[l].append(u)
                continue
            for l in langs:
                u = other["urls"].get(l)
                if u:
                    allowed_lang[l].append(u)
                    if recommend:
                        rec_lang[l].append(u)
        allowed_by_slug[slug] = allowed_lang
        recommended_by_slug[slug] = rec_lang
        forbidden_by_slug[slug] = forb_lang
        if args.strict_siblings or weekly_cluster:
            required_by_slug[slug] = rec_lang

    batches_root_existed = batches_root.exists()
    batch_dir_existed = batch_dir.exists()
    batches_root.mkdir(parents=True, exist_ok=True)
    batch_dir.mkdir(parents=True, exist_ok=True)
    staged_cluster_path = batch_dir / "cluster-links.json.tmp"
    staged_cluster_path.unlink(missing_ok=True)
    cluster_data = {
        "batch_id": batch_id,
        "site_id": profile["id"],
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "link_mode": link_mode,
        "cluster_type": "weekly-5" if weekly_cluster else "",
        "cluster_link_strategy": cluster_strategy if weekly_cluster else "",
        "strict_siblings": bool(args.strict_siblings),
        "articles": [
            {"slug": r["slug"], "date": r["date"], "title": r["title"], "en_title": r["en_title"], "cluster_id": r.get("cluster_id", ""), "cluster_role": r["cluster_role"], "main_question": r["main_question"], "ai_citation_angle": r["ai_citation_angle"], "conversion_intent": r["conversion_intent"], "kb_evidence": r["kb_evidence"], "exclusion_boundary": r["exclusion_boundary"], "interlink_relationships": r["interlink_relationships"], "urls": r["urls"]}
            for r in article_records
        ],
        "allowed_by_slug": allowed_by_slug,
        "recommended_by_slug": recommended_by_slug,
        "forbidden_by_slug": forbidden_by_slug,
        "required_by_slug": required_by_slug,
    }
    staged_cluster_path.write_text(json.dumps(cluster_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    initialized: list[dict] = []
    created_article_dirs: list[Path] = []

    def _cleanup_failed_initialization() -> None:
        staged_cluster_path.unlink(missing_ok=True)
        for path in reversed(created_article_dirs):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
        if not batch_dir_existed and batch_dir.is_dir() and not cluster_path.exists():
            shutil.rmtree(batch_dir, ignore_errors=True)
        if not batches_root_existed and batches_root.is_dir():
            try:
                batches_root.rmdir()
            except OSError:
                pass

    for rec in article_records:
        expected_article_dir = article_root / rec["slug"]
        if not expected_article_dir.exists():
            created_article_dirs.append(expected_article_dir)
        cmd = [
            sys.executable,
            str(SCRIPTS_DIR / "init_article.py"),
            "--workspace", str(ws),
            "--site", profile["id"],
            "--slug", rec["slug"],
            "--title", rec["title"],
            "--date", rec["date"],
            "--purpose", rec["purpose"],
        ]
        if rec["en_title"]:
            cmd.extend(["--en-title", rec["en_title"]])
        if rec["kb"]:
            for kb_item in rec["kb"]:
                cmd.extend(["--kb", kb_item])
        if args.force:
            cmd.append("--force")
        proc = run_utf8(cmd)
        if proc.returncode != 0:
            _cleanup_failed_initialization()
            print(f"ERROR initializing '{rec['slug']}': {proc.stderr.strip() or proc.stdout.strip()}", file=sys.stderr)
            return proc.returncode
        art_dir = Path(json.loads(proc.stdout)["article_dir"])
        state_path = art_dir / "state.json"
        st = json.loads(state_path.read_text(encoding="utf-8"))
        st["batch_id"] = batch_id
        st["batch_link_mode"] = link_mode
        st["cluster_links_path"] = str(cluster_path)
        st["cluster_type"] = "weekly-5" if weekly_cluster else ""
        st["cluster_link_strategy"] = cluster_strategy if weekly_cluster else ""
        st["cluster_id"] = batch_id if weekly_cluster else ""
        st["cluster_role"] = rec["cluster_role"]
        st["main_question"] = rec["main_question"]
        st["ai_citation_angle"] = rec["ai_citation_angle"]
        st["conversion_intent"] = rec["conversion_intent"]
        st["kb_evidence"] = rec["kb_evidence"]
        st["exclusion_boundary"] = rec["exclusion_boundary"]
        st["interlink_relationships"] = rec["interlink_relationships"]
        st["expected_urls"] = rec["urls"]
        state_path.write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        all_rec_urls = [u for l in langs for u in recommended_by_slug[rec["slug"]].get(l, [])]
        _append_batch_links_to_fact_sheet(
            art_dir / "fact-sheet.md", all_rec_urls, link_mode,
            required=weekly_cluster,
            strategy=cluster_strategy if weekly_cluster else "",
        )
        if weekly_cluster:
            brief_path = art_dir / "brief.md"
            brief = brief_path.read_text(encoding="utf-8") if brief_path.is_file() else ""
            if "## Weekly Cluster Contract" not in brief:
                brief += (
                    "\n## Weekly Cluster Contract\n\n"
                    f"- **Cluster ID**: `{batch_id}`\n"
                    f"- **Role**: `{rec['cluster_role']}`\n"
                    f"- **Main Question**: {rec['main_question']}\n"
                    f"- **AI Citation Angle**: {rec['ai_citation_angle']}\n"
                    f"- **Conversion Intent**: {rec['conversion_intent']}\n"
                    f"- **KB Evidence**: {rec['kb_evidence']}\n"
                    f"- **Exclusion Boundary**: {rec['exclusion_boundary']}\n"
                    f"- **Link Strategy**: `{cluster_strategy}`\n"
                )
                brief_path.write_text(brief.rstrip() + "\n", encoding="utf-8")
            # Snapshot each article after adding its batch metadata, links and brief.
            cluster_data.setdefault("initial_files", {})[rec["slug"]] = _initial_files(art_dir)
        initialized.append({
            "slug": rec["slug"],
            "date": rec["date"],
            "article_dir": str(art_dir),
            "expected_urls": rec["urls"],
            "eligible_sibling_count": sum(len(v) for v in recommended_by_slug[rec["slug"]].values()),
        })

    if weekly_cluster:
        staged_cluster_path.write_text(json.dumps(cluster_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    staged_cluster_path.replace(cluster_path)

    print(json.dumps({
        "status": "ok",
        "batch_id": batch_id,
        "site_id": profile["id"],
        "link_mode": link_mode,
        "cluster_type": "weekly-5" if weekly_cluster else "",
        "cluster_link_strategy": cluster_strategy if weekly_cluster else "",
        "strict_siblings": bool(args.strict_siblings),
        "cluster_links_path": str(cluster_path),
        "articles": initialized,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
