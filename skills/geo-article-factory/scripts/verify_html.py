#!/usr/bin/env python3
"""Portable objective verification gate for compiled static GEO HTML outputs.

Runs standalone (zero external repo dependencies) enforcing both Daohe and Huaxia
CMS contract rules, and optionally invokes real local CMS sanitizer sources when
passed via --huaxia-cms-dir or --daohe-sanitizer.
"""
from __future__ import annotations

import argparse
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
import sys

VERIFIED_LINKS = {
    "daohe": {
        "https://daohefashion.com/",
        "https://daohefashion.com/about",
        "https://daohefashion.com/products",
        "https://daohefashion.com/faq",
        "https://daohefashion.com/contact",
        "https://daohefashion.com/contact?type=trial#form",
        "https://daohefashion.com/contact?type=cooperation#form",
        "https://daohefashion.com/privacy",
        "https://daohefashion.com/products/anti-hair-loss-shampoo",
        "https://daohefashion.com/products/anti-hair-loss-essence",
        "https://daohefashion.com/products/scalp-cleansing-paste",
        "https://daohefashion.com/products/selenium-sulfide-shampoo",
        "https://daohefashion.com/products/nourishing-shampoo",
        "https://daohefashion.com/products/hair-mask",
        "https://daohefashion.com/products/scalp-soothing-essence",
        "https://daohefashion.com/products/polygonum-essence",
    },
    "huaxia": {
        "https://huaxia-cosmetic.com/",
        "https://huaxia-cosmetic.com/capabilities/",
        "https://huaxia-cosmetic.com/terms/",
        "https://huaxia-cosmetic.com/faq/",
        "https://huaxia-cosmetic.com/zh/guides/private-label-oem-odm-cooperation-guide/",
        "https://daohefashion.com/",
    },
}

CSS_FORBIDDEN = re.compile(
    r"@import|https?://|expression\s*\(|-moz-binding|(?<![-\w])behavior\s*:|(?:-webkit-)?image-set\s*\(|(?:paint|element|attr)\s*\(",
    re.I,
)
RASTER_DATA_URI = re.compile(r"^data:image/(?:webp|png|jpeg|gif);base64,[A-Za-z0-9+/=\s]+$", re.I)


class StaticAuditor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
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
        self.wrapper_classes: set[str] = set()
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
            for cls in a["class"].split():
                if cls in ("daohe-article", "hx-article"):
                    self.wrapper_classes.add(cls)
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
        elif t == "div" and any(cls in a.get("class", "").split() for cls in ("dh-table-wrap", "hx-table-wrap")):
            self.table_wraps += 1
        elif t == "style":
            self._in_style = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "style":
            self._in_style = False

    def handle_data(self, data: str) -> None:
        if self._in_style:
            self.styles.append(data)


def check_huaxia_local_cms(html_text: str, cms_dir: Path) -> dict:
    sys.path.insert(0, str(cms_dir))
    import content_document as cd  # type: ignore

    inspect_res = cd.inspect_document(html_text)
    render_err = None
    try:
        cd.render_document(html_text)
    except Exception as exc:  # noqa: BLE001
        render_err = str(exc)
    return {
        "cms": "huaxia-content_document.py",
        "valid": bool(inspect_res.get("valid")) and render_err is None,
        "errors": inspect_res.get("errors", []),
        "warnings": inspect_res.get("warnings", []),
        "render_error": render_err,
    }


