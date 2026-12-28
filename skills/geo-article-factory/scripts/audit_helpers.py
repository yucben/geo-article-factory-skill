#!/usr/bin/env python3
"""Shared deterministic audit helpers for draft/SVG hashing, SVG text extraction, and caption collection."""
from __future__ import annotations

from functools import lru_cache
import hashlib
from itertools import product
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse, urlsplit

from runtime_env import windows_no_window_kwargs

MD_IMAGE_RE = re.compile(r"""!\[([^\]]*)\]\((?:<([^>\n]+)>|([^)\s]+))(?:\s+(?:"([^"]*)"|'([^']*)'|\(([^)]*)\)))?\)""")
MD_LINK_RE = re.compile(r'(?<!!)\[([^\]]*)\]\((?:<([^>\n]+)>|([^)\s]+))(?:\s+"[^"]*")?\)')
MD_REF_DEF_RE = re.compile(r'^\s*\[[^\]]+\]:\s*(?:<([^>\n]+)>|(\S+))', re.M)
MD_FENCED_CODE_RE = re.compile(r'(?m)^```[^\n]*\n[\s\S]*?^```\s*$')
MD_INLINE_CODE_RE = re.compile(r'`[^`\n]+`')
MD_URL_RE = re.compile(r'https?://[^\s<>"\')`]+')
FILE_URL_RE = re.compile(r'file://[^\s<>"\')`]+', re.I)
LEADING_H1_RE = re.compile(r'^\s*#\s+(.+?)\s*$', re.M)
CJK_CHAR_RE = re.compile(r'[\u4e00-\u9fff]')
FORBIDDEN_DOC_EXTS = (".md", ".markdown")
ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".jfif"}


def is_upload_filename(name: str) -> bool:
    """True for single image filenames the workbench can fill on every platform."""
    return (isinstance(name, str) and bool(re.fullmatch(r"[\w-][\w.-]*", name)) and ".." not in name
            and Path(name).suffix.lower() in ALLOWED_IMAGE_EXTS
            and not re.match(r"^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])\.", name, re.I))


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
    warn_chars: int = 30,
    max_chars: int = 36,
    title_suffix: str = "",
    title_suffix_chars: int = 0,
) -> tuple[list[str], list[str]]:
    """Audit Chinese SEO title length against SERP display limits, including optional CMS title suffix."""
    clean = " ".join(str(title or "").split()).strip()
    if not clean or lang == "en":
        return [], []
    # Only enforce Chinese character budget when the title itself contains Chinese characters
    if not CJK_CHAR_RE.search(clean):
        return [], []
    h1_len = len(clean)
    suffix_str = str(title_suffix or "")
    if suffix_str:
        suffix_len = 0 if clean.endswith(suffix_str) else len(suffix_str)
    else:
        suffix_len = max(0, int(title_suffix_chars or 0))
    total_len = h1_len + suffix_len
    budget_detail = (
        f"H1 {h1_len} + suffix {suffix_len} = {total_len} chars"
        if suffix_len > 0
        else f"{total_len} chars"
    )
    errors: list[str] = []
    warnings: list[str] = []
    if max_chars > 0 and total_len > max_chars:
        h1_cap = max(1, max_chars - suffix_len) if suffix_len > 0 else max_chars
        cap_hint = f"; keep H1 <= {h1_cap} chars" if suffix_len > 0 else ""
        errors.append(
            f"ZH_TITLE_TOO_LONG ({budget_detail} > {max_chars} max{cap_hint}; Baidu SERP truncates ~28-32 chars): '{clean}'"
        )
    elif warn_chars > 0 and total_len > warn_chars:
        h1_rec = max(1, warn_chars - suffix_len) if suffix_len > 0 else warn_chars
        rec_hint = f"; recommend H1 <= {h1_rec} chars" if suffix_len > 0 else ""
        warnings.append(
            f"ZH_TITLE_LONG ({budget_detail} > {warn_chars} recommended{rec_hint} for Baidu SERP ~28-32 chars): '{clean}'"
        )
    return errors, warnings


def _canonical_host(host: str) -> str:
    raw = (host or "").strip().lower().rstrip(".")
    if not raw:
        return ""
    # Preserve IPv6 literal wrapped in brackets so host and port never collide
    if ":" in raw:
        bare = raw.strip("[]")
        return f"[{bare}]"
    try:
        ascii_host = raw.encode("idna").decode("ascii").lower()
    except UnicodeError:
        ascii_host = raw
    if ascii_host.startswith("www.") and len(ascii_host) > 4:
        return ascii_host[4:]
    return ascii_host


