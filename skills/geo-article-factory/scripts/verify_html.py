#!/usr/bin/env python3
"""Profile-driven objective verification gate for self-contained Base64 GEO HTML outputs.

Validates:
- Static HTML/CSS/Asset/Anchor/Verified-URL/Size contracts from the active Site Profile.
- Optional external local CMS validator hooks (--cms-python-dir or --cms-ts-sanitizer).
"""
from __future__ import annotations

import argparse
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from profile_loader import load_profile  # noqa: E402

CSS_FORBIDDEN = re.compile(
    r"@import|https?://|expression\s*\(|-moz-binding|(?<![-\w])behavior\s*:|(?:-webkit-)?image-set\s*\(|(?:paint|element|attr)\s*\(",
    re.I,
)
RASTER_DATA_URI = re.compile(r"^data:image/(?:webp|png|jpeg|gif);base64,[A-Za-z0-9+/=\s]+$", re.I)


class StaticAuditor(HTMLParser):
    def __init__(self, expected_wrapper: str) -> None:
        super().__init__()
        self.expected_wrapper = expected_wrapper
        self.h1_count = 0
        self.time_values: list[str] = []
        self.ids: set[str] = set()
        self.anchors: list[str] = []
        self.external_links: list[str] = []
        self.imgs: list[dict] = []
        self.forbidden_tags: list[str] = []
        self.forbidden_attrs: list[str] = []
        self.external_resources: list[str] = []
        self.tables = 0
        self.table_wraps = 0
        self.styles: list[str] = []
        self.has_expected_wrapper = False
        self._in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        for k in a:
            if k.startswith("on") or k in ("srcset", "srcdoc", "http-equiv"):
                self.forbidden_attrs.append(f"{t}[{k}]")
        if "id" in a and a["id"]:
            self.ids.add(a["id"])
        if t in ("article", "div") and a.get("class"):
            if self.expected_wrapper in a["class"].split():
                self.has_expected_wrapper = True
        if t == "h1":
            self.h1_count += 1
        elif t == "time" and a.get("datetime"):
            self.time_values.append(a["datetime"])
        elif t in ("script", "iframe", "form", "svg", "object", "embed", "source", "input", "button", "noscript", "template"):
            self.forbidden_tags.append(t)
        elif t == "img":
            src = a.get("src", "")
            self.imgs.append({
                "src_prefix": src[:40],
                "alt": a.get("alt", ""),
                "is_webp_b64": src.startswith("data:image/webp;base64,"),
                "is_raster_b64": bool(RASTER_DATA_URI.fullmatch(src)),
            })
            if re.match(r"^(?:https?:)?//", src, re.I):
                self.external_resources.append(src)
        elif t == "link":
            href = a.get("href", "")
            if href:
                self.external_resources.append(href)
        elif t == "a":
            href = a.get("href", "").strip()
            if href.startswith("#") and len(href) > 1:
                self.anchors.append(href[1:])
            elif re.match(r"^https?://", href, re.I):
                self.external_links.append(href)
        elif t == "table":
            self.tables += 1
        elif t == "div" and "gf-table-wrap" in a.get("class", "").split():
            self.table_wraps += 1
        elif t == "style":
            self._in_style = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "style":
            self._in_style = False

    def handle_data(self, data: str) -> None:
        if self._in_style:
            self.styles.append(data)


def run_python_cms_hook(html_text: str, cms_dir: Path) -> dict:
    sys.path.insert(0, str(cms_dir))
    import content_document as cd  # type: ignore

    inspect_res = cd.inspect_document(html_text)
    render_err = None
    try:
        cd.render_document(html_text)
    except Exception as exc:  # noqa: BLE001
        render_err = str(exc)
    return {
        "cms": "external-python-content_document",
        "valid": bool(inspect_res.get("valid")) and render_err is None,
        "errors": inspect_res.get("errors", []),
        "warnings": inspect_res.get("warnings", []),
        "render_error": render_err,
    }


