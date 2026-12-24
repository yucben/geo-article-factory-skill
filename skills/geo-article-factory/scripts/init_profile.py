#!/usr/bin/env python3
"""Bootstrap a reusable Site Profile in <workspace>/profiles/<id>/ in seconds.

Optionally auto-extracts primary-domain verified links from a knowledge base .md
and/or a local sitemap.xml file.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import sys
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from profile_loader import GEO_AUDIENCES, LAYOUTS, PROFILE_ID_RE, save_site_local_hooks, validate_profile  # noqa: E402
from runtime_env import configure_utf8_stdio  # noqa: E402

configure_utf8_stdio()

ASSET_EXT_RE = re.compile(r"\.(?:png|jpe?g|webp|gif|svg|ico|pdf|xml|zip|css|js|woff2?)$", re.I)
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".jfif"}

THEME_PRESETS = {
    "emerald-clean": {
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
    "daohefashion": {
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
        "max_width_px": 1120,
        "fonts_by_lang": {
            "zh": "\"PingFang SC\", \"Microsoft YaHei\", \"Noto Sans SC\", system-ui, -apple-system, sans-serif",
        },
    },
    "huaxia-cosmetic": {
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
        "cta_btn_ink": "#1E2017",
        "max_width_px": 880,
        "fonts_by_lang": {
            "zh": "\"Source Sans 3\", \"PingFang SC\", \"Microsoft YaHei\", \"Noto Sans SC\", sans-serif",
            "en": "\"Source Sans 3\", \"Segoe UI\", Arial, sans-serif",
        },
    },
}


def theme_preset(theme: str, layout: str = "") -> dict:
    preset = dict(THEME_PRESETS[theme])
    preset["layout"] = layout or "sidebar-toc"
    if preset["layout"] == "single-column":
        if preset["max_width_px"] > 960:
            preset["max_width_px"] = 860
    else:
        preset["max_width_px"] = max(1120, preset["max_width_px"])
    return preset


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
    parser.add_argument(
        "--geo-audience", required=True, choices=tuple(GEO_AUDIENCES),
        help="GEO 对象: c=C端, b=B端, b_primary_c_secondary=主B辅C, c_primary_b_secondary=主C辅B",
    )
    parser.add_argument("--author-zh", default="", help="Default Chinese author/brand line")
    parser.add_argument("--author-en", default="", help="Default English author/brand line")
    parser.add_argument("--output-format", default="self_contained_html", choices=["self_contained_html"])
    parser.add_argument("--theme-preset", default="emerald-clean", choices=list(THEME_PRESETS.keys()))
    parser.add_argument("--layout", default="", choices=("", *LAYOUTS), help="Optional layout override")
    parser.add_argument("--kb", default="", help="Optional knowledge base .md path (copied into profiles/<id>/knowledge-base/ & auto-extracts links)")
    parser.add_argument("--keep-external-kb", action="store_true", help="Reference external --kb path directly instead of copying into project folder")
    parser.add_argument("--assets-dir", default="", help="Optional directory of vetted real photos to copy into profiles/<id>/assets/")
    parser.add_argument("--cms-python-dir", default="", help="Optional local Python CMS dir to persist in .geo-factory-local.json")
    parser.add_argument("--cms-ts-sanitizer", default="", help="Optional local TS sanitizer file to persist in .geo-factory-local.json")
    parser.add_argument("--article-url-zh", default="", help="Optional Chinese article URL template (e.g. https://example.com/zh/guides/{slug}/)")
    parser.add_argument("--article-url-en", default="", help="Optional English article URL template (e.g. https://example.com/guides/{slug}/)")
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
    ws = Path(args.workspace).expanduser().resolve()
    profile_dir = ws / "profiles" / pid
    pf = profile_dir / "profile.json"
    if pf.exists() and not args.force:
        print(f"ERROR: Profile already exists: {pf} (pass --force to overwrite)", file=sys.stderr)
        return 1

    # Self-contained project folder structure (no symlinks)
    kb_dir = profile_dir / "knowledge-base"
    assets_dir = profile_dir / "assets"
    batches_dir = profile_dir / "batches"
    for d in (profile_dir, kb_dir, assets_dir, batches_dir):
        d.mkdir(parents=True, exist_ok=True)

    links: list[str] = []
    if args.site_url.strip():
        links.append(args.site_url.strip())

    resolved_kb = ""
    stored_kb = ""
    if args.kb and Path(args.kb).expanduser().is_file():
        src_kb = Path(args.kb).expanduser().resolve()
        links.extend(extract_links_from_kb(src_kb, args.site_url))
        if args.keep_external_kb:
            resolved_kb = str(src_kb)
            stored_kb = resolved_kb
        else:
            dst_kb = kb_dir / src_kb.name
            if dst_kb.resolve() != src_kb:
                shutil.copy2(src_kb, dst_kb)
            resolved_kb = str(dst_kb.resolve())
            stored_kb = f"knowledge-base/{src_kb.name}"

    if args.sitemap and Path(args.sitemap).expanduser().is_file():
        links.extend(extract_links_from_sitemap(Path(args.sitemap).expanduser()))
    links.extend(args.link)
    dedup_links = list(dict.fromkeys(u.strip() for u in links if u.strip()))

    # Copy vetted photos into project's self-contained assets/ folder & initialize asset-library.json
    lib_path = assets_dir / "asset-library.json"
    lib_items: list[dict] = []
    if args.assets_dir and Path(args.assets_dir).expanduser().is_dir():
        src_assets = Path(args.assets_dir).expanduser().resolve()
        for f in sorted(src_assets.iterdir()):
            if f.is_file() and f.suffix.lower() in IMAGE_EXTS:
                dst_img = assets_dir / f.name
                if dst_img.resolve() != f.resolve():
                    shutil.copy2(f, dst_img)
                lib_items.append({
                    "file": f.name,
                    "source": "real_photo",
                    "tags": [],
                    "notes": "",
                    "added_at": datetime.now().isoformat(timespec="seconds"),
                })
    if not lib_path.exists() or args.force or lib_items:
        existing_blocked: list[str] = []
        if lib_path.is_file() and not args.force:
            try:
                old = json.loads(lib_path.read_text(encoding="utf-8"))
                existing_blocked = list(old.get("blocked_files") or [])
            except (OSError, json.JSONDecodeError):
                pass
        lib_path.write_text(
            json.dumps({
                "site_id": pid,
                "blocked_files": existing_blocked,
                "items": lib_items,
            }, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    article_url_tpl: dict[str, str] = {}
    if args.article_url_zh.strip():
        article_url_tpl["zh"] = args.article_url_zh.strip()
    if args.article_url_en.strip():
        article_url_tpl["en"] = args.article_url_en.strip()

    preset = theme_preset(args.theme_preset, args.layout)
    profile_data = validate_profile({
        "id": pid,
        "name": args.name.strip(),
        "site_url": args.site_url.strip(),
        "languages": langs,
        "geo_audience": args.geo_audience.strip(),
        "authors": {
            **({"zh": args.author_zh.strip() or args.name.strip()} if "zh" in langs else {}),
            **({"en": args.author_en.strip() or args.name.strip()} if "en" in langs else {}),
        },
        "default_kickers": {
            **({"zh": f"{args.name.strip()} 专业指南"} if "zh" in langs else {}),
            **({"en": f"{args.name.strip()} Field Guide"} if "en" in langs else {}),
        },
        "default_kb": stored_kb,
        "output_format": args.output_format,
        "verified_links": dedup_links,
        "allow_any_links": bool(args.allow_any_links or not dedup_links),
        "compliance_redlines": args.redline,
        "terminology_locks": args.term,
        "article_url_template": article_url_tpl,
        "theme": {
            "container_class": f"{pid}-article",
            **preset,
        },
    })

    pf.write_text(json.dumps(profile_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.cms_python_dir.strip() or args.cms_ts_sanitizer.strip():
        save_site_local_hooks(
            ws,
            pid,
            cms_python_dir=args.cms_python_dir,
            cms_ts_sanitizer=args.cms_ts_sanitizer,
        )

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

    publish_guide_path = profile_dir / "publish-guide.md"
    if not publish_guide_path.exists() or args.force:
        publish_guide_path.write_text(
            f"# CMS Publishing Guide: {args.name.strip()} (`{pid}`)\n\n"
            "> Machine-local private guide for `geo-cms-publisher`. Never store passwords, cookies, or API tokens here.\n\n"
            "## CMS Entry\n\n"
            f"- **Site URL**: {args.site_url.strip() or '(fill in site URL)'}\n"
            "- **Admin Panel URL**: `(fill in CMS admin URL)`\n"
            "- **Auth Method**: Existing logged-in browser session (pause for human takeover on login/CAPTCHA).\n"
            "- **Default Action**: `publish` (or `draft` if human review in CMS is required).\n\n"
            "## Field Mapping (Always Match `publish-manifest.json` Verbatim)\n\n"
            "- **Title**: `item.title`\n"
            "- **Slug / URL Suffix**: `item.slug` (NEVER auto-generate or alter)\n"
            "- **Meta Description / Summary**: `item.meta_description` (fill when CMS provides a summary/meta field)\n"
            "- **Publish Date**: `item.publish_date`\n"
            "- **Language**: `item.lang`\n"
            "- **HTML Content**: upload or paste full contents of `item.html_file`\n\n"
            "## Submission & Confirmation Selectors\n\n"
            "> Prefer stable semantic attributes (`name`, `value`, `data-*`, `id`) over exact button text, since Create and Edit screens often use different labels (e.g., Publish vs Save Changes / 发布 vs 发布修改).\n\n"
            "- **Preview Button (if two-stage)**: `(e.g., button[name=\"action\"][value=\"preview\"])`\n"
            "- **Create / Edit Publish Button**: `(e.g., button[name=\"action\"][value=\"publish\"]:not([disabled]))`\n"
            "- **Save Draft Button**: `(e.g., button[name=\"action\"][value=\"draft\"])`\n"
            "- **Confirmation Dialog (if any)**: `(e.g., dialog[open] button[value=\"yes\"] or modal confirm selector)`\n\n"
            "## Persistence Success Signal\n\n"
            "> Never report `published` / `ok: true` without observing at least one persistence signal below.\n\n"
            "- **Success Banner / Toast**: `(selector or expected success message)`\n"
            "- **Post-Submit Redirect / URL Pattern**: `(e.g., /admin/articles/<id> or list view containing item.slug)`\n"
            "- **Reload Verification Fields**: `slug` + critical updated fields (e.g., title, meta_description, linked products/tags)\n",
            encoding="utf-8",
        )

    init_warnings: list[str] = []
    if not dedup_links and not args.allow_any_links:
        init_warnings.append(
            "No verified https:// links were extracted from KB; profile temporarily set allow_any_links=true. "
            "Run sync_sitemap.py and set allow_any_links=false to enforce strict internal link whitelisting "
            "(local .md and file:// links remain unconditionally blocked)."
        )

    print(json.dumps({
        "status": "ok",
        "profile_id": pid,
        "profile_dir": str(profile_dir),
        "profile_path": str(pf),
        "editorial_guide": str(guide_path),
        "publish_guide": str(publish_guide_path),
        "kb_dir": str(kb_dir),
        "default_kb": resolved_kb,
        "assets_dir": str(assets_dir),
        "asset_library": str(lib_path),
        "imported_assets_count": len(lib_items),
        "extracted_links_count": len(dedup_links),
        "allow_any_links": profile_data["allow_any_links"],
        "warnings": init_warnings,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
