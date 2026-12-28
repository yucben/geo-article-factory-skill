#!/usr/bin/env python3
"""Step 1: Multi-source seed keyword & buyer-question collector for geo-topic-planner.

Supports combining:
  - Raw CSV/TSV/TXT exports (5118, Aizhan, Ahrefs, Semrush, Google Search Console, RFQ/inquiry logs)
  - Optional free real-time search autocomplete (Baidu Suggest for ZH, Google Suggest for EN)
  - Site knowledge-base heading & capability extraction (zero-input baseline)

Outputs normalized seeds.json + cannibalization preview against live sitemap-links.json
and workspace articles, ready for Step 1 expansion into 100 GEO short questions.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import io
import json
from pathlib import Path
import re
import sys
import urllib.parse
import urllib.request

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from planner_common import (  # noqa: E402
    DEFAULT_CANNIBAL_BLOCK,
    DEFAULT_CANNIBAL_WARN,
    check_cannibalization,
    check_kb_grounding,
    configure_utf8_stdio,
    load_site_context,
    read_text_auto,
    write_csv_bom,
    write_json,
)

configure_utf8_stdio()

# Common keyword column names across 5118, Aizhan, Ahrefs, Semrush, GSC, and custom sheets
KEYWORD_COL_CANDIDATES = (
    "keyword", "keywords", "keyword text", "query", "queries", "top queries", "search query", "search queries",
    "search term", "search terms", "term", "phrase", "search phrase", "question", "title",
    "关键词", "关键字", "长尾词", "长尾关键词", "搜索词", "查询", "热门查询", "搜索查询", "提问", "短问题", "问题", "主题", "标题",
)
VOLUME_COL_CANDIDATES = (
    "volume", "search volume", "monthly search volume", "avg. monthly searches",
    "impressions", "搜索量", "月搜索量", "月均搜索量", "曝光", "曝光次数", "展示次数", "展现次数", "指数", "日均检索量",
)

SOURCE_WEIGHTS = {
    "inquiry_log": 1.0,
    "gsc": 0.95,
    "seo_csv": 0.85,
    "autocomplete": 0.80,
    "manual": 0.85,
    "kb_matrix": 0.75,
}


def _find_column(headers: list[str], names: tuple[str, ...], *, metric: bool = False) -> str:
    # Only metric labels may include trailing region or date qualifiers.
    # Query columns must match in full, so "Keyword (Difficulty)" cannot win.
    qualified = ""
    for header in headers:
        label = re.sub(r"[\s_-]+", " ", header.strip().lower())
        if label in names:
            return header
        if metric and not qualified:
            base = re.sub(r"(?:\s*(?:\([^()]+\)|（[^（）]+）))+$", "", label)
            if base in names:
                qualified = header
    return qualified


def _parse_csv_or_txt(path: Path, source_type: str) -> list[dict]:
    text = read_text_auto(path)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []

    rows_out: list[dict] = []
    if path.suffix.lower() in {".csv", ".tsv"}:
        delim = "\t" if path.suffix.lower() == ".tsv" else ","
        reader = csv.DictReader(io.StringIO(text.lstrip("\r\n")), delimiter=delim)
        raw_headers = [h for h in (reader.fieldnames or []) if h is not None]
        kw_col = _find_column(raw_headers, KEYWORD_COL_CANDIDATES)
        vol_col = _find_column(raw_headers, VOLUME_COL_CANDIDATES, metric=True)
        if kw_col:
            for r in reader:
                kw = str(r.get(kw_col) or "").strip()
                if not kw:
                    continue
                vol_raw = str(r.get(vol_col) or "").strip().replace(",", "") if vol_col else ""
                vol = int(float(vol_raw)) if re.fullmatch(r"\d+(?:\.\d+)?", vol_raw) else None
                rows_out.append({
                    "text": kw,
                    "source": source_type,
                    "source_file": path.name,
                    "source_weight": SOURCE_WEIGHTS.get(source_type, 0.8),
                    "volume": vol,
                })
            return rows_out
        # A multi-column export is never a line-oriented list of questions.
        # DictReader stores any extra columns under None for a short first row.
        if len(raw_headers) > 1 or any(None in row for row in reader):
            raise SystemExit(f"ERROR: {path.name} 未识别到查询列，请将该列表头改为“关键词”或“Top queries”后重试。")

    # Plain line-based text / inquiry log
    for ln in lines:
        clean = re.sub(r"^[\-\*\d\.\)\s]+", "", ln).strip()
        if len(clean) < 2 or clean.startswith("#"):
            continue
        rows_out.append({
            "text": clean,
            "source": source_type,
            "source_file": path.name,
            "source_weight": SOURCE_WEIGHTS.get(source_type, 0.8),
            "volume": None,
        })
    return rows_out


def fetch_autocomplete(seed: str, engine: str, timeout: int = 8) -> list[str]:
    """Fetch free public search autocomplete suggestions (Baidu ZH or Google EN)."""
    q = urllib.parse.quote(seed.strip())
    if engine == "baidu":
        url = f"https://suggestion.baidu.com/su?wd={q}&action=opensearch"
    elif engine == "google":
        url = f"https://suggestqueries.google.com/complete/search?client=firefox&q={q}"
    else:
        return []
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
        try:
            txt = raw.decode("utf-8")
        except UnicodeDecodeError:
            txt = raw.decode("gb18030", errors="replace")
        data = json.loads(txt)
        if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list):
            return [str(x).strip() for x in data[1] if str(x).strip()]
    except Exception:  # noqa: BLE001
        return []
    return []


def extract_kb_seed_hints(kb_files: list[dict]) -> list[dict]:
    """Extract clean topic seeds from KB H2/H3 headings as zero-input grounding material."""
    out: list[dict] = []
    for f in kb_files:
        for h in f.get("headings") or []:
            clean = re.sub(r"^#{1,3}\s+", "", h).strip()
            clean = re.sub(r"^\d+(?:\.\d+)*[\.\s、:：-]+", "", clean).strip()
            if len(clean) < 4:
                continue
            out.append({
                "text": clean,
                "source": "kb_matrix",
                "source_file": f["name"],
                "source_weight": SOURCE_WEIGHTS["kb_matrix"],
                "volume": None,
            })
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect and normalize multi-source GEO topic seeds with cannibalization pre-check.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    parser.add_argument("--site", "--profile", dest="site", required=True, help="Site profile ID")
    parser.add_argument("--input", dest="inputs", action="append", default=[], help="SEO CSV/TSV/TXT keyword file (repeatable)")
    parser.add_argument("--inquiries", dest="inquiries", action="append", default=[], help="Sales/support RFQ or inquiry log file (repeatable)")
    parser.add_argument("--gsc-csv", dest="gsc_csvs", action="append", default=[], help="Google Search Console Queries CSV (repeatable)")
    parser.add_argument("--seed", dest="manual_seeds", action="append", default=[], help="Manual seed keyword/question (repeatable)")
    parser.add_argument("--autocomplete", default="none", choices=["none", "baidu", "google", "both"], help="Optional free autocomplete expansion")
    parser.add_argument("--autocomplete-limit", type=int, default=8, help="Max seed terms to query via autocomplete")
    parser.add_argument("--include-kb-headings", action="store_true", help="Also extract H2/H3 headings from site knowledge-base files")
    parser.add_argument("--block-threshold", type=float, default=DEFAULT_CANNIBAL_BLOCK)
    parser.add_argument("--warn-threshold", type=float, default=DEFAULT_CANNIBAL_WARN)
    parser.add_argument("--out", default="", help="Output seeds JSON path (default: profiles/<site>/topic-bank/seeds-latest.json)")
    args = parser.parse_args()

    ws = Path(args.workspace).expanduser().resolve()
    ctx = load_site_context(ws, args.site)

    collected: list[dict] = []
    for p in args.inquiries:
        collected.extend(_parse_csv_or_txt(Path(p).expanduser().resolve(), "inquiry_log"))
    for p in args.gsc_csvs:
        collected.extend(_parse_csv_or_txt(Path(p).expanduser().resolve(), "gsc"))
    for p in args.inputs:
        collected.extend(_parse_csv_or_txt(Path(p).expanduser().resolve(), "seo_csv"))
    for s in args.manual_seeds:
        if s.strip():
            collected.append({
                "text": s.strip(),
                "source": "manual",
                "source_file": "cli",
                "source_weight": SOURCE_WEIGHTS["manual"],
                "volume": None,
            })

    if args.include_kb_headings or not collected:
        collected.extend(extract_kb_seed_hints(ctx["kb_files"]))

    # Optional free autocomplete expansion on top unique seeds
    ac_queries_run = 0
    if args.autocomplete != "none":
        engines = ["baidu", "google"] if args.autocomplete == "both" else [args.autocomplete]
        base_terms = list(dict.fromkeys(x["text"] for x in collected if len(x["text"]) <= 28))[: args.autocomplete_limit]
        for term in base_terms:
            for eng in engines:
                suggestions = fetch_autocomplete(term, eng)
                ac_queries_run += 1
                for sug in suggestions:
                    collected.append({
                        "text": sug,
                        "source": "autocomplete",
                        "source_file": f"{eng}:{term}",
                        "source_weight": SOURCE_WEIGHTS["autocomplete"],
                        "volume": None,
                    })

    # Deduplicate case-insensitively keeping highest source_weight
    dedup: dict[str, dict] = {}
    for item in collected:
        key = re.sub(r"\s+", " ", item["text"]).strip().lower()
        if not key:
            continue
        prev = dedup.get(key)
        if prev is None or item["source_weight"] > prev["source_weight"]:
            dedup[key] = item
        elif prev["volume"] is None and item["volume"] is not None:
            prev["volume"] = item["volume"]

    seeds = list(dedup.values())
    seeds.sort(key=lambda x: (-x["source_weight"], -(x["volume"] or 0), x["text"]))

    # Run deterministic cannibalization & KB grounding preview
    cannibal_inputs = [{"question": s["text"], "seed_keyword": s["text"]} for s in seeds]
    cannibal = check_cannibalization(
        cannibal_inputs,
        ctx["existing_articles"],
        block_threshold=args.block_threshold,
        warn_threshold=args.warn_threshold,
    )
    enriched: list[dict] = []
    for idx, (s, c) in enumerate(zip(seeds, cannibal), start=1):
        kb_info = check_kb_grounding({"seed_keyword": s["text"]}, ctx["kb_files"])
        enriched.append({
            "id": f"S{idx:03d}",
            **s,
            "cannibalization": c,
            "kb_grounding": kb_info,
        })

    out_path = Path(args.out).expanduser().resolve() if args.out else (Path(ctx["topic_bank_dir"]) / "seeds-latest.json")
    payload = {
        "site_id": ctx["site_id"],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "existing_article_count": len(ctx["existing_articles"]),
        "kb_files": [{"name": f["name"], "path": f["path"], "headings_count": len(f["headings"])} for f in ctx["kb_files"]],
        "autocomplete_engine": args.autocomplete,
        "autocomplete_queries_run": ac_queries_run,
        "seed_count": len(enriched),
        "summary": {
            "covered": sum(1 for x in enriched if x["cannibalization"]["status"] == "covered"),
            "adjacent": sum(1 for x in enriched if x["cannibalization"]["status"] == "adjacent"),
            "new": sum(1 for x in enriched if x["cannibalization"]["status"] == "new"),
            "kb_grounded": sum(1 for x in enriched if x["kb_grounding"]["grounded"]),
        },
        "seeds": enriched,
    }
    write_json(out_path, payload)
    csv_path = out_path.with_suffix(".csv")
    write_csv_bom(
        csv_path,
        ["id", "text", "source", "source_weight", "volume", "status", "max_sim", "matched_slug", "kb_files"],
        [
            {
                "id": x["id"],
                "text": x["text"],
                "source": x["source"],
                "source_weight": x["source_weight"],
                "volume": x["volume"],
                "status": x["cannibalization"]["status"],
                "max_sim": x["cannibalization"]["max_sim"],
                "matched_slug": x["cannibalization"]["matched_slug"],
                "kb_files": ", ".join(x["kb_grounding"]["matched_files"]),
            }
            for x in enriched
        ],
    )

    print(json.dumps({
        "status": "ok",
        "site_id": ctx["site_id"],
        "seed_count": len(enriched),
        "summary": payload["summary"],
        "out_json": str(out_path),
        "out_csv": str(csv_path),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
