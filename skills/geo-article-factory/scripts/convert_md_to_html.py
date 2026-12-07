#!/usr/bin/env python3
"""Zero-boilerplate direct Markdown + Images -> offline Base64 WebP static HTML converter.

Reuses the canonical build_html.mjs compiler and verify_html.py contract auditor
as a single source of truth—no state.json, init_article.py, or workspace setup required.

Works in two modes:
  1. Standalone mode (default): pick --theme <emerald-clean|warm-editorial|olive-gold|modern-slate>.
  2. Site Profile mode: pass --site <site-id> [--workspace .] to reuse a site's palette,
     container class, verified_links, and optional .geo-factory-local.json CMS hooks.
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
import tempfile
from urllib.parse import unquote

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from init_profile import THEME_PRESETS  # noqa: E402
from profile_loader import load_profile, resolve_site_local_hooks, validate_profile  # noqa: E402
from runtime_env import configure_utf8_stdio, run_utf8  # noqa: E402

configure_utf8_stdio()
from verify_html import audit_file  # noqa: E402

MD_IMAGE_RE = re.compile(r'!\[([^\]]*)\]\((?:<([^>\n]+)>|([^)\s]+))(?:\s+"([^"]*)")?\)')
CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def detect_language(md_text: str) -> str:
    return "zh" if CJK_RE.search(md_text) else "en"


def extract_title(md_text: str, fallback: str) -> str:
    m = re.search(r"^\s*#\s+(.+?)\s*$", md_text, re.M)
    return m.group(1).strip() if m else fallback


def resolve_publish_date(raw: str) -> str:
    val = raw.strip()
    if not val or val.lower() in ("today", "今天"):
        return datetime.now().strftime("%Y-%m-%d")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", val):
        raise ValueError(f"Invalid date '{raw}'. Use YYYY-MM-DD or 'today'.")
    datetime.strptime(val, "%Y-%m-%d")
    return val


def stage_images_and_rewrite_md(
    md_text: str,
    md_dir: Path,
    images_dir: Path | None,
    stage_assets_dir: Path,
) -> tuple[str, list[str]]:
    """Resolve relative markdown image paths (including CJK/spaces) and stage them into temp assets/."""
    missing: list[str] = []
    counter = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal counter
        alt = match.group(1)
        raw_src = (match.group(2) or match.group(3) or "").strip()
        cap = match.group(4)
        if re.match(r"^(?:https?:|data:)", raw_src, re.I):
            return match.group(0)

        decoded_src = unquote(raw_src)
        candidates: list[Path] = []
        for cand_str in dict.fromkeys([decoded_src, raw_src]):
            raw_p = Path(cand_str)
            if raw_p.is_absolute():
                candidates.append(raw_p)
            else:
                candidates.append((md_dir / cand_str).resolve())
                if images_dir is not None:
                    candidates.append((images_dir / cand_str).resolve())
                    candidates.append((images_dir / raw_p.name).resolve())

        resolved = next((p for p in candidates if p.is_file()), None)
        if resolved is None:
            missing.append(raw_src)
            return match.group(0)
        counter += 1
        ext = resolved.suffix.lower() or ".png"
        staged_name = f"img-{counter:02d}{ext}"
        shutil.copy2(resolved, stage_assets_dir / staged_name)
        cap_part = f' "{cap}"' if cap else ""
        return f"![{alt}](assets/{staged_name}{cap_part})"

    rewritten = MD_IMAGE_RE.sub(_replace, md_text)
    return rewritten, missing


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert a Markdown file + local images directly into verified offline Base64 WebP static HTML."
    )
    parser.add_argument("--md", required=True, help="Input Markdown file path")
    parser.add_argument("--out", default="", help="Output HTML file path (default: <md-stem>.html next to --md)")
    parser.add_argument("--images-dir", default="", help="Optional fallback directory containing referenced images")
    parser.add_argument("--site", "--profile", dest="site", default="", help="Optional existing Site Profile ID")
    parser.add_argument("--workspace", default=".", help="Workspace root when using --site (default: current directory)")
    parser.add_argument("--profile-path", default="", help="Optional explicit profile.json path")
    parser.add_argument("--theme", default="emerald-clean", choices=list(THEME_PRESETS.keys()), help="Theme preset when not using --site")
    parser.add_argument("--layout", default="", choices=["", "sidebar-toc", "single-column"], help="Optional layout override")
    parser.add_argument("--lang", default="auto", choices=["auto", "zh", "en"], help="Document language (default: auto-detect)")
    parser.add_argument("--title", default="", help="Override H1 title (default: first '# ' heading in Markdown)")
    parser.add_argument("--author", default="", help="Optional author/brand byline")
    parser.add_argument("--kicker", default="", help="Optional eyebrow label above H1")
    parser.add_argument("--date", default="today", help="Publish date YYYY-MM-DD or 'today' (default: today)")
    parser.add_argument("--allow-any-links", action="store_true", help="Skip profile verified_links allowlist check")
    parser.add_argument("--cms-python-dir", default="", help="Optional external Python CMS dir containing content_document.py")
    parser.add_argument("--cms-ts-sanitizer", default="", help="Optional external TS sanitizer exporting sanitizeArticleHtml")
    args = parser.parse_args()

    md_path = Path(args.md).expanduser().resolve()
    if not md_path.is_file():
        print(f"ERROR: Markdown file not found: {md_path}", file=sys.stderr)
        return 2

    images_dir = Path(args.images_dir).expanduser().resolve() if args.images_dir.strip() else None
    if images_dir is not None and not images_dir.is_dir():
        print(f"ERROR: Images directory not found: {images_dir}", file=sys.stderr)
        return 2

    md_text = md_path.read_text(encoding="utf-8")
    lang = detect_language(md_text) if args.lang == "auto" else args.lang
    title = args.title.strip() or extract_title(md_text, md_path.stem)
    pub_date = resolve_publish_date(args.date)
    out_path = Path(args.out).expanduser().resolve() if args.out.strip() else md_path.with_suffix(".html")

    ws = Path(args.workspace).expanduser().resolve()
    py_dir_str = args.cms_python_dir.strip()
    ts_san_str = args.cms_ts_sanitizer.strip()

    node_bin = shutil.which("node")
    if not node_bin:
        print("ERROR: Node.js not found on PATH. Install Node.js 18+ LTS first.", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="geo-direct-") as tmp:
        tdir = Path(tmp)
        art_dir = tdir / "articles" / "direct"
        stage_assets_dir = art_dir / "assets"
        stage_assets_dir.mkdir(parents=True, exist_ok=True)

        rewritten_md, missing_imgs = stage_images_and_rewrite_md(md_text, md_path.parent, images_dir, stage_assets_dir)
        if missing_imgs:
            print(f"ERROR: Referenced image file(s) not found: {missing_imgs}", file=sys.stderr)
            return 2

        if args.site.strip() or args.profile_path.strip():
            explicit_pp = Path(args.profile_path).expanduser().resolve() if args.profile_path.strip() else None
            profile = load_profile(args.site.strip().lower(), workspace=ws, profile_path=explicit_pp)
            if args.layout:
                profile["theme"]["layout"] = args.layout
            local_hooks = resolve_site_local_hooks(ws, profile["id"])
            py_dir_str = py_dir_str or local_hooks.get("cms_python_dir", "")
            ts_san_str = ts_san_str or local_hooks.get("cms_ts_sanitizer", "")
            allow_any_links = bool(args.allow_any_links or profile.get("allow_any_links"))
        else:
            preset = dict(THEME_PRESETS[args.theme])
            if args.layout:
                preset["layout"] = args.layout
                if args.layout == "sidebar-toc" and preset.get("max_width_px", 860) < 1040:
                    preset["max_width_px"] = 1120
                elif args.layout == "single-column" and preset.get("max_width_px", 860) > 960:
                    preset["max_width_px"] = 860
            has_images = bool(MD_IMAGE_RE.search(rewritten_md))
            profile = validate_profile({
                "id": "direct-html",
                "name": args.author.strip() or "Editorial",
                "languages": [lang],
                "authors": {lang: args.author.strip()} if args.author.strip() else {lang: ""},
                "default_kickers": {lang: args.kicker.strip()} if args.kicker.strip() else {},
                "allow_any_links": True,
                "theme": {
                    "container_class": "geo-direct-article",
                    **preset,
                },
                "cms_constraints": {
                    "require_cover_image": has_images,
                },
            })
            allow_any_links = True

        (art_dir / f"draft.{lang}.md").write_text(rewritten_md, encoding="utf-8")

        ephemeral_profile = tdir / "profile.json"
        ephemeral_profile.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        author_val = args.author.strip() or (profile.get("authors") or {}).get(lang, "")
        kicker_val = args.kicker.strip() or (profile.get("default_kickers") or {}).get(lang, "")
        state = {
            "slug": "direct",
            "site": profile["id"],
            "profile_id": profile["id"],
            "profile_path": str(ephemeral_profile),
            "languages": [lang],
            "publish_date": pub_date,
            "titles": {lang: title},
            "authors": {lang: author_val},
            "kickers": {lang: kicker_val},
        }
        (art_dir / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        proc = run_utf8(
            [
                node_bin,
                str(SCRIPTS_DIR / "build_html.mjs"),
                "--article-dir", str(art_dir),
                "--mode", "dist",
                "--lang", lang,
                "--profile-path", str(ephemeral_profile),
            ],
        )
        if proc.returncode != 0:
            print(proc.stderr.strip() or proc.stdout.strip(), file=sys.stderr)
            return proc.returncode

        built_html = art_dir / "dist" / f"direct-{lang}.html"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(built_html, out_path)

        py_dir = Path(py_dir_str).expanduser().resolve() if py_dir_str else None
        ts_san = Path(ts_san_str).expanduser().resolve() if ts_san_str else None
        report = audit_file(
            out_path,
            profile,
            lang=lang,
            article_dir=None,
            allow_any_links=allow_any_links,
            cms_python_dir=py_dir,
            cms_ts_sanitizer=ts_san,
            require_review_gate=False,
            skip_review_gate=True,
        )

    result = {
        "status": "ok" if report["passed"] else "failed",
        "input_md": str(md_path),
        "output_html": str(out_path),
        "lang": lang,
        "title": title,
        "publish_date": pub_date,
        "theme": args.site.strip() or args.theme,
        **report,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
