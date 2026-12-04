#!/usr/bin/env python3
"""Initialize a resumable per-article workspace inside <workspace>/articles/<slug>."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys

DEFAULT_AUTHORS = {
    "daohe": {"zh": "道和时尚"},
    "huaxia": {
        "zh": "广州华厦生物制药有限公司（Huaxia Cosmetic）",
        "en": "Guangzhou Huaxia Biopharmaceutical Co., Ltd. (Huaxia Cosmetic)",
    },
}


def validate_date(raw: str) -> str:
    if raw.strip().lower() in ("today", "今天"):
        return datetime.now().strftime("%Y-%m-%d")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw.strip()):
        raise ValueError(f"Invalid publish date '{raw}'. Use YYYY-MM-DD or 'today'/'今天'.")
    datetime.strptime(raw.strip(), "%Y-%m-%d")
    return raw.strip()


def validate_slug(raw: str) -> str:
    slug = raw.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,95}", slug):
        raise ValueError(f"Invalid slug '{raw}'. Use lowercase letters, digits, and hyphens.")
    return slug


def main() -> int:
    parser = argparse.ArgumentParser(description="Initialize a geo-article-factory article workspace.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory (creates articles/<slug> inside)")
    parser.add_argument("--site", required=True, choices=["daohe", "huaxia"])
    parser.add_argument("--slug", required=True, help="Directory & output filename slug (kebab-case)")
    parser.add_argument("--title", required=True, help="Chinese article title (H1)")
    parser.add_argument("--en-title", default="", help="English article title (optional, Huaxia)")
    parser.add_argument("--date", required=True, help="Confirmed publish date YYYY-MM-DD (or 'today'/'今天')")
    parser.add_argument("--purpose", required=True, help="Core GEO purpose (AI citation + conversion intent)")
    parser.add_argument("--kb", action="append", required=True, help="Knowledge base .md path (repeatable)")
    parser.add_argument("--kicker-zh", default="", help="Optional small eyebrow label above H1 (ZH)")
    parser.add_argument("--kicker-en", default="", help="Optional small eyebrow label above H1 (EN)")
    parser.add_argument("--meta-extra-zh", default="", help="Optional extra metadata line (ZH)")
    parser.add_argument("--meta-extra-en", default="", help="Optional extra metadata line (EN)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing state.json/brief.md if present")
    args = parser.parse_args()

    slug = validate_slug(args.slug)
    pub_date = validate_date(args.date)
    for p in args.kb:
        if not Path(p).is_file():
            print(f"ERROR: Knowledge base file not found: {p}", file=sys.stderr)
            return 2

    workspace = Path(args.workspace).expanduser().resolve()
    article_dir = workspace / "articles" / slug
    for sub in ("assets", "reviews", "preview", "dist"):
        (article_dir / sub).mkdir(parents=True, exist_ok=True)

    state_path = article_dir / "state.json"
    if state_path.exists() and not args.force:
        print(f"ERROR: Workspace already exists: {article_dir} (pass --force to reinitialize)", file=sys.stderr)
        return 1

    langs = ["zh"] if args.site == "daohe" else ["zh", "en"]
    state = {
        "schema_version": 1,
        "slug": slug,
        "site": args.site,
        "languages": langs,
        "phase": "initialized",
        "publish_date": pub_date,
        "titles": {
            "zh": args.title.strip(),
            **({"en": args.en_title.strip()} if args.site == "huaxia" else {}),
        },
        "authors": DEFAULT_AUTHORS[args.site],
        "kickers": {
            "zh": args.kicker_zh.strip() or ("东方草本头皮洗护指南" if args.site == "daohe" else "化妆品 OEM/ODM 供应链实务指南"),
            **({"en": args.kicker_en.strip() or "Cosmetics OEM/ODM Sourcing Guide"} if args.site == "huaxia" else {}),
        },
        "meta_extra": {
            "zh": args.meta_extra_zh.strip(),
            **({"en": args.meta_extra_en.strip()} if args.site == "huaxia" else {}),
        },
        "purpose": args.purpose.strip(),
        "knowledge_bases": [str(Path(p).expanduser().resolve()) for p in args.kb],
        "scoring_policy": {
            "target_score": 85.0,
            "fallback_score_after_round_3": 80.0,
            "max_rounds": 3,
            "factual_fidelity_floor": 22.0,
        },
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    en_line = f"- **Title (EN)**: {args.en_title.strip()}\n" if args.en_title.strip() else ""
    kb_lines = "\n".join(f"  - `{p}`" for p in args.kb)
    brief_md = (
        f"# Article Brief: {args.title.strip()}\n\n"
        f"- **Slug**: `{slug}`\n"
        f"- **Target Site**: `{args.site}`\n"
        f"- **Publish Date**: `{pub_date}`\n"
        f"- **Languages**: `{', '.join(langs)}`\n"
        f"- **Title (ZH)**: {args.title.strip()}\n"
        f"{en_line}"
        f"- **Knowledge Base(s)**:\n{kb_lines}\n\n"
        f"## Core GEO Purpose (AI Citation + Conversion Intent)\n\n"
        f"{args.purpose.strip()}\n"
    )
    (article_dir / "brief.md").write_text(brief_md, encoding="utf-8")

    fact_sheet_path = article_dir / "fact-sheet.md"
    if not fact_sheet_path.exists() or args.force:
        fact_sheet_path.write_text(
            f"# Locked Fact Sheet: {args.title.strip()}\n\n"
            "Extract ONLY verified facts, figures, certifications, processes, and URLs from the source KB(s).\n\n"
            "## Verified Core Claims\n\n- (TBD)\n\n"
            "## Verified Specifications & Standards\n\n- (TBD)\n\n"
            "## Verified Internal Links\n\n- (TBD)\n\n"
            "## Compliance Boundaries (Single-Home)\n\n- (TBD)\n\n"
            "## Missing Facts (Ask User Before Inventing)\n\n- None\n",
            encoding="utf-8",
        )

    manifest_path = article_dir / "assets" / "manifest.json"
    if not manifest_path.exists() or args.force:
        manifest_path.write_text(json.dumps({"images": []}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({"status": "ok", "article_dir": str(article_dir), "state": str(state_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
