#!/usr/bin/env python3
"""Step 3: Persistent GEO Core Question Bank & Monthly Sampling Sheet manager.

Persists two long-lived site assets inside <workspace>/profiles/<site-id>/topic-bank/:
  1. core-questions.{json,md,csv}       — Cumulative core GEO question bank with coverage state
  2. monthly-samples/YYYY-MM.{json,md,csv} — Monthly Top-15 sampling sheet with T0 & T+30d
                                             target-engine citation baseline tracking

Subcommands:
  - promote:       Promote scored Top-K short questions into the Core Bank & Monthly Sheet
  - sync-coverage: Re-check all stored core questions against live sitemap-links.json & articles
  - record-probe:  Record T0 or T+30d target-engine citation probe results & compute lift
"""
from __future__ import annotations

import argparse
from datetime import datetime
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
    SEVEN_DIMENSIONS,
    check_cannibalization,
    configure_utf8_stdio,
    dimension_label,
    load_site_context,
    normalize_dimension,
    read_text_auto,
    write_csv_bom,
    write_json,
)

configure_utf8_stdio()

MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _validate_month_and_path(samples_dir: Path, month: str) -> Path:
    m = (month or "").strip()
    if not MONTH_RE.fullmatch(m):
        raise ValueError(f"Invalid --month '{month}': expected YYYY-MM (e.g. 2026-12).")
    base = samples_dir.resolve()
    target = (base / f"{m}.json").resolve()
    if target.parent != base:
        raise ValueError(f"Month path escapes monthly-samples directory: '{month}'")
    return target


def _next_bank_id(existing_questions: list[dict[str, Any]]) -> int:
    max_num = 0
    for q in existing_questions:
        m = re.match(r"^CQ(\d+)$", str(q.get("id") or "").strip())
        if m:
            max_num = max(max_num, int(m.group(1)))
    return max_num + 1


def _parse_optional_bool(val: Any) -> bool | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "yes", "1"):
            return True
        if low in ("false", "no", "0"):
            return False
        if low in ("null", "none", "unknown", "na", "n/a", "-"):
            return None
    raise ValueError(f"Expected boolean or null for probe observation, got {val!r}")


def _compute_lift_summary(questions: list[dict[str, Any]]) -> dict[str, Any]:
    def _unpaired(ckpt: str, field: str) -> tuple[float | None, int]:
        vals = [
            q.get("baseline_probes", {}).get(ckpt, {}).get(field)
            for q in questions
            if isinstance(q.get("baseline_probes", {}).get(ckpt, {}).get(field), bool)
        ]
        if not vals:
            return None, 0
        return round(100.0 * sum(1 for v in vals if v) / len(vals), 1), len(vals)

    def _paired(field: str) -> tuple[float | None, float | None, int]:
        pairs = []
        for q in questions:
            v0 = q.get("baseline_probes", {}).get("t0", {}).get(field)
            v30 = q.get("baseline_probes", {}).get("t30", {}).get(field)
            if isinstance(v0, bool) and isinstance(v30, bool):
                pairs.append((v0, v30))
        if not pairs:
            return None, None, 0
        r0 = round(100.0 * sum(1 for a, _ in pairs if a) / len(pairs), 1)
        r30 = round(100.0 * sum(1 for _, b in pairs if b) / len(pairs), 1)
        return r0, r30, len(pairs)

    t0_m, t0_m_n = _unpaired("t0", "brand_mentioned")
    t0_c, t0_c_n = _unpaired("t0", "brand_cited")
    t30_m, t30_m_n = _unpaired("t30", "brand_mentioned")
    t30_c, t30_c_n = _unpaired("t30", "brand_cited")
    p_t0_m, p_t30_m, p_m_n = _paired("brand_mentioned")
    p_t0_c, p_t30_c, p_c_n = _paired("brand_cited")

    by_dimension: dict[str, dict[str, Any]] = {}
    for code, info in SEVEN_DIMENSIONS.items():
        subset = [q for q in questions if normalize_dimension(q.get("dimension")) == code]
        if not subset:
            continue
        t0_sub = [q.get("baseline_probes", {}).get("t0", {}).get("brand_mentioned") for q in subset if isinstance(q.get("baseline_probes", {}).get("t0", {}).get("brand_mentioned"), bool)]
        t30_sub = [q.get("baseline_probes", {}).get("t30", {}).get("brand_mentioned") for q in subset if isinstance(q.get("baseline_probes", {}).get("t30", {}).get("brand_mentioned"), bool)]
        by_dimension[code] = {
            "label": info["zh"],
            "count": len(subset),
            "t0_mention_rate": round(100.0 * sum(1 for v in t0_sub if v) / len(t0_sub), 1) if t0_sub else None,
            "t30_mention_rate": round(100.0 * sum(1 for v in t30_sub if v) / len(t30_sub), 1) if t30_sub else None,
        }

    return {
        "t0_probed_count": max(t0_m_n, t0_c_n),
        "t30_probed_count": max(t30_m_n, t30_c_n),
        "paired_count": max(p_m_n, p_c_n),
        "t0_mention_rate": t0_m,
        "t0_citation_rate": t0_c,
        "t30_mention_rate": t30_m,
        "t30_citation_rate": t30_c,
        "paired_t0_mention_rate": p_t0_m,
        "paired_t30_mention_rate": p_t30_m,
        "paired_t0_citation_rate": p_t0_c,
        "paired_t30_citation_rate": p_t30_c,
        "by_dimension": by_dimension,
    }


