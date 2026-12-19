#!/usr/bin/env python3
"""Initialize a multi-article GEO batch with zero-404 interlinking contracts.

Link modes:
  - auto (default): selects 'same_day_mesh' when all articles share one publish date,
    or 'staggered_dag' when dates span multiple days (forbidding links to future unpublished posts).
  - same_day_mesh: allow same-day siblings, recommend earlier entries for sequential release.
  - staggered_dag: each article may only link to siblings with date <= its own publish date.

Sibling links are soft recommendations by default (articles may link freely to live site pages/products/older guides);
pass --strict-siblings to require all recommended earlier links.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from init_article import validate_date  # noqa: E402
from profile_loader import load_profile  # noqa: E402
from runtime_env import configure_utf8_stdio, run_utf8  # noqa: E402

configure_utf8_stdio()

BATCH_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


def _build_article_urls(slug: str, langs: list[str], templates: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for lang in langs:
        tpl = (templates.get(lang) or "").strip()
        if tpl and "{slug}" in tpl:
            out[lang] = tpl.replace("{slug}", slug)
    return out


def _append_batch_links_to_fact_sheet(fact_sheet_path: Path, urls: list[str], link_mode: str) -> None:
    if not fact_sheet_path.is_file() or not urls:
        return
    text = fact_sheet_path.read_text(encoding="utf-8")
    marker = "## Batch Sibling URLs"
    if marker in text:
        return
    block = (
        f"\n{marker} ({link_mode}, optional contextual links)\n\n"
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
    parser.add_argument("--force", action="store_true", help="Pass --force to init_article.py")
    args = parser.parse_args()

    ws = Path(args.workspace).expanduser().resolve()
    profile = load_profile(args.site.strip().lower(), workspace=ws)
    langs = list(profile["languages"])
    templates = profile.get("article_url_template") or {}

    spec_path = Path(args.spec).expanduser().resolve()
    raw_spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if isinstance(raw_spec, list):
        items = raw_spec
        spec_batch_id = ""
    elif isinstance(raw_spec, dict) and isinstance(raw_spec.get("articles"), list):
        items = raw_spec["articles"]
        spec_batch_id = str(raw_spec.get("batch_id") or "").strip()
    else:
        print("ERROR: Batch spec must be a JSON array or object with 'articles' list.", file=sys.stderr)
        return 2

    if not items:
        print("ERROR: Batch spec contains no articles.", file=sys.stderr)
        return 2

    batch_id = args.batch_id.strip() or spec_batch_id or f"batch-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    if not BATCH_ID_RE.fullmatch(batch_id) or ".." in batch_id:
        print(f"ERROR: Invalid batch_id '{batch_id}'. Use a single safe name (letters, digits, '.', '_', '-').", file=sys.stderr)
        return 2
    try:
        dates = [validate_date(str(it.get("date") or "")) for it in items]
    except ValueError as exc:
        parser.error(str(exc))
    unique_dates = {d for d in dates if d}
    link_mode = args.link_mode
    if link_mode == "auto":
        link_mode = "same_day_mesh" if len(unique_dates) <= 1 else "staggered_dag"

    # Build expected URLs per article
    article_records: list[dict] = []
    for it, pub_date in zip(items, dates):
        slug = str(it.get("slug") or "").strip().lower()
        if not slug or not pub_date or not str(it.get("title") or "").strip():
            print(f"ERROR: Each batch item requires 'slug', 'title', and 'date': {it}", file=sys.stderr)
            return 2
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
            "urls": _build_article_urls(slug, langs, templates),
        })

    if args.strict_siblings and len(article_records) > 1:
        for lang in langs:
            if any(not item["urls"].get(lang) for item in article_records):
                parser.error(f"--strict-siblings requires article_url_template.{lang} before initialization")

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
            if other["date"] > rec["date"] or (args.strict_siblings and not earlier):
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
                    if earlier:
                        rec_lang[l].append(u)
        allowed_by_slug[slug] = allowed_lang
        recommended_by_slug[slug] = rec_lang
        forbidden_by_slug[slug] = forb_lang
        if args.strict_siblings:
            required_by_slug[slug] = rec_lang

    profile_dir = Path(profile["_meta"]["profile_dir"])
    if profile["_meta"]["scope"] == "builtin":
        profile_dir = ws / "profiles" / profile["id"]
    batches_root = (profile_dir / "batches").resolve()
    batches_root.mkdir(parents=True, exist_ok=True)
    batch_dir = (batches_root / batch_id).resolve()
    if batch_dir == batches_root or not batch_dir.is_relative_to(batches_root):
        print(f"ERROR: batch_id '{batch_id}' escapes batches directory.", file=sys.stderr)
        return 2
    batch_dir.mkdir(parents=True, exist_ok=True)
    cluster_path = batch_dir / "cluster-links.json"
    cluster_data = {
        "batch_id": batch_id,
        "site_id": profile["id"],
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "link_mode": link_mode,
        "strict_siblings": bool(args.strict_siblings),
        "articles": [
            {"slug": r["slug"], "date": r["date"], "title": r["title"], "en_title": r["en_title"], "urls": r["urls"]}
            for r in article_records
        ],
        "allowed_by_slug": allowed_by_slug,
        "recommended_by_slug": recommended_by_slug,
        "forbidden_by_slug": forbidden_by_slug,
        "required_by_slug": required_by_slug,
    }
    cluster_path.write_text(json.dumps(cluster_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    initialized: list[dict] = []
    for rec in article_records:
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
            print(f"ERROR initializing '{rec['slug']}': {proc.stderr.strip() or proc.stdout.strip()}", file=sys.stderr)
            return proc.returncode
        art_dir = Path(json.loads(proc.stdout)["article_dir"])
        state_path = art_dir / "state.json"
        st = json.loads(state_path.read_text(encoding="utf-8"))
        st["batch_id"] = batch_id
        st["batch_link_mode"] = link_mode
        st["cluster_links_path"] = str(cluster_path)
        st["expected_urls"] = rec["urls"]
        state_path.write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        all_rec_urls = [u for l in langs for u in recommended_by_slug[rec["slug"]].get(l, [])]
        _append_batch_links_to_fact_sheet(art_dir / "fact-sheet.md", all_rec_urls, link_mode)
        initialized.append({
            "slug": rec["slug"],
            "date": rec["date"],
            "article_dir": str(art_dir),
            "expected_urls": rec["urls"],
            "eligible_sibling_count": sum(len(v) for v in recommended_by_slug[rec["slug"]].values()),
        })

    print(json.dumps({
        "status": "ok",
        "batch_id": batch_id,
        "site_id": profile["id"],
        "link_mode": link_mode,
        "strict_siblings": bool(args.strict_siblings),
        "cluster_links_path": str(cluster_path),
        "articles": initialized,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
