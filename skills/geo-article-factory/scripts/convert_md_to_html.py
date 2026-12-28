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

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from audit_helpers import inspect_markdown  # noqa: E402
from init_profile import THEME_PRESETS, theme_preset  # noqa: E402
from profile_loader import LAYOUTS, load_profile, resolve_site_local_hooks, validate_profile  # noqa: E402
from runtime_env import configure_utf8_stdio, run_utf8  # noqa: E402

configure_utf8_stdio()
from verify_html import audit_file  # noqa: E402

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


def publish_verified_html(built_html: Path, out_path: Path) -> None:
    """Keep the previous file intact even if staging the new copy fails."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # The build and destination can be on different volumes. Replace from the destination volume.
    with tempfile.TemporaryDirectory(dir=out_path.parent, prefix=".geo-direct-") as tmp:
        candidate = Path(tmp) / "verified.html"
        shutil.copy2(built_html, candidate)
        candidate.replace(out_path)


def stage_images(
    md_text: str,
    md_dir: Path,
    images_dir: Path | None,
    stage_assets_dir: Path,
    out_path: Path,
) -> dict[str, str]:
    """Map only rendered image sources to staged files, leaving code and reference definitions intact."""
    if "![" not in md_text:
        return {}
    parsed = inspect_markdown(md_text)
    if parsed["misplacedImages"]:
        raise ValueError(
            "Put each image in its own body paragraph between blank lines, outside CTA and SUMMARY blocks."
        )
    staged: dict[str, str] = {}
    missing: list[str] = []
    for slot in parsed["images"]:
        src = slot["src"]
        if src in staged:
            continue
        if re.match(r"^(?:https?:|data:|//)", src, re.I):
            raise ValueError("Use local image files for offline conversion.")
        # MarkdownIt has already decoded the path. Retain the literal filename fallback.
        candidates: list[Path] = []
        for name in dict.fromkeys([src, slot.get("rawSrc", src)]):
            path = Path(name)
            candidates.append(md_dir / path)
            if images_dir is not None and not path.is_absolute():
                candidates.extend([images_dir / path, images_dir / path.name])
        resolved = next((p for p in candidates if p.is_file()), None)
        if resolved is None:
            missing.append(src)
            continue
        if out_path.exists() and out_path.samefile(resolved):
            raise ValueError(f"--out points to a source image: {resolved}. Choose a different HTML path.")
        ext = resolved.suffix.lower() or ".png"
        staged_name = f"img-{len(staged) + 1:02d}{ext}"
        shutil.copy2(resolved, stage_assets_dir / staged_name)
        staged[src] = f"assets/{staged_name}"
    if missing:
        raise ValueError(f"Referenced image file(s) not found: {missing}")
    return staged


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
    parser.add_argument("--layout", default="", choices=("", *LAYOUTS), help="Optional layout override")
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
    if out_path == md_path or (out_path.exists() and out_path.samefile(md_path)):
        print("ERROR: --out points to the original Markdown file. Choose a different HTML path.", file=sys.stderr)
        return 2
    if out_path.exists() and not out_path.is_file():
        print(f"ERROR: --out must name an HTML file: {out_path}", file=sys.stderr)
        return 2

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

        try:
            staged = stage_images(md_text, md_path.parent, images_dir, stage_assets_dir, out_path)
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        if args.site.strip() or args.profile_path.strip():
            explicit_pp = Path(args.profile_path).expanduser().resolve() if args.profile_path.strip() else None
            profile = load_profile(args.site.strip().lower(), workspace=ws, profile_path=explicit_pp)
            if args.layout:
                theme = profile["theme"]
                if args.layout in ("sidebar-toc", "adaptive") and theme["layout"] != args.layout:
                    # A one-off preview can outgrow the source site's single-column preset.
                    theme["max_width_px"] = max(1120, theme["max_width_px"])
                theme["layout"] = args.layout
            local_hooks = resolve_site_local_hooks(ws, profile["id"])
            py_dir_str = py_dir_str or local_hooks.get("cms_python_dir", "")
            ts_san_str = ts_san_str or local_hooks.get("cms_ts_sanitizer", "")
            allow_any_links = bool(args.allow_any_links or profile.get("allow_any_links"))
        else:
            preset = theme_preset(args.theme, args.layout)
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
                    "require_cover_image": bool(staged),
                },
            })
            allow_any_links = True

        (art_dir / f"draft.{lang}.md").write_text(md_text, encoding="utf-8")

        ephemeral_profile = tdir / "profile.json"
        ephemeral_profile.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        author_val = args.author.strip() or (profile.get("authors") or {}).get(lang, "")
        kicker_val = args.kicker.strip() or (profile.get("default_kickers") or {}).get(lang, "")
        state = {
            "slug": "direct",
            "direct_assets": staged,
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
                "--direct-assets",
                "--lang", lang,
                "--profile-path", str(ephemeral_profile),
            ],
        )
        if proc.returncode != 0:
            print(proc.stderr.strip() or proc.stdout.strip(), file=sys.stderr)
            return proc.returncode

        built_html = art_dir / "dist" / f"direct-{lang}.html"

        py_dir = Path(py_dir_str).expanduser().resolve() if py_dir_str else None
        ts_san = Path(ts_san_str).expanduser().resolve() if ts_san_str else None
        report = audit_file(
            built_html,
            profile,
            lang=lang,
            article_dir=None,
            allow_any_links=allow_any_links,
            cms_python_dir=py_dir,
            cms_ts_sanitizer=ts_san,
            require_review_gate=False,
            skip_review_gate=True,
        )
        if report["passed"]:
            try:
                publish_verified_html(built_html, out_path)
            except OSError as exc:
                report["passed"] = False
                report["errors"].append(f"Cannot write HTML to {out_path}: {exc}")
        # Keep the public destination fields stable. A failed report describes the rejected candidate.
        report["file"] = str(out_path)
        report["output_written"] = report["passed"]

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
