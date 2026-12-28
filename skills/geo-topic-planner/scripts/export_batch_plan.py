#!/usr/bin/env python3
"""Step 5: Export approved monthly Top-N GEO titles into an init_batch.py-ready batch-plan.json.

Enforces final pre-production safety checks:
  - Rejects vetoed candidates and covered cannibalized duplicates (unless --allow-refresh)
  - Locks unique ASCII slugs (preventing collisions with existing site slugs or within batch)
  - Verifies KB file bindings
  - Assigns staggered or same-day publish dates
  - Optionally invokes geo-article-factory/scripts/init_batch.py directly (--init-batch)
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from planner_common import (  # noqa: E402
    DEFAULT_CANNIBAL_BLOCK,
    DEFAULT_CANNIBAL_WARN,
    FACTORY_DIR,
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


def _first_value(item: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = str(item.get(key) or "").strip()
        if value:
            return value
    return ""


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
    parser.add_argument("--count", type=int, default=20, help="Max number of articles to schedule (default 20)")
    parser.add_argument("--start-date", required=True, help="First publish date YYYY-MM-DD")
    parser.add_argument("--cadence", default="weekdays", choices=["weekdays", "daily", "every-2-days", "same-day"])
    parser.add_argument("--batch-id", default="", help="Batch ID (default: plan-YYYY-MM, or weekly-YYYY-MM-DD for --weekly-cluster)")
    parser.add_argument("--ids", help="Comma-separated approved candidate IDs, each present exactly once")
    parser.add_argument("--allow-refresh", action="store_true", help="Allow already-covered topics into the batch (for refresh)")
    parser.add_argument("--require-kb", action="store_true", help="Skip/fail items with no matched KB file")
    parser.add_argument("--block-threshold", type=float, default=DEFAULT_CANNIBAL_BLOCK)
    parser.add_argument("--warn-threshold", type=float, default=DEFAULT_CANNIBAL_WARN)
    parser.add_argument("--out", default="", help="Output batch-plan.json path")
    parser.add_argument("--init-batch", action="store_true", help="Immediately invoke geo-article-factory/scripts/init_batch.py")
    parser.add_argument("--force", action="store_true", help="Replace a weekly plan or contract. With --init-batch, only unchanged articles may be reinitialized.")
    parser.add_argument("--weekly-cluster", action="store_true", help="Require a fixed 5-article weekly cluster with one pillar and four children published on the same date")
    parser.add_argument("--cluster-link-strategy", choices=["hub_and_spoke", "dense_mesh"], default="", help="Weekly cluster link contract")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be at least 1")

    ws = Path(args.workspace).expanduser().resolve()
    ctx = load_site_context(ws, args.site)

    raw = json.loads(read_text_auto(Path(args.input).expanduser().resolve()))
    weekly_cluster = bool(args.weekly_cluster or (isinstance(raw, dict) and (str(raw.get("cluster_type") or "").strip().lower() == "weekly-5" or raw.get("weekly_cluster"))))
    raw_cluster_strategy = str(raw.get("cluster_link_strategy") or "").strip().lower() if isinstance(raw, dict) else ""
    cluster_link_strategy = args.cluster_link_strategy or raw_cluster_strategy or "hub_and_spoke"
    if cluster_link_strategy == "selective_sibling":
        cluster_link_strategy = "hub_and_spoke"
    if weekly_cluster and cluster_link_strategy not in {"hub_and_spoke", "dense_mesh"}:
        print(f"ERROR: Unknown weekly cluster link strategy '{cluster_link_strategy}'.", file=sys.stderr)
        return 2
    if isinstance(raw, dict) and "ranking" in raw:
        ranking = raw["ranking"]
        source_items = list((ranking.get("all_ranked") if args.ids else None) or ranking.get("selected_top_k") or [])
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

    if weekly_cluster and args.cadence != "same-day":
        print("ERROR: --weekly-cluster requires --cadence same-day so all five articles share one publish date.", file=sys.stderr)
        return 2

    if args.ids is not None:
        wanted = [x.strip() for x in args.ids.split(",")]
        if "" in wanted:
            print("ERROR: --ids contains an empty candidate ID. Check commas and missing IDs.", file=sys.stderr)
            return 2
        requested = Counter(wanted)
        duplicates = [key for key, count in requested.items() if count > 1]
        if duplicates:
            print(f"ERROR: --ids contains duplicate candidate IDs: {', '.join(duplicates)}. Keep each ID once.", file=sys.stderr)
            return 2
        by_id = {}
        for item in source_items:
            key = str(item.get("id") or "").strip()
            if key not in requested:
                continue
            if key in by_id:
                print(f"ERROR: Candidate ID {key} appears more than once in --input. Assign unique IDs.", file=sys.stderr)
                return 2
            by_id[key] = dict(item, id=key)
        missing = [key for key in wanted if key not in by_id]
        if missing:
            print(f"ERROR: --ids contains unknown candidate IDs: {', '.join(missing)}. Check --input.", file=sys.stderr)
            return 2
        source_items = [by_id[key] for key in wanted]
        if weekly_cluster and len(source_items) != 5:
            print(f"ERROR: --weekly-cluster with --ids requires exactly 5 selected IDs, got {len(source_items)}.", file=sys.stderr)
            return 2

    # Check weekly output and factory contract before running selection. This
    # keeps a rerun from reaching a misleading "no eligible articles" result
    # after the first export has already created its article workspaces.
    batch_id = args.batch_id.strip() or (f"weekly-{args.start_date}" if weekly_cluster else f"plan-{args.start_date[:7]}")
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
    if weekly_cluster:
        existing_plan = out_path.exists()
        contract_path = (Path(ctx["profile_dir"]) / "batches" / batch_id / "cluster-links.json").resolve()
        existing_contract = contract_path.exists()
        if (existing_plan or existing_contract) and not args.force:
            conflicts = []
            if existing_plan:
                conflicts.append(f"plan {out_path}")
            if existing_contract:
                conflicts.append(f"batch contract {contract_path}")
            print(
                "ERROR: Weekly export would replace an existing "
                + " and ".join(conflicts)
                + ". Pass --force to replace it explicitly. With --init-batch, edited or unverified articles are protected.",
                file=sys.stderr,
            )
            return 1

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
    target_count = 5 if weekly_cluster else args.count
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
        cluster_role = _first_value(item, "cluster_role", "role").lower()
        main_question = _first_value(item, "main_question", "source_question", "question")
        kb_evidence = _first_value(item, "kb_evidence", "kb_evidence_anchor")
        exclusion_boundary = _first_value(item, "exclusion_boundary", "exclusion_boundaries", "exclusions")
        interlink_relationships = item.get("interlink_relationships") or item.get("interlink_relation") or item.get("link_relationships") or []
        if isinstance(interlink_relationships, str):
            interlink_relationships = interlink_relationships.strip()
        accepted.append({
            "source_id": str(item.get("id") or f"T{idx:03d}"),
            "cluster_role": cluster_role,
            "main_question": main_question,
            "ai_citation_angle": ai_pos,
            "conversion_intent": conv,
            "kb_evidence": kb_evidence,
            "exclusion_boundary": exclusion_boundary,
            "interlink_relationships": interlink_relationships,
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
        if len(accepted) >= target_count:
            # Only explicit selections need an accounting for every requested ID.
            # idx is one-based and includes any candidates filtered before this one.
            if args.ids is not None:
                skipped.extend({"id": rest["id"], "reason": "count_limit"} for rest in source_items[idx:])
            break

    if not accepted:
        print(json.dumps({"status": "error", "error": "No eligible articles remained after safety checks.", "skipped": skipped}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1

    if weekly_cluster:
        if args.count not in (5, 20):
            print("ERROR: --weekly-cluster accepts --count 5 or the default 20; the cluster always exports exactly 5 articles.", file=sys.stderr)
            return 2
        if len(accepted) != 5:
            print(f"ERROR: Weekly cluster requires exactly 5 eligible articles, got {len(accepted)}.", file=sys.stderr)
            return 2
        roles = [str(a.get("cluster_role") or "").lower() for a in accepted]
        if roles.count("pillar") != 1 or roles.count("child") != 4:
            print("ERROR: Weekly cluster requires exactly one cluster_role=pillar and four cluster_role=child items.", file=sys.stderr)
            return 2
        required = ("main_question", "ai_citation_angle", "conversion_intent", "kb_evidence", "exclusion_boundary")
        missing = [str(a.get("source_id")) for a in accepted if any(not str(a.get(k) or "").strip() for k in required)]
        if missing:
            print(f"ERROR: Weekly cluster metadata incomplete for: {', '.join(missing)}. Required fields: {', '.join(required)}.", file=sys.stderr)
            return 2

    dates = _generate_dates(args.start_date, len(accepted), args.cadence)
    for rec, pub_date in zip(accepted, dates):
        rec["date"] = pub_date

    if weekly_cluster:
        for item in accepted:
            item["cluster_id"] = batch_id
    plan_payload = {
        "batch_id": batch_id,
        "site_id": ctx["site_id"],
        "market": market,
        "cadence": args.cadence,
        "cluster_type": "weekly-5" if weekly_cluster else "",
        "cluster_link_strategy": cluster_link_strategy if weekly_cluster else "",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "skipped": skipped,
        "articles": accepted,
    }
    # Human-readable Markdown + CSV schedule views
    md_lines = [
        f"# Monthly GEO Batch Plan — `{batch_id}` (`{ctx['site_id']}`)",
        "",
        f"- **Articles Scheduled**: {len(accepted)} | **Skipped**: {len(skipped)} | **Cadence**: `{args.cadence}`",
        f"- **Factory Handoff**: `python3 <GEO_FACTORY_SKILL_DIR>/scripts/init_batch.py --workspace \"{ws}\" --site {ctx['site_id']} --spec \"{out_path}\"`",
        "",
        "| # | Publish Date | Role | Dim | Locked Slug | Title | EN Title | Score | KB File |",
        "| :---: | :---: | :---: | :---: | :--- | :--- | :--- | :---: | :--- |",
    ]
    for i, a in enumerate(accepted, start=1):
        md_lines.append(
            f"| {i} | {a['date']} | `{a.get('cluster_role') or '-'}` | `{a.get('dimension') or '-'}` | `{a['slug']}` | {a['title']} | {a['en_title'] or '-'} | "
            f"{a['weighted_score']} | {', '.join(a['kb_files']) or '-'} |"
        )
    if skipped and args.ids is not None:
        md_lines.extend(["", "## Skipped candidate IDs", ""])
        for item in skipped:
            reason = f"reached --count {target_count}" if item["reason"] == "count_limit" else item["reason"]
            md_lines.append(f"- {item['id']} ({reason})")
    init_result = None
    if args.init_batch:
        init_script = FACTORY_DIR / "scripts" / "init_batch.py"
        if not init_script.is_file():
            print(f"ERROR: init_batch.py not found at {init_script}. Check GEO_FACTORY_SKILL_DIR.", file=sys.stderr)
            return 2

        # Keep all three output files untouched until the factory accepts the
        # staged spec. The staging directory lives beside the destination so
        # successful os.replace calls remain atomic on the same filesystem.
        out_path.parent.mkdir(parents=True, exist_ok=True)
        stage_dir = Path(tempfile.mkdtemp(prefix=f".{out_path.stem}.stage-", dir=str(out_path.parent)))
        stage_json = stage_dir / out_path.name
        stage_md = stage_dir / out_path.with_suffix(".md").name
        stage_csv = stage_dir / out_path.with_suffix(".csv").name
        try:
            write_json(stage_json, plan_payload)
            stage_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
            write_csv_bom(
                stage_csv,
                ["date", "cluster_id", "cluster_role", "main_question", "ai_citation_angle", "conversion_intent", "kb_evidence", "exclusion_boundary", "interlink_relationships", "dimension", "dimension_label", "slug", "title", "en_title", "purpose", "kb_files", "weighted_score", "cannibalization_status", "adjacent_slug"],
                accepted,
            )
            proc = run_utf8([
                sys.executable,
                str(init_script),
                "--workspace", str(ws),
                "--site", ctx["site_id"],
                "--spec", str(stage_json),
                *( ["--weekly-cluster"] if weekly_cluster else [] ),
                *( ["--cluster-link-strategy", cluster_link_strategy] if weekly_cluster else [] ),
                *( ["--force"] if weekly_cluster and args.force else [] ),
            ])
            if proc.returncode != 0:
                print(proc.stderr.strip() or proc.stdout.strip() or "ERROR: init_batch.py failed.", file=sys.stderr)
                return proc.returncode
            init_result = json.loads(proc.stdout)
            os.replace(stage_json, out_path)
            os.replace(stage_md, out_path.with_suffix(".md"))
            os.replace(stage_csv, out_path.with_suffix(".csv"))
        finally:
            for staged in (stage_json, stage_md, stage_csv):
                staged.unlink(missing_ok=True)
            try:
                stage_dir.rmdir()
            except OSError:
                pass
    else:
        write_json(out_path, plan_payload)
        out_path.with_suffix(".md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        write_csv_bom(
            out_path.with_suffix(".csv"),
            ["date", "cluster_id", "cluster_role", "main_question", "ai_citation_angle", "conversion_intent", "kb_evidence", "exclusion_boundary", "interlink_relationships", "dimension", "dimension_label", "slug", "title", "en_title", "purpose", "kb_files", "weighted_score", "cannibalization_status", "adjacent_slug"],
            accepted,
        )

    print(json.dumps({
        "status": "ok",
        "batch_id": batch_id,
        "site_id": ctx["site_id"],
        "scheduled_count": len(accepted),
        "skipped_count": len(skipped),
        "skipped": skipped,
        "out_json": str(out_path),
        "out_md": str(out_path.with_suffix(".md")),
        "out_csv": str(out_path.with_suffix(".csv")),
        "init_batch_result": init_result,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