def _parse_http_url(url: str) -> tuple[tuple[str, str, int | None, str, str] | None, str]:
    """Parse HTTP(S) URL safely using urlsplit (preserving ;params in path) and validating host & port.

    Returns ((scheme, canonical_host, effective_port_or_none, raw_path, query), error_reason).
    """
    raw = str(url or "").strip().split("#", 1)[0]
    if not raw:
        return None, "empty URL"
    try:
        parsed = urlsplit(raw)
        scheme = (parsed.scheme or "").lower()
        hostname = parsed.hostname or ""
        port = parsed.port  # validates numeric range & raises ValueError on invalid/out-of-range ports
    except ValueError as exc:
        return None, str(exc)
    if scheme not in ("http", "https") or not hostname:
        return None, "missing valid http(s) scheme or hostname"
    if port is not None and not (1 <= port <= 65535):
        return None, f"port out of range: {port}"
    canon_host = _canonical_host(hostname)
    if not canon_host:
        return None, "empty canonical host"
    eff_port = None
    if port is not None:
        if not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
            eff_port = port
    raw_path = parsed.path or "/"
    query = parsed.query or ""
    return (scheme, canon_host, eff_port, raw_path, query), ""


def normalize_url_key(url: str) -> str:
    """Return canonical comparison key for an HTTP(S) URL (IDNA lowercase host without www, IPv6 brackets, default port normalized, ;params preserved, trimmed trailing slash on non-root path)."""
    parts, err = _parse_http_url(url)
    if err or parts is None:
        return ""
    _scheme, canon_host, eff_port, raw_path, query = parts
    port_s = f":{eff_port}" if eff_port is not None else ""
    path = raw_path if raw_path == "/" else (raw_path.rstrip("/") or "/")
    query_s = f"?{query}" if query else ""
    return f"{canon_host}{port_s}{path}{query_s}"


def publish_url_key(url: str) -> str:
    """Keep query-based routing while ignoring common tracking parameters."""
    key = normalize_url_key(url)
    path, _, query = key.partition("?")
    if not query:
        return path
    fields = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True)
              if not k.lower().startswith("utm_") and k.lower() not in {"gclid", "fbclid", "msclkid"}]
    return path + ("?" + urlencode(sorted(fields)) if fields else "")


def _strict_redirect_key(url: str) -> str:
    """Comparison key for redirects that differ only by scheme, default port, or trailing slash (normalizes scheme/host casing while preserving scheme and trailing slash)."""
    parts, err = _parse_http_url(url)
    if err or parts is None:
        return str(url or "").strip().split("#", 1)[0]
    scheme, canon_host, eff_port, raw_path, query = parts
    port_s = f":{eff_port}" if eff_port is not None else ""
    query_s = f"?{query}" if query else ""
    return f"{scheme}://{canon_host}{port_s}{raw_path}{query_s}"


def is_first_party_url(url: str, site_url: str) -> bool:
    """Return True if url belongs to the same primary domain (or subdomain) as site_url (IDNA-normalized)."""
    if not site_url or not url:
        return False
    site_parts, site_err = _parse_http_url(site_url)
    url_parts, url_err = _parse_http_url(url)
    if site_err or url_err or site_parts is None or url_parts is None:
        return False
    site_host = site_parts[1]
    url_host = url_parts[1]
    if site_host.startswith("[") or url_host.startswith("["):
        return url_host == site_host
    return url_host == site_host or url_host.endswith("." + site_host)


def _last_path_slug(url: str) -> str:
    parts, err = _parse_http_url(url)
    if err or parts is None:
        return ""
    path = parts[3]
    segs = [s for s in path.strip("/").split("/") if s]
    return segs[-1].lower() if segs else ""


def find_same_domain_slug_suggestions(bad_url: str, allowed_urls: set[str], site_url: str) -> list[str]:
    """Find verified first-party URLs sharing the same trailing path slug as bad_url (e.g. /news/<slug> -> /products/<slug>)."""
    if not is_first_party_url(bad_url, site_url):
        return []
    slug = _last_path_slug(bad_url)
    if not slug or len(slug) < 2:
        return []
    bad_key = normalize_url_key(bad_url)
    matches: list[str] = []
    for cand in sorted(allowed_urls):
        if not is_first_party_url(cand, site_url):
            continue
        if normalize_url_key(cand) == bad_key:
            continue
        if _last_path_slug(cand) == slug:
            matches.append(cand)
    return matches


