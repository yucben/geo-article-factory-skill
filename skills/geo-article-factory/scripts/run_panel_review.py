#!/usr/bin/env python3
"""Profile-aware multi-vendor blind GEO review helper & convergence evaluator.

Modes:
  - prompt-only : Build blind-prompt.md (author & prior scores hidden; injects site redlines & locked terminology).
  - ingest      : Parse one or more saved reviewer output files (fenced JSON) and evaluate 85 / round-3 80 rules.
  - herdr-orch  : Dispatch cross-vendor reviewers via herdr-orch's run_cross_vendor_review.py if installed.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

if os.name == "nt":
    import msvcrt
else:
    import fcntl

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
RUBRIC_PATH = SKILL_DIR / "references" / "geo-rubric.md"
sys.path.insert(0, str(SCRIPTS_DIR))
from audit_helpers import (  # noqa: E402
    article_link_base,
    audit_links,
    compute_review_fingerprints,
    extract_svg_texts,
    markdown_article_links,
    normalize_url_key,
    publish_url_key,
    resolve_referenced_assets,
    review_title,
    reviewed_context,
    scoring_policy_matches,
    scoring_policy_sha256,
    review_round_sets,
)
from pre_review_lint import _load_cluster_config, lint_article  # noqa: E402
from profile_loader import load_profile  # noqa: E402
from runtime_env import configure_utf8_stdio, run_utf8  # noqa: E402

configure_utf8_stdio()

DEFAULT_PANEL_BY_AUTHOR_VENDOR = {
    "google": ["gpt-6.2-sol", "claude-opus-5-5-medium"],
    "openai": ["claude-opus-5-5-medium", "gemini-4-neon-high"],
    "anthropic": ["gpt-6.2-sol", "gemini-4-neon-high"],
}


_HISTORY_LOCKS_GUARD = threading.Lock()
_HISTORY_LOCKS: dict[str, threading.Lock] = {}


@contextmanager
def _score_history_lock(reviews_dir: Path):
    reviews_dir.mkdir(parents=True, exist_ok=True)
    key = str(reviews_dir.resolve())
    with _HISTORY_LOCKS_GUARD:
        tlock = _HISTORY_LOCKS.setdefault(key, threading.Lock())
    lock_file = reviews_dir / ".score-history.lock"
    with tlock:
        fh = lock_file.open("a+b")
        try:
            if os.name == "nt":
                fh.seek(0)
                if fh.tell() == 0:
                    fh.write(b"0")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            else:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                if os.name == "nt":
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            finally:
                fh.close()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _is_finite_num(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_json_sha256(obj: object) -> str:
    blob = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _report_parsed_sha256(parsed: dict | None, *, legacy: bool = False) -> str | None:
    if not isinstance(parsed, dict):
        return None
    # Only old persisted summaries lost precision. Current reviewers must remain distinct.
    number = (lambda value: round(float(value), 2)) if legacy else float
    data = dict(parsed)
    if _is_finite_num(data.get("total_score")):
        data["total_score"] = number(data["total_score"])
    scores = data.get("scores")
    if isinstance(scores, dict) and _is_finite_num(scores.get("factual_fidelity")):
        data["scores"] = {**scores, "factual_fidelity": number(scores["factual_fidelity"])}
    return _canonical_json_sha256(data)


def _review_inputs(fp: dict) -> dict:
    return {key: fp.get(key) for key in ("draft_sha256", "svg_hashes", "review_manifest_sha256")}


def _same_review_prompt(path: Path, recorded_sha: str, current: str) -> bool:
    """Authenticate the saved prompt before allowing a date-only reschedule."""
    try:
        saved = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    if _sha256_text(saved) != recorded_sha:
        return False
    # Ignore only the assignment's schedule. Dates in the facts, purpose or draft stay locked.
    date = re.compile(r"\n- Publish Date: \d{4}-\d{2}-\d{2}(?=\n- Core GEO Purpose )")
    return date.sub("", saved, count=1) == date.sub("", current, count=1)


def _round_history(article_dir: Path, lang: str) -> list[dict]:
    path = article_dir / "reviews" / "score-history.json"
    rows = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    return [row for row in rows if isinstance(row, dict) and row.get("lang", "zh") == lang
            and type(row.get("round")) is int and row["round"] > 0]


def _recorded_reports(article_dir: Path, row: dict) -> set[str]:
    if "report_digests" in row:
        return set(row["report_digests"])
    # Legacy rows lack a prompt binding. Retire any identifiable report in their saved summary.
    folder = f"{row.get('lang', 'zh')}-round-{row['round']}"
    root = article_dir / "reviews" / folder
    paths = [root / "summary.json", *sorted((root / "attempts").glob("attempt-*/summary.json"))]
    retired = set()
    for path in paths:
        if not path.is_file():
            continue
        summary = json.loads(path.read_text(encoding="utf-8"))
        if "input_fingerprints" in summary:
            continue  # A newer attempt has its own report_digests row.
        for result in summary.get("results", []):
            digest = _report_parsed_sha256(result.get("parsed"), legacy=True)
            if digest:
                retired.add("legacy:" + digest)
    return retired


def _archive_round_attempt(round_dir: Path) -> Path | None:
    """Copy existing round-level evidence before a same-round retry overwrites it."""
    if not round_dir.is_dir():
        return None
    files = [p for p in round_dir.iterdir() if p.is_file()]
    if not any(p.name == "summary.json" for p in files):
        return None
    attempts_dir = round_dir / "attempts"
    attempts_dir.mkdir(parents=True, exist_ok=True)
    n = 1
    while (attempts_dir / f"attempt-{n:04d}").exists():
        n += 1
    dest = attempts_dir / f"attempt-{n:04d}"
    dest.mkdir(parents=True)
    for src in files:
        shutil.copy2(src, dest / src.name)
    return dest


def find_reusable_reports(
    article_dir: Path, reviewers: list[str], *, lang: str, round_num: int,
    author_model: str, prompt_text: str, state: dict, fingerprints: dict,
) -> dict[str, dict]:
    """Only resume the immediately preceding unfinished automated panel for this language."""
    history = _round_history(article_dir, lang)
    if not history or history[-1].get("decision") != "needs_second_vendor":
        return {}
    last = history[-1]
    n = last["round"]
    if round_num not in (n, n + 1):
        return {}
    reviews = article_dir / "reviews"
    summary_path = reviews / f"{lang}-round-{n}" / "summary.json"
    try:
        text = summary_path.read_text(encoding="utf-8")
        if _sha256_text(text) != last.get("summary_sha256"):
            return {}
        summary = json.loads(text)
        expected = {
            "lang": lang, "round": n, "author_model": author_model, "source": "herdr-orch",
            "decision": "needs_second_vendor", "valid_reviewer_count": 1, "p0_count": 0,
            "input_fingerprints": _review_inputs(fingerprints),
        }
        if any(summary.get(k) != v for k, v in expected.items()):
            return {}
        if not scoring_policy_matches(state, summary.get("scoring_policy_sha256")):
            return {}
        if not _same_review_prompt(summary_path.parent / "blind-prompt.md", summary.get("prompt_sha256"), prompt_text):
            return {}
        for result in summary["results"]:
            model = result["reviewer_model"]
            if not result.get("valid") or result.get("returncode") != 0 or model not in reviewers:
                continue
            origin = result.get("reused_from_round", n)
            path = Path(result["report_path"]).resolve()
            if path.parent != reviews / f"{lang}-round-{origin}":
                return {}
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != result["raw_sha256"]:
                return {}
            parsed = extract_json_block(raw.decode("utf-8", errors="replace"))
            if not parsed or _report_parsed_sha256(parsed) != result["parsed_sha256"]:
                return {}
            return {model: {**result, "parsed": parsed, "reused": True, "reused_from_round": origin}}
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return {}


def detect_vendor(model: str) -> str:
    low = model.lower()
    if "gemini" in low or "google" in low:
        return "google"
    if "gpt" in low or "codex" in low or "openai" in low or re.search(r"(?:^|[-_/])o[34](?:$|[-_/])", low):
        return "openai"
    if "claude" in low or "opus" in low or "sonnet" in low or "anthropic" in low:
        return "anthropic"
    if "deepseek" in low:
        return "deepseek"
    if "doubao" in low or "seed" in low:
        return "bytedance"
    if "qwen" in low:
        return "alibaba"
    if "kimi" in low or "moonshot" in low:
        return "moonshot"
    return "unknown"


def extract_json_block(text: str) -> dict | None:
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, flags=re.S)
    for candidate in reversed(blocks):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict) and ("total_score" in obj or "p0_blockers" in obj):
                return obj
        except json.JSONDecodeError:
            continue
    matches = list(re.finditer(r"\{[^{}]*\"(?:total_score|p0_blockers)\"[\s\S]*?\}", text))
    for m in reversed(matches):
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict) and ("total_score" in obj or "p0_blockers" in obj):
                return obj
        except json.JSONDecodeError:
            continue
    return None


def _try_load_profile(article_dir: Path, state: dict) -> dict | None:
    try:
        pid = state.get("profile_id") or state.get("site") or ""
        pp = Path(state["profile_path"]) if state.get("profile_path") and Path(state["profile_path"]).is_file() else None
        return load_profile(pid, workspace=article_dir.parent.parent, profile_path=pp)
    except Exception:
        return None


_QUOTA_ERROR_RE = re.compile(
    r"you['’]ve hit your usage limit|usage limit reached|exceeded your current quota|"
    r"insufficient_quota|quota exceeded|resource_exhausted|"
    r"rate[_ -]?limit(?:_error|ed)?|too many requests|overloaded|"
    r"(?:http|status|code|error)[\s:=]*(?:429|529)\b",
    re.I,
)


def is_quota_or_rate_limit_error(returncode: int, stdout: str = "", stderr: str = "") -> bool:
    """Detect vendor quota / rate-limit failures so batch runs trip a circuit breaker."""
    if returncode == 0:
        return False
    combined = f"{stdout}\n{stderr}"
    return bool(_QUOTA_ERROR_RE.search(combined))


def _quota_breaker_path(article_dir: Path) -> Path:
    return article_dir.parent / ".panel-quota-breaker.json"


def check_quota_breaker(breaker_path: Path, vendor: str, now_ts: float | None = None) -> dict | None:
    """Return active cooldown record for vendor if still within cooldown window, else None."""
    if not vendor or vendor == "unknown" or not breaker_path.is_file():
        return None
    now = time.time() if now_ts is None else now_ts
    try:
        data = json.loads(breaker_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    entry = data.get(vendor)
    if isinstance(entry, dict) and float(entry.get("until_epoch") or 0) > now:
        return entry
    return None


def trip_quota_breaker(
    breaker_path: Path,
    vendor: str,
    model: str,
    reason: str,
    cooldown_sec: int = 900,
    now_ts: float | None = None,
) -> None:
    """Record a short-lived vendor quota cooldown so concurrent/subsequent calls stop hammering it."""
    if not vendor or vendor == "unknown" or cooldown_sec <= 0:
        return
    now = time.time() if now_ts is None else now_ts
    with _score_history_lock(breaker_path.parent):
        data: dict = {}
        if breaker_path.is_file():
            try:
                loaded = json.loads(breaker_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, json.JSONDecodeError):
                data = {}
        # Prune expired entries while updating
        data = {
            k: v for k, v in data.items()
            if isinstance(v, dict) and float(v.get("until_epoch") or 0) > now
        }
        data[vendor] = {
            "vendor": vendor,
            "model": model,
            "tripped_at": datetime.now().isoformat(timespec="seconds"),
            "until_epoch": round(now + cooldown_sec, 3),
            "reason": reason[:240],
        }
        _atomic_write_text(breaker_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def build_blind_prompt(article_dir: Path, state: dict, lang: str, draft_path: Path, *,
                       draft: str, fact_sheet: str, title: str) -> str:
    rubric = RUBRIC_PATH.read_text(encoding="utf-8")
    profile = _try_load_profile(article_dir, state)

    profile_rules = ""
    if profile:
        redlines = profile.get("compliance_redlines") or []
        terms = profile.get("terminology_locks") or []
        vlinks = profile.get("verified_links") or []
        if redlines or terms or vlinks:
            parts = ["\n## Site Profile Rules & Verified Internal Links"]
            if redlines:
                parts.append("### Compliance Redlines")
                parts.extend(f"- {r}" for r in redlines)
            if terms:
                parts.append("### Locked Terminology")
                parts.extend(f"- {t}" for t in terms)
            if vlinks or profile.get("allow_any_links"):
                # Keep blind prompts lean & consistent with pre_review_lint.py:
                # normalize via normalize_url_key / audit_links, honor allow_any_links & forbidden sibling URLs.
                cp_raw = str(state.get("cluster_links_path") or "").strip()
                extra_allowed: set[str] = set()
                forbidden_links: set[str] = set()
                if cp_raw and Path(cp_raw).expanduser().is_file():
                    try:
                        extra_allowed, _, forbidden_links = _load_cluster_config(
                            cp_raw, str(state.get("slug") or ""), lang
                        )
                    except (OSError, ValueError, json.JSONDecodeError):
                        pass
                base = article_link_base(profile, state.get("slug", ""), lang,
                                         (state.get("expected_urls") or {}).get(lang))
                draft_urls = list(dict.fromkeys(markdown_article_links(draft, base)))
                forbidden_keys = {publish_url_key(u) for u in forbidden_links if publish_url_key(u)}
                allow_keys = {
                    normalize_url_key(u) for u in (*vlinks, *extra_allowed) if normalize_url_key(u)
                }
                parts.append(
                    "### Verified Internal Links (Draft Link Audit Summary — full allowlist enforced by pre_review_lint.py)"
                )
                parts.append(
                    f"- Allowlist loaded: {len(vlinks)} verified site URLs (full list omitted to save review context)."
                )
                if draft_urls:
                    link_errors, _, _ = audit_links(draft_urls, profile, extra_allowed_links=extra_allowed)
                    err_blob = "\n".join(link_errors)
                    for u in draft_urls:
                        ukey = normalize_url_key(u)
                        if ukey and publish_url_key(u) in forbidden_keys:
                            tag = "FORBIDDEN_FUTURE_SIBLING"
                        elif (ukey and ukey in allow_keys) or (profile.get("allow_any_links") and u not in err_blob):
                            tag = "VERIFIED"
                        else:
                            tag = "UNVERIFIED"
                        parts.append(f"- [{tag}] `{u}`")
                else:
                    parts.append("- Draft currently cites 0 URLs (body arguments should cite 3–6 relevant verified links naturally).")
            profile_rules = "\n".join(parts) + "\n"

    visual_audit = ""
    slots = resolve_referenced_assets(article_dir, lang, draft)
    if slots:
        vparts = ["\n## Referenced Visual Captions & SVG Diagram Text (Audit Against Fact Sheet Too)"]
        for slot in slots:
            vparts.append(f"- Slot `{slot['id']}` (`{slot['rel_path']}`): alt=\"{slot['alt']}\" | caption=\"{slot['caption']}\"")
            if slot["is_svg"] and slot["full_path"].is_file():
                svg_lines = extract_svg_texts(slot["full_path"])
                if svg_lines:
                    vparts.append(f"  - SVG text ({slot['rel_path']}): " + " | ".join(svg_lines))
        visual_audit = "\n".join(vparts) + "\n"

    return f"""You are an independent, blind GEO & editorial judge.
