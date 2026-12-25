#!/usr/bin/env python3
"""Shared zero-dependency utilities for geo-topic-planner (Python 3.9+ stdlib only).

Covers:
  - Cross-OS UTF-8 stdio & multi-encoding file reading (UTF-8-SIG / UTF-8 / GB18030)
  - Site profile, sitemap-links.json, workspace articles, and knowledge-base discovery
  - Dual-channel EN/ZH TF-IDF similarity, anti-cannibalization checks, and MMR deduplication
  - Generic OpenAI-compatible gateway client (supports both /chat/completions and /responses,
    with automatic proxy bypass for localhost/private gateway IPs and retry/backoff)
  - Excel-safe UTF-8 BOM CSV and Markdown table helpers
"""
from __future__ import annotations

import csv
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from collections import Counter
from typing import Any, Mapping, Sequence
import urllib.error
import urllib.parse
import urllib.request

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
# A split install gets this absolute path from the host, never from site data.
FACTORY_DIR = Path(os.environ.get("GEO_FACTORY_SKILL_DIR", ""))
if not FACTORY_DIR.is_absolute():
    FACTORY_DIR = SKILL_DIR.parent / "geo-article-factory"

PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")
VALID_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,120}$")
ARTICLE_SLUG_RE = re.compile(r"/(?:guides|news|blog|articles)/([a-z0-9][a-z0-9-]{1,120})/?$", re.I)

SEVEN_DIMENSIONS: dict[str, dict[str, str]] = {
    "D1": {"code": "D1", "key": "solution", "zh": "解决方案类", "en": "Solution"},
    "D2": {"code": "D2", "key": "standard", "zh": "标准号类", "en": "Standard / Compliance"},
    "D3": {"code": "D3", "key": "category", "zh": "产品分类类", "en": "Product Category"},
    "D4": {"code": "D4", "key": "industry", "zh": "行业类", "en": "Industry"},
    "D5": {"code": "D5", "key": "product", "zh": "产品词类", "en": "Specific Product"},
    "D6": {"code": "D6", "key": "standard_industry", "zh": "标准+行业混搭类", "en": "Standard + Industry"},
    "D7": {"code": "D7", "key": "comprehensive", "zh": "综合/整体类", "en": "Comprehensive"},
}

_DIMENSION_ALIASES: dict[str, str] = {
    "d1": "D1", "1": "D1", "solution": "D1", "解决方案": "D1", "解决方案类": "D1", "维度一": "D1",
    "d2": "D2", "2": "D2", "standard": "D2", "标准号": "D2", "标准号类": "D2", "标准类": "D2", "维度二": "D2",
    "d3": "D3", "3": "D3", "category": "D3", "产品分类": "D3", "产品分类类": "D3", "品类类": "D3", "维度三": "D3",
    "d4": "D4", "4": "D4", "industry": "D4", "行业": "D4", "行业类": "D4", "维度四": "D4",
    "d5": "D5", "5": "D5", "product": "D5", "产品词": "D5", "产品词类": "D5", "维度五": "D5",
    "d6": "D6", "6": "D6", "standard_industry": "D6", "standard+industry": "D6", "标准+行业": "D6",
    "标准+行业混搭类": "D6", "标准行业混搭": "D6", "混搭类": "D6", "维度六": "D6",
    "d7": "D7", "7": "D7", "comprehensive": "D7", "overall": "D7", "综合": "D7", "综合/整体类": "D7",
    "综合类": "D7", "整体类": "D7", "总表": "D7", "维度七": "D7",
}


def normalize_dimension(raw: Any) -> str:
    """Normalize a 7-dimension label (D1..D7, key, or Chinese name) to canonical D1..D7 or ''."""
    s = str(raw or "").strip()
    if not s:
        return ""
    low = s.lower().replace(" ", "")
    if low in _DIMENSION_ALIASES:
        return _DIMENSION_ALIASES[low]
    # Substring match for verbose strings like "维度六：标准+行业混搭类"
    for alias, code in sorted(_DIMENSION_ALIASES.items(), key=lambda kv: len(kv[0]), reverse=True):
        if len(alias) >= 2 and alias in low:
            return code
    return ""


