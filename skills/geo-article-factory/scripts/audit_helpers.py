#!/usr/bin/env python3
"""Shared deterministic audit helpers for draft/SVG hashing, SVG text extraction, and caption collection."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from urllib.parse import unquote, urljoin, urlparse

MD_IMAGE_RE = re.compile(r'!\[([^\]]*)\]\((?:<([^>\n]+)>|([^)\s]+))(?:\s+"([^"]*)")?\)')
MD_LINK_RE = re.compile(r'(?<!!)\[([^\]]*)\]\((?:<([^>\n]+)>|([^)\s]+))(?:\s+"[^"]*")?\)')
MD_REF_DEF_RE = re.compile(r'^\s*\[[^\]]+\]:\s*(?:<([^>\n]+)>|(\S+))', re.M)
MD_FENCED_CODE_RE = re.compile(r'(?m)^```[^\n]*\n[\s\S]*?^```\s*$')
MD_INLINE_CODE_RE = re.compile(r'`[^`\n]+`')
MD_URL_RE = re.compile(r'https?://[^\s<>"\')`]+')
FILE_URL_RE = re.compile(r'file://[^\s<>"\')`]+', re.I)
LEADING_H1_RE = re.compile(r'^\s*#\s+(.+?)\s*$', re.M)
CJK_CHAR_RE = re.compile(r'[\u4e00-\u9fff]')
FORBIDDEN_DOC_EXTS = (".md", ".markdown")


def is_forbidden_local_doc_href(href: str) -> bool:
    """Return True if href points to a local file:// URI or a .md/.markdown source document (including percent-encoded paths)."""
    raw = str(href or "").strip()
    if not raw or raw.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return False
    low = raw.lower()
    if low.startswith("file:"):
        return True
    parsed = urlparse(raw)
    path_raw = (parsed.path or "").strip()
    if not path_raw:
        path_raw = raw.split("#", 1)[0].split("?", 1)[0].strip()
    path_decoded = unquote(path_raw).strip().lower()
    return any(path_decoded.endswith(ext) for ext in FORBIDDEN_DOC_EXTS)


def extract_forbidden_local_doc_links(md_text: str) -> list[str]:
    """Return sorted unique Markdown/local-file links (.md, .markdown, file://) outside code blocks/spans."""
    scrubbed = MD_FENCED_CODE_RE.sub("", md_text or "")
    scrubbed = MD_INLINE_CODE_RE.sub("", scrubbed)
    hits: set[str] = set()
    for m in MD_LINK_RE.finditer(scrubbed):
        dest = (m.group(2) or m.group(3) or "").strip()
        if is_forbidden_local_doc_href(dest):
            hits.add(dest)
    for m in MD_REF_DEF_RE.finditer(scrubbed):
        dest = (m.group(1) or m.group(2) or "").strip()
        if is_forbidden_local_doc_href(dest):
            hits.add(dest)
    for raw in MD_URL_RE.findall(scrubbed):
        cleaned = raw.rstrip(".,;:!?。，；：！？")
        if is_forbidden_local_doc_href(cleaned):
            hits.add(cleaned)
    for raw in FILE_URL_RE.findall(scrubbed):
        cleaned = raw.rstrip(".,;:!?。，；：！？")
        if cleaned:
            hits.add(cleaned)
    return sorted(hits)


def extract_leading_h1(md_text: str) -> str:
    """Extract visible text of the first Markdown H1 heading, stripping inline link URLs and emphasis markup."""
    m = LEADING_H1_RE.search(md_text or "")
    if not m:
        return ""
    text = m.group(1).strip()
    text = re.sub(r"\s+#+\s*$", "", text).strip()
    text = MD_IMAGE_RE.sub(lambda mm: (mm.group(1) or "").strip(), text)
    text = MD_LINK_RE.sub(lambda mm: (mm.group(1) or "").strip(), text)
    text = re.sub(r"[`*_~]+", "", text)
    return " ".join(text.split()).strip()


def audit_zh_title_length(
    title: str,
    lang: str,
    warn_chars: int = 32,
    max_chars: int = 36,
) -> tuple[list[str], list[str]]:
    """Audit Chinese SEO title length against Baidu SERP display limits (~28-32 chars)."""
    clean = " ".join(str(title or "").split()).strip()
    if not clean or lang == "en":
        return [], []
    # Only enforce Chinese character budget when the title itself contains Chinese characters
    if not CJK_CHAR_RE.search(clean):
        return [], []
    n = len(clean)
    errors: list[str] = []
    warnings: list[str] = []
    if max_chars > 0 and n > max_chars:
        errors.append(
            f"ZH_TITLE_TOO_LONG ({n} chars > {max_chars} max; Baidu SERP truncates ~28-32 chars): '{clean}'"
        )
    elif warn_chars > 0 and n > warn_chars:
        warnings.append(
            f"ZH_TITLE_LONG ({n} chars > {warn_chars} recommended for Baidu SERP ~28-32 chars): '{clean}'"
        )
    return errors, warnings


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_manifest(article_dir: Path) -> dict:
    mp = article_dir / "assets" / "manifest.json"
    if not mp.is_file():
        return {"images": []}
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"images": []}
    except (OSError, json.JSONDecodeError):
        return {"images": []}


def find_manifest_entry(manifest: dict, rel_src: str) -> dict | None:
    base = Path(rel_src).name
    for item in manifest.get("images") or []:
        if not isinstance(item, dict):
            continue
        f_main = str(item.get("file") or "")
        f_en = str(item.get("file_en") or "")
        if (
            f_main == base
            or f_en == base
            or str(item.get("id") or "") == base
            or f"assets/{f_main}" == rel_src
            or f"assets/{f_en}" == rel_src
        ):
            return item
    return None


