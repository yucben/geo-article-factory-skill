#!/usr/bin/env python3
"""Initialize a resumable per-article workspace inside <workspace>/articles/<slug> using any Site Profile."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from profile_loader import load_profile  # noqa: E402
from runtime_env import configure_utf8_stdio  # noqa: E402

configure_utf8_stdio()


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
    parser = argparse.ArgumentParser(description="Initialize a generic geo-article-factory article workspace.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory (creates articles/<slug> inside)")
    parser.add_argument("--site", "--profile", dest="site", required=True, help="Site profile ID (from workspace/profiles or built-in profiles)")
    parser.add_argument("--profile-path", default="", help="Optional explicit path to a profile.json file")
    parser.add_argument("--slug", required=True, help="Directory & output filename slug (kebab-case)")
    parser.add_argument("--title", required=True, help="Primary article title (H1)")
    parser.add_argument("--en-title", default="", help="English article title (optional, for bilingual/EN profiles)")
    parser.add_argument("--date", required=True, help="Confirmed publish date YYYY-MM-DD (or 'today'/'今天')")
    parser.add_argument("--purpose", required=True, help="Core GEO purpose (AI citation + conversion intent)")
    parser.add_argument("--kb", action="append", default=[], help="Knowledge base .md path (repeatable; defaults to profile.default_kb)")
    parser.add_argument("--kicker-zh", default="", help="Optional eyebrow label above H1 (ZH)")
    parser.add_argument("--kicker-en", default="", help="Optional eyebrow label above H1 (EN)")
    parser.add_argument("--meta-extra-zh", default="", help="Optional extra metadata line (ZH)")
    parser.add_argument("--meta-extra-en", default="", help="Optional extra metadata line (EN)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing state.json/brief.md if present")
    args = parser.parse_args()

    workspace = Path(args.workspace).expanduser().resolve()
    profile = load_profile(
        args.site.strip().lower(),
        workspace=workspace,
        profile_path=Path(args.profile_path) if args.profile_path else None,
    )

    slug = validate_slug(args.slug)
    pub_date = validate_date(args.date)
    kb_list = list(args.kb)
    if not kb_list and profile.get("default_kb"):
        kb_list = [profile["default_kb"]]
    if not kb_list:
        print("ERROR: At least one --kb <file.md> is required (or set default_kb in profile.json).", file=sys.stderr)
        return 2
    for p in kb_list:
        if not Path(p).expanduser().is_file():
            print(f"ERROR: Knowledge base file not found: {p}", file=sys.stderr)
            return 2

    article_dir = workspace / "articles" / slug
    for sub in ("assets", "reviews", "preview", "dist"):
        (article_dir / sub).mkdir(parents=True, exist_ok=True)

    state_path = article_dir / "state.json"
    if state_path.exists() and not args.force:
        print(f"ERROR: Workspace already exists: {article_dir} (pass --force to reinitialize)", file=sys.stderr)
        return 1

    langs = list(profile["languages"])
    primary_lang = langs[0]
    titles = {}
    if "zh" in langs:
        titles["zh"] = args.title.strip()
    if "en" in langs:
        titles["en"] = args.en_title.strip() or (args.title.strip() if primary_lang == "en" else "")

    kickers = {}
    default_kickers = profile.get("default_kickers") or {}
    if "zh" in langs:
        kickers["zh"] = args.kicker_zh.strip() or default_kickers.get("zh", "")
    if "en" in langs:
        kickers["en"] = args.kicker_en.strip() or default_kickers.get("en", "")

    meta_extra = {}
    if "zh" in langs:
        meta_extra["zh"] = args.meta_extra_zh.strip()
    if "en" in langs:
        meta_extra["en"] = args.meta_extra_en.strip()

    state = {
        "schema_version": 2,
        "visual_plan_version": 1,
        "slug": slug,
        "site": profile["id"],
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "profile_path": profile["_meta"]["profile_path"],
        "output_format": profile["output_format"],
        "languages": langs,
        "phase": "initialized",
        "publish_date": pub_date,
        "titles": titles,
        "authors": profile["authors"],
        "kickers": kickers,
        "meta_extra": meta_extra,
        "purpose": args.purpose.strip(),
        "knowledge_bases": [str(Path(p).expanduser().resolve()) for p in kb_list],
        "scoring_policy": profile["scoring_policy"],
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    en_line = f"- **Title (EN)**: {titles.get('en', '')}\n" if titles.get("en") else ""
    kb_lines = "\n".join(f"  - `{p}`" for p in state["knowledge_bases"])
    guide_line = (
        f"- **Editorial Guide**: `{profile['_meta']['editorial_guide_path']}`\n"
        if profile["_meta"].get("editorial_guide_path")
        else ""
    )
    brief_md = (
        f"# Article Brief: {args.title.strip()}\n\n"
        f"- **Slug**: `{slug}`\n"
        f"- **Site Profile**: `{profile['id']}` ({profile['name']})\n"
        f"- **Output Format**: `{profile['output_format']}`\n"
        f"- **Publish Date**: `{pub_date}`\n"
        f"- **Languages**: `{', '.join(langs)}`\n"
        f"- **Primary Title**: {args.title.strip()}\n"
        f"{en_line}"
        f"{guide_line}"
        f"- **Knowledge Base(s)**:\n{kb_lines}\n\n"
        f"## Core GEO Purpose (AI Citation + Conversion Intent)\n\n"
        f"{args.purpose.strip()}\n"
    )
    (article_dir / "brief.md").write_text(brief_md, encoding="utf-8")

    fact_sheet_path = article_dir / "fact-sheet.md"
    if not fact_sheet_path.exists() or args.force:
        vlinks = list(profile.get("verified_links") or [])
        max_inline_links = 25
        if len(vlinks) > max_inline_links:
            links_md = "\n".join(f"- `{u}`" for u in vlinks[:max_inline_links]) + (
                f"\n- ... (+{len(vlinks) - max_inline_links} additional verified/sitemap URLs in profile.json / sitemap-links.json; enforced by pre_review_lint.py)"
            )
        else:
            links_md = "\n".join(f"- `{u}`" for u in vlinks) or "- (Add verified URLs from KB)"
        redlines_md = "\n".join(f"- {r}" for r in profile.get("compliance_redlines") or []) or "- Never fabricate unverified metrics, certifications, or claims."
        fact_sheet_path.write_text(
            f"# Locked Fact Sheet: {args.title.strip()}\n\n"
            "Extract ONLY verified facts, figures, certifications, processes, and URLs from the source KB(s).\n\n"
            "## Verified Core Claims\n\n- (TBD)\n\n"
            "## Verified Specifications & Standards\n\n- (TBD)\n\n"
            f"## Verified Internal Links\n\n{links_md}\n\n"
            f"## Compliance Boundaries (Single-Home)\n\n{redlines_md}\n\n"
            "## Missing Facts (Ask User Before Inventing)\n\n- None\n",
            encoding="utf-8",
        )

    manifest_path = article_dir / "assets" / "manifest.json"
    if not manifest_path.exists() or args.force:
        manifest_path.write_text(json.dumps({"images": []}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({
        "status": "ok",
        "article_dir": str(article_dir),
        "state": str(state_path),
        "profile_id": profile["id"],
        "output_format": profile["output_format"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
