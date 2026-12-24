#!/usr/bin/env python3
"""Shared Site Profile loader & validator (workspace/profiles overrides skill/profiles)."""
from __future__ import annotations

import json
from pathlib import Path
import re
from urllib.parse import urlparse

SKILL_DIR = Path(__file__).resolve().parent.parent
BUILTIN_PROFILES_DIR = SKILL_DIR / "profiles"
PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")
CLASS_RE = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
VALID_FORMATS = {"self_contained_html"}
VALID_LANGS = {"zh", "en"}
GEO_AUDIENCES = {
    "c": "C端",
    "b": "B端",
    "b_primary_c_secondary": "主B辅C",
    "c_primary_b_secondary": "主C辅B",
}
LAYOUTS = ("single-column", "sidebar-toc", "adaptive")


def validate_profile(data: dict, source: str = "profile.json") -> dict:
    if not isinstance(data, dict):
        raise ValueError(f"{source}: profile must be a JSON object")
    pid = str(data.get("id") or "").strip()
    if not PROFILE_ID_RE.fullmatch(pid):
        raise ValueError(f"{source}: invalid profile id '{pid}' (use lowercase letters, digits, hyphens)")
    if not str(data.get("name") or "").strip():
        raise ValueError(f"{source}: missing 'name'")
    langs = data.get("languages")
    if not isinstance(langs, list) or not langs or any(l not in VALID_LANGS for l in langs):
        raise ValueError(f"{source}: 'languages' must be a non-empty list of 'zh'/'en'")
    geo_audience = str(data.get("geo_audience") or "").strip()
    if geo_audience and geo_audience not in GEO_AUDIENCES:
        raise ValueError(f"{source}: invalid geo_audience '{geo_audience}' (allowed: {sorted(GEO_AUDIENCES)})")
    fmt = data.get("output_format", "self_contained_html")
    if fmt not in VALID_FORMATS:
        raise ValueError(f"{source}: invalid output_format '{fmt}' (allowed: {sorted(VALID_FORMATS)})")
    theme = data.get("theme") or {}
    if not isinstance(theme, dict):
        raise ValueError(f"{source}: 'theme' must be an object")
    ccls = str(theme.get("container_class") or f"{pid}-article").strip()
    if not CLASS_RE.fullmatch(ccls):
        raise ValueError(f"{source}: invalid theme.container_class '{ccls}'")

    layout = theme.get("layout")
    if layout not in LAYOUTS:
        layout = "single-column"

    cms_in = data.get("cms_constraints") or {}
    if not isinstance(cms_in, dict):
        raise ValueError(f"{source}: 'cms_constraints' must be an object")

    def _validate_nonneg_int(field_name: str, default_val: int) -> int:
        if field_name not in cms_in:
            return default_val
        raw_val = cms_in[field_name]
        if isinstance(raw_val, bool) or not isinstance(raw_val, int) or raw_val < 0:
            raise ValueError(f"{source}: cms_constraints.{field_name} must be a non-negative integer (got {raw_val!r})")
        return raw_val

    raw_suffix = cms_in.get("title_suffix", "")
    if not isinstance(raw_suffix, str):
        raise ValueError(f"{source}: cms_constraints.title_suffix must be a string (got {raw_suffix!r})")
    validated_suffix_chars = _validate_nonneg_int("title_suffix_chars", 0)
    validated_zh_warn = _validate_nonneg_int("zh_title_warn_chars", 30)
    validated_zh_max = _validate_nonneg_int("zh_title_max_chars", 36)

    # Apply safe defaults without mutating caller
    normalized = {
        "id": pid,
        "name": str(data["name"]).strip(),
        "site_url": str(data.get("site_url") or "").strip(),
        "languages": list(langs),
        "geo_audience": geo_audience,
        "authors": dict(data.get("authors") or {l: str(data["name"]).strip() for l in langs}),
        "default_kickers": dict(data.get("default_kickers") or {}),
        "default_kb": str(data.get("default_kb") or "").strip(),
        "output_format": fmt,
        "verified_links": [str(u).strip() for u in (data.get("verified_links") or []) if str(u).strip()],
        "allowed_external_hosts": [str(h).strip().lower() for h in (data.get("allowed_external_hosts") or []) if str(h).strip()],
        "deprecated_links": [str(u).strip() for u in (data.get("deprecated_links") or []) if str(u).strip()],
        "redirect_map": {
            str(k).strip(): str(v).strip()
            for k, v in (data.get("redirect_map") or {}).items()
            if str(k).strip()
        } if isinstance(data.get("redirect_map"), dict) else {},
        "hub_link_rules": [
            {
                "child_path_prefix": str(rule.get("child_path_prefix") or "").strip(),
                "hub_url": str(rule.get("hub_url") or "").strip(),
                "min_children": max(1, int(rule.get("min_children") or 3)),
                "note": str(rule.get("note") or "").strip(),
            }
            for rule in (data.get("hub_link_rules") or [])
            if isinstance(rule, dict) and str(rule.get("child_path_prefix") or "").strip() and str(rule.get("hub_url") or "").strip()
        ],
        "allow_any_links": bool(data.get("allow_any_links", False)),
        "compliance_redlines": [str(x).strip() for x in (data.get("compliance_redlines") or []) if str(x).strip()],
        "terminology_locks": [str(x).strip() for x in (data.get("terminology_locks") or []) if str(x).strip()],
        "terminology_rules": [
            {
                "pattern": str(rule["pattern"]),
                "expect": str(rule.get("expect") or "").strip(),
                "langs": [str(l).strip() for l in (rule.get("langs") or []) if str(l).strip() in VALID_LANGS],
                "note": str(rule.get("note") or "").strip(),
                "severity": "warning" if rule.get("severity") == "warning" else "error",
                "svg_only": rule.get("svg_only") is True,
            }
            for rule in (data.get("terminology_rules") or [])
            if isinstance(rule, dict) and str(rule.get("pattern") or "").strip()
        ],
        "lang_url_rules": {
            str(lang).strip(): {
                "require_path_prefix": str(cfg.get("require_path_prefix") or "").strip(),
                "forbid_path_prefix": str(cfg.get("forbid_path_prefix") or "").strip(),
                "exempt_hosts": [str(h).strip().lower() for h in (cfg.get("exempt_hosts") or []) if str(h).strip()],
            }
            for lang, cfg in (data.get("lang_url_rules") or {}).items()
            if str(lang).strip() in VALID_LANGS and isinstance(cfg, dict)
        },
        "article_url_template": {
            str(lang).strip(): str(tpl).strip()
            for lang, tpl in (data.get("article_url_template") or {}).items()
            if str(lang).strip() in VALID_LANGS and str(tpl).strip()
        },
        "scoring_policy": {
            "target_score": 85.0,
            "fallback_score_after_round_3": 80.0,
            "max_rounds": 3,
            "factual_fidelity_floor": 22.0,
            **(data.get("scoring_policy") or {}),
        },
        "theme": {
            "container_class": ccls,
            "layout": layout,
            "max_width_px": int(theme.get("max_width_px", 860 if layout == "single-column" else 1120)),
            "bg": str(theme.get("bg") or "#FAF8F3"),
            "surface": str(theme.get("surface") or "#FFFFFF"),
            "tint": str(theme.get("tint") or "#F2EFE6"),
            "ink": str(theme.get("ink") or "#1F221A"),
            "muted": str(theme.get("muted") or "#5B5F52"),
            "border": str(theme.get("border") or "rgba(31, 34, 26, 0.14)"),
            "accent": str(theme.get("accent") or "#8A6D1B"),
            "cta_bg": str(theme.get("cta_bg") or "#1F221A"),
            "cta_ink": str(theme.get("cta_ink") or "#FAF8F3"),
            "cta_btn_bg": str(theme.get("cta_btn_bg") or "#C5A500"),
            "cta_btn_ink": str(theme.get("cta_btn_ink") or "#1C1E15"),
            "fonts_by_lang": {
                "zh": '"PingFang SC", "Microsoft YaHei", "Noto Sans SC", system-ui, -apple-system, sans-serif',
                "en": 'system-ui, -apple-system, "Segoe UI", Arial, sans-serif',
                **(theme.get("fonts_by_lang") or {}),
            },
        },
        "cms_constraints": {
            "max_html_bytes": 2 * 1024 * 1024,
            "safe_budget_bytes": 1_900_000,
            "forbid_inline_svg": True,
            "rasterize_svg_to_webp": True,
            "max_image_edge": 1800,
            "require_cover_image": True,
            **cms_in,
            "zh_title_warn_chars": validated_zh_warn,
            "zh_title_max_chars": validated_zh_max,
            "title_suffix": raw_suffix,
            "title_suffix_chars": validated_suffix_chars,
        },
    }
    return normalized