def resolve_referenced_assets(article_dir: Path, lang: str, draft_text: str) -> list[dict]:
    """Return ordered list of visual slots referenced by draft.<lang>.md, resolved for lang."""
    manifest = load_manifest(article_dir)
    slots: list[dict] = []
    seen_paths: set[str] = set()

    for m in MD_IMAGE_RE.finditer(draft_text):
        md_alt = (m.group(1) or "").strip()
        raw_src = (m.group(2) or m.group(3) or "").strip()
        md_caption = (m.group(4) or "").strip()
        entry = find_manifest_entry(manifest, raw_src)
        rel_path = raw_src
        if entry and lang == "en" and entry.get("file_en"):
            rel_path = f"assets/{entry['file_en']}"
        elif not rel_path.startswith("assets/") and entry and entry.get("file"):
            rel_path = f"assets/{entry['file']}"
        full_path = Path(rel_path) if Path(rel_path).is_absolute() else (article_dir / rel_path)
        alt = md_alt or str((entry or {}).get(f"alt_{lang}") or (entry or {}).get("alt_zh") or "").strip()
        caption = md_caption or str((entry or {}).get(f"caption_{lang}") or "").strip()
        slots.append({
            "id": str((entry or {}).get("id") or Path(rel_path).stem),
            "rel_path": rel_path,
            "full_path": full_path,
            "alt": alt,
            "caption": caption,
            "is_svg": full_path.suffix.lower() == ".svg",
        })
        seen_paths.add(str(full_path.resolve()) if full_path.exists() else rel_path)

    # Also include any lang-matched SVG in manifest even if not yet embedded via markdown
    for item in manifest.get("images") or []:
        if not isinstance(item, dict):
            continue
        fname = str(item.get("file_en") if (lang == "en" and item.get("file_en")) else (item.get("file") or "")).strip()
        if not fname:
            continue
        full_path = article_dir / "assets" / fname
        key = str(full_path.resolve()) if full_path.exists() else f"assets/{fname}"
        if key in seen_paths:
            continue
        if full_path.suffix.lower() == ".svg" and full_path.is_file():
            slots.append({
                "id": str(item.get("id") or full_path.stem),
                "rel_path": f"assets/{fname}",
                "full_path": full_path,
                "alt": str(item.get(f"alt_{lang}") or item.get("alt_zh") or "").strip(),
                "caption": str(item.get(f"caption_{lang}") or "").strip(),
                "is_svg": True,
            })
            seen_paths.add(key)

    return slots


def extract_svg_texts(svg_path: Path) -> list[str]:
    """Extract readable <text>/<tspan> strings from an SVG file without executing scripts."""
    if not svg_path.is_file():
        return []
    try:
        root = ET.fromstring(svg_path.read_text(encoding="utf-8", errors="replace"))
    except ET.ParseError:
        return []
    texts: list[str] = []
    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag == "text":
            joined = "".join(t.strip() for t in elem.itertext() if t and t.strip())
            # Keep internal spacing for English sentences while collapsing line breaks
            raw_joined = " ".join(" ".join(t.split()) for t in elem.itertext() if t and t.strip()).strip()
            val = raw_joined or joined
            if val:
                texts.append(val)
    return texts


def compute_review_fingerprints(article_dir: Path, lang: str, draft_path: Path) -> dict:
    """Compute SHA-256 fingerprints of draft.<lang>.md, referenced SVGs, and manifest.json."""
    draft_sha = sha256_file(draft_path)
    draft_text = draft_path.read_text(encoding="utf-8", errors="replace") if draft_path.is_file() else ""
    slots = resolve_referenced_assets(article_dir, lang, draft_text)
    svg_hashes: dict[str, str] = {}
    for slot in slots:
        fp: Path = slot["full_path"]
        if slot["is_svg"] and fp.is_file():
            h = sha256_file(fp)
            if h:
                svg_hashes[slot["rel_path"]] = h
    manifest_sha = sha256_file(article_dir / "assets" / "manifest.json")
    return {
        "draft_sha256": draft_sha,
        "svg_hashes": svg_hashes,
        "manifest_sha256": manifest_sha,
    }


def extract_markdown_urls(md_text: str, site_url: str = "") -> list[str]:
    """Extract cleaned HTTP(S) URLs plus relative/protocol-relative markdown links resolved against site_url."""
    urls: list[str] = []
    for raw in MD_URL_RE.findall(md_text):
        cleaned = raw.rstrip(".,;:!?。，；：！？")
        if cleaned:
            urls.append(cleaned)
    base = site_url.strip()
    for m in MD_LINK_RE.finditer(md_text):
        dest = (m.group(2) or m.group(3) or "").strip()
        if not dest or dest.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
            continue
        if dest.startswith(("http://", "https://")):
            cleaned = dest.split("#", 1)[0].rstrip(".,;:!?。，；：！？")
            if cleaned and cleaned not in urls:
                urls.append(cleaned)
        elif dest.startswith("//") and base:
            scheme = base.split("://", 1)[0] if "://" in base else "https"
            resolved = f"{scheme}:{dest}".split("#", 1)[0]
            if resolved not in urls:
                urls.append(resolved)
        elif base and (dest.startswith("/") or dest.startswith("./") or dest.startswith("../")):
            resolved = urljoin(base.rstrip("/") + "/", dest).split("#", 1)[0]
            if resolved.startswith(("http://", "https://")) and resolved not in urls:
                urls.append(resolved)
    return urls