def _resolve_profile_url(raw_entry: str, site_url: str, *, keep_fragment: bool = False) -> str:
    entry = str(raw_entry or "").strip()
    if not entry:
        return ""
    if re.match(r"^https?://", entry, re.I):
        return entry if keep_fragment else entry.split("#", 1)[0]
    if entry.startswith("/") and site_url:
        resolved = urljoin(site_url.rstrip("/") + "/", entry)
        return resolved if keep_fragment else resolved.split("#", 1)[0]
    return entry


def article_link_base(profile: dict, slug: str, lang: str, expected_url: str = "") -> str:
    template = (profile.get("article_url_template") or {}).get(lang, "")
    return expected_url or template.replace("{slug}", slug) or profile.get("site_url") or ""


def resolve_article_href(href: str, site_url: str) -> str:
    """Resolve an actual article anchor identically in Markdown preflight and HTML acceptance."""
    href = (href or "").strip()
    if not href or href.startswith("#"):
        return ""
    if not re.match(r"^https?://", href, re.I):
        if not site_url:
            return ""
        href = urljoin(site_url, href)
    return href.split("#", 1)[0] if re.match(r"^https?://", href, re.I) else ""


def markdown_article_links(draft: str, site_url: str) -> list[str]:
    """Count rendered links only. MarkdownIt has linkify disabled in publication builds."""
    hrefs = inspect_markdown(draft)["hrefs"]
    return [link for href in hrefs if (link := resolve_article_href(href, site_url))]