Do NOT edit any files. Return your critique and finish with the exact fenced ```json block specified in the rubric.

## Target Assignment
- Site Profile: {state.get('profile_name') or state.get('site')} (`{state.get('profile_id') or state.get('site')}`)
- Language: {lang}
- Article Title: {title}
- Publish Date: {state.get('publish_date', '')}
- Core GEO Purpose (AI Citation Positioning + Conversion Intent):
{state.get('purpose', '')}
{profile_rules}
## Anti-Conservatism Rule (Important)
Do NOT deduct points because the draft states verified facts directly without blanket disclaimers.
Only flag genuine factual mismatches against the Fact Sheet below or real regulatory/policy overreach.

## Rubric
{rubric}

## Locked Fact Sheet (Source of Truth)
{fact_sheet}
{visual_audit}
## Draft Under Review ({draft_path.name})
{draft}
"""


def evaluate_results(
    results: list[dict],
    state: dict,
    lang: str,
    round_num: int,
    author_model: str,
    review_mode: str = "multi_vendor",
    fingerprints: dict | None = None,
    prior_rounds: set[int] | None = None,
    allow_degraded_pass: bool = False,
    prior_attempt_rounds: set[int] | None = None,
    prompt_sha256: str | None = None,
    used_reports: set[str] | None = None,
) -> dict:
    valid_scores: list[float] = []
    factual_scores: list[float] = []
    all_p0: list[dict] = []
    all_p1: list[dict] = []
    schema_errors: list[str] = []
    seen_hashes = set(used_reports or ())
    seen_models: set[str] = set()
    valid_reviewers: list[dict] = []

    for r in results:
        p = r.get("parsed")
        rev_name = str(r.get("reviewer_model") or "unknown")
        if not isinstance(p, dict):
            continue
        # Preserve any reported P0 blockers even if score fields are malformed (fail-closed)
        p0_raw = p.get("p0_blockers")
        if isinstance(p0_raw, list):
            for item in p0_raw:
                if not isinstance(item, str) or not item.strip():
                    schema_errors.append(f"{rev_name}: P0 entries must be nonempty strings")
                    all_p0.append({"reviewer": rev_name, "item": "Malformed P0 entry"})
                elif item.strip():
                    all_p0.append({"reviewer": rev_name, "item": item.strip()})
        else:
            schema_errors.append(f"{rev_name}: p0_blockers must be a list")
            all_p0.append({"reviewer": rev_name, "item": "Malformed non-list p0_blockers field"})

        if (r.get("returncode", 0) != 0 or not isinstance(p0_raw, list)
                or any(not isinstance(entry, str) or not entry.strip() for entry in p0_raw)):
            continue
        raw_total = p.get("total_score")
        if not _is_finite_num(raw_total) or not (0.0 <= float(raw_total) <= 100.0):
            schema_errors.append(f"{rev_name}: total_score must be a finite number in 0..100")
            continue
        sub = p.get("scores")
        if not isinstance(sub, dict) or not _is_finite_num(sub.get("factual_fidelity")):
            schema_errors.append(f"{rev_name}: scores.factual_fidelity is required and must be a finite number")
            continue
        fact_val = float(sub["factual_fidelity"])
        if not (0.0 <= fact_val <= 30.0):
            schema_errors.append(f"{rev_name}: scores.factual_fidelity must be in 0..30")
            continue
        p1_raw = p.get("p1_improvements", [])
        if not isinstance(p0_raw, list) or not isinstance(p1_raw, list):
            schema_errors.append(f"{rev_name}: p0_blockers and p1_improvements must be lists")
            continue

        # Normalize numeric total_score in parsed payload to prevent raw string/HTML injection downstream
        p["total_score"] = float(raw_total)
        sub["factual_fidelity"] = fact_val

        chash = str(r.get("parsed_sha256") or r.get("content_sha256") or "")
        legacy_match = used_reports and ("legacy:" + _report_parsed_sha256(p, legacy=True)) in used_reports
        if legacy_match or (chash and chash in seen_hashes):
            schema_errors.append(f"{rev_name}: duplicate report content ignored")
            continue
        if chash:
            seen_hashes.add(chash)

        model_vendor = detect_vendor(rev_name)
        declared_vendor = str(p.get("vendor") or "").strip().lower()
        if model_vendor != "unknown" and declared_vendor and declared_vendor != "unknown" and declared_vendor != model_vendor:
            schema_errors.append(f"{rev_name}: declared vendor '{declared_vendor}' contradicts model vendor '{model_vendor}'")
            continue
        vendor = model_vendor if model_vendor != "unknown" else (declared_vendor or "unknown")

        if vendor != "unknown" and vendor == detect_vendor(author_model):
            schema_errors.append(f"{rev_name}: reviewer shares the author vendor")
            continue
        model_key = rev_name.strip().lower()
        if model_key in seen_models:
            schema_errors.append(f"{rev_name}: duplicate reviewer ignored")
            continue
        seen_models.add(model_key)
        r["valid"] = True
        valid_scores.append(float(raw_total))
        factual_scores.append(fact_val)
        valid_reviewers.append({"model": rev_name, "vendor": vendor})
        for item in p1_raw:
            if isinstance(item, str) and item.strip():
                all_p1.append({"reviewer": rev_name, "item": item.strip()})

    policy = state.get("scoring_policy") or {}
    target = max(85.0, float(policy.get("target_score", 85.0)))
    fallback = max(80.0, float(policy.get("fallback_score_after_round_3", 80.0)))
    max_rounds = max(3, int(policy.get("max_rounds", 3)))
    fact_floor = max(22.0, float(policy.get("factual_fidelity_floor", 22.0)))

    mean_score = math.fsum(valid_scores) / len(valid_scores) if valid_scores else None
    min_fact = min(factual_scores) if factual_scores else None

    effective_review_mode = review_mode
    degraded_reason = ""
    vendor_violation = False
    if review_mode == "multi_vendor":
        if len(valid_scores) == 1:
            effective_review_mode = "single_cross_vendor_degraded"
            degraded_reason = "only_one_valid_reviewer"
        elif len(valid_scores) >= 2:
            known_vendors = [rv["vendor"] for rv in valid_reviewers if rv["vendor"] != "unknown"]
            distinct_models = {rv["model"].strip().lower() for rv in valid_reviewers}
            if len(distinct_models) < 2:
                vendor_violation = True
                effective_review_mode = "single_vendor_duplicate"
                degraded_reason = "duplicate_reviewer_identity"
            elif len(known_vendors) < 2:
                vendor_violation = True
                effective_review_mode = "unverified_panel"
                degraded_reason = "unverified_reviewer_vendors"
            elif len(set(known_vendors)) < 2:
                vendor_violation = True
                effective_review_mode = "single_vendor_duplicate"
                degraded_reason = f"same_vendor_reviewers:{known_vendors[0]}"

    prior_complete = {n for n in (prior_rounds or set()) if 0 < n < round_num}
    attempts = prior_attempt_rounds if prior_attempt_rounds is not None else prior_complete
    current_is_full_panel = review_mode == "multi_vendor" and len(valid_scores) >= 2 and not vendor_violation
    max_rounds_reached = current_is_full_panel and len(prior_complete) + 1 >= max_rounds
    # Failed attempts explain skipped numbers, but never consume a full panel.
    round_gap = round_num >= max_rounds and sum(0 < n < round_num for n in attempts) != round_num - 1
    round_limit_reached = max_rounds_reached or round_gap

    if not valid_scores:
        decision = "review_failed_no_valid_json"
    elif vendor_violation:
        decision = "review_failed_same_vendor" if effective_review_mode == "single_vendor_duplicate" else "review_failed_unverified_vendor"
    elif all_p0 or min_fact is None or min_fact < fact_floor:
        decision = "escalate_to_human" if round_limit_reached else "revise_p0_or_fact_floor"
    elif effective_review_mode == "single_cross_vendor_degraded" and not allow_degraded_pass:
        decision = "needs_second_vendor"
    elif mean_score >= target:
        decision = "pass_target_85"
    elif round_limit_reached:
        if max_rounds_reached and not round_gap and mean_score >= fallback:
            decision = "pass_fallback_80"
        else:
            decision = "escalate_to_human"
    else:
        decision = "revise_for_next_round"

    panel_complete = current_is_full_panel
    fp = fingerprints or {}
    quota_exhausted = [
        str(r.get("reviewer_model") or "unknown")
        for r in results
        if r.get("quota_exhausted")
    ]
    return {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "lang": lang,
        "round": round_num,
        "author_model": author_model,
        "review_mode": effective_review_mode,
        "degraded_reason": degraded_reason,
        "schema_errors": schema_errors,
        "quota_exhausted_reviewers": quota_exhausted,
        "requested_reviewer_count": len(results),
        "valid_reviewer_count": len(valid_scores),
        "mean_score": mean_score,
        "min_factual_fidelity": min_fact,
        "decision": decision,
        "panel_complete": panel_complete,
        "completed_panel_count": len(prior_complete) + int(panel_complete),
        "p0_count": len(all_p0),
        "p0_blockers": all_p0,
        "p1_improvements": all_p1,
        "draft_sha256": fp.get("draft_sha256"),
        "svg_hashes": fp.get("svg_hashes") or {},
        "manifest_sha256": fp.get("manifest_sha256"),
        "review_manifest_sha256": fp.get("review_manifest_sha256"),
        "reviewed_context": fp.get("reviewed_context"),
        "input_fingerprints": _review_inputs(fp),
        "prompt_sha256": prompt_sha256 or "",
        "scoring_policy_sha256": scoring_policy_sha256(state),
        "reused_reviewers": [
            str(r.get("reviewer_model") or "unknown")
            for r in results
            if isinstance(r, dict) and r.get("reused")
        ],
        "results": results,
    }


def save_summary(article_dir: Path, round_dir: Path, summary: dict) -> None:
    reviews_dir = article_dir / "reviews"
    with _score_history_lock(reviews_dir):
        serialized = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
        _atomic_write_text(round_dir / "summary.json", serialized)
        history_path = reviews_dir / "score-history.json"
        history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.exists() else []
        history.append({
            "summary_sha256": _sha256_text(serialized),
            "prompt_sha256": summary["prompt_sha256"],
            "author_model": summary["author_model"],
            "scoring_policy_sha256": summary["scoring_policy_sha256"],
            "timestamp": summary["timestamp"],
            "lang": summary["lang"],
            "round": summary["round"],
            "review_mode": summary.get("review_mode", "multi_vendor"),
            "degraded_reason": summary.get("degraded_reason", ""),
            "requested_reviewer_count": summary.get("requested_reviewer_count", summary["valid_reviewer_count"]),
            "valid_reviewer_count": summary["valid_reviewer_count"],
            "mean_score": summary["mean_score"],
            "min_factual_fidelity": summary["min_factual_fidelity"],
            "p0_count": summary.get("p0_count", len(summary.get("p0_blockers") or [])),
            "draft_sha256": summary.get("draft_sha256"),
            "svg_hashes": summary.get("svg_hashes") or {},
            "manifest_sha256": summary.get("manifest_sha256"),
            "review_manifest_sha256": summary.get("review_manifest_sha256"),
            "reviewed_context": summary.get("reviewed_context"),
            "panel_complete": bool(summary.get("panel_complete")),
            "completed_panel_count": summary["completed_panel_count"],
            "report_digests": [r["parsed_sha256"] for r in summary["results"] if r.get("valid")],
            "decision": summary["decision"],
        })
        _atomic_write_text(history_path, json.dumps(history, ensure_ascii=False, indent=2) + "\n")


def run_herdr_reviewer(
    cross_vendor_script: Path,
    reviewer_model: str,
    author_model: str,
    article_dir: Path,
    prompt_file: Path,
    report_out: Path,
    decisions_tsv: Path,
    timeout_sec: int,
    fallback: bool = True,
    breaker_path: Path | None = None,
    quota_cooldown_sec: int = 900,
    ignore_quota_breaker: bool = False,
) -> dict:
    vendor = detect_vendor(reviewer_model)
    if breaker_path is not None and not ignore_quota_breaker and quota_cooldown_sec > 0:
        tripped = check_quota_breaker(breaker_path, vendor)
        if tripped:
            reason = str(tripped.get("reason") or "vendor quota/rate limit active")
            return {
                "reviewer_model": reviewer_model,
                "returncode": 75,
                "report_path": str(report_out),
                "stdout_tail": "",
                "stderr_tail": f"Skipped by workspace quota circuit breaker for vendor '{vendor}': {reason}",
                "quota_exhausted": True,
                "skipped_by_quota_breaker": True,
                "parsed": None,
            }

    cmd = [
        sys.executable,
        str(cross_vendor_script),
        "--author-model", author_model,
        "--reviewer-model", reviewer_model,
        "--cwd", str(article_dir),
        "--prompt-file", str(prompt_file),
        "--report-out", str(report_out),
        "--decisions", str(decisions_tsv),
        "--exec",
        "--timeout", str(timeout_sec),
    ]
    if fallback:
        cmd.append("--fallback")
    try:
        proc = run_utf8(cmd, timeout=timeout_sec + 30)
        rc, out, err = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        rc, out, err = 124, "", f"Hard timeout after {timeout_sec + 30}s"
    raw_bytes = report_out.read_bytes() if report_out.exists() else b""
    raw = raw_bytes.decode("utf-8", errors="replace")
    parsed = extract_json_block(raw) if raw else None
    quota_hit = parsed is None and is_quota_or_rate_limit_error(rc, out, err)
    if quota_hit and breaker_path is not None and quota_cooldown_sec > 0:
        trip_quota_breaker(
            breaker_path,
            vendor,
            reviewer_model,
            (err or out).strip()[-240:],
            cooldown_sec=quota_cooldown_sec,
        )
    return {
        "reviewer_model": reviewer_model,
        "returncode": rc,
        "report_path": str(report_out),
        "raw_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "parsed_sha256": _report_parsed_sha256(parsed),
        "stdout_tail": out[-600:] if out else "",
        "stderr_tail": err[-600:] if err else "",
        "quota_exhausted": quota_hit,
        "skipped_by_quota_breaker": False,
        "parsed": parsed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Blind multi-vendor GEO review prompt generator & score evaluator.")
    parser.add_argument("--article-dir", required=True)
    parser.add_argument("--lang", default="zh", choices=["zh", "en"])
    parser.add_argument("--round", required=True, type=int, help="Positive review attempt number")
    parser.add_argument("--mode", default="prompt-only", choices=["prompt-only", "ingest", "herdr-orch"])
    parser.add_argument("--author-model", default="unknown-author")
    parser.add_argument("--reviewers", nargs="*", default=None, help="Explicit cross-vendor reviewer models (herdr-orch mode)")
    parser.add_argument("--report", nargs="*", default=[], help="Saved reviewer output file(s) to parse (ingest mode)")
    parser.add_argument("--review-mode", default="multi_vendor", choices=["multi_vendor", "single_vendor_fallback"])
    parser.add_argument("--herdr-script", default=os.environ.get("HERDR_CROSS_VENDOR_SCRIPT", ""))
    parser.add_argument("--fallback", action=argparse.BooleanOptionalAction, default=True, help="Pass --fallback to herdr-orch cross-vendor runner (default: enabled)")
    parser.add_argument("--allow-unverified-first-party", action="store_true",
                        help="Use a site-authorized first-party exception with allow_any_links profiles")
    parser.add_argument("--allow-missing-fingerprints", action="store_true", help="Allow ingest without prior prompt-fingerprints.json (legacy escape hatch)")
    parser.add_argument("--allow-single-reviewer-pass", action="store_true", help="Allow degraded single-cross-vendor round to pass instead of failing closed with needs_second_vendor")
    parser.add_argument("--ignore-quota-breaker", action="store_true", help="Ignore active workspace vendor quota cooldown breaker")
    parser.add_argument("--quota-cooldown-sec", type=int, default=900, help="Cooldown seconds after vendor quota/rate-limit failure (0 disables)")
    parser.add_argument("--timeout", type=int, default=240)
    args = parser.parse_args()
    if args.round < 1:
        parser.error("--round must be positive")

    article_dir = Path(args.article_dir).expanduser().resolve()
    state = json.loads((article_dir / "state.json").read_text(encoding="utf-8"))
    if args.author_model == "unknown-author" and state.get("author_model"):
        args.author_model = str(state["author_model"])
    draft_path = article_dir / f"draft.{args.lang}.md"
    if not draft_path.is_file():
        print(f"ERROR: Draft not found: {draft_path}", file=sys.stderr)
        return 2

    try:
        report = lint_article(article_dir, state, args.lang,
                              allow_unverified_first_party=args.allow_unverified_first_party)["reports"][0]
    except (OSError, ValueError, KeyError) as exc:
        print(f"PRE_REVIEW_LINT: {exc}", file=sys.stderr)
        return 2
    for warning in report["warnings"]:
        print(f"WARNING: {warning}", file=sys.stderr)
    if not report["passed"]:
        print("PRE_REVIEW_LINT: " + " | ".join(report["errors"]), file=sys.stderr)
        return 2

    try:
        draft = draft_path.read_text(encoding="utf-8")
        facts = (article_dir / "fact-sheet.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        print(f"ERROR: Cannot read draft or fact-sheet.md: {exc}", file=sys.stderr)
        return 2
    title = review_title(state, args.lang, draft)
    round_dir = article_dir / "reviews" / f"{args.lang}-round-{args.round}"
    round_dir.mkdir(parents=True, exist_ok=True)
    prompt_file = round_dir / "blind-prompt.md"
    prompt_fp_file = round_dir / "prompt-fingerprints.json"
    fingerprints = compute_review_fingerprints(article_dir, args.lang, draft_path)
    fingerprints["reviewed_context"] = reviewed_context(title, facts)

    prompt_text = build_blind_prompt(article_dir, state, args.lang, draft_path,
                                     draft=draft, fact_sheet=facts, title=title)
    prompt_sha256 = _sha256_text(prompt_text)
    if args.mode == "prompt-only":
        fingerprints["prompt_sha256"] = prompt_sha256
        fingerprints["scoring_policy_sha256"] = scoring_policy_sha256(state)
        prompt_file.write_text(prompt_text, encoding="utf-8")
        prompt_fp_file.write_text(json.dumps(fingerprints, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({
            "mode": "prompt-only",
            "warnings": report["warnings"],
            "prompt_file": str(prompt_file),
            "draft_sha256": fingerprints["draft_sha256"],
            "next_step": "Send prompt_file to 2 cross-vendor models, save responses as .txt, then run --mode ingest --report <f1> <f2>.",
        }, ensure_ascii=False, indent=2))
        return 0

    if args.mode == "ingest":
        if not args.report:
            print("ERROR: --mode ingest requires at least one --report <file>.", file=sys.stderr)
            return 2
        if not prompt_fp_file.is_file() and not args.allow_missing_fingerprints:
            print(
                "ERROR: MISSING_PROMPT_FINGERPRINTS — prompt-fingerprints.json not found for this round. "
                "Run --mode prompt-only before --mode ingest (or pass --allow-missing-fingerprints for legacy reports).",
                file=sys.stderr,
            )
            return 2
        expected_fp = {}
        if prompt_fp_file.is_file():
            try:
                expected_fp = json.loads(prompt_fp_file.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                expected_fp = None
            if not isinstance(expected_fp, dict):
                print("ERROR: INGEST_INPUT_DRIFT — prompt-fingerprints.json is unreadable.", file=sys.stderr)
                return 2
            manifest_key = "review_manifest_sha256" if "review_manifest_sha256" in expected_fp else "manifest_sha256"
            if (
                expected_fp.get("draft_sha256") != fingerprints.get("draft_sha256")
                or (expected_fp.get("svg_hashes") or {}) != (fingerprints.get("svg_hashes") or {})
                or expected_fp.get(manifest_key) != fingerprints.get(manifest_key)
                or ("reviewed_context" in expected_fp and expected_fp["reviewed_context"] != fingerprints["reviewed_context"])
                or ("scoring_policy_sha256" in expected_fp and not scoring_policy_matches(state, expected_fp["scoring_policy_sha256"]))
                or ("prompt_sha256" in expected_fp and not _same_review_prompt(prompt_file, expected_fp["prompt_sha256"], prompt_text))
            ):
                print(
                    "ERROR: INGEST_INPUT_DRIFT — prompt, policy, title, fact sheet, draft, SVG, or manifest changed after blind-prompt.md was generated. "
                    "Re-run --mode prompt-only before ingesting reviewer reports.",
                    file=sys.stderr,
                )
                return 2
        # Preserve the authenticated digest of the version sent, including its original date.
        prompt_sha256 = expected_fp.get("prompt_sha256", "")
        if not prompt_sha256 and not expected_fp.get("reviewed_context"):
            # A legacy import preserves the report without attributing it to today's title or facts.
            fingerprints.pop("reviewed_context", None)
            report["warnings"].append(
                "STALE_REVIEW_CONTEXT: no evidence of the reviewed title and fact-sheet.md. "
                "Re-run blind review before delivery."
            )
        history = _round_history(article_dir, args.lang)
        prior_attempts, prior_complete = review_round_sets(history)
        # Only an unfinished report on identical inputs can be carried into another attempt.
        other_lang = "en" if args.lang == "zh" else "zh"
        consumed = {digest for row in _round_history(article_dir, other_lang)
                    for digest in _recorded_reports(article_dir, row)}
        for row in history:
            if (row.get("prompt_sha256") != prompt_sha256 or row.get("author_model") != args.author_model
                    or not scoring_policy_matches(state, row.get("scoring_policy_sha256"))
                    or any(row.get(k) != v for k, v in _review_inputs(fingerprints).items())
                    or (row.get("panel_complete") and row["round"] != args.round)):
                consumed.update(_recorded_reports(article_dir, row))
        results = []
        for rep_str in args.report:
            rp = Path(rep_str).expanduser().resolve()
            raw_bytes = rp.read_bytes()
            raw = raw_bytes.decode("utf-8", errors="replace")
            parsed = extract_json_block(raw)
            results.append({
                "reviewer_model": rp.stem,
                "returncode": 0,
                "report_path": str(rp),
                "raw_sha256": hashlib.sha256(raw_bytes).hexdigest(),
                "parsed_sha256": _report_parsed_sha256(parsed),
                "content_sha256": hashlib.sha256(raw.strip().encode("utf-8")).hexdigest(),
                "parsed": parsed,
            })
        summary = evaluate_results(
            results,
            state,
            args.lang,
            args.round,
            args.author_model,
            review_mode=args.review_mode,
            fingerprints=fingerprints,
            prior_rounds=prior_complete,
            used_reports=consumed,
            allow_degraded_pass=args.allow_single_reviewer_pass,
            prior_attempt_rounds=prior_attempts,
            prompt_sha256=prompt_sha256,
        )
        _archive_round_attempt(round_dir)
        save_summary(article_dir, round_dir, summary)
        print(json.dumps({
            "lang": args.lang,
            "round": args.round,
            "review_mode": summary["review_mode"],
            "degraded_reason": summary["degraded_reason"],
            "warnings": report["warnings"],
            "schema_errors": summary.get("schema_errors") or [],
            "valid_reviewer_count": summary["valid_reviewer_count"],
            "mean_score": summary["mean_score"],
            "min_factual_fidelity": summary["min_factual_fidelity"],
            "decision": summary["decision"],
            "panel_complete": summary.get("panel_complete", False),
            "reused_reviewers": summary.get("reused_reviewers") or [],
            "p0_count": len(summary["p0_blockers"]),
            "p1_count": len(summary["p1_improvements"]),
            "draft_sha256": summary["draft_sha256"],
            "summary_path": str(round_dir / "summary.json"),
        }, ensure_ascii=False, indent=2))
        return 0 if summary["valid_reviewer_count"] > 0 and summary["decision"] not in ("review_failed_same_vendor", "review_failed_unverified_vendor") else 1

    candidate_script = Path(args.herdr_script) if args.herdr_script else Path.home() / ".agents/skills/herdr-orch/scripts/run_cross_vendor_review.py"
    if not candidate_script.is_file():
        print(f"ERROR: herdr-orch script not found at {candidate_script}. Use --mode prompt-only + --mode ingest instead.", file=sys.stderr)
        return 2

    author_vendor = detect_vendor(args.author_model)
    reviewers = args.reviewers or DEFAULT_PANEL_BY_AUTHOR_VENDOR.get(author_vendor, ["gpt-6.2-sol", "claude-opus-5-5-medium"])
    reviewers = list({r.strip().lower(): r.strip() for r in reviewers}.values())
    for r in reviewers:
        if author_vendor != "unknown" and detect_vendor(r) == author_vendor:
            print(f"ERROR: Reviewer '{r}' shares vendor '{author_vendor}' with author '{args.author_model}'.", file=sys.stderr)
            return 2

    # Preserve prior attempt evidence before overwriting same-round files on retry.
    _archive_round_attempt(round_dir)
    reused_results = find_reusable_reports(
        article_dir,
        reviewers,
        round_num=args.round,
        lang=args.lang,
        author_model=args.author_model,
        prompt_text=prompt_text,
        state=state,
        fingerprints=fingerprints,
    )
    prompt_file.write_text(prompt_text, encoding="utf-8")
    decisions_tsv = article_dir / "reviews" / "decisions.tsv"
    breaker_path = _quota_breaker_path(article_dir)
    results = []
    with ThreadPoolExecutor(max_workers=max(1, len(reviewers))) as ex:
        futs = {}
        for idx, rev in enumerate(reviewers, 1):
            if rev in reused_results:
                results.append(reused_results[rev])
                continue
            safe_model = re.sub(r"[^a-zA-Z0-9_.-]", "_", rev)
            rep = round_dir / f"reviewer-{idx}-{safe_model}-{time.time_ns()}.txt"
            futs[ex.submit(
                run_herdr_reviewer,
                candidate_script,
                rev,
                args.author_model,
                article_dir,
                prompt_file,
                rep,
                decisions_tsv,
                args.timeout,
                args.fallback,
                breaker_path,
                args.quota_cooldown_sec,
                args.ignore_quota_breaker,
            )] = rev
        for fut in as_completed(futs):
            results.append(fut.result())

    prior_attempts_herdr, prior_complete_herdr = review_round_sets(_round_history(article_dir, args.lang))
    summary = evaluate_results(
        results,
        state,
        args.lang,
        args.round,
        args.author_model,
        review_mode="multi_vendor",
        fingerprints=fingerprints,
        prior_rounds=prior_complete_herdr,
        allow_degraded_pass=args.allow_single_reviewer_pass,
        prior_attempt_rounds=prior_attempts_herdr,
        prompt_sha256=prompt_sha256,
    )
    summary["source"] = "herdr-orch"
    save_summary(article_dir, round_dir, summary)
    print(json.dumps({
        "lang": args.lang,
        "round": args.round,
        "review_mode": summary["review_mode"],
        "degraded_reason": summary["degraded_reason"],
        "warnings": report["warnings"],
        "quota_exhausted_reviewers": summary.get("quota_exhausted_reviewers") or [],
        "valid_reviewer_count": summary["valid_reviewer_count"],
        "mean_score": summary["mean_score"],
        "min_factual_fidelity": summary["min_factual_fidelity"],
        "decision": summary["decision"],
        "panel_complete": summary.get("panel_complete", False),
        "reused_reviewers": summary.get("reused_reviewers") or [],
        "p0_count": len(summary["p0_blockers"]),
        "p1_count": len(summary["p1_improvements"]),
        "draft_sha256": summary["draft_sha256"],
        "summary_path": str(round_dir / "summary.json"),
    }, ensure_ascii=False, indent=2))
    return 0 if summary["valid_reviewer_count"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