def dimension_label(code: str) -> str:
    info = SEVEN_DIMENSIONS.get(code)
    return f"{info['code']} {info['zh']}" if info else ""

# Empirically calibrated defaults from real bilingual site benchmarks
DEFAULT_CANNIBAL_BLOCK = 0.62
DEFAULT_CANNIBAL_WARN = 0.35
DEFAULT_MMR_DUP_CUTOFF = 0.32

STOPWORDS_EN = {
    "a", "an", "the", "to", "for", "of", "in", "on", "at", "by", "from", "with",
    "and", "or", "but", "not", "is", "are", "be", "was", "were", "can", "do",
    "does", "how", "what", "why", "when", "where", "which", "who", "your", "our",
    "best", "top", "guide", "tips", "vs", "versus", "about", "into", "complete",
}

STOPWORDS_ZH = {
    "的", "了", "吗", "呢", "啊", "吧", "怎么", "如何", "什么", "哪家", "哪些",
    "可以", "一般", "需要", "有没有", "是否", "应该", "怎样", "到底", "真的",
    "这个", "那个", "一个", "以及", "或者", "还是", "时候", "什么样",
}


def configure_utf8_stdio() -> None:
    """Prevent Windows cp1252/gbk or POSIX LC_ALL=C crashes on CJK/UTF-8 output."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def utf8_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base_env is None else base_env)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def windows_no_window_kwargs() -> dict[str, int]:
    """Return subprocess kwargs that prevent a transient Windows console window."""
    if os.name != "nt":
        return {}
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


def run_utf8(
    cmd: Sequence[str],
    *,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        cwd=str(cwd) if cwd is not None else None,
        env=utf8_env(env),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=check,
        **windows_no_window_kwargs(),
    )


def read_text_auto(path: Path) -> str:
    """Read UTF-8-SIG, UTF-8, or GB18030 text/CSV files safely."""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_csv_bom(path: Path, fieldnames: Sequence[str], rows: Sequence[Mapping[str, Any]]) -> None:
    """Write Excel-friendly UTF-8-with-BOM CSV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            clean = {}
            for k in fieldnames:
                v = row.get(k, "")
                if isinstance(v, (list, dict)):
                    clean[k] = json.dumps(v, ensure_ascii=False)
                else:
                    clean[k] = "" if v is None else str(v)
            writer.writerow(clean)


def slugify_ascii(text: str, fallback: str = "geo-topic") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    s = re.sub(r"-{2,}", "-", s)[:80].strip("-")
    if len(s) < 2 or not VALID_SLUG_RE.fullmatch(s):
        fb = re.sub(r"[^a-z0-9]+", "-", (fallback or "geo-topic").lower()).strip("-")[:80].strip("-")
        return fb if len(fb) >= 2 and VALID_SLUG_RE.fullmatch(fb) else "geo-topic"
    return s