def audit_links(
    urls: list[str],
    profile: dict,
    extra_allowed_links: set[str] | None = None,
    allow_any_links: bool = False,
    allow_unverified_first_party: bool = False,
    *,
    rendered_links: list[str] | None = None,
) -> tuple[list[str], list[str], list[str]]:
    """Validate URLs against deprecated/redirect maps, first-party allowlist, external allowlist, and hub-link rules.

    Returns (errors, warnings, verified_used_urls).
    """
    errors: list[str] = []
    warnings: list[str] = []
    site_url = str(profile.get("site_url") or "").strip()
    unique_urls = sorted({str(u).strip() for u in urls if str(u).strip()})

    # 0. Malformed HTTP(S) URL guard (e.g., invalid/out-of-range port) -> structured error instead of crash
    valid_urls: list[str] = []
    for u in unique_urls:
        _parts, parse_err = _parse_http_url(u)
        if parse_err:
            errors.append(f"MALFORMED_URL: '{u}' ({parse_err})")
        else:
            valid_urls.append(u)

    # 1. Deprecated / known-302 redirect entry checks (ALWAYS enforced when configured in profile)
    redirect_map = profile.get("redirect_map") or {}
    deprecated_list = profile.get("deprecated_links") or []
    exact_redirects: dict[str, str] = {}
    key_redirects: dict[str, str] = {}
    if isinstance(redirect_map, dict):
        for raw_src, raw_dst in redirect_map.items():
            src = _resolve_profile_url(str(raw_src), site_url)
            dst = _resolve_profile_url(str(raw_dst), site_url, keep_fragment=True) if raw_dst else ""
            if not src:
                continue
            src_key = normalize_url_key(src)
            dst_key = normalize_url_key(dst) if dst else ""
            if not src_key:
                continue
            if dst and src_key == dst_key:
                exact_redirects[_strict_redirect_key(src)] = dst
            else:
                key_redirects[src_key] = dst
    for raw_dep in deprecated_list:
        dep = _resolve_profile_url(str(raw_dep), site_url)
        if dep:
            dep_key = normalize_url_key(dep)
            if dep_key:
                key_redirects.setdefault(dep_key, "")

    for u in valid_urls:
        u_strict = _strict_redirect_key(u)
        u_key = normalize_url_key(u)
        if u_strict in exact_redirects:
            target = exact_redirects[u_strict]
            errors.append(f"DEPRECATED_LINK: '{u}' is a redirect/deprecated URL -> use '{target}'")
        elif u_key in key_redirects:
            target = key_redirects[u_key]
            hint = f" -> use '{target}'" if target else " (remove or replace with canonical URL)"
            errors.append(f"DEPRECATED_LINK: '{u}' is a deprecated/redirect entry{hint}")

    # 2. Allowlist checks: allow_any_links only relaxes third-party external links;
    #    first-party same-domain links remain strictly enforced when first-party verified links exist
    #    (unless allow_unverified_first_party=True).
    allow_external = bool(allow_any_links or profile.get("allow_any_links"))
    allowed_raw = set(profile.get("verified_links") or []) | set(extra_allowed_links or ())
    allowed_keys = {normalize_url_key(u) for u in allowed_raw if normalize_url_key(u)}
    first_party_allowed = {u for u in allowed_raw if is_first_party_url(u, site_url)}

    # Raw URLs still undergo the ordinary safety checks, but text, code examples and
    # unused reference definitions cannot satisfy a site's minimum internal link.
    candidates = urls if rendered_links is None else rendered_links
    verified_used = [u for u in candidates if normalize_url_key(u) in allowed_keys]
    if rendered_links is not None and not allow_external and allowed_raw:
        internal = [u for u in verified_used if not site_url or is_first_party_url(u, site_url)]
        if not internal:
            errors.append("MISSING_VERIFIED_LINK: No verified internal links found in article. "
                          "Add a Markdown link to a verified site or cluster page in the body or CTA.")
        elif len(allowed_raw) >= 3 and len(internal) < 3:
            warnings.append(f"Only {len(internal)} verified internal link(s) used; recommend weaving "
                            "3-6 contextual internal links into body arguments for richer evidence.")

    if allowed_keys:
        if not allow_external:
            unverified = [u for u in valid_urls if normalize_url_key(u) not in allowed_keys]
            if unverified:
                suggestions: list[str] = []
                for bad in unverified:
                    sugg = find_same_domain_slug_suggestions(bad, allowed_raw, site_url)
                    if sugg:
                        suggestions.append(f"'{bad}' -> did you mean {', '.join(sugg)}?")
                hint = f" | Suggestions: {'; '.join(suggestions)}" if suggestions else ""
                errors.append(f"Unverified URL(s) not in profile/cluster allowlist: {unverified}{hint}")
        elif not allow_unverified_first_party and first_party_allowed:
            unverified_fp = [
                u for u in valid_urls
                if is_first_party_url(u, site_url) and normalize_url_key(u) not in allowed_keys
            ]
            if unverified_fp:
                suggestions = []
                for bad in unverified_fp:
                    sugg = find_same_domain_slug_suggestions(bad, allowed_raw, site_url)
                    if sugg:
                        suggestions.append(f"'{bad}' -> did you mean {', '.join(sugg)}?")
                hint = f" | Suggestions: {'; '.join(suggestions)}" if suggestions else ""
                errors.append(
                    f"UNVERIFIED_FIRST_PARTY_LINK: same-domain URL(s) not in verified link pool "
                    f"(allow_any_links only permits third-party external links; pass --allow-unverified-first-party to override): "
                    f"{unverified_fp}{hint}"
                )

    # 3. Optional generic hub-link backlink reminders (e.g., linking >=3 /products/<slug> without linking /products)
    url_keys = {normalize_url_key(u) for u in valid_urls}
    for rule in profile.get("hub_link_rules") or []:
        if not isinstance(rule, dict):
            continue
        child_prefix = str(rule.get("child_path_prefix") or "").strip()
        hub_url = _resolve_profile_url(str(rule.get("hub_url") or ""), site_url)
        min_children = max(1, int(rule.get("min_children") or 3))
        if not child_prefix or not hub_url:
            continue
        hub_key = normalize_url_key(hub_url)
        stripped_prefix = child_prefix.strip("/")
        prefix_boundary = f"/{stripped_prefix}/" if stripped_prefix else "/"
        matched_children: set[str] = set()
        for u in valid_urls:
            if site_url and not is_first_party_url(u, site_url):
                continue
            u_key = normalize_url_key(u)
            if u_key == hub_key:
                continue
            parts, parse_err = _parse_http_url(u)
            if parse_err or parts is None:
                continue
            p = parts[3]
            if p.startswith(prefix_boundary) and p != prefix_boundary:
                matched_children.add(u_key)
        if len(matched_children) >= min_children and hub_key not in url_keys:
            note = str(rule.get("note") or "").strip()
            extra = f" ({note})" if note else ""
            warnings.append(
                f"HUB_LINK_RECOMMENDED: article links {len(matched_children)} child pages under '{prefix_boundary}' "
                f"without linking hub page '{hub_url}'{extra}"
            )

    return errors, warnings, verified_used