def _normalize_host_entry(raw: str) -> str:
    """Normalize a bare hostname or full URL to lowercase without leading www."""
    text = str(raw or "").strip()
    if not text:
        return ""
    host = (urlparse(text).hostname if "://" in text else text.split("/", 1)[0].split(":", 1)[0]) or ""
    host = host.strip().lower().rstrip(".")
    if host.startswith("www.") and len(host) > 4:
        host = host[4:]
    return host


def audit_profile_verified_links_hosts(profile: dict) -> list[str]:
    """Flag verified_links pointing to hosts outside site_url unless explicitly declared as external/exempt."""
    if profile.get("allow_any_links"):
        return []
    primary_host = _normalize_host_entry(str(profile.get("site_url") or ""))
    if not primary_host:
        return []
    declared_external: set[str] = {
        h for h in (_normalize_host_entry(x) for x in (profile.get("allowed_external_hosts") or [])) if h
    }
    for cfg in (profile.get("lang_url_rules") or {}).values():
        if isinstance(cfg, dict):
            for x in (cfg.get("exempt_hosts") or []):
                h = _normalize_host_entry(x)
                if h:
                    declared_external.add(h)

    def _matches(host: str, allowed: str) -> bool:
        return host == allowed or host.endswith("." + allowed)

    errors: list[str] = []
    seen_bad: set[str] = set()
    for raw_u in (profile.get("verified_links") or []):
        u = str(raw_u).strip()
        host = _normalize_host_entry(u)
        if not host:
            continue
        if _matches(host, primary_host):
            continue
        if any(_matches(host, ext) for ext in declared_external):
            continue
        if u not in seen_bad:
            seen_bad.add(u)
            errors.append(
                f"PROFILE_UNDECLARED_EXTERNAL_LINK: verified_links contains foreign host '{host}' ({u}) "
                f"outside site_url host '{primary_host}'. Remove cross-site leak or explicitly declare '{host}' "
                f"in profile.allowed_external_hosts / lang_url_rules.*.exempt_hosts."
            )
    return errors