def _write_core_bank_views(bank_dir: Path, bank: dict[str, Any]) -> None:
    write_json(bank_dir / "core-questions.json", bank)
    items = bank.get("questions") or []
    write_csv_bom(
        bank_dir / "core-questions.csv",
        ["id", "month_added", "status", "dimension", "dimension_label", "form", "pillar", "question", "target_audience", "weighted_score", "kb_files", "matched_slug", "search_gap"],
        [
            {
                "id": q.get("id", ""),
                "month_added": q.get("month_added", ""),
                "status": q.get("status", "active"),
                "dimension": q.get("dimension", ""),
                "dimension_label": dimension_label(q.get("dimension", "")),
                "form": q.get("form", "short"),
                "pillar": q.get("pillar") or q.get("intent_cluster") or "",
                "question": q.get("question", ""),
                "target_audience": q.get("target_audience", ""),
                "weighted_score": q.get("weighted_score", ""),
                "kb_files": ", ".join(q.get("kb_files") or []),
                "matched_slug": q.get("matched_slug", ""),
                "search_gap": q.get("search_gap", ""),
            }
            for q in items
        ],
    )
    lines = [
        f"# GEO Core Question Bank — `{bank.get('site_id')}`",
        "",
        f"- **Updated**: {bank.get('updated_at')}",
        f"- **Total Questions**: {len(items)} (Active: {sum(1 for x in items if x.get('status') == 'active')}, Covered: {sum(1 for x in items if x.get('status') == 'covered')})",
        "",
        "| ID | Month | Status | Dim | Score | Pillar | GEO Short Question | KB Files | Covered Slug |",
        "| :--- | :---: | :---: | :---: | :---: | :--- | :--- | :--- | :--- |",
    ]
    for q in items:
        kbs = ", ".join(q.get("kb_files") or []) or "-"
        lines.append(
            f"| {q.get('id')} | {q.get('month_added')} | `{q.get('status')}` | `{q.get('dimension') or '-'}` | {q.get('weighted_score', '')} | "
            f"{q.get('pillar') or q.get('intent_cluster') or '-'} | {q.get('question')} | {kbs} | {q.get('matched_slug') or '-'} |"
        )
    (bank_dir / "core-questions.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_monthly_views(samples_dir: Path, month: str, sheet: dict[str, Any]) -> None:
    samples_dir.mkdir(parents=True, exist_ok=True)
    write_json(samples_dir / f"{month}.json", sheet)
    rows = sheet.get("questions") or []
    write_csv_bom(
        samples_dir / f"{month}.csv",
        [
            "rank", "id", "dimension", "dimension_label", "question", "weighted_score", "kb_files", "t0_web_search", "t0_brand_mentioned",
            "t0_brand_cited", "t0_competitors", "t30_brand_mentioned", "t30_brand_cited", "t30_cited_urls",
        ],
        [
            {
                "rank": idx,
                "id": q.get("id", ""),
                "dimension": q.get("dimension", ""),
                "dimension_label": dimension_label(q.get("dimension", "")),
                "question": q.get("question", ""),
                "weighted_score": q.get("weighted_score", ""),
                "kb_files": ", ".join(q.get("kb_files") or []),
                "t0_web_search": (q.get("baseline_probes", {}).get("t0") or {}).get("web_search_triggered", ""),
                "t0_brand_mentioned": (q.get("baseline_probes", {}).get("t0") or {}).get("brand_mentioned", ""),
                "t0_brand_cited": (q.get("baseline_probes", {}).get("t0") or {}).get("brand_cited", ""),
                "t0_competitors": ", ".join((q.get("baseline_probes", {}).get("t0") or {}).get("top_competitors") or []),
                "t30_brand_mentioned": (q.get("baseline_probes", {}).get("t30") or {}).get("brand_mentioned", ""),
                "t30_brand_cited": (q.get("baseline_probes", {}).get("t30") or {}).get("brand_cited", ""),
                "t30_cited_urls": ", ".join((q.get("baseline_probes", {}).get("t30") or {}).get("cited_urls") or []),
            }
            for idx, q in enumerate(rows, start=1)
        ],
    )
    lift = sheet.get("lift_summary") or {}
    lines = [
        f"# Monthly GEO Sampling Sheet — `{sheet.get('site_id')}` ({month})",
        "",
        f"- **Market**: `{sheet.get('market')}` | **Target Primary Engine**: `{sheet.get('primary_engine')}`",
        f"- **Questions**: {len(rows)} | **Created**: {sheet.get('created_at')}",
    ]
    if lift:
        lines.append(
            f"- **Citation Lift (`T0 -> T+30d`)**: Mention Rate `{lift.get('t0_mention_rate')}% -> {lift.get('t30_mention_rate')}%` | "
            f"Direct Citation Rate `{lift.get('t0_citation_rate')}% -> {lift.get('t30_citation_rate')}%`"
        )
    lines.extend([
        "",
        "| Rank | ID | Dim | Score | GEO Short Question | KB Files | T0 Mentioned | T0 Cited | T+30d Mentioned | T+30d Cited |",
        "| :---: | :--- | :---: | :---: | :--- | :--- | :---: | :---: | :---: | :---: |",
    ])
    for idx, q in enumerate(rows, start=1):
        t0 = q.get("baseline_probes", {}).get("t0") or {}
        t30 = q.get("baseline_probes", {}).get("t30") or {}
        lines.append(
            f"| {idx} | {q.get('id')} | `{q.get('dimension') or '-'}` | {q.get('weighted_score', '')} | {q.get('question')} | "
            f"{', '.join(q.get('kb_files') or []) or '-'} | {t0.get('brand_mentioned', '-')} | {t0.get('brand_cited', '-')} | "
            f"{t30.get('brand_mentioned', '-')} | {t30.get('brand_cited', '-')} |"
        )
    (samples_dir / f"{month}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_promote(args: argparse.Namespace) -> int:
    ws = Path(args.workspace).expanduser().resolve()
    ctx = load_site_context(ws, args.site)
    bank_dir = Path(ctx["topic_bank_dir"])
    bank_dir.mkdir(parents=True, exist_ok=True)
    month = args.month.strip() or datetime.now().strftime("%Y-%m")
    samples_dir = bank_dir / "monthly-samples"
    try:
        sheet_path = _validate_month_and_path(samples_dir, month)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    raw = json.loads(read_text_auto(Path(args.scored).expanduser().resolve()))
    if isinstance(raw, dict) and "ranking" in raw:
        selected = list(raw["ranking"].get("selected_top_k") or [])
        market = str(args.market or raw.get("market") or "cn")
        primaries = raw["ranking"].get("primary_judges") or []
        primary_engine = primaries[0] if primaries else ("doubao" if market == "cn" else "gpt")
    elif isinstance(raw, list):
        selected = raw
        market = str(args.market or "cn")
        primary_engine = "doubao" if market == "cn" else "gpt"
    else:
        print("ERROR: Input must be a score_candidates.py output JSON or a list of question objects.", file=sys.stderr)
        return 2

    if args.limit > 0:
        selected = selected[: args.limit]
    if not selected:
        print("ERROR: No selected questions to promote.", file=sys.stderr)
        return 2

    core_path = bank_dir / "core-questions.json"
    if core_path.is_file():
        bank = json.loads(core_path.read_text(encoding="utf-8"))
    else:
        bank = {"site_id": ctx["site_id"], "updated_at": "", "questions": []}

    existing_by_text = {str(q.get("question") or "").strip().lower(): q for q in bank.get("questions") or []}
    next_id_num = _next_bank_id(bank.get("questions") or [])

    # Preserve existing monthly sampling sheet & recorded T0/T30 probes on re-promote
    prev_sheet: dict[str, Any] = {}
    prev_monthly_by_id: dict[str, dict[str, Any]] = {}
    prev_monthly_by_text: dict[str, dict[str, Any]] = {}
    prev_archived_by_id: dict[str, dict[str, Any]] = {}
    if sheet_path.is_file():
        try:
            prev_sheet = json.loads(sheet_path.read_text(encoding="utf-8"))
            for pq in prev_sheet.get("questions") or []:
                if isinstance(pq, dict):
                    if pq.get("id"):
                        prev_monthly_by_id[str(pq["id"])] = pq
                    qt = str(pq.get("question") or "").strip().lower()
                    if qt:
                        prev_monthly_by_text[qt] = pq
            for aq in prev_sheet.get("archived_questions") or []:
                if isinstance(aq, dict) and aq.get("id"):
                    prev_archived_by_id[str(aq["id"])] = aq
        except (OSError, json.JSONDecodeError):
            prev_sheet = {}

    monthly_rows: list[dict[str, Any]] = []
    added = 0
    updated = 0

    for item in selected:
        q_text = str(item.get("question") or "").strip()
        if not q_text:
            continue
        kb_files = list((item.get("kb_grounding") or {}).get("matched_files") or item.get("kb_files") or [])
        cann = item.get("cannibalization") or {}
        status = "covered" if cann.get("status") == "covered" else "active"
        key = q_text.lower()
        cand_id = str(item.get("id") or "").strip()
        dim_code = normalize_dimension(item.get("dimension") or item.get("dim") or item.get("维度"))

        if key in existing_by_text:
            rec = existing_by_text[key]
            rec["weighted_score"] = item.get("weighted_score", rec.get("weighted_score"))
            rec["last_sampled_month"] = month
            if cand_id:
                rec["source_candidate_id"] = cand_id
            if dim_code:
                rec["dimension"] = dim_code
            if kb_files:
                rec["kb_files"] = kb_files
            updated += 1
        else:
            bank_id = f"CQ{next_id_num:03d}"
            next_id_num += 1
            rec = {
                "id": bank_id,
                "source_candidate_id": cand_id,
                "month_added": month,
                "last_sampled_month": month,
                "status": status,
                "dimension": dim_code,
                "form": str(item.get("form") or ("long" if len(q_text) > 22 else "short")),
                "pillar": str(item.get("pillar") or item.get("intent_cluster") or ""),
                "question": q_text,
                "seed_keyword": str(item.get("seed_keyword") or ""),
                "target_audience": str(item.get("target_audience") or ""),
                "search_gap": str(item.get("search_gap") or ""),
                "kb_evidence_anchor": str(item.get("kb_evidence_anchor") or ""),
                "kb_files": kb_files,
                "weighted_score": item.get("weighted_score", 0.0),
                "judge_scores": item.get("judge_scores") or {},
                "matched_slug": str(cann.get("matched_slug") or ""),
            }
            bank["questions"].append(rec)
            existing_by_text[key] = rec
            added += 1

        prev_row = prev_monthly_by_id.get(rec["id"]) or prev_archived_by_id.get(rec["id"]) or prev_monthly_by_text.get(key)
        default_probes = {
            "t0": {
                "probed_at": "",
                "engine": primary_engine,
                "web_search_triggered": None,
                "brand_mentioned": None,
                "brand_cited": None,
                "cited_urls": [],
                "top_competitors": [],
                "notes": "",
            },
            "t30": {
                "probed_at": "",
                "engine": primary_engine,
                "web_search_triggered": None,
                "brand_mentioned": None,
                "brand_cited": None,
                "cited_urls": [],
                "top_competitors": [],
                "notes": "",
            },
        }
        preserved_probes = prev_row.get("baseline_probes") if isinstance(prev_row, dict) and isinstance(prev_row.get("baseline_probes"), dict) else default_probes

        monthly_rows.append({
            "id": rec["id"],
            "source_candidate_id": rec.get("source_candidate_id", ""),
            "dimension": rec.get("dimension", ""),
            "question": q_text,
            "weighted_score": rec["weighted_score"],
            "kb_files": rec["kb_files"],
            "target_audience": rec["target_audience"],
            "pillar": rec["pillar"],
            "baseline_probes": preserved_probes,
        })

    def _has_recorded_probe(row: dict[str, Any]) -> bool:
        bp = row.get("baseline_probes")
        if not isinstance(bp, dict):
            return False
        for cp in ("t0", "t30"):
            obs = bp.get(cp)
            if isinstance(obs, dict) and (
                obs.get("probed_at")
                or obs.get("brand_mentioned") is not None
                or obs.get("brand_cited") is not None
                or obs.get("notes")
            ):
                return True
        return False

    active_ids = {str(r["id"]) for r in monthly_rows}
    archived_map: dict[str, dict[str, Any]] = {
        qid: row for qid, row in prev_archived_by_id.items() if qid not in active_ids
    }
    for qid, prow in prev_monthly_by_id.items():
        if qid not in active_ids and _has_recorded_probe(prow):
            archived_entry = dict(prow)
            archived_entry["archived_at"] = datetime.now().isoformat(timespec="seconds")
            archived_map[qid] = archived_entry
    archived_questions = [archived_map[k] for k in sorted(archived_map)]

    bank["updated_at"] = datetime.now().isoformat(timespec="seconds")
    _write_core_bank_views(bank_dir, bank)

    sheet = {
        "site_id": ctx["site_id"],
        "month": month,
        "market": market,
        "primary_engine": primary_engine,
        "created_at": str(prev_sheet.get("created_at") or datetime.now().isoformat(timespec="seconds")),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "questions": monthly_rows,
        "archived_questions": archived_questions,
        "lift_summary": _compute_lift_summary(monthly_rows),
    }
    _write_monthly_views(samples_dir, month, sheet)

    print(json.dumps({
        "status": "ok",
        "site_id": ctx["site_id"],
        "month": month,
        "added_to_core_bank": added,
        "updated_in_core_bank": updated,
        "total_core_questions": len(bank["questions"]),
        "monthly_sample_count": len(monthly_rows),
        "core_bank_path": str(core_path),
        "monthly_sample_path": str(samples_dir / f"{month}.json"),
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_sync_coverage(args: argparse.Namespace) -> int:
    ws = Path(args.workspace).expanduser().resolve()
    ctx = load_site_context(ws, args.site)
    bank_dir = Path(ctx["topic_bank_dir"])
    core_path = bank_dir / "core-questions.json"
    if not core_path.is_file():
        print(f"ERROR: Core question bank not found: {core_path}", file=sys.stderr)
        return 2

    bank = json.loads(core_path.read_text(encoding="utf-8"))
    questions = bank.get("questions") or []
    cann_list = check_cannibalization(
        questions,
        ctx["existing_articles"],
        block_threshold=args.block_threshold,
        warn_threshold=args.warn_threshold,
    )
    flipped = 0
    for q, c in zip(questions, cann_list):
        prev = q.get("status")
        q["matched_slug"] = c["matched_slug"]
        q["max_sim"] = c["max_sim"]
        if c["status"] == "covered":
            q["status"] = "covered"
        elif prev == "covered":
            q["status"] = "active"
        if q["status"] != prev:
            flipped += 1
    bank["updated_at"] = datetime.now().isoformat(timespec="seconds")
    _write_core_bank_views(bank_dir, bank)

    print(json.dumps({
        "status": "ok",
        "site_id": ctx["site_id"],
        "total": len(questions),
        "covered": sum(1 for x in questions if x.get("status") == "covered"),
        "active": sum(1 for x in questions if x.get("status") == "active"),
        "status_changes": flipped,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_record_probe(args: argparse.Namespace) -> int:
    ws = Path(args.workspace).expanduser().resolve()
    ctx = load_site_context(ws, args.site)
    samples_dir = Path(ctx["topic_bank_dir"]) / "monthly-samples"
    try:
        sheet_path = _validate_month_and_path(samples_dir, args.month)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not sheet_path.is_file():
        print(f"ERROR: Monthly sampling sheet not found: {sheet_path}", file=sys.stderr)
        return 2

    sheet = json.loads(sheet_path.read_text(encoding="utf-8"))
    probe_data = json.loads(read_text_auto(Path(args.probes).expanduser().resolve()))
    probe_list = probe_data if isinstance(probe_data, list) else (probe_data.get("probes") or [])
    by_id = {str(p.get("id") or "").strip(): p for p in probe_list if isinstance(p, dict) and str(p.get("id") or "").strip()}

    updated = 0
    now = datetime.now().isoformat(timespec="seconds")
    for q in sheet.get("questions") or []:
        p = by_id.get(str(q.get("id") or "")) or by_id.get(str(q.get("source_candidate_id") or ""))
        if not p:
            continue
        slot = q.setdefault("baseline_probes", {}).setdefault(args.checkpoint, {})
        slot["probed_at"] = str(p.get("probed_at") or now)
        slot["engine"] = str(p.get("engine") or sheet.get("primary_engine") or "")
        try:
            if "web_search_triggered" in p:
                slot["web_search_triggered"] = _parse_optional_bool(p.get("web_search_triggered"))
            if "brand_mentioned" in p:
                slot["brand_mentioned"] = _parse_optional_bool(p.get("brand_mentioned"))
            if "brand_cited" in p:
                slot["brand_cited"] = _parse_optional_bool(p.get("brand_cited"))
        except ValueError as exc:
            print(f"ERROR in probe '{q.get('id')}': {exc}", file=sys.stderr)
            return 2
        if "cited_urls" in p:
            slot["cited_urls"] = list(p.get("cited_urls") or [])
        if "top_competitors" in p:
            slot["top_competitors"] = list(p.get("top_competitors") or [])
        if "notes" in p:
            slot["notes"] = str(p.get("notes") or "")
        updated += 1

    sheet["updated_at"] = now
    sheet["lift_summary"] = _compute_lift_summary(sheet.get("questions") or [])
    _write_monthly_views(samples_dir, args.month, sheet)

    print(json.dumps({
        "status": "ok",
        "month": args.month,
        "checkpoint": args.checkpoint,
        "updated_questions": updated,
        "lift_summary": sheet["lift_summary"],
        "sheet_path": str(sheet_path),
    }, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage persistent GEO Core Question Bank and Monthly Sampling Sheets.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_prom = sub.add_parser("promote", help="Promote scored Top-K questions into Core Bank and Monthly Sampling Sheet")
    p_prom.add_argument("--workspace", default=".")
    p_prom.add_argument("--site", "--profile", dest="site", required=True)
    p_prom.add_argument("--scored", required=True, help="Path to score_candidates.py scored.json")
    p_prom.add_argument("--month", default="", help="Month key YYYY-MM (default: current month)")
    p_prom.add_argument("--market", default="", help="Override market (cn/global)")
    p_prom.add_argument("--limit", type=int, default=15, help="Max questions to promote (default 15)")
    p_prom.set_defaults(func=cmd_promote)

    p_sync = sub.add_parser("sync-coverage", help="Re-check Core Question Bank against live sitemap & workspace articles")
    p_sync.add_argument("--workspace", default=".")
    p_sync.add_argument("--site", "--profile", dest="site", required=True)
    p_sync.add_argument("--block-threshold", type=float, default=DEFAULT_CANNIBAL_BLOCK)
    p_sync.add_argument("--warn-threshold", type=float, default=DEFAULT_CANNIBAL_WARN)
    p_sync.set_defaults(func=cmd_sync_coverage)

    p_probe = sub.add_parser("record-probe", help="Record T0 or T+30d target-engine citation probe results")
    p_probe.add_argument("--workspace", default=".")
    p_probe.add_argument("--site", "--profile", dest="site", required=True)
    p_probe.add_argument("--month", required=True, help="Month key YYYY-MM")
    p_probe.add_argument("--checkpoint", required=True, choices=["t0", "t30"])
    p_probe.add_argument("--probes", required=True, help="JSON file of probe results [{id, brand_mentioned, brand_cited, ...}]")
    p_probe.set_defaults(func=cmd_record_probe)

    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