def run_ts_cms_hook(html_path: Path, sanitizer_ts: Path) -> dict:
    script = (
        "import fs from 'node:fs';\n"
        f"const {{ sanitizeArticleHtml }} = await import({json.dumps(str(sanitizer_ts))});\n"
        "let html = fs.readFileSync(process.argv[1], 'utf8');\n"
        "let idx = 0, dataImgCount = 0;\n"
        "html = html.replace(/src=\"(data:image\\/(?:webp|png|jpeg|gif);base64,[A-Za-z0-9+/=\\s]+)\"/gi, () => { dataImgCount += 1; return `src=\"/media/sim-upload-${++idx}.webp\"`; });\n"
        "const res = sanitizeArticleHtml(html);\n"
        "console.log(JSON.stringify({ cms: 'external-ts-sanitizer', valid: res.warnings.length === 0 && res.mediaKeys.length === dataImgCount, dataImgCount, mediaKeysCount: res.mediaKeys.length, warnings: res.warnings }));\n"
    )
    proc = subprocess.run(["node", "--experimental-strip-types", "-e", script, str(html_path)], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return {"cms": "external-ts-sanitizer", "valid": False, "error": proc.stderr.strip() or proc.stdout.strip()}
    return json.loads(proc.stdout.strip())


def audit_file(
    html_path: Path,
    profile: dict,
    allow_any_links: bool = False,
    cms_python_dir: Path | None = None,
    cms_ts_sanitizer: Path | None = None,
) -> dict:
    raw = html_path.read_text(encoding="utf-8")
    byte_len = len(raw.encode("utf-8"))
    wrapper = profile["theme"]["container_class"]
    cms_cfg = profile["cms_constraints"]
    max_bytes = int(cms_cfg.get("max_html_bytes", 2 * 1024 * 1024))

    auditor = StaticAuditor(wrapper)
    auditor.feed(raw)
    auditor.close()

    errors: list[str] = []
    if not auditor.has_expected_wrapper:
        errors.append(f"Missing scoped outer container class '{wrapper}'")
    if auditor.h1_count != 1:
        errors.append(f"Expected exactly 1 <h1>, found {auditor.h1_count}")
    if not auditor.time_values:
        errors.append("Missing publish date <time datetime=...>")
    if auditor.forbidden_tags:
        errors.append(f"Forbidden tags found: {sorted(set(auditor.forbidden_tags))}")
    if auditor.forbidden_attrs:
        errors.append(f"Forbidden attributes found: {sorted(set(auditor.forbidden_attrs))}")
    if auditor.external_resources:
        errors.append(f"External resources loaded: {auditor.external_resources}")
    if cms_cfg.get("require_cover_image", True) and len(auditor.imgs) < 1:
        errors.append("At least 1 real <img> is required")
    for idx, img in enumerate(auditor.imgs):
        if not img["is_webp_b64"]:
            errors.append(f"Image #{idx+1} is not Base64 WebP ({img['src_prefix']})")
        if not img["alt"].strip():
            errors.append(f"Image #{idx+1} is missing non-empty alt text")
    broken_anchors = [a for a in auditor.anchors if a not in auditor.ids]
    if broken_anchors:
        errors.append(f"Broken in-page anchors: {broken_anchors}")

    enforce_links = not (allow_any_links or profile.get("allow_any_links"))
    allowed = set(profile.get("verified_links") or [])
    warnings: list[str] = []
    if enforce_links and allowed:
        unverified_links = [u for u in auditor.external_links if u not in allowed]
        if unverified_links:
            errors.append(f"Unverified external URLs not in profile link pool: {sorted(set(unverified_links))}")
        verified_used = [u for u in auditor.external_links if u in allowed]
        if len(verified_used) < 1:
            errors.append("No verified internal links found in article (include contextual body links + CTA links from profile.verified_links)")
        elif len(allowed) >= 3 and len(verified_used) < 3:
            warnings.append(f"Only {len(verified_used)} verified internal link(s) used; recommend weaving 3-6 contextual internal links into body arguments for richer evidence.")

    if auditor.tables > auditor.table_wraps:
        errors.append(f"Unwrapped tables detected ({auditor.tables} tables vs {auditor.table_wraps} wrappers)")
    css_blob = "\n".join(auditor.styles)
    if CSS_FORBIDDEN.search(css_blob):
        errors.append("CSS contains forbidden directive (@import, http(s)://, expression, attr(), image-set(), etc.)")
    if byte_len > max_bytes:
        errors.append(f"HTML exceeds {max_bytes} byte limit ({byte_len} bytes)")

    cms_result: dict = {"cms": f"profile-contract:{profile['id']}", "valid": len(errors) == 0}
    if cms_python_dir and (cms_python_dir / "content_document.py").is_file():
        cms_result = run_python_cms_hook(raw, cms_python_dir)
        if not cms_result.get("valid"):
            errors.append(f"External Python CMS check failed: {cms_result}")
    elif cms_ts_sanitizer and cms_ts_sanitizer.is_file():
        cms_result = run_ts_cms_hook(html_path, cms_ts_sanitizer)
        if not cms_result.get("valid"):
            errors.append(f"External TS sanitizer check failed: {cms_result}")

    return {
        "file": str(html_path),
        "output_format": profile.get("output_format", "self_contained_html"),
        "bytes": byte_len,
        "max_bytes": max_bytes,
        "mib": round(byte_len / (1024 * 1024), 3),
        "image_count": len(auditor.imgs),
        "table_count": auditor.tables,
        "anchor_count": len(auditor.anchors),
        "external_link_count": len(auditor.external_links),
        "cms_check": cms_result,
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify compiled GEO outputs against active Site Profile contracts.")
    parser.add_argument("--article-dir", required=True)
    parser.add_argument("--profile-path", default="", help="Optional explicit profile.json path")
    parser.add_argument("--allow-any-links", action="store_true", help="Skip profile link-pool allowlist check")
    parser.add_argument("--cms-python-dir", default="", help="Optional local CMS directory containing content_document.py")
    parser.add_argument("--cms-ts-sanitizer", default="", help="Optional local TS sanitizer exporting sanitizeArticleHtml")
    args = parser.parse_args()

    article_dir = Path(args.article_dir).expanduser().resolve()
    state = json.loads((article_dir / "state.json").read_text(encoding="utf-8"))
    pid = state.get("profile_id") or state.get("site")
    explicit_pp = Path(args.profile_path) if args.profile_path else (
        Path(state["profile_path"]) if state.get("profile_path") and Path(state["profile_path"]).is_file() else None
    )
    profile = load_profile(pid, workspace=article_dir.parent.parent, profile_path=explicit_pp)
    slug = state["slug"]
    langs = state.get("languages") or profile["languages"]

    py_dir = Path(args.cms_python_dir).expanduser().resolve() if args.cms_python_dir else None
    ts_san = Path(args.cms_ts_sanitizer).expanduser().resolve() if args.cms_ts_sanitizer else None

    reports = []
    all_ok = True
    for lang in langs:
        html_path = article_dir / "dist" / f"{slug}-{lang}.html"
        if not html_path.is_file():
            reports.append({"file": str(html_path), "passed": False, "errors": ["Output HTML file missing"]})
            all_ok = False
            continue
        rep = audit_file(html_path, profile, args.allow_any_links, py_dir, ts_san)
        reports.append(rep)
        if not rep["passed"]:
            all_ok = False

    out = {"site": profile["id"], "output_format": profile["output_format"], "slug": slug, "all_passed": all_ok, "reports": reports}
    (article_dir / "dist" / "verify-report.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