def _search_roots(workspace: Path | None) -> list[tuple[str, Path]]:
    roots: list[tuple[str, Path]] = []
    if workspace is not None:
        ws_dir = workspace.expanduser().resolve() / "profiles"
        if ws_dir.is_dir():
            roots.append(("workspace", ws_dir))
    if BUILTIN_PROFILES_DIR.is_dir():
        roots.append(("builtin", BUILTIN_PROFILES_DIR))
    return roots


def _attach_profile_meta_and_sitemap(data: dict, pf: Path, scope: str, workspace: Path | None = None) -> dict:
    pdir = pf.parent
    guide = pdir / "editorial-guide.md"
    kb_dir = pdir / "knowledge-base"
    assets_dir = pdir / "assets"
    asset_lib = assets_dir / "asset-library.json"
    publish_guide = pdir / "publish-guide.md"
    batches_dir = pdir / "batches"

    # Resolve project-relative default_kb cleanly so moving the project folder never breaks it
    raw_kb = str(data.get("default_kb") or "").strip()
    if raw_kb and not Path(raw_kb).is_absolute():
        rel_cand = (pdir / raw_kb).resolve()
        if rel_cand.is_file():
            data["default_kb"] = str(rel_cand)

    # Check both profile-adjacent sitemap-links.json and workspace overlay (for built-in profiles)
    sitemap_candidates = [pdir / "sitemap-links.json"]
    if workspace is not None:
        ws_overlay = workspace.expanduser().resolve() / "profiles" / data["id"] / "sitemap-links.json"
        if ws_overlay not in sitemap_candidates:
            sitemap_candidates.append(ws_overlay)

    sitemap_urls: list[str] = []
    sitemap_synced_at = ""
    active_cache_path = ""
    for sc_path in sitemap_candidates:
        if sc_path.is_file():
            try:
                sc = json.loads(sc_path.read_text(encoding="utf-8"))
                if isinstance(sc, dict):
                    urls = [str(u).strip() for u in (sc.get("urls") or []) if str(u).strip()]
                    if urls:
                        sitemap_urls.extend(urls)
                    sitemap_synced_at = str(sc.get("synced_at") or sitemap_synced_at)
                    active_cache_path = str(sc_path)
            except (OSError, json.JSONDecodeError):
                pass
    sitemap_urls = list(dict.fromkeys(sitemap_urls))

    if sitemap_urls:
        merged = list(dict.fromkeys([*(data.get("verified_links") or []), *sitemap_urls]))
        data["verified_links"] = merged

    data["_meta"] = {
        "scope": scope,
        "profile_dir": str(pdir),
        "profile_path": str(pf),
        "editorial_guide_path": str(guide) if guide.is_file() else "",
        "sitemap_links_path": active_cache_path,
        "sitemap_synced_at": sitemap_synced_at,
        "sitemap_url_count": len(sitemap_urls),
        "kb_dir": str(kb_dir) if kb_dir.is_dir() else "",
        "assets_dir": str(assets_dir) if assets_dir.is_dir() else "",
        "asset_library_path": str(asset_lib) if asset_lib.is_file() else "",
        "publish_guide_path": str(publish_guide) if publish_guide.is_file() else "",
        "batches_dir": str(batches_dir) if batches_dir.is_dir() else "",
    }
    return data


