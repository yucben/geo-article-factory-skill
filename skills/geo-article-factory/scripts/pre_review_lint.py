#!/usr/bin/env python3
"""Deterministic pre-review linter run BEFORE multi-vendor blind scoring.

Catches mechanical P0s cheaply before spending cross-vendor LLM review rounds:
- Terminology rules across draft.<lang>.md, referenced SVG <text> nodes, and figure alt/captions.
- Bilingual URL routing isolation (lang_url_rules) and verified link allowlist (+ optional cluster links).
- Required mutual interlinks (optional --cluster-links).
- Anti-defensive copy gate (check-defensive-copy).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from urllib.parse import urljoin, urlparse

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from audit_helpers import (  # noqa: E402
    audit_links,
    audit_zh_title_length,
    extract_forbidden_local_doc_links,
    extract_leading_h1,
    extract_markdown_urls,
    extract_svg_texts,
    resolve_referenced_assets,
    publish_url_key,
    inspect_markdown,
)
from copy_check import check_copy  # noqa: E402
from profile_loader import audit_profile_verified_links_hosts, load_profile  # noqa: E402
from runtime_env import configure_utf8_stdio  # noqa: E402

configure_utf8_stdio()


def _load_cluster_config(path_str: str, slug: str, lang: str) -> tuple[set[str], list[str], set[str]]:
    """Load extra allowed URLs, optional required sibling URLs, and forbidden future URLs from cluster JSON."""
    if not path_str:
        return set(), [], set()
    cp = Path(path_str).expanduser().resolve()
    if not cp.is_file():
        raise FileNotFoundError(f"Cluster links file not found: {cp}")
    data = json.loads(cp.read_text(encoding="utf-8"))
    extra_allowed: set[str] = set()
    required: list[str] = []
    forbidden: set[str] = set()

    if isinstance(data, list):
        extra_allowed.update(str(u).strip() for u in data if str(u).strip())
    elif isinstance(data, dict):
        # Support {"zh": [...], "en": [...]} or {"allowed": [...], "required_by_slug": {...}}
        if isinstance(data.get(lang), list):
            extra_allowed.update(str(u).strip() for u in data[lang] if str(u).strip())
        if isinstance(data.get("allowed"), list):
            extra_allowed.update(str(u).strip() for u in data["allowed"] if str(u).strip())
        if isinstance(data.get("allowed_by_lang"), dict) and isinstance(data["allowed_by_lang"].get(lang), list):
            extra_allowed.update(str(u).strip() for u in data["allowed_by_lang"][lang] if str(u).strip())
        abs_map = data.get("allowed_by_slug")
        if isinstance(abs_map, dict):
            entry = abs_map.get(slug)
            if isinstance(entry, list):
                extra_allowed.update(str(u).strip() for u in entry if str(u).strip())
            elif isinstance(entry, dict) and isinstance(entry.get(lang), list):
                extra_allowed.update(str(u).strip() for u in entry[lang] if str(u).strip())
        forb_map = data.get("forbidden_by_slug")
        if isinstance(forb_map, dict):
            entry = forb_map.get(slug)
            if isinstance(entry, list):
                forbidden.update(str(u).strip() for u in entry if str(u).strip())
            elif isinstance(entry, dict) and isinstance(entry.get(lang), list):
                forbidden.update(str(u).strip() for u in entry[lang] if str(u).strip())
        req_map = data.get("required_by_slug")
        if isinstance(req_map, dict):
            entry = req_map.get(slug)
            if isinstance(entry, list):
                required.extend(str(u).strip() for u in entry if str(u).strip())
            elif isinstance(entry, dict) and isinstance(entry.get(lang), list):
                required.extend(str(u).strip() for u in entry[lang] if str(u).strip())
        extra_allowed.update(required)
    return extra_allowed, required, forbidden


def audit_copy(path: Path, workspace: Path) -> tuple[list[str], list[str], dict]:
    """Return the current file's blocking errors, advisory warnings and local checker result."""
    result = check_copy(path, workspace=workspace)
    prefix = f"check-defensive-copy ({path.name})"
    errors = []
    if not result["passed"]:
        errors.append(f"{prefix}: " + " | ".join(result["errors"] or [result["status"]]))
    warnings = [f"{prefix}: {warning}" for warning in result["warnings"]]
    return errors, warnings, result


