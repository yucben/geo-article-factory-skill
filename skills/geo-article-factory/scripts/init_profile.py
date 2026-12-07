#!/usr/bin/env python3
"""Bootstrap a reusable Site Profile in <workspace>/profiles/<id>/ in seconds.

Optionally auto-extracts primary-domain verified links from a knowledge base .md
and/or a local sitemap.xml file.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from profile_loader import PROFILE_ID_RE, validate_profile  # noqa: E402

ASSET_EXT_RE = re.compile(r"\.(?:png|jpe?g|webp|gif|svg|ico|pdf|xml|zip|css|js|woff2?)$", re.I)

THEME_PRESETS = {
    "emerald-clean": {
        "layout": "sidebar-toc",
        "bg": "#FFFFFF",
        "surface": "#FFFFFF",
        "tint": "#F5F7FA",
        "ink": "#111827",
        "muted": "#6B7280",
        "border": "#E5E7EB",
        "accent": "#2E9E5B",
        "cta_bg": "#F5F7FA",
        "cta_ink": "#111827",
        "cta_btn_bg": "#2E9E5B",
        "cta_btn_ink": "#FFFFFF",
        "max_width_px": 1120,
    },
    "warm-editorial": {
        "layout": "single-column",
        "bg": "#FDF9F3",
        "surface": "#FFFFFF",
        "tint": "#F5EBDD",
        "ink": "#332D29",
        "muted": "#6B5E53",
        "border": "rgba(51, 45, 41, 0.14)",
        "accent": "#84592E",
        "cta_bg": "#F5EBDD",
        "cta_ink": "#332D29",
        "cta_btn_bg": "#84592E",
        "cta_btn_ink": "#FFFFFF",
        "max_width_px": 820,
    },
    "olive-gold": {
        "layout": "single-column",
        "bg": "#F6F5EC",
        "surface": "#FFFFFF",
        "tint": "#EFECE0",
        "ink": "#2A2C21",
        "muted": "#555847",
        "border": "rgba(42, 44, 33, 0.16)",
        "accent": "#C5A500",
        "cta_bg": "#2A2C21",
        "cta_ink": "#F6F5EC",
        "cta_btn_bg": "#C5A500",
        "cta_btn_ink": "#1C1E15",
        "max_width_px": 880,
    },
    "modern-slate": {
        "layout": "sidebar-toc",
        "bg": "#FFFFFF",
        "surface": "#FFFFFF",
        "tint": "#F3F5F8",
        "ink": "#18202C",
        "muted": "#526071",
        "border": "rgba(24, 32, 44, 0.12)",
        "accent": "#2563EB",
        "cta_bg": "#18202C",
        "cta_ink": "#F8FAFC",
        "cta_btn_bg": "#2563EB",
        "cta_btn_ink": "#FFFFFF",
        "max_width_px": 1120,
    },
}


def extract_links_from_kb(kb_path: Path, site_url: str) -> list[str]:
    text = kb_path.read_text(encoding="utf-8", errors="replace")
    raw_urls = sorted(set(re.findall(r'https?://[^\s<>"\')`]+', text)))
    primary_host = urlparse(site_url).hostname.lower() if site_url and urlparse(site_url).hostname else ""
    out: list[str] = []
    for u in raw_urls:
        cleaned = u.rstrip(".,;:!?。，；：！？")
        parsed = urlparse(cleaned)
        host = (parsed.hostname or "").lower()
        if not host:
            continue
        if primary_host and not (host == primary_host or host.endswith("." + primary_host)):
            continue
        if ASSET_EXT_RE.search(parsed.path or ""):
            continue
        if cleaned not in out:
            out.append(cleaned)
    return out


def extract_links_from_sitemap(sitemap_path: Path) -> list[str]:
    root = ET.fromstring(sitemap_path.read_text(encoding="utf-8", errors="replace"))
    out: list[str] = []
    for elem in root.iter():
        if elem.tag.endswith("loc") and elem.text:
            u = elem.text.strip()
            if u.startswith(("http://", "https://")) and not ASSET_EXT_RE.search(urlparse(u).path or ""):
                if u not in out:
                    out.append(u)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a reusable Site Profile for any GEO project.")
    parser.add_argument("--workspace", default=".", help="Workspace directory (creates profiles/<id>/)")
    parser.add_argument("--id", required=True, help="Site profile ID (kebab-case, e.g. acme-saas)")
    parser.add_argument("--name", required=True, help="Display name (e.g. Acme Industrial)")
    parser.add_argument("--site-url", default="", help="Primary site URL (e.g. https://acme.example/)")
    parser.add_argument("--languages", default="zh", help="Comma-separated languages: zh, en, or zh,en")
    parser.add_argument("--author-zh", default="", help="Default Chinese author/brand line")
    parser.add_argument("--author-en", default="", help="Default English author/brand line")
    parser.add_argument("--output-format", default="self_contained_html", choices=["self_contained_html"])
    parser.add_argument("--theme-preset", default="emerald-clean", choices=list(THEME_PRESETS.keys()))
    parser.add_argument("--layout", default="", choices=["", "single-column", "sidebar-toc"], help="Optional layout override")
    parser.add_argument("--kb", default="", help="Optional knowledge base .md path (auto-extracts links)")
    parser.add_argument("--sitemap", default="", help="Optional local sitemap.xml path (auto-extracts links)")
    parser.add_argument("--link", action="append", default=[], help="Extra verified URL (repeatable)")
    parser.add_argument("--allow-any-links", action="store_true", help="Skip strict internal link allowlist check")
    parser.add_argument("--redline", action="append", default=[], help="Project compliance redline (repeatable)")
    parser.add_argument("--term", action="append", default=[], help="Locked terminology phrase (repeatable)")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    pid = args.id.strip().lower()
    if not PROFILE_ID_RE.fullmatch(pid):
        print(f"ERROR: Invalid profile id '{pid}'", file=sys.stderr)
        return 2
    langs = [x.strip() for x in args.languages.split(",") if x.strip()]
    links: list[str] = []
    if args.site_url.strip():
        links.append(args.site_url.strip())
    if args.kb and Path(args.kb).is_file():
        links.extend(extract_links_from_kb(Path(args.kb), args.site_url))
    if args.sitemap and Path(args.sitemap).is_file():
        links.extend(extract_links_from_sitemap(Path(args.sitemap)))
    links.extend(args.link)
    dedup_links = list(dict.fromkeys(u.strip() for u in links if u.strip()))

    preset = dict(THEME_PRESETS[args.theme_preset])
    if args.layout:
        preset["layout"] = args.layout
        if args.layout == "sidebar-toc" and preset.get("max_width_px", 860) < 1040:
            preset["max_width_px"] = 1120
        elif args.layout == "single-column" and preset.get("max_width_px", 860) > 960:
            preset["max_width_px"] = 860
    profile_data = validate_profile({
        "id": pid,
        "name": args.name.strip(),
        "site_url": args.site_url.strip(),
        "languages": langs,
        "authors": {
            **({"zh": args.author_zh.strip() or args.name.strip()} if "zh" in langs else {}),
            **({"en": args.author_en.strip() or args.name.strip()} if "en" in langs else {}),
        },
        "default_kickers": {
            **({"zh": f"{args.name.strip()} 专业指南"} if "zh" in langs else {}),
            **({"en": f"{args.name.strip()} Field Guide"} if "en" in langs else {}),
        },
        "default_kb": str(Path(args.kb).expanduser().resolve()) if args.kb and Path(args.kb).is_file() else "",
        "output_format": args.output_format,
        "verified_links": dedup_links,
        "allow_any_links": bool(args.allow_any_links or not dedup_links),
        "compliance_redlines": args.redline,
        "terminology_locks": args.term,
        "theme": {
            "container_class": f"{pid}-article",
            **preset,
        },
    })

    profile_dir = Path(args.workspace).expanduser().resolve() / "profiles" / pid
    pf = profile_dir / "profile.json"
    if pf.exists() and not args.force:
        print(f"ERROR: Profile already exists: {pf} (pass --force to overwrite)", file=sys.stderr)
        return 1
    profile_dir.mkdir(parents=True, exist_ok=True)
    pf.write_text(json.dumps(profile_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    guide_path = profile_dir / "editorial-guide.md"
    if not guide_path.exists() or args.force:
        redlines_md = "\n".join(f"- {r}" for r in args.redline) or "- Never fabricate unverified metrics, certifications, pricing, or client names."
        terms_md = "\n".join(f"- {t}" for t in args.term) or "- Keep brand, product, and compliance names consistent with the knowledge base."
        guide_path.write_text(
            f"# Editorial Guide: {args.name.strip()} (`{pid}`)\n\n"
            "## Voice & Protagonist\n\n"
            f"- Protagonist: **{args.name.strip()}**\n"
            "- Tone: Confident practitioner / domain advisor (70% verifiable Answer-First evidence + 30% concrete next-step CTA).\n\n"
            "## Knowledge Base Split (Pass 1 vs Pass 2)\n\n"
            "- **Pass 1 (Drafting)**: Feed only positive facts, workflows, specs, and verified URLs.\n"
            "- **Pass 2 (Compliance Trim)**: Audit against project redlines below; replace overreach with real processes/tests rather than hedging adverbs.\n\n"
            "## Project Compliance Redlines\n\n"
            f"{redlines_md}\n\n"
            "## Locked Terminology\n\n"
            f"{terms_md}\n",
            encoding="utf-8",
        )

    print(json.dumps({
        "status": "ok",
        "profile_id": pid,
        "profile_path": str(pf),
        "editorial_guide": str(guide_path),
        "extracted_links_count": len(dedup_links),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