def check_daohe_local_cms(html_path: Path, sanitizer_ts: Path) -> dict:
    script = (
        "import fs from 'node:fs';\n"
        f"const {{ sanitizeArticleHtml }} = await import({json.dumps(str(sanitizer_ts))});\n"
        "let html = fs.readFileSync(process.argv[1], 'utf8');\n"
        "let idx = 0, dataImgCount = 0;\n"
        "html = html.replace(/src=\"(data:image\\/(?:webp|png|jpeg|gif);base64,[A-Za-z0-9+/=\\s]+)\"/gi, () => { dataImgCount += 1; return `src=\"/media/sim-upload-${++idx}.webp\"`; });\n"
        "const res = sanitizeArticleHtml(html);\n"
        "console.log(JSON.stringify({ cms: 'daohe-article-html.ts', valid: res.warnings.length === 0 && res.mediaKeys.length === dataImgCount, dataImgCount, mediaKeysCount: res.mediaKeys.length, warnings: res.warnings }));\n"
    )
    proc = subprocess.run(["node", "--experimental-strip-types", "-e", script, str(html_path)], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return {"cms": "daohe-article-html.ts", "valid": False, "error": proc.stderr.strip() or proc.stdout.strip()}
    return json.loads(proc.stdout.strip())


def audit_file(
    html_path: Path,
    site: str,
    allow_any_links: bool = False,
    huaxia_cms_dir: Path | None = None,
    daohe_sanitizer: Path | None = None,
) -> dict:
    raw = html_path.read_text(encoding="utf-8")
    byte_len = len(raw.encode("utf-8"))
    auditor = StaticAuditor()
    auditor.feed(raw)
    auditor.close()

    errors: list[str] = []
    expected_wrapper = "daohe-article" if site == "daohe" else "hx-article"
    if expected_wrapper not in auditor.wrapper_classes:
        errors.append(f"Missing scoped outer container class '{expected_wrapper}'")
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
    if len(auditor.imgs) < 1:
        errors.append("At least 1 real <img> is required")
    for idx, img in enumerate(auditor.imgs):
        if not img["is_webp_b64"]:
            errors.append(f"Image #{idx+1} is not Base64 WebP ({img['src_prefix']})")
        if not img["alt"].strip():
            errors.append(f"Image #{idx+1} is missing non-empty alt text")
    broken_anchors = [a for a in auditor.anchors if a not in auditor.ids]
    if broken_anchors:
        errors.append(f"Broken in-page anchors: {broken_anchors}")
    if not allow_any_links:
        allowed = VERIFIED_LINKS[site]
        unverified_links = [u for u in auditor.external_links if u not in allowed]
        if unverified_links:
            errors.append(f"Unverified external URLs not in site link pool: {sorted(set(unverified_links))}")
    if auditor.tables > auditor.table_wraps:
        errors.append(f"Unwrapped tables detected ({auditor.tables} tables vs {auditor.table_wraps} wrappers)")
    css_blob = "\n".join(auditor.styles)
    if CSS_FORBIDDEN.search(css_blob):
        errors.append("CSS contains forbidden directive (@import, http(s)://, expression, attr(), image-set(), etc.)")
    if byte_len > 2 * 1024 * 1024:
        errors.append(f"HTML exceeds 2 MiB hard limit ({byte_len} bytes)")

    cms_result: dict = {"cms": f"built-in-{site}-contract", "valid": len(errors) == 0}
    if site == "huaxia" and huaxia_cms_dir and (huaxia_cms_dir / "content_document.py").is_file():
        cms_result = check_huaxia_local_cms(raw, huaxia_cms_dir)
        if not cms_result.get("valid"):
            errors.append(f"Local Huaxia CMS contract failed: {cms_result}")
    elif site == "daohe" and daohe_sanitizer and daohe_sanitizer.is_file():
        cms_result = check_daohe_local_cms(html_path, daohe_sanitizer)
        if not cms_result.get("valid"):
            errors.append(f"Local Daohe CMS contract failed: {cms_result}")

    return {
        "file": str(html_path),
        "bytes": byte_len,
        "mib": round(byte_len / (1024 * 1024), 3),
        "image_count": len(auditor.imgs),
        "table_count": auditor.tables,
        "anchor_count": len(auditor.anchors),
        "external_link_count": len(auditor.external_links),
        "cms_check": cms_result,
        "passed": len(errors) == 0,
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify compiled static GEO HTML outputs.")
    parser.add_argument("--article-dir", required=True)
    parser.add_argument("--allow-any-links", action="store_true", help="Skip site link-pool allowlist check")
    parser.add_argument("--huaxia-cms-dir", default="", help="Optional path to local huaxia-cms repo for extra live check")
    parser.add_argument("--daohe-sanitizer", default="", help="Optional path to local Daohe article-html.ts for extra live check")
    args = parser.parse_args()

    article_dir = Path(args.article_dir).expanduser().resolve()
    state = json.loads((article_dir / "state.json").read_text(encoding="utf-8"))
    site = state["site"]
    slug = state["slug"]
    langs = state.get("languages", ["zh"])

    huaxia_dir = Path(args.huaxia_cms_dir).expanduser().resolve() if args.huaxia_cms_dir else None
    daohe_ts = Path(args.daohe_sanitizer).expanduser().resolve() if args.daohe_sanitizer else None

    reports = []
    all_ok = True
    for lang in langs:
        html_path = article_dir / "dist" / f"{slug}-{lang}.html"
        if not html_path.is_file():
            reports.append({"file": str(html_path), "passed": False, "errors": ["Output HTML file missing"]})
            all_ok = False
            continue
        rep = audit_file(html_path, site, args.allow_any_links, huaxia_dir, daohe_ts)
        reports.append(rep)
        if not rep["passed"]:
            all_ok = False

    out = {"site": site, "slug": slug, "all_passed": all_ok, "reports": reports}
    (article_dir / "dist" / "verify-report.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