def lint_language(
    article_dir: Path,
    profile: dict,
    slug: str,
    lang: str,
    cluster_links_path: str = "",
    skip_defensive_copy: bool = False,
    state_title: str = "",
    allow_unverified_first_party: bool = False,
    expected_url: str = "",
) -> dict:
    draft_path = article_dir / f"draft.{lang}.md"
    errors: list[str] = []
    warnings: list[str] = []

    if not draft_path.is_file():
        return {
            "lang": lang,
            "draft": str(draft_path),
            "passed": False,
            "errors": [f"Draft file missing: {draft_path}"],
            "warnings": [],
            "link_count": 0,
            "svg_text_count": 0,
        }

    draft_text = draft_path.read_text(encoding="utf-8")
    slots = resolve_referenced_assets(article_dir, lang, draft_text)

    # Collect all text surfaces to check terminology rules against
    surfaces: list[tuple[str, str]] = [(draft_path.name, draft_text)]
    svg_text_count = 0
    for slot in slots:
        if slot["alt"]:
            surfaces.append((f"image-alt:{slot['id']}", slot["alt"]))
        if slot["caption"]:
            surfaces.append((f"image-caption:{slot['id']}", slot["caption"]))
        if slot["is_svg"]:
            fp: Path = slot["full_path"]
            if fp.is_file():
                svg_lines = extract_svg_texts(fp)
                svg_text_count += len(svg_lines)
                if svg_lines:
                    surfaces.append((f"svg:{slot['rel_path']}", "\n".join(svg_lines)))

    # 0. Profile verified_links host hygiene (catch cross-client domain leaks before blind review)
    errors.extend(audit_profile_verified_links_hosts(profile))

    # 1. Terminology rules check across draft + SVG text + captions
    for rule in profile.get("terminology_rules") or []:
        rule_langs = rule.get("langs") or []
        if rule_langs and lang not in rule_langs:
            continue
        pat = rule["pattern"]
        expect = rule.get("expect") or ""
        note = rule.get("note") or ""
        try:
            rx = re.compile(pat)
        except re.error as exc:
            warnings.append(f"Invalid terminology_rules regex '{pat}': {exc}")
            continue
        for surf_name, surf_text in surfaces:
            if rule.get("svg_only") and not surf_name.startswith("svg:"):
                continue
            for m in rx.finditer(surf_text):
                snippet = m.group(0)
                hint = f" -> use '{expect}'" if expect else ""
                extra = f" ({note})" if note else ""
                findings = warnings if rule.get("severity") == "warning" else errors
                findings.append(f"Terminology rule violated in {surf_name}: matched '{snippet}'{hint}{extra}")

    # 2. Unconditional local/Markdown dead-link ban (NEVER bypassed by allow_any_links)
    local_doc_links = extract_forbidden_local_doc_links(draft_text)
    if local_doc_links:
        errors.append(
            f"FORBIDDEN_LOCAL_DOC_LINKS: local/Markdown links must never ship to web articles: {local_doc_links}"
        )

    # 2b. Chinese SEO title length check (SERP display budget including optional CMS site suffix)
    cms_cfg = profile.get("cms_constraints") or {}
    zh_warn = int(cms_cfg.get("zh_title_warn_chars", 30))
    zh_max = int(cms_cfg.get("zh_title_max_chars", 36))
    title_suffix = str(cms_cfg.get("title_suffix") or "")
    title_suffix_chars = int(cms_cfg.get("title_suffix_chars", 0))
    checked_titles: list[str] = []
    h1_title = extract_leading_h1(draft_text)
    for cand_title in (h1_title, state_title):
        clean_t = " ".join(str(cand_title or "").split()).strip()
        if clean_t and clean_t not in checked_titles:
            checked_titles.append(clean_t)
            t_errs, t_warns = audit_zh_title_length(
                clean_t,
                lang,
                warn_chars=zh_warn,
                max_chars=zh_max,
                title_suffix=title_suffix,
                title_suffix_chars=title_suffix_chars,
            )
            errors.extend(t_errs)
            warnings.extend(t_warns)

    # 2c. URL allowlist + deprecated/redirect checks + first-party guard + bilingual routing + cluster links
    urls = extract_markdown_urls(draft_text, site_url=profile.get("site_url") or "")
    extra_allowed, required_links, forbidden_links = _load_cluster_config(cluster_links_path, slug, lang)

    anchors = set()
    if required_links or forbidden_links:
        template = (profile.get("article_url_template") or {}).get(lang, "")
        base = expected_url or template.replace("{slug}", slug) or profile.get("site_url") or ""
        anchors = {urljoin(base, href) for href in inspect_markdown(draft_text)["hrefs"]
                   if href and not href.startswith("#")}
    if forbidden_links:
        forbidden_keys = {publish_url_key(u) for u in forbidden_links}
        hit_forbidden = sorted({u for u in anchors if publish_url_key(u) in forbidden_keys})
        if hit_forbidden:
            errors.append(f"Forbidden future-dated sibling URL(s) (staggered_dag): {hit_forbidden}")

    link_errors, link_warnings, _ = audit_links(
        urls,
        profile,
        extra_allowed_links=extra_allowed,
        allow_unverified_first_party=allow_unverified_first_party,
    )
    errors.extend(link_errors)
    warnings.extend(link_warnings)

    # Bilingual routing rules on primary site host
    lang_rule = (profile.get("lang_url_rules") or {}).get(lang)
    primary_host = (urlparse(profile.get("site_url") or "").hostname or "").lower()
    if lang_rule:
        req_prefix = lang_rule.get("require_path_prefix") or ""
        forbid_prefix = lang_rule.get("forbid_path_prefix") or ""
        exempt = set(lang_rule.get("exempt_hosts") or [])
        for u in sorted(set(urls)):
            parsed = urlparse(u)
            host = (parsed.hostname or "").lower()
            if not host or host in exempt:
                continue
            if primary_host and host != primary_host and not host.endswith("." + primary_host):
                continue
            path = parsed.path or "/"
            if req_prefix and not path.startswith(req_prefix):
                errors.append(f"Bilingual URL isolation ({lang}): '{u}' must start with '{req_prefix}'")
            if forbid_prefix and path.startswith(forbid_prefix):
                errors.append(f"Bilingual URL isolation ({lang}): '{u}' must NOT start with '{forbid_prefix}'")

    # Required sibling links (for batch interlinking)
    url_set = {publish_url_key(u) for u in anchors}
    missing_req = [u for u in required_links if publish_url_key(u) not in url_set]
    if missing_req:
        errors.append(f"Missing required cluster sibling link(s): {missing_req}")

    if skip_defensive_copy:
        defensive_status = "skipped"
        warnings.append("Preview only. Run lint without --skip-defensive-copy before review.")
    else:
        copy_errors, copy_warnings, result = audit_copy(draft_path, article_dir.parent.parent)
        defensive_status = result["status"]
        errors.extend(copy_errors)
        warnings.extend(copy_warnings)

    return {
        "lang": lang,
        "draft": str(draft_path),
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "link_count": len(set(urls)),
        "svg_text_count": svg_text_count,
        "defensive_copy": defensive_status,
    }