# ---------------------------------------------------------------------------
# Workspace Local Config (.geo-factory-local.json)
# ---------------------------------------------------------------------------
def load_local_config(workspace: Path | None) -> dict[str, Any]:
    if workspace is None:
        return {}
    cfg_path = workspace.expanduser().resolve() / ".geo-factory-local.json"
    if not cfg_path.is_file():
        return {}
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_local_config(workspace: Path, updates: Mapping[str, Any]) -> Path:
    ws = workspace.expanduser().resolve()
    cfg_path = ws / ".geo-factory-local.json"
    existing: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Refusing to overwrite malformed {cfg_path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ValueError(f"Refusing to overwrite {cfg_path}: expected a JSON object at top level.")
        existing = loaded
    for k, v in updates.items():
        if isinstance(v, dict) and isinstance(existing.get(k), dict):
            merged = dict(existing[k])
            merged.update(v)
            existing[k] = merged
        else:
            existing[k] = v
    write_json(cfg_path, existing)
    return cfg_path


# ---------------------------------------------------------------------------
# Site Context Discovery (Profile + Sitemap + Existing Articles + KB Files)
# ---------------------------------------------------------------------------
def _find_profile_path(site_id: str, workspace: Path) -> tuple[Path, str]:
    if not PROFILE_ID_RE.fullmatch(site_id):
        raise ValueError(f"Invalid site profile id '{site_id}'")
    ws = workspace.expanduser().resolve()
    candidates = [
        (ws / "profiles" / site_id / "profile.json", "workspace"),
        (FACTORY_DIR / "profiles" / site_id / "profile.json", "builtin"),
    ]
    for pf, scope in candidates:
        if pf.is_file():
            return pf, scope
    raise FileNotFoundError(
        f"Site profile '{site_id}' not found in {ws / 'profiles'} or {FACTORY_DIR / 'profiles'}."
    )


def load_site_context(workspace: Path, site_id: str) -> dict[str, Any]:
    """Load site profile, live sitemap URLs, existing article slugs/titles, and KB files."""
    ws = workspace.expanduser().resolve()
    pf, scope = _find_profile_path(site_id.strip().lower(), ws)
    profile = json.loads(pf.read_text(encoding="utf-8"))
    pdir = pf.parent
    ws_profile_dir = ws / "profiles" / site_id.strip().lower()
    topic_bank_dir = ws_profile_dir / "topic-bank"

    # Merge sitemap-links.json from profile dir and workspace overlay
    sitemap_urls: list[str] = []
    published_slugs: list[str] = []
    for cand in dict.fromkeys([pdir / "sitemap-links.json", ws_profile_dir / "sitemap-links.json"]):
        if cand.is_file():
            try:
                sc = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(sc, dict):
                    sitemap_urls.extend(str(u).strip() for u in (sc.get("urls") or []) if str(u).strip())
                    published_slugs.extend(str(s).strip() for s in (sc.get("published_slugs") or []) if str(s).strip())
            except (OSError, json.JSONDecodeError):
                pass
    all_urls = list(dict.fromkeys([*(profile.get("verified_links") or []), *sitemap_urls]))

    # Collect existing published/in-progress articles (both from workspace/articles and sitemap URLs)
    existing_map: dict[str, dict[str, str]] = {}
    articles_dir = ws / "articles"
    if articles_dir.is_dir():
        for st_path in sorted(articles_dir.glob("*/state.json")):
            try:
                st = json.loads(st_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            st_site = str(st.get("site") or st.get("profile_id") or st.get("site_id") or "").strip().lower()
            if st_site != site_id.strip().lower():
                continue
            slug = str(st.get("slug") or st_path.parent.name).strip().lower()
            if not slug:
                continue
            titles_obj = st.get("titles") if isinstance(st.get("titles"), dict) else {}
            zh_title = str(titles_obj.get("zh") or st.get("title") or "").strip()
            en_title = str(titles_obj.get("en") or st.get("en_title") or "").strip()
            existing_map[slug] = {
                "slug": slug,
                "title": zh_title,
                "en_title": en_title,
                "url": "",
                "source": "workspace_article",
            }

    templates = profile.get("article_url_template") or {}
    tpl_patterns: list[re.Pattern[str]] = []
    for tpl in templates.values():
        if isinstance(tpl, str) and "{slug}" in tpl:
            esc = re.escape(tpl).replace(r"\{slug\}", r"([a-z0-9][a-z0-9-]{1,120})")
            tpl_patterns.append(re.compile(f"^{esc}$", re.I))

    for u in all_urls:
        slug = ""
        for pat in tpl_patterns:
            m = pat.match(u)
            if m:
                slug = m.group(1).lower()
                break
        if not slug:
            m = ARTICLE_SLUG_RE.search(u)
            if m:
                slug = m.group(1).lower()
        if slug:
            if slug not in existing_map:
                existing_map[slug] = {"slug": slug, "title": "", "en_title": "", "url": u, "source": "sitemap"}
            elif not existing_map[slug]["url"]:
                existing_map[slug]["url"] = u

    for s in published_slugs:
        sl = s.lower()
        if sl and sl not in existing_map:
            existing_map[sl] = {"slug": sl, "title": "", "en_title": "", "url": "", "source": "sitemap_slug"}

    # Discover knowledge base files
    kb_files: list[dict[str, Any]] = []
    seen_kb: set[Path] = set()
    for kb_dir in dict.fromkeys([ws_profile_dir / "knowledge-base", pdir / "knowledge-base"]):
        if kb_dir.is_dir():
            for f in sorted(kb_dir.glob("*.md")):
                rf = f.resolve()
                if rf not in seen_kb:
                    seen_kb.add(rf)
                    kb_files.append(_summarize_kb_file(rf))
    raw_kb = str(profile.get("default_kb") or "").strip()
    if raw_kb:
        kb_p = Path(raw_kb)
        if not kb_p.is_absolute():
            kb_p = (pdir / kb_p).resolve()
        if kb_p.is_file() and kb_p.resolve() not in seen_kb:
            seen_kb.add(kb_p.resolve())
            kb_files.append(_summarize_kb_file(kb_p.resolve()))

    # Editorial guide
    editorial_guide = ""
    for eg in (ws_profile_dir / "editorial-guide.md", pdir / "editorial-guide.md"):
        if eg.is_file():
            editorial_guide = eg.read_text(encoding="utf-8", errors="replace")[:3000]
            break

    return {
        "site_id": site_id.strip().lower(),
        "scope": scope,
        "workspace": str(ws),
        "profile_dir": str(ws_profile_dir),
        "source_profile_dir": str(pdir),
        "topic_bank_dir": str(topic_bank_dir),
        "profile": profile,
        "verified_links": all_urls,
        "existing_articles": list(existing_map.values()),
        "kb_files": kb_files,
        "editorial_guide": editorial_guide,
    }


def _summarize_kb_file(path: Path) -> dict[str, Any]:
    txt = read_text_auto(path)
    headings = [line.strip() for line in txt.splitlines() if re.match(r"^#{1,3}\s+", line)]
    return {
        "name": path.name,
        "path": str(path),
        "chars": len(txt),
        "headings": headings[:40],
        "snippet": txt[:1200],
    }


# ---------------------------------------------------------------------------
# Dual-Channel EN/ZH TF-IDF Similarity, Cannibalization, and MMR Diversity
# ---------------------------------------------------------------------------
def _tokenize_en(text: str, extra_stopwords: set[str] | None = None) -> Counter:
    stops = STOPWORDS_EN | (extra_stopwords or set())
    low = re.sub(r"[^a-z0-9]+", " ", (text or "").lower())
    out: list[str] = []
    for w in low.split():
        if len(w) < 2 or w in stops:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        if len(w) > 5 and w.endswith("ing"):
            w = w[:-3]
        if w not in stops:
            out.append(w)
    return Counter(out)


def _tokenize_zh(text: str, extra_stopwords: set[str] | None = None) -> Counter:
    stops = STOPWORDS_ZH | (extra_stopwords or set())
    out: list[str] = []
    for seg in re.findall(r"[\u4e00-\u9fff]+", text or ""):
        if len(seg) < 2:
            continue
        for i in range(len(seg) - 1):
            bg = seg[i : i + 2]
            if bg not in stops:
                out.append(bg)
    return Counter(out)


def _build_tfidf_vectors(counters: Sequence[Counter]) -> list[dict[str, float]]:
    n_docs = max(len(counters), 1)
    df: Counter = Counter()
    for c in counters:
        for tok in c:
            df[tok] += 1
    vecs: list[dict[str, float]] = []
    for c in counters:
        v: dict[str, float] = {}
        norm_sq = 0.0
        for tok, cnt in c.items():
            idf = math.log((1.0 + n_docs) / (1.0 + df[tok])) + 1.0
            w = (1.0 + math.log(cnt)) * idf
            v[tok] = w
            norm_sq += w * w
        norm = math.sqrt(norm_sq) or 1.0
        vecs.append({k: val / norm for k, val in v.items()})
    return vecs


def cosine_sim(a: Mapping[str, float], b: Mapping[str, float]) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    return sum(val * b.get(k, 0.0) for k, val in a.items())


def _combined_channel_sim(
    ev_a: Mapping[str, float],
    zv_a: Mapping[str, float],
    ev_b: Mapping[str, float],
    zv_b: Mapping[str, float],
) -> tuple[float, float, float]:
    """Combine EN and ZH TF-IDF similarities safely.

    Prevents a single shared acronym (e.g. 'oem' or 'odm') inside two unrelated
    Chinese sentences from producing a spurious en_sim=1.0 match.
    """
    sz = cosine_sim(zv_a, zv_b)
    se = cosine_sim(ev_a, ev_b)
    both_have_zh = bool(zv_a) and bool(zv_b)
    en_reliable = (len(ev_a) >= 2 and len(ev_b) >= 2) or (not both_have_zh)
    effective_en = se if en_reliable else 0.0
    return max(effective_en, sz), effective_en, sz


def check_cannibalization(
    candidates: Sequence[Mapping[str, Any]],
    existing_articles: Sequence[Mapping[str, Any]],
    *,
    block_threshold: float = DEFAULT_CANNIBAL_BLOCK,
    warn_threshold: float = DEFAULT_CANNIBAL_WARN,
    domain_stopwords_en: set[str] | None = None,
    domain_stopwords_zh: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Compare candidate topics against existing site articles on separate EN and ZH channels.

    Separating EN slug/title similarity from ZH title/question similarity avoids diluting
    English slug matches with Chinese character n-grams.
    """
    if not candidates:
        return []
    if not existing_articles:
        return [
            {"status": "new", "max_sim": 0.0, "en_sim": 0.0, "zh_sim": 0.0, "matched_slug": "", "matched_url": ""}
            for _ in candidates
        ]

    ex_en_texts = [
        f"{str(d.get('slug') or '').replace('-', ' ')} {d.get('en_title') or ''} {d.get('title') or ''}"
        for d in existing_articles
    ]
    ex_zh_texts = [
        f"{d.get('title') or ''} {d.get('en_title') or ''}"
        for d in existing_articles
    ]
    cand_en_texts = [
        f"{str(c.get('slug') or '').replace('-', ' ')} {c.get('en_title') or ''} {c.get('title') or ''} {c.get('question') or ''} {c.get('seed_keyword') or ''}"
        for c in candidates
    ]
    cand_zh_texts = [
        f"{c.get('title') or ''} {c.get('question') or ''} {c.get('seed_keyword') or ''}"
        for c in candidates
    ]

    # Auto-detect ultra-frequent site-generic tokens (>=45% of existing corpus) so brand/category words don't cause false positives
    auto_en_stop = set(domain_stopwords_en or set())
    auto_zh_stop = set(domain_stopwords_zh or set())
    if len(existing_articles) >= 5:
        df_en: Counter = Counter()
        df_zh: Counter = Counter()
        for t in ex_en_texts:
            for k in _tokenize_en(t):
                df_en[k] += 1
        for t in ex_zh_texts:
            for k in _tokenize_zh(t):
                df_zh[k] += 1
        cutoff = max(3, int(len(existing_articles) * 0.45))
        auto_en_stop.update(k for k, v in df_en.items() if v >= cutoff)
        auto_zh_stop.update(k for k, v in df_zh.items() if v >= cutoff)

    en_vecs = _build_tfidf_vectors([_tokenize_en(t, auto_en_stop) for t in (ex_en_texts + cand_en_texts)])
    zh_vecs = _build_tfidf_vectors([_tokenize_zh(t, auto_zh_stop) for t in (ex_zh_texts + cand_zh_texts)])

    n_ex = len(existing_articles)
    results: list[dict[str, Any]] = []
    for idx in range(len(candidates)):
        pe = en_vecs[n_ex + idx]
        pz = zh_vecs[n_ex + idx]
        best = (0.0, 0.0, 0.0, "", "")
        cand_slug = str(candidates[idx].get("slug") or "").strip().lower()
        for j, ex in enumerate(existing_articles):
            ex_slug = str(ex.get("slug") or "").strip().lower()
            if cand_slug and ex_slug and cand_slug == ex_slug:
                best = (1.0, 1.0, 1.0, ex_slug, str(ex.get("url") or ""))
                break
            sm, se, sz = _combined_channel_sim(pe, pz, en_vecs[j], zh_vecs[j])
            if sm > best[0]:
                best = (sm, se, sz, ex_slug, str(ex.get("url") or ""))
        status = "new"
        if best[0] >= block_threshold:
            status = "covered"
        elif best[0] >= warn_threshold:
            status = "adjacent"
        results.append({
            "status": status,
            "max_sim": round(best[0], 4),
            "en_sim": round(best[1], 4),
            "zh_sim": round(best[2], 4),
            "matched_slug": best[3],
            "matched_url": best[4],
        })
    return results


def mmr_deduplicate(
    ranked_items: Sequence[dict[str, Any]],
    *,
    top_k: int,
    dup_cutoff: float = DEFAULT_MMR_DUP_CUTOFF,
    max_per_cluster: int = 0,
    max_per_dimension: int = 0,
    text_fields: Sequence[str] = ("title", "en_title", "question", "slug"),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select top_k diverse non-vetoed items while filtering semantic near-duplicates and cluster/dimension crowding."""
    eligible = [dict(x) for x in ranked_items if not x.get("veto")]
    if not eligible:
        return [], []
    texts_en = [" ".join(str(x.get(f) or "") for f in text_fields) for x in eligible]
    texts_zh = texts_en
    en_vecs = _build_tfidf_vectors([_tokenize_en(t) for t in texts_en])
    zh_vecs = _build_tfidf_vectors([_tokenize_zh(t) for t in texts_zh])

    selected: list[dict[str, Any]] = []
    sel_vecs: list[tuple[dict[str, float], dict[str, float]]] = []
    deduped: list[dict[str, Any]] = []
    cluster_counts: Counter = Counter()
    dim_counts: Counter = Counter()

    for item, ev, zv in zip(eligible, en_vecs, zh_vecs):
        cluster = str(item.get("intent_cluster") or item.get("pillar") or "").strip()
        if max_per_cluster > 0 and cluster and cluster_counts[cluster] >= max_per_cluster:
            deduped.append({**item, "dedup_reason": f"cluster_cap:{cluster}"})
            continue
        dim = normalize_dimension(item.get("dimension"))
        if max_per_dimension > 0 and dim and dim_counts[dim] >= max_per_dimension:
            deduped.append({**item, "dedup_reason": f"dimension_cap:{dim}"})
            continue
        max_sim = 0.0
        matched_id = ""
        for prev, (pev, pzv) in zip(selected, sel_vecs):
            s, _, _ = _combined_channel_sim(ev, zv, pev, pzv)
            if s > max_sim:
                max_sim = s
                matched_id = str(prev.get("id") or "")
        if max_sim >= dup_cutoff:
            deduped.append({**item, "dedup_reason": f"near_duplicate:{matched_id}({max_sim:.2f})"})
            continue
        selected.append(item)
        sel_vecs.append((ev, zv))
        if cluster:
            cluster_counts[cluster] += 1
        if dim:
            dim_counts[dim] += 1
        if len(selected) >= top_k:
            break
    return selected, deduped


def check_kb_grounding(
    candidate: Mapping[str, Any],
    kb_files: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Verify whether candidate references real KB files or has textual overlap with site KB."""
    if not kb_files:
        return {"grounded": False, "matched_files": [], "note": "No knowledge-base files configured for this site."}

    kb_names = {str(f["name"]): str(f["path"]) for f in kb_files}
    kb_paths = {str(Path(f["path"]).resolve()): str(f["name"]) for f in kb_files}
    explicit = candidate.get("kb_files") or candidate.get("kb") or []
    if isinstance(explicit, str):
        explicit = [explicit] if explicit.strip() else []

    matched: list[str] = []
    for ref in explicit:
        r = str(ref).strip()
        if not r:
            continue
        if r in kb_names:
            matched.append(r)
        elif Path(r).name in kb_names:
            matched.append(Path(r).name)
        else:
            try:
                rp = str(Path(r).expanduser().resolve())
                if rp in kb_paths:
                    matched.append(kb_paths[rp])
            except OSError:
                pass
    if matched:
        return {"grounded": True, "matched_files": list(dict.fromkeys(matched)), "note": "explicit_kb_binding"}

    # Fallback: match candidate text + anchor against KB headings/snippets
    q_text = " ".join(
        str(candidate.get(k) or "")
        for k in (
            "question", "main_question", "source_question", "title", "en_title",
            "kb_evidence_anchor", "kb_evidence", "seed_keyword",
        )
    )
    q_zh = _tokenize_zh(q_text)
    q_en = _tokenize_en(q_text)
    scored: list[tuple[int, str]] = []
    for f in kb_files:
        kb_blob = " ".join(f.get("headings") or []) + " " + str(f.get("snippet") or "")
        overlap = len(set(q_zh) & set(_tokenize_zh(kb_blob))) + len(set(q_en) & set(_tokenize_en(kb_blob)))
        if overlap >= 2:
            scored.append((overlap, str(f["name"])))
    scored.sort(reverse=True)
    if scored:
        return {
            "grounded": True,
            "matched_files": [name for _, name in scored[:2]],
            "note": f"auto_matched_kb(overlap={scored[0][0]})",
        }
    return {"grounded": False, "matched_files": [], "note": "no_kb_overlap"}


# ---------------------------------------------------------------------------
# Generic OpenAI-Compatible Gateway Client (Chat Completions + Responses API)
# ---------------------------------------------------------------------------
def _is_local_or_private_host(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").strip().lower()
    if not host:
        return False
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            for info in infos:
                ip = ipaddress.ip_address(info[4][0])
                if ip.is_private or ip.is_loopback or ip.is_link_local:
                    return True
        except OSError:
            pass
    return False


def resolve_provider_credentials(provider_cfg: Mapping[str, Any]) -> tuple[str, str, str, str]:
    """Resolve (base_url, api_key, model, api_type) without hardcoding secrets in repo files."""
    base_url = str(provider_cfg.get("base_url") or "").strip().rstrip("/")
    model = str(provider_cfg.get("model") or "").strip()
    api_type = str(provider_cfg.get("api") or "openai-completions").strip()
    api_key = ""

    # 1. Environment variable (most portable)
    env_name = str(provider_cfg.get("api_key_env") or "").strip()
    if env_name:
        api_key = os.environ.get(env_name, "").strip()

    # 2. Optional external local config file reference (e.g. ~/.pi/agent/models.json)
    ext_file = str(provider_cfg.get("credentials_file") or "").strip()
    ext_provider = str(provider_cfg.get("credentials_provider") or "").strip()
    if ext_file and ext_provider:
        p = Path(ext_file).expanduser()
        if p.is_file():
            try:
                ext_data = json.loads(p.read_text(encoding="utf-8"))
                prov = (ext_data.get("providers") or {}).get(ext_provider) or {}
                if not base_url:
                    base_url = str(prov.get("baseUrl") or prov.get("base_url") or "").strip().rstrip("/")
                if not api_key:
                    api_key = str(prov.get("apiKey") or prov.get("api_key") or "").strip()
            except (OSError, json.JSONDecodeError):
                pass

    # 3. Direct api_key inside gitignored .geo-factory-local.json
    if not api_key:
        api_key = str(provider_cfg.get("api_key") or "").strip()

    if not base_url:
        raise ValueError("Judge provider is missing 'base_url'.")
    if not model:
        raise ValueError("Judge provider is missing 'model'.")
    return base_url, api_key, model, api_type


def extract_all_json_payloads(text: str) -> list[Any]:
    """Extract one or more JSON arrays/objects from model output (supports concatenated or multi-fence replies)."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Empty model output; no JSON found.")

    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", raw)
    chunks = [c.strip() for c in fenced if c.strip()] if fenced else [raw]

    decoder = json.JSONDecoder()
    payloads: list[Any] = []
    for chunk in chunks:
        pos = 0
        n = len(chunk)
        while pos < n:
            m = re.search(r"[\[{]", chunk[pos:])
            if not m:
                break
            start = pos + m.start()
            try:
                obj, end = decoder.raw_decode(chunk, start)
                payloads.append(obj)
                pos = end
            except json.JSONDecodeError:
                pos = start + 1
    if not payloads:
        raise ValueError(f"No JSON found in model output: {raw[:200]}")
    return payloads


def extract_json_payload(text: str) -> Any:
    """Extract first JSON array or object robustly from model output."""
    return extract_all_json_payloads(text)[0]


class _SafeGatewayRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block cross-origin redirects and HTTPS->HTTP downgrades so Bearer tokens cannot leak."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        src = urllib.parse.urlparse(req.full_url)
        dst = urllib.parse.urlparse(urllib.parse.urljoin(req.full_url, newurl))
        src_port = src.port or (443 if src.scheme == "https" else 80)
        dst_port = dst.port or (443 if dst.scheme == "https" else 80)
        if src.scheme == "https" and dst.scheme != "https":
            raise urllib.error.HTTPError(
                req.full_url, code, f"Refused HTTPS-to-{dst.scheme.upper()} redirect to {newurl}", headers, fp
            )
        if (src.hostname or "").lower() != (dst.hostname or "").lower() or src_port != dst_port:
            raise urllib.error.HTTPError(
                req.full_url, code, f"Refused cross-origin redirect from {src.netloc} to {dst.netloc}", headers, fp
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class GatewayResponseError(RuntimeError):
    """A successful HTTP response that cannot satisfy the text-score contract."""


def call_openai_compat(
    provider_cfg: Mapping[str, Any],
    system_prompt: str,
    user_prompt: str,
    *,
    timeout: int = 60,
    retries: int = 2,
) -> tuple[str, float]:
    """Call an OpenAI-compatible gateway (/chat/completions or /responses) with retry & proxy bypass."""
    base_url, api_key, model, api_type = resolve_provider_credentials(provider_cfg)
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    bypass_proxy = bool(provider_cfg.get("bypass_proxy", _is_local_or_private_host(base_url)))
    handlers: list[Any] = [_SafeGatewayRedirectHandler()]
    if bypass_proxy:
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)

    if api_type == "openai-responses":
        url = f"{base_url}/responses"
        payload: dict[str, Any] = {
            "model": model,
            "instructions": system_prompt,
            "input": user_prompt,
        }
        effort = str(provider_cfg.get("reasoning_effort") or "low").strip()
        if effort and effort != "none":
            payload["reasoning"] = {"effort": effort}
    else:
        url = f"{base_url}/chat/completions"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": float(provider_cfg.get("temperature", 0.1)),
            "max_tokens": int(provider_cfg.get("max_tokens", 3000)),
        }

    body_bytes = json.dumps(payload).encode("utf-8")
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        t0 = time.time()
        try:
            req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            dt = time.time() - t0
            data = json.loads(raw)
            if api_type == "openai-responses":
                text = str(data.get("output_text") or "")
                if not text:
                    parts: list[str] = []
                    for item in data.get("output") or []:
                        for c in item.get("content") or []:
                            if c.get("type") in ("output_text", "text"):
                                parts.append(str(c.get("text") or ""))
                    text = "".join(parts)
            else:
                choice = (data.get("choices") or [{}])[0] or {}
                message = choice.get("message") or {}
                text = str(message.get("content") or "")
                tool_calls = message.get("tool_calls") or []
                if choice.get("finish_reason") == "tool_calls" and tool_calls and not text.strip():
                    raise GatewayResponseError(
                        f"Gateway returned finish_reason=tool_calls with empty message.content for {model}. "
                        "This scorer requires plain JSON text. Disable tool calling/tools in the gateway, "
                        "or rerun with --mode prompt-only and then --mode ingest."
                    )
            return text, dt
        except GatewayResponseError:
            raise
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            last_exc = RuntimeError(f"HTTP {exc.code} from {model}: {err_body}")
            if exc.code in (400, 401, 403, 404):
                break
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
        if attempt < retries:
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Gateway call failed for {model}: {last_exc}")