def audit_meta_description(meta_desc: str, h1_title: str, lang: str = "zh") -> list[str]:
    """Return non-blocking quality warnings for extracted meta_description purity."""
    warnings: list[str] = []
    clean = " ".join(str(meta_desc or "").split()).strip()
    if not clean:
        warnings.append("META_DESCRIPTION_MISSING: no clean meta_description found in HTML/build manifest.")
        return warnings
    if re.search(r"(?:发布日期\s*[：:]|Published\s*:)", clean, re.I):
        warnings.append(
            f"META_DESCRIPTION_HEADER_NOISE: meta_description contains header/date metadata: '{clean[:80]}'"
        )
    h1_clean = " ".join(str(h1_title or "").split()).strip()
    if h1_clean:
        low_desc = clean.lower()
        low_h1 = h1_clean.lower()
        if low_desc == low_h1 or (low_desc.startswith(low_h1) and len(h1_clean) >= int(len(clean) * 0.65)):
            warnings.append(
                "META_DESCRIPTION_DUPLICATES_H1: meta_description overlaps heavily with H1 title; write a distinct lead summary."
            )
    min_len = 50 if lang == "en" else 30
    if len(clean) < min_len:
        warnings.append(
            f"META_DESCRIPTION_TOO_SHORT ({len(clean)} chars < {min_len} recommended): '{clean}'"
        )
    return warnings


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
        return data if isinstance(data, dict) and isinstance(data.get("images"), list) else {"images": []}
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {"images": []}


def matching_manifest_entries(manifest: dict, rel_src: str) -> list[dict]:
    """Match the builder's lookup order, retaining ambiguous matches for lint."""
    base = Path(rel_src).name
    matches = []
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
            matches.append(item)
    return matches


@lru_cache(maxsize=16)
def inspect_markdown(text: str) -> dict:
    """Resolve review-visible slots with the same MarkdownIt tokens as the builder."""
    helper = Path(__file__).with_name("build_html.mjs")
    proc = subprocess.run(["node", str(helper), "--inspect-markdown"], input=text, encoding="utf-8",
                          capture_output=True, timeout=30, **windows_no_window_kwargs())
    if proc.returncode:
        raise ValueError(f"Cannot parse Markdown: {proc.stderr[:320]}")
    return json.loads(proc.stdout)


def review_title(state: dict, lang: str, draft_text: str) -> str:
    """Use the localized title that will appear in the article and publish manifest."""
    titles = state.get("titles") or {}
    explicit = str(titles.get(lang) or "").strip()
    if explicit:
        return explicit
    if lang == "en":
        return str(inspect_markdown(draft_text).get("leadingTitle") or "").strip()
    return str(titles.get("zh") or titles.get("en") or state.get("slug") or "").strip()


def reviewed_context(title: str, facts: str | None) -> dict:
    """Keep the title and exact UTF-8 text shown to reviewers, independent of the release date."""
    return {
        "title": title,
        "fact_sheet_sha256": hashlib.sha256(facts.encode("utf-8")).hexdigest() if facts is not None else None,
    }


def resolve_referenced_assets(
    article_dir: Path, lang: str, draft_text: str, *, manifest: dict | None = None,
    include_manifest_svgs: bool = True,
) -> list[dict]:
    """Return ordered list of visual slots referenced by draft.<lang>.md, resolved for lang."""
    if manifest is None:
        manifest = load_manifest(article_dir)
    slots: list[dict] = []
    seen_paths: set[str] = set()

    images = inspect_markdown(draft_text)["images"] if "![" in draft_text else []
    for image in images:
        md_alt, raw_src, md_caption = image["alt"], image["src"], image["caption"]
        matches = matching_manifest_entries(manifest, raw_src)
        entry = matches[0] if matches else None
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

    # The review may inspect planned diagrams. Only Markdown slots enter compiled HTML.
    if not include_manifest_svgs:
        return slots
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


def extract_svg_texts(svg_path: Path, *, strict: bool = False) -> list[str]:
    """Extract readable <text>/<tspan> strings from an SVG file without executing scripts."""
    if not svg_path.is_file():
        if strict:
            raise FileNotFoundError(svg_path)
        return []
    try:
        root = ET.fromstring(svg_path.read_text(encoding="utf-8", errors="strict" if strict else "replace"))
        if strict and root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
            raise ValueError("Expected an SVG document")
    except (ET.ParseError, UnicodeError) as exc:
        if strict:
            raise ValueError("Invalid SVG document") from exc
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


