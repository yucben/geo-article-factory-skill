#!/usr/bin/env python3
"""Step 5: Export approved monthly Top-N GEO titles into an init_batch.py-ready batch-plan.json.

Enforces final pre-production safety checks:
  - Rejects vetoed candidates and covered cannibalized duplicates (unless --allow-refresh)
  - Locks unique ASCII slugs (preventing collisions with existing site slugs or within batch)
  - Verifies KB file bindings
  - Assigns staggered or same-day publish dates
  - Optionally invokes sibling geo-article-factory/scripts/init_batch.py directly (--init-batch)
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from planner_common import (  # noqa: E402
    DEFAULT_CANNIBAL_BLOCK,
    DEFAULT_CANNIBAL_WARN,
    SIBLING_FACTORY_DIR,
    VALID_SLUG_RE,
    check_cannibalization,
    check_kb_grounding,
    configure_utf8_stdio,
    dimension_label,
    load_site_context,
    normalize_dimension,
    read_text_auto,
    run_utf8,
    slugify_ascii,
    write_csv_bom,
    write_json,
)

configure_utf8_stdio()

BATCH_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


def _generate_dates(start_str: str, count: int, cadence: str) -> list[str]:
    start = date.fromisoformat(start_str)
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cadence == "same-day":
            out.append(start.isoformat())
        elif cadence == "weekdays":
            if cur.weekday() < 5:
                out.append(cur.isoformat())
            cur += timedelta(days=1)
        elif cadence == "every-2-days":
            out.append(cur.isoformat())
            cur += timedelta(days=2)
        else:  # daily
            out.append(cur.isoformat())
            cur += timedelta(days=1)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Export selected GEO titles to an init_batch.py-compatible batch-plan.json.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    parser.add_argument("--site", "--profile", dest="site", required=True, help="Site profile ID")
    parser.add_argument("--input", required=True, help="Scored titles JSON from score_candidates.py (or approved JSON array)")
    parser.add_argument("--count", type=int, default=15, help="Max number of articles to schedule (default 15)")
    parser.add_argument("--start-date", required=True, help="First publish date YYYY-MM-DD")
    parser.add_argument("--cadence", default="weekdays", choices=["weekdays", "daily", "every-2-days", "same-day"])
    parser.add_argument("--batch-id", default="", help="Batch ID (default: plan-YYYY-MM or plan-YYYYMMDD)")
    parser.add_argument("--ids", default="", help="Optional comma-separated explicit candidate IDs approved by human")
    parser.add_argument("--allow-refresh", action="store_true", help="Allow already-covered topics into the batch (for refresh)")
    parser.add_argument("--require-kb", action="store_true", help="Skip/fail items with no matched KB file")
    parser.add_argument("--block-threshold", type=float, default=DEFAULT_CANNIBAL_BLOCK)
    parser.add_argument("--warn-threshold", type=float, default=DEFAULT_CANNIBAL_WARN)
    parser.add_argument("--out", default="", help="Output batch-plan.json path")
    parser.add_argument("--init-batch", action="store_true", help="Immediately invoke sibling geo-article-factory/scripts/init_batch.py")
    args = parser.parse_args()

    ws = Path(args.workspace).expanduser().resolve()
    ctx = load_site_context(ws, args.site)

    raw = json.loads(read_text_auto(Path(args.input).expanduser().resolve()))
    if isinstance(raw, dict) and "ranking" in raw:
        source_items = list(raw["ranking"].get("all_ranked") if args.ids else (raw["ranking"].get("selected_top_k") or []))
        market = str(raw.get("market") or "cn")
    elif isinstance(raw, dict) and isinstance(raw.get("articles"), list):
        source_items = list(raw["articles"])
        market = str(raw.get("market") or "cn")
    elif isinstance(raw, list):
        source_items = list(raw)
        market = "cn"
    else:
        print("ERROR: Unsupported input JSON format.", file=sys.stderr)
        return 2

    if args.ids:
        wanted = [x.strip() for x in args.ids.split(",") if x.strip()]
        by_id = {str(it.get("id") or ""): it for it in source_items}
        source_items = [by_id[w] for w in wanted if w in by_id]

    # Re-run deterministic cannibalization & KB grounding checks on final selection
    cann_list = check_cannibalization(
        source_items,
        ctx["existing_articles"],
        block_threshold=args.block_threshold,
        warn_threshold=args.warn_threshold,
    )
    existing_slugs = {str(a.get("slug") or "").lower() for a in ctx["existing_articles"]}
    used_slugs = set(existing_slugs)
    batch_slugs: set[str] = set()
    kb_path_by_name = {f["name"]: f["path"] for f in ctx["kb_files"]}
    raw_default_kb = str(ctx["profile"].get("default_kb") or "").strip()
    resolved_default_kb = ""
    if raw_default_kb:
        cand_kb = Path(raw_default_kb)
        if not cand_kb.is_absolute():
            cand_kb = (Path(ctx["source_profile_dir"]) / cand_kb).resolve()
        if cand_kb.is_file():
            resolved_default_kb = str(cand_kb)

    accepted: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for idx, (item, cann) in enumerate(zip(source_items, cann_list), start=1):
        if item.get("veto"):
            skipped.append({"id": str(item.get("id") or idx), "reason": "vetoed"})
            continue
        is_refresh = False
        if cann["status"] == "covered":
            if not args.allow_refresh:
                skipped.append({"id": str(item.get("id") or idx), "reason": f"covered:{cann['matched_slug']}"})
                continue
            is_refresh = True
        kb_info = check_kb_grounding(item, ctx["kb_files"])
        if args.require_kb and not kb_info["grounded"]:
            skipped.append({"id": str(item.get("id") or idx), "reason": "ungrounded_kb"})
            continue

        title = str(item.get("title") or item.get("question") or "").strip()
        en_title = str(item.get("en_title") or "").strip()
        if not title and en_title:
            title = en_title
        if not title:
            skipped.append({"id": str(item.get("id") or idx), "reason": "empty_title"})
            continue

        if is_refresh and cann.get("matched_slug") and VALID_SLUG_RE.fullmatch(cann["matched_slug"]):
            # Preserve existing live slug when explicitly refreshing a covered article
            slug = cann["matched_slug"]
            if slug in batch_slugs:
                skipped.append({"id": str(item.get("id") or idx), "reason": f"duplicate_refresh_target:{slug}"})
                continue
            batch_slugs.add(slug)
        else:
            raw_slug = str(item.get("slug") or "").strip()
            base_slug = slugify_ascii(raw_slug or en_title or title, fallback=f"{ctx['site_id']}-topic-{idx:02d}")
            slug = base_slug
            suffix = 2
            while slug in used_slugs or slug in batch_slugs:
                slug = f"{base_slug[:74]}-{suffix}"
                suffix += 1
            used_slugs.add(slug)
            batch_slugs.add(slug)

        ai_pos = str(item.get("ai_citation_angle") or "").strip()
        conv = str(item.get("conversion_intent") or "").strip()
        purpose = str(item.get("purpose") or "").strip()
        if not purpose:
            parts = [p for p in (f"AI citation: {ai_pos}" if ai_pos else "", f"Conversion: {conv}" if conv else "") if p]
            purpose = " | ".join(parts) or "GEO high-intent authority article"

        matched_kb = kb_info["matched_files"]
        resolved_kbs = [kb_path_by_name[name] for name in matched_kb if name in kb_path_by_name]
        if len(resolved_kbs) > 1:
            kb_field: str | list[str] = resolved_kbs
        elif len(resolved_kbs) == 1:
            kb_field = resolved_kbs[0]
        else:
            kb_field = resolved_default_kb

        dim_code = normalize_dimension(item.get("dimension") or item.get("dim") or item.get("维度"))
        accepted.append({
            "source_id": str(item.get("id") or f"T{idx:03d}"),
            "dimension": dim_code,
            "dimension_label": dimension_label(dim_code),
            "slug": slug,
            "title": title,
            "en_title": en_title,
            "purpose": purpose,
            "kb": kb_field,
            "kb_files": matched_kb,
            "refresh_target": is_refresh,
            "source_question": str(item.get("source_question") or item.get("question") or ""),
            "weighted_score": item.get("weighted_score", 0.0),
            "cannibalization_status": cann["status"],
            "adjacent_slug": cann["matched_slug"] if cann["status"] == "adjacent" else "",
        })
        if len(accepted) >= args.count:
            break

    if not accepted:
        print(json.dumps({"status": "error", "error": "No eligible articles remained after safety checks.", "skipped": skipped}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1

    dates = _generate_dates(args.start_date, len(accepted), args.cadence)
    for rec, pub_date in zip(accepted, dates):
        rec["date"] = pub_date

    batch_id = args.batch_id.strip() or f"plan-{args.start_date[:7]}"
    if not BATCH_ID_RE.fullmatch(batch_id) or ".." in batch_id:
        print(f"ERROR: Invalid --batch-id '{batch_id}'. Use letters, digits, '.', '_', '-' only.", file=sys.stderr)
        return 2
    plans_dir = (Path(ctx["topic_bank_dir"]) / "plans").resolve()
    if args.out:
        out_path = Path(args.out).expanduser().resolve()
    else:
        out_path = (plans_dir / f"{batch_id}-batch-plan.json").resolve()
        if out_path.parent != plans_dir:
            print(f"ERROR: batch_id '{batch_id}' escapes plans directory.", file=sys.stderr)
            return 2
    plan_payload = {
        "batch_id": batch_id,
        "site_id": ctx["site_id"],
        "market": market,
        "cadence": args.cadence,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "skipped": skipped,
        "articles": accepted,
    }
    write_json(out_path, plan_payload)

    # Human-readable Markdown + CSV schedule views
    md_lines = [
        f"# Monthly GEO Batch Plan — `{batch_id}` (`{ctx['site_id']}`)",
        "",
        f"- **Articles Scheduled**: {len(accepted)} | **Skipped**: {len(skipped)} | **Cadence**: `{args.cadence}`",
        f"- **Factory Handoff**: `python3 <GEO_FACTORY_SKILL_DIR>/scripts/init_batch.py --workspace \"{ws}\" --site {ctx['site_id']} --spec \"{out_path}\"`",
        "",
        "| # | Publish Date | Dim | Locked Slug | Title | EN Title | Score | KB File |",
        "| :---: | :---: | :---: | :--- | :--- | :--- | :---: | :--- |",
    ]
    for i, a in enumerate(accepted, start=1):
        md_lines.append(
            f"| {i} | {a['date']} | `{a.get('dimension') or '-'}` | `{a['slug']}` | {a['title']} | {a['en_title'] or '-'} | "
            f"{a['weighted_score']} | {', '.join(a['kb_files']) or '-'} |"
        )
    out_path.with_suffix(".md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    write_csv_bom(
        out_path.with_suffix(".csv"),
        ["date", "dimension", "dimension_label", "slug", "title", "en_title", "purpose", "kb_files", "weighted_score", "cannibalization_status", "adjacent_slug"],
        accepted,
    )

    init_result = None
    if args.init_batch:
        init_script = SIBLING_FACTORY_DIR / "scripts" / "init_batch.py"
        if not init_script.is_file():
            print(f"ERROR: Sibling init_batch.py not found at {init_script}", file=sys.stderr)
            return 2
        proc = run_utf8([
            sys.executable,
            str(init_script),
            "--workspace", str(ws),
            "--site", ctx["site_id"],
            "--spec", str(out_path),
        ])
        if proc.returncode != 0:
            print(f"ERROR invoking init_batch.py: {proc.stderr or proc.stdout}", file=sys.stderr)
            return proc.returncode
        init_result = json.loads(proc.stdout)

    print(json.dumps({
        "status": "ok",
        "batch_id": batch_id,
        "site_id": ctx["site_id"],
        "scheduled_count": len(accepted),
        "skipped_count": len(skipped),
        "out_json": str(out_path),
        "out_md": str(out_path.with_suffix(".md")),
        "out_csv": str(out_path.with_suffix(".csv")),
        "init_batch_result": init_result,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