def lint_article(article_dir: Path, state: dict, lang: str = "", *, profile_path: str = "",
                 cluster_links: str = "", skip_defensive_copy: bool = False,
                 allow_unverified_first_party: bool = False) -> dict:
    """Use the same site, cluster, and language rules for CLI and review jobs."""
    pid = state.get("profile_id") or state.get("site")
    explicit_pp = Path(profile_path) if profile_path else (
        Path(state["profile_path"]) if state.get("profile_path") and Path(state["profile_path"]).is_file() else None
    )
    profile = load_profile(pid, workspace=article_dir.parent.parent, profile_path=explicit_pp)
    langs = [lang] if lang else (state.get("languages") or profile["languages"])
    slug = state["slug"]

    cluster_path = cluster_links.strip()
    if not cluster_path and state.get("cluster_links_path"):
        cluster_path = str(state["cluster_links_path"])

    state_titles = state.get("titles") if isinstance(state.get("titles"), dict) else {}
    reports = [
        lint_language(
            article_dir=article_dir,
            profile=profile,
            slug=slug,
            lang=lang,
            cluster_links_path=cluster_path,
            skip_defensive_copy=skip_defensive_copy,
            state_title=str(state_titles.get(lang) or ""),
            expected_url=(state.get("expected_urls") or {}).get(lang, ""),
            allow_unverified_first_party=allow_unverified_first_party,
        )
        for lang in langs
    ]
    all_passed = all(r["passed"] for r in reports)
    return {
        "site": profile["id"],
        "slug": slug,
        "all_passed": all_passed,
        "reports": reports,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic pre-review linter for GEO drafts, SVG text, and URLs.")
    parser.add_argument("--article-dir", required=True)
    parser.add_argument("--lang", default="", choices=["", "zh", "en"], help="Single language (default: all profile languages)")
    parser.add_argument("--profile-path", default="", help="Optional explicit profile.json path")
    parser.add_argument("--cluster-links", default="", help="Optional cluster-links.json file with extra allowed/required sibling URLs")
    parser.add_argument("--skip-defensive-copy", action="store_true", help="Preview other lint findings only. Review always checks copy.")
    parser.add_argument("--allow-unverified-first-party", action="store_true", help="Explicitly allow unverified same-domain URLs when profile.allow_any_links is true")
    args = parser.parse_args()

    article_dir = Path(args.article_dir).expanduser().resolve()
    state = json.loads((article_dir / "state.json").read_text(encoding="utf-8"))
    out = lint_article(article_dir, state, args.lang, profile_path=args.profile_path,
                       cluster_links=args.cluster_links, skip_defensive_copy=args.skip_defensive_copy,
                       allow_unverified_first_party=args.allow_unverified_first_party)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