def list_profiles_with_errors(workspace: Path | None = None) -> tuple[list[dict], list[dict]]:
    """Return (valid_profiles, invalid_profiles) without letting one malformed profile crash callers."""
    found: dict[str, dict] = {}
    invalid: list[dict] = []
    for scope, root in _search_roots(workspace):
        for p in sorted(root.iterdir()):
            pf = p / "profile.json"
            if not p.is_dir() or not pf.is_file():
                continue
            try:
                data = validate_profile(json.loads(pf.read_text(encoding="utf-8")), str(pf))
                pid = data["id"]
                if pid in found:
                    continue  # workspace overrides builtin
                found[pid] = _attach_profile_meta_and_sitemap(data, pf, scope, workspace=workspace)
            except Exception as exc:  # noqa: BLE001
                invalid.append({"scope": scope, "dir": p.name, "path": str(pf), "error": str(exc)})
    valid = sorted(found.values(), key=lambda x: (0 if x["_meta"]["scope"] == "workspace" else 1, x["id"]))
    return valid, invalid


def list_profiles(workspace: Path | None = None) -> list[dict]:
    valid, _ = list_profiles_with_errors(workspace)
    return valid


def load_profile(profile_id: str, workspace: Path | None = None, profile_path: Path | None = None) -> dict:
    if profile_path is not None:
        pf = profile_path.expanduser().resolve()
        if not pf.is_file():
            raise FileNotFoundError(f"Profile file not found: {pf}")
        data = validate_profile(json.loads(pf.read_text(encoding="utf-8")), str(pf))
        return _attach_profile_meta_and_sitemap(data, pf, "explicit", workspace=workspace)

    if not PROFILE_ID_RE.fullmatch(profile_id):
        raise ValueError(f"Invalid profile id: '{profile_id}'")
    for scope, root in _search_roots(workspace):
        pf = root / profile_id / "profile.json"
        if pf.is_file():
            data = validate_profile(json.loads(pf.read_text(encoding="utf-8")), str(pf))
            return _attach_profile_meta_and_sitemap(data, pf, scope, workspace=workspace)
    available = [p["id"] for p in list_profiles(workspace)]
    raise FileNotFoundError(f"Site profile '{profile_id}' not found. Available profiles: {available}")


def load_local_config(workspace: Path | None) -> dict:
    """Load optional machine-local config from <workspace>/.geo-factory-local.json."""
    if workspace is None:
        return {}
    cfg_path = workspace.expanduser().resolve() / ".geo-factory-local.json"
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def resolve_site_local_hooks(workspace: Path | None, site_id: str = "") -> dict[str, str]:
    """Resolve optional local CMS validators and export dir from .geo-factory-local.json."""
    cfg = load_local_config(workspace)
    sites = cfg.get("sites") if isinstance(cfg.get("sites"), dict) else {}
    site_cfg = sites.get(site_id) if site_id and isinstance(sites.get(site_id), dict) else {}

    def _pick(key: str) -> str:
        val = site_cfg.get(key) or cfg.get(key) or ""
        return str(val).strip()

    return {
        "cms_python_dir": _pick("cms_python_dir"),
        "cms_ts_sanitizer": _pick("cms_ts_sanitizer"),
        "export_dir": _pick("export_dir"),
    }


def save_site_local_hooks(
    workspace: Path,
    site_id: str,
    cms_python_dir: str = "",
    cms_ts_sanitizer: str = "",
    export_dir: str = "",
) -> Path:
    """Upsert per-site machine-local CMS hooks into <workspace>/.geo-factory-local.json."""
    ws = workspace.expanduser().resolve()
    cfg_path = ws / ".geo-factory-local.json"
    cfg = load_local_config(ws)
    sites = cfg.get("sites")
    if not isinstance(sites, dict):
        sites = {}
        cfg["sites"] = sites
    entry = sites.get(site_id)
    if not isinstance(entry, dict):
        entry = {}
        sites[site_id] = entry
    if cms_python_dir.strip():
        entry["cms_python_dir"] = str(Path(cms_python_dir.strip()).expanduser().resolve())
    if cms_ts_sanitizer.strip():
        entry["cms_ts_sanitizer"] = str(Path(cms_ts_sanitizer.strip()).expanduser().resolve())
    if export_dir.strip():
        entry["export_dir"] = str(Path(export_dir.strip()).expanduser().resolve())
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg_path