FAILED_PANEL_DECISIONS = {
    "review_failed_no_valid_json",
    "review_failed_same_vendor",
    "review_failed_unverified_vendor",
    "needs_second_vendor",
}


def review_round_sets(history: list[dict]) -> tuple[set[int], set[int]]:
    latest = {row["round"]: row for row in history
              if type(row.get("round")) is int and row["round"] > 0}
    complete = {
        n for n, row in latest.items()
        if row.get("review_mode", "multi_vendor") == "multi_vendor"
        and row.get("panel_complete") is True
        and len(set(row.get("report_digests") or [])) >= 2
        and type(row.get("valid_reviewer_count")) is int and row["valid_reviewer_count"] >= 2
        and row.get("decision") and row["decision"] not in FAILED_PANEL_DECISIONS
    }
    return set(latest), complete


def _policy_digests(state: dict):
    """Yield the canonical digest first, then equivalent pre-upgrade JSON number spellings."""
    policy = state.get("scoring_policy") or {}
    forms = {}
    # Profiles initialize scores as floats and max_rounds as an integer. JSON tools can
    # rewrite 85.0 as 85 (or vice versa). Keep booleans, fractions and other fields exact.
    if isinstance(policy, dict):
        for key in ("target_score", "fallback_score_after_round_3", "factual_fidelity_floor", "max_rounds"):
            value = policy.get(key)
            if type(value) in (int, float) and 0 <= value <= 2**53 - 1 and value == int(value):
                forms[key] = (int(value), float(value)) if key == "max_rounds" else (float(value), int(value))
    # At most 16 representations, checked lazily only for records with a different digest.
    for values in product(*forms.values()):
        variant = {**policy, **dict(zip(forms, values))} if forms else policy
        canonical = json.dumps(variant, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        yield hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def scoring_policy_sha256(state: dict) -> str:
    return next(_policy_digests(state))


def scoring_policy_matches(state: dict, recorded: str) -> bool:
    return recorded in _policy_digests(state)


def _compute_media_hashes(article_dir: Path, slots: list[dict]) -> tuple[dict[str, str], dict[str, str]]:
    """Return (svg_hashes, raster_hashes) keyed by resolved slot rel_path for existing referenced files."""
    svg_hashes: dict[str, str] = {}
    raster_hashes: dict[str, str] = {}
    for slot in slots:
        fp = slot["full_path"].resolve()
        if not fp.is_file() or not fp.is_relative_to(article_dir.resolve()):
            continue
        h = sha256_file(fp)
        if not h:
            continue
        if slot["is_svg"]:
            svg_hashes[slot["rel_path"]] = h
        else:
            raster_hashes[fp.relative_to(article_dir.resolve()).as_posix()] = h
    return svg_hashes, raster_hashes


def _effective_review_manifest_sha256(slots: list[dict]) -> str:
    """Hash only the effective language-specific review-visible manifest fields per referenced slot."""
    effective = [
        {
            "id": str(slot.get("id") or ""),
            "alt": str(slot.get("alt") or ""),
            "caption": str(slot.get("caption") or ""),
            "rel_path": str(slot.get("rel_path") or ""),
        }
        for slot in slots
    ]
    canonical = json.dumps(effective, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_review_fingerprints(
    article_dir: Path, lang: str, draft_path: Path, *, include_manifest_svgs: bool = True,
) -> dict:
    """Compute SHA-256 fingerprints of draft.<lang>.md, referenced assets, and manifest.json.

    ``manifest_sha256`` remains the raw manifest.json hash for legacy review gates.
    ``review_manifest_sha256`` hashes only effective language-specific referenced review content
    (id, alt, caption, rel_path), ignoring unrelated fields and other-language metadata.
    """
    draft_sha = sha256_file(draft_path)
    draft_text = draft_path.read_text(encoding="utf-8", errors="replace") if draft_path.is_file() else ""
    slots = resolve_referenced_assets(article_dir, lang, draft_text, include_manifest_svgs=include_manifest_svgs)
    svg_hashes, raster_hashes = _compute_media_hashes(article_dir, slots)
    manifest_sha = sha256_file(article_dir / "assets" / "manifest.json")
    return {
        "draft_sha256": draft_sha,
        "svg_hashes": svg_hashes,
        "raster_hashes": raster_hashes,
        "manifest_sha256": manifest_sha,
        "review_manifest_sha256": _effective_review_manifest_sha256(slots),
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
