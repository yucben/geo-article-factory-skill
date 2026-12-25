#!/usr/bin/env python3
"""Thin-shell planner, background job runner, and publishing/probe helpers for workbench.py.

Delegates all GEO scoring, 7-dimension bank management, and batch export directly to
`geo-topic-planner` CLI scripts while enforcing strict sandboxing, credential
redaction, cross-thread/cross-process mutation locks, and verified-fresh publish checks.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
import csv
from datetime import datetime, timezone
from functools import cache
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Callable
import urllib.parse
import uuid

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]

from audit_helpers import is_first_party_url, publish_url_key, sha256_file
from copy_check import check_copy, probe_copy
from doctor import find_companion
from export_publish_bundle import _check_verified_and_fresh, article_profile_path, resolve_expected_url
from profile_loader import list_profiles, load_profile
from runtime_env import run_utf8, utf8_env, windows_no_window_kwargs

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent

SITE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
MONTH_RE = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])$")
RUN_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
JOB_ID_RE = re.compile(r"^job-[a-zA-Z0-9_-]{1,40}$")
BATCH_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")

# Centralized redaction patterns for credentials/secrets in logs, errors, and gateway payloads
_SECRET_PATTERNS = [
    (re.compile(r"(https?://)([^/@\s:]+):([^/@\s]+)@", re.IGNORECASE), r"\1[REDACTED]@"),
    (re.compile(r"(https?://)([^/@\s]+)@", re.IGNORECASE), r"\1[REDACTED]@"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]{6,}", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Authorization['\"]?\s*[:=]\s*['\"]?)(?:Bearer\s+)?[A-Za-z0-9._\-+/=]{6,}", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{8,})\b"), "[REDACTED]"),
    (re.compile(r"((?:api[_-]?key|access[_-]?token|secret|password|token)['\"]?\s*[:=]\s*['\"]?)([^\s'\",;}{]{6,})", re.IGNORECASE), r"\1[REDACTED]"),
]

SEVEN_DIMENSIONS = [
    {"code": "D1", "name": "解决方案类", "en": "Solution / Turnkey"},
    {"code": "D2", "name": "标准号类", "en": "Standard / Certification"},
    {"code": "D3", "name": "产品分类类", "en": "Product Category"},
    {"code": "D4", "name": "行业类", "en": "Industry / Scenario"},
    {"code": "D5", "name": "产品词类", "en": "Specific Product"},
    {"code": "D6", "name": "标准+行业混搭类", "en": "Standard x Industry"},
    {"code": "D7", "name": "综合/整体类", "en": "Composite / Overall"},
]

DIM_NAME_ALIASES = {
    "D1": "D1", "维度一": "D1", "解决方案": "D1", "解决方案类": "D1",
    "D2": "D2", "维度二": "D2", "标准号": "D2", "标准号类": "D2",
    "D3": "D3", "维度三": "D3", "产品分类": "D3", "产品分类类": "D3",
    "D4": "D4", "维度四": "D4", "行业": "D4", "行业类": "D4",
    "D5": "D5", "维度五": "D5", "产品词": "D5", "产品词类": "D5",
    "D6": "D6", "维度六": "D6", "标准+行业": "D6", "标准+行业混搭": "D6", "标准+行业混搭类": "D6",
    "D7": "D7", "维度七": "D7", "综合": "D7", "综合/整体": "D7", "综合/整体类": "D7",
}

_BANK_THREAD_LOCKS_GUARD = threading.Lock()
_BANK_THREAD_LOCKS: dict[str, threading.Lock] = {}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sanitize_sensitive_text(text: str, workspace: Path | None = None) -> str:
    """Strip ANSI codes, URL userinfo, bearer/API tokens, and absolute workspace prefixes."""
    s = ANSI_RE.sub("", str(text or ""))
    for pat, repl in _SECRET_PATTERNS:
        s = pat.sub(repl, s)
    if workspace is not None:
        ws_str = str(workspace.resolve())
        if ws_str and ws_str in s:
            s = s.replace(ws_str, "<workspace>")
    return s


def sanitize_obj(obj, workspace: Path | None = None):
    if isinstance(obj, str):
        return sanitize_sensitive_text(obj, workspace)
    if isinstance(obj, list):
        return [sanitize_obj(x, workspace) for x in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if lk in ("api_key", "apikey", "authorization", "password", "secret", "access_token"):
                out[k] = "[REDACTED]"
            else:
                out[k] = sanitize_obj(v, workspace)
        return out
    return obj


def rel_workspace_path(workspace: Path, path: Path) -> str:
    ws = workspace.resolve()
    resolved = path.resolve()
    try:
        return resolved.relative_to(ws).as_posix()
    except ValueError:
        return path.name


def safe_host_from_url(url: str) -> str:
    """Extract hostname[:port] strictly without userinfo/credentials."""
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname or ""
        if not host:
            return ""
        try:
            port = parsed.port
        except ValueError:
            port = None
        return f"{host}:{port}" if port else host
    except Exception:  # noqa: BLE001
        return ""


def safe_resolve_child(base_dir: Path, *parts: str) -> Path:
    base = base_dir.resolve()
    target = base.joinpath(*parts).resolve()
    if target != base and base not in target.parents:
        raise ValueError(f"Path escapes sandbox: {target.name}")
    return target


def assert_profile_sandboxed(workspace: Path, site_id: str) -> Path:
    """Ensure profiles/<site_id> and any existing profile/topic-bank files do not escape via symlinks."""
    sid = validate_site_id(site_id)
    profiles_root = (workspace / "profiles").resolve()
    raw_site_dir = workspace / "profiles" / sid
    if raw_site_dir.is_symlink():
        raise ValueError("Workspace profile directory symlink is not permitted")
    site_dir = safe_resolve_child(profiles_root, sid)
    # Check existing key targets under the site directory for escaping symlinks
    for rel in ("profile.json", "topic-bank", "topic-bank/core-questions.json", "topic-bank/monthly-samples", "batches"):
        cand = site_dir / rel
        if cand.is_symlink():
            resolved = cand.resolve()
            if resolved != site_dir and site_dir not in resolved.parents:
                raise ValueError(f"Symlink target escapes profile sandbox: {rel}")
        elif cand.exists():
            safe_resolve_child(site_dir, rel)
    return site_dir


@contextmanager
def site_bank_lock(workspace: Path, site_id: str):
    """Serialize read-modify-write bank & probe mutations across both threads and processes."""
    site_dir = assert_profile_sandboxed(workspace, site_id)
    bdir = safe_resolve_child(site_dir, "topic-bank")
    bdir.mkdir(parents=True, exist_ok=True)
    lock_path = safe_resolve_child(bdir, ".bank.lock")
    lock_key = str(lock_path)
    with _BANK_THREAD_LOCKS_GUARD:
        tlock = _BANK_THREAD_LOCKS.setdefault(lock_key, threading.Lock())
    with tlock:
        fh = lock_path.open("a+b")
        try:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            elif msvcrt is not None:
                fh.seek(0)
                if lock_path.stat().st_size == 0:
                    fh.write(b"0")
                    fh.flush()
                    fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            yield
        finally:
            try:
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                elif msvcrt is not None:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            fh.close()


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def read_json_if_exists(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def parse_bounded_int(val, default: int, min_val: int, max_val: int, field: str) -> int:
    if val is None or val == "":
        return default
    if isinstance(val, bool) or not isinstance(val, (int, str)):
        raise ValueError(f"{field} must be an integer")
    try:
        num = int(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an integer") from exc
    return max(min_val, min(num, max_val))


def normalize_dimension(raw: str | None) -> str:
    if not raw:
        return ""
    s = str(raw).strip()
    if not s:
        return ""
    up = s.upper()
    m = re.match(r"^(D[1-7])(?:\b|[-_:\s])", up)
    if m:
        return m.group(1)
    if s in DIM_NAME_ALIASES:
        return DIM_NAME_ALIASES[s]
    for k in sorted(DIM_NAME_ALIASES.keys(), key=len, reverse=True):
        if k in s:
            return DIM_NAME_ALIASES[k]
    return ""


def find_planner_scripts_dir() -> Path | None:
    skill = find_companion("geo-topic-planner")
    return skill / "scripts" if skill else None


def _factory_env() -> dict[str, str]:
    """Give the planner the running factory's profiles and batch CLI, even across installs."""
    return {**utf8_env(), "GEO_FACTORY_SKILL_DIR": str(SKILL_DIR)}


def _run_planner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return run_utf8(cmd, env=_factory_env())


def _load_planner_common(workspace: Path):
    pdir = find_planner_scripts_dir()
    if not pdir:
        return None
    if str(pdir) not in sys.path:
        sys.path.insert(0, str(pdir))
    import planner_common  # type: ignore  # noqa: PLC0415
    return planner_common


def validate_site_id(site_id: str) -> str:
    s = str(site_id or "").strip()
    if not SITE_ID_RE.fullmatch(s):
        raise ValueError(f"Invalid site ID: {site_id!r}")
    return s


def validate_month(month: str) -> str:
    m = str(month or "").strip()
    if not m:
        return datetime.now().strftime("%Y-%m")
    if not MONTH_RE.fullmatch(m):
        raise ValueError(f"Invalid month (expected YYYY-MM): {month!r}")
    return m


def topic_bank_dir(workspace: Path, site_id: str) -> Path:
    site_dir = assert_profile_sandboxed(workspace, site_id)
    return safe_resolve_child(site_dir, "topic-bank")


def summarize_judge_config(workspace: Path) -> dict:
    """Return allowlisted, redacted local judge panel configuration (zero raw secrets or userinfo)."""
    cfg_path = (workspace / ".geo-factory-local.json").resolve()
    raw = read_json_if_exists(cfg_path, {})
    if not isinstance(raw, dict):
        raw = {}
    providers = raw.get("judge_providers") if isinstance(raw.get("judge_providers"), dict) else {}
    panels_raw = raw.get("market_panels") if isinstance(raw.get("market_panels"), dict) else {}
    redacted_providers = {}
    for alias, entry in providers.items():
        if not isinstance(entry, dict):
            continue
        base_url = str(entry.get("base_url") or "")
        host = safe_host_from_url(base_url)
        if entry.get("api_key_env"):
            cred_src = f"env:{entry['api_key_env']}"
            cred_ready = bool(os.environ.get(str(entry["api_key_env"])))
        elif entry.get("credentials_file"):
            p = Path(str(entry["credentials_file"])).expanduser()
            cred_src = f"file:{entry.get('credentials_provider') or 'provider'}"
            cred_ready = p.is_file()
        elif entry.get("api_key"):
            cred_src = "inline(redacted)"
            cred_ready = True
        else:
            cred_src = "none"
            cred_ready = False
        redacted_providers[alias] = {
            "alias": alias,
            "model": str(entry.get("model") or ""),
            "fallback_model": str(entry.get("fallback_model") or ""),
            "api": str(entry.get("api") or "openai-completions"),
            "host": host,
            "reasoning_effort": str(entry.get("reasoning_effort") or ""),
            "timeout": entry.get("timeout") or 90,
            "max_concurrency": entry.get("max_concurrency") or 2,
            "credential_source": cred_src,
            "credential_ready": cred_ready,
        }
    safe_panels = {}
    for mkt, members in panels_raw.items():
        if isinstance(members, list):
            safe_panels[str(mkt)] = [
                {
                    "judge": str(m.get("judge") or ""),
                    "weight": float(m.get("weight") or 0),
                    "primary": bool(m.get("primary", False)),
                }
                for m in members
                if isinstance(m, dict) and m.get("judge")
            ]
    return {
        "configured": bool(redacted_providers),
        "config_exists": cfg_path.is_file(),
        "providers": redacted_providers,
        "market_panels": safe_panels,
    }


def probe_judge_panel(workspace: Path, market: str = "cn") -> dict:
    """Ping each judge in the selected market panel and strictly require JSON {\"ok\": true}."""
    pc = _load_planner_common(workspace)
    if pc is None:
        return {"ok": False, "error": "geo-topic-planner skill not installed", "judges": []}
    cfg = pc.load_local_config(workspace)
    panels = cfg.get("market_panels") or {}
    providers = cfg.get("judge_providers") or {}
    panel = panels.get(market) or []
    aliases = [item.get("judge") for item in panel if isinstance(item, dict) and item.get("judge")]
    if not aliases:
        aliases = list(providers.keys())
    if not aliases:
        return {"ok": False, "market": market, "error": "No judges configured in .geo-factory-local.json", "judges": []}

    results = []
    lock = threading.Lock()

    def _ping(alias: str) -> None:
        entry = providers.get(alias)
        if not isinstance(entry, dict):
            with lock:
                results.append({"judge": alias, "ok": False, "latency_ms": 0, "error": "Provider definition missing"})
            return
        t0 = time.perf_counter()
        try:
            probe_cfg = dict(entry)
            probe_cfg["max_tokens"] = 32
            reply, dt = pc.call_openai_compat(
                probe_cfg,
                'Reply ONLY with valid JSON: {"ok": true}',
                'Return {"ok": true}',
                timeout=min(int(entry.get("timeout") or 30), 25),
                retries=0,
            )
            ms = round(dt * 1000) if dt else round((time.perf_counter() - t0) * 1000)
            parsed = None
            try:
                parsed = pc.extract_json_payload(reply)
            except Exception:  # noqa: BLE001
                parsed = None
            ok = isinstance(parsed, dict) and parsed.get("ok") is True
            with lock:
                results.append({
                    "judge": alias,
                    "model": str(entry.get("model") or ""),
                    "api": str(entry.get("api") or "openai-completions"),
                    "ok": ok,
                    "latency_ms": ms,
                    "error": "" if ok else "Probe response did not return valid JSON {\"ok\": true}",
                })
        except Exception as exc:  # noqa: BLE001
            ms = round((time.perf_counter() - t0) * 1000)
            msg = sanitize_sensitive_text(str(exc), workspace)
            with lock:
                results.append({
                    "judge": alias,
                    "model": str(entry.get("model") or ""),
                    "api": str(entry.get("api") or "openai-completions"),
                    "ok": False,
                    "latency_ms": ms,
                    "error": msg[:240],
                })

    threads = [threading.Thread(target=_ping, args=(a,), daemon=True) for a in aliases]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    order = {a: idx for idx, a in enumerate(aliases)}
    results.sort(key=lambda r: order.get(r["judge"], 999))
    return {
        "ok": any(r["ok"] for r in results),
        "all_ok": bool(results) and all(r["ok"] for r in results),
        "market": market,
        "judges": results,
        "probed_at": now_iso(),
    }


def _compute_dimension_coverage(questions: list[dict]) -> dict:
    counts = {d["code"]: 0 for d in SEVEN_DIMENSIONS}
    untagged = 0
    for q in questions:
        dim = normalize_dimension(q.get("dimension"))
        if dim in counts:
            counts[dim] += 1
        else:
            untagged += 1
    covered = [code for code, n in counts.items() if n > 0]
    missing = [code for code, n in counts.items() if n == 0]
    return {
        "counts": counts,
        "covered_count": len(covered),
        "total_dimensions": len(SEVEN_DIMENSIONS),
        "missing": missing,
        "untagged": untagged,
        "dimensions": SEVEN_DIMENSIONS,
    }


def _extract_run_lists(data: dict) -> tuple[list[dict], list[dict], list[dict], dict]:
    ranking = data.get("ranking") if isinstance(data.get("ranking"), dict) else {}
    selected = ranking.get("selected_top_k") or data.get("selected") or []
    all_ranked = ranking.get("all_ranked") or selected
    vetoed = ranking.get("vetoed") or data.get("vetoed") or []
    dim_cov = ranking.get("dimension_coverage") or data.get("dimension_coverage") or _compute_dimension_coverage(selected)
    return selected, all_ranked, vetoed, dim_cov


def _allowlisted_run_payload(run_id: str, rdata: dict, workspace: Path) -> dict:
    """Return an allowlisted, sanitized summary of a scored run (never raw gateway error bodies)."""
    sel, all_ranked, vet, dcov = _extract_run_lists(rdata)
    return {
        "run_id": run_id,
        "site": str(rdata.get("site") or rdata.get("site_id") or ""),
        "stage": str(rdata.get("stage") or ""),
        "market": str(rdata.get("market") or ""),
        "mode": str(rdata.get("mode") or ""),
        "status": str(rdata.get("status") or "ok"),
        "created_at": str(rdata.get("created_at") or rdata.get("generated_at") or ""),
        "total_candidates": int(rdata.get("total_candidates") or len(all_ranked)),
        "selected": sanitize_obj(sel, workspace),
        "vetoed": sanitize_obj(vet, workspace),
        "dimension_coverage": dcov,
    }


def _list_recent_runs(workspace: Path, bank_dir: Path) -> list[dict]:
    runs_dir = bank_dir / "runs"
    if not runs_dir.is_dir():
        return []
    out = []
    for rd in sorted(runs_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not rd.is_dir():
            continue
        scored_path = rd / "scored.json"
        if not scored_path.is_file():
            continue
        data = read_json_if_exists(scored_path, None)
        if not isinstance(data, dict):
            continue
        selected, all_ranked, vetoed, dim_cov = _extract_run_lists(data)
        alerts = [
            item for item in selected
            if item.get("primary_low") or item.get("primary_divergence") or (item.get("alerts") or [])
        ]
        out.append({
            "run_id": rd.name,
            "stage": str(data.get("stage") or ""),
            "market": str(data.get("market") or ""),
            "status": str(data.get("status") or "ok"),
            "mode": str(data.get("mode") or ""),
            "created_at": str(data.get("created_at") or data.get("generated_at") or ""),
            "total_candidates": int(data.get("total_candidates") or len(all_ranked)),
            "selected_count": len(selected),
            "vetoed_count": len(vetoed),
            "alert_count": len(alerts),
            "dimension_coverage": dim_cov,
            "scored_rel_path": rel_workspace_path(workspace, scored_path),
            "has_batch_plan": (rd / "batch-plan.json").is_file(),
        })
        if len(out) >= 20:
            break
    return out


def get_planner_overview(workspace: Path, site_id: str, month: str = "", run_id: str = "") -> dict:
    sid = validate_site_id(site_id)
    bdir = topic_bank_dir(workspace, sid)
    planner_installed = find_planner_scripts_dir() is not None

    bank = read_json_if_exists(bdir / "core-questions.json", None)
    questions = bank.get("questions", []) if isinstance(bank, dict) else []

    samples_dir = bdir / "monthly-samples"
    months = []
    if samples_dir.is_dir():
        for p in sorted(samples_dir.glob("*.json"), reverse=True):
            m = p.stem
            if MONTH_RE.fullmatch(m):
                months.append(m)

    active_month = ""
    if month:
        active_month = validate_month(month)
    elif months:
        active_month = months[0]
    else:
        active_month = datetime.now().strftime("%Y-%m")

    monthly_sheet = read_json_if_exists(samples_dir / f"{active_month}.json", None)
    runs = _list_recent_runs(workspace, bdir)

    active_run = None
    target_run_id = run_id.strip() if run_id else (runs[0]["run_id"] if runs else "")
    if target_run_id and RUN_ID_RE.fullmatch(target_run_id):
        rp = safe_resolve_child(bdir, "runs", target_run_id, "scored.json")
        if rp.is_file():
            rdata = read_json_if_exists(rp, None)
            if isinstance(rdata, dict):
                active_run = _allowlisted_run_payload(target_run_id, rdata, workspace)

    profile = None
    try:
        profile = load_profile(sid, workspace=workspace)
    except Exception:  # noqa: BLE001
        profile = None

    default_market = "global" if (profile and "en" in (profile.get("languages") or [])) else "cn"

    return {
        "site": sid,
        "planner_installed": planner_installed,
        "default_market": default_market,
        "dimensions": SEVEN_DIMENSIONS,
        "bank": {
            "exists": isinstance(bank, dict),
            "updated_at": bank.get("updated_at", "") if isinstance(bank, dict) else "",
            "total_questions": len(questions),
            "questions": questions,
            "dimension_coverage": _compute_dimension_coverage(questions),
        },
        "months": months,
        "active_month": active_month,
        "monthly_sheet": monthly_sheet,
        "runs": runs,
        "active_run": active_run,
        "judge_config": summarize_judge_config(workspace),
    }


def _strip_md_formatting(text: str) -> str:
    s = re.sub(r"\*\*(.*?)\*\*", r"\1", str(text or ""))
    s = re.sub(r"`([^`]*)`", r"\1", s)
    return s.strip()


def parse_topic_import_bytes(filename: str, raw: bytes) -> list[dict]:
    """Parse Markdown tables (e.g. 7-dimension 56-question or Top-20 tables), CSV, or JSON into candidates."""
    ext = Path(filename or "").suffix.lower()
    text = None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("Unable to decode file as UTF-8 or GB18030")

    items: list[dict] = []
    if ext == ".json":
        obj = json.loads(text)
        arr = obj.get("candidates") or obj.get("questions") or obj.get("selected") if isinstance(obj, dict) else obj
        if not isinstance(arr, list):
            raise ValueError("JSON import must be a list or contain candidates/questions/selected")
        for idx, row in enumerate(arr, start=1):
            if not isinstance(row, dict):
                continue
            q = _strip_md_formatting(row.get("question") or row.get("text") or row.get("title") or "")
            if not q:
                continue
            cid = str(row.get("id") or f"IMP{idx:03d}").strip()
            dim = normalize_dimension(row.get("dimension")) or normalize_dimension(cid.split("-")[0])
            items.append({
                **row,
                "id": cid,
                "text": q,
                "question": q,
                "dimension": dim,
                "intent_cluster": str(row.get("intent_cluster") or row.get("cluster") or row.get("pillar") or row.get("product") or "").strip(),
                "audience": str(row.get("audience") or row.get("target_audience") or "").strip(),
                "evidence_anchor": str(row.get("evidence_anchor") or row.get("kb_evidence_anchor") or row.get("evidence") or "").strip(),
                "suggested_url": str(row.get("suggested_url") or "").strip(),
                "final_score": float(row.get("weighted_score") or row.get("final_score") or 85.0),
            })
        return items

    if ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delim)
        for idx, raw_row in enumerate(reader, start=1):
            row = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items() if k is not None}
            q = _strip_md_formatting(
                row.get("question") or row.get("GEO 短关键问题") or row.get("GEO短问题")
                or row.get("问题") or row.get("title") or row.get("keyword") or ""
            )
            if not q:
                continue
            cid = row.get("id") or row.get("编号") or f"IMP{idx:03d}"
            dim = normalize_dimension(row.get("dimension") or row.get("维度") or cid.split("-")[0])
            items.append({
                "id": cid,
                "text": q,
                "question": q,
                "dimension": dim,
                "intent_cluster": row.get("intent_cluster") or row.get("决策板块") or row.get("对应产品") or row.get("cluster") or "",
                "audience": row.get("audience") or row.get("目标受众") or "",
                "evidence_anchor": row.get("evidence_anchor") or row.get("绑定知识库硬证据锚点") or "",
                "suggested_url": row.get("suggested_url") or row.get("建议承接/内链页") or "",
                "final_score": float(row.get("final_score") or row.get("score") or 85.0),
            })
        return items

    lines = text.splitlines()
    i = 0
    seen_questions: set[str] = set()
    seq = 1
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("|") and line.endswith("|") and i + 1 < len(lines):
            sep = lines[i + 1].strip()
            if sep.startswith("|") and re.fullmatch(r"[\|\s:\-]+", sep):
                headers = [c.strip() for c in line.strip("|").split("|")]
                q_col = next(
                    (h for h in headers if any(k in h for k in ("短关键问题", "短问题", "GEO 问题", "question", "问题"))),
                    None,
                )
                if q_col and "淘汰" not in q_col and "被淘汰" not in "".join(headers):
                    j = i + 2
                    while j < len(lines) and lines[j].strip().startswith("|") and lines[j].strip().endswith("|"):
                        cells = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                        if len(cells) >= len(headers):
                            row = dict(zip(headers, cells[: len(headers)]))
                            q = _strip_md_formatting(row.get(q_col, ""))
                            if q and q not in seen_questions:
                                seen_questions.add(q)
                                cid = _strip_md_formatting(row.get("编号") or row.get("id") or f"IMP{seq:03d}")
                                raw_dim = row.get("维度") or row.get("dimension") or cid.split("-")[0]
                                dim = normalize_dimension(raw_dim)
                                cluster = _strip_md_formatting(
                                    row.get("决策板块") or row.get("对应产品") or row.get("意图簇") or row.get("cluster") or ""
                                )
                                items.append({
                                    "id": cid,
                                    "text": q,
                                    "question": q,
                                    "dimension": dim,
                                    "intent_cluster": cluster,
                                    "audience": _strip_md_formatting(row.get("目标受众") or row.get("受众") or ""),
                                    "evidence_anchor": _strip_md_formatting(row.get("绑定知识库硬证据锚点") or ""),
                                    "suggested_url": _strip_md_formatting(row.get("建议承接/内链页") or ""),
                                    "final_score": 88.0,
                                })
                                seq += 1
                        j += 1
                    if items:
                        break
                i = i + 2
                continue
        i += 1

    if not items and ext in (".txt", ".md"):
        for line in lines:
            s = re.sub(r"^\s*(?:[-*+]|\d+[.)、])\s*", "", line).strip()
            s = _strip_md_formatting(s)
            if not s or s.startswith("#") or s.startswith("|") or len(s) < 4:
                continue
            if s not in seen_questions:
                seen_questions.add(s)
                items.append({
                    "id": f"IMP{seq:03d}",
                    "text": s,
                    "question": s,
                    "dimension": "",
                    "intent_cluster": "",
                    "final_score": 85.0,
                })
                seq += 1

    return items


def import_questions_to_bank(
    workspace: Path,
    site_id: str,
    filename: str,
    raw: bytes,
    month: str = "",
    market: str = "cn",
    limit: int = 100,
) -> dict:
    """Import parsed Markdown/CSV/JSON questions through manage_topic_bank.py under site_bank_lock."""
    sid = validate_site_id(site_id)
    m = validate_month(month)
    pdir = find_planner_scripts_dir()
    if not pdir:
        raise RuntimeError("geo-topic-planner skill not installed")

    parsed = parse_topic_import_bytes(filename, raw)
    if not parsed:
        raise ValueError("No valid questions found in uploaded file")

    lim = parse_bounded_int(limit, len(parsed), 1, 200, "limit")
    with site_bank_lock(workspace, sid):
        bdir = topic_bank_dir(workspace, sid)
        run_id = f"import-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        run_dir = safe_resolve_child(bdir, "runs", run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        canonical_items = []
        for row in parsed:
            score = float(row.get("weighted_score") or row.get("final_score") or 88.0)
            canonical_items.append({
                **row,
                "weighted_score": score,
                "veto": False,
                "veto_roles": [],
                "alerts": [],
                "cannibalization": row.get("cannibalization") or {"status": "new", "matched_slug": "", "similarity": 0.0},
                "pillar": row.get("pillar") or row.get("intent_cluster") or "",
                "target_audience": row.get("target_audience") or row.get("audience") or "",
            })
        dim_cov = _compute_dimension_coverage(canonical_items)
        scored_payload = {
            "site": sid,
            "stage": "questions",
            "market": market if market in ("cn", "global") else "cn",
            "mode": "import",
            "status": "ok",
            "source_file": Path(filename or "import").name,
            "created_at": now_iso(),
            "total_candidates": len(canonical_items),
            "ranking": {
                "selected_top_k": canonical_items,
                "all_ranked": canonical_items,
                "vetoed": [],
                "deduped_near_duplicates": [],
                "covered_excluded": [],
                "dimension_coverage": dim_cov,
            },
        }
        scored_path = run_dir / "scored.json"
        atomic_write_text(scored_path, json.dumps(scored_payload, ensure_ascii=False, indent=2) + "\n")

        proc = _run_planner([
            sys.executable, str(pdir / "manage_topic_bank.py"),
            "promote",
            "--workspace", str(workspace),
            "--site", sid,
            "--scored", str(scored_path),
            "--month", m,
            "--market", scored_payload["market"],
            "--limit", str(lim),
        ])
        if proc.returncode != 0:
            raise RuntimeError(sanitize_sensitive_text(proc.stderr.strip() or proc.stdout.strip() or "manage_topic_bank promote failed", workspace))

        sync_proc = _run_planner([
            sys.executable, str(pdir / "manage_topic_bank.py"),
            "sync-coverage",
            "--workspace", str(workspace),
            "--site", sid,
        ])
        sync_out = {}
        if sync_proc.returncode == 0 and sync_proc.stdout.strip():
            try:
                sync_out = json.loads(sync_proc.stdout)
            except json.JSONDecodeError:
                sync_out = {}

        promote_out = {}
        if proc.stdout.strip():
            try:
                promote_out = sanitize_obj(json.loads(proc.stdout), workspace)
            except json.JSONDecodeError:
                promote_out = {}

        return {
            "ok": True,
            "imported_count": len(parsed),
            "run_id": run_id,
            "month": m,
            "promote": promote_out,
            "sync": sanitize_obj(sync_out, workspace),
            "overview": get_planner_overview(workspace, sid, month=m, run_id=run_id),
        }


def sync_bank_coverage(workspace: Path, site_id: str, month: str = "") -> dict:
    sid = validate_site_id(site_id)
    pdir = find_planner_scripts_dir()
    if not pdir:
        raise RuntimeError("geo-topic-planner skill not installed")
    with site_bank_lock(workspace, sid):
        proc = _run_planner([
            sys.executable, str(pdir / "manage_topic_bank.py"),
            "sync-coverage",
            "--workspace", str(workspace),
            "--site", sid,
        ])
        if proc.returncode != 0:
            raise RuntimeError(sanitize_sensitive_text(proc.stderr.strip() or proc.stdout.strip() or "sync-coverage failed", workspace))
        res = sanitize_obj(json.loads(proc.stdout), workspace) if proc.stdout.strip() else {}
        return {"ok": True, "sync": res, "overview": get_planner_overview(workspace, sid, month=month)}


def promote_run(workspace: Path, site_id: str, run_id: str, month: str = "", limit: int = 20, ids: list[str] | None = None) -> dict:
    sid = validate_site_id(site_id)
    m = validate_month(month)
    if not RUN_ID_RE.fullmatch(str(run_id or "")):
        raise ValueError(f"Invalid run_id: {run_id!r}")
    pdir = find_planner_scripts_dir()
    if not pdir:
        raise RuntimeError("geo-topic-planner skill not installed")
    lim_arg = parse_bounded_int(limit, 20, 1, 100, "limit")

    with site_bank_lock(workspace, sid):
        bdir = topic_bank_dir(workspace, sid)
        scored_path = safe_resolve_child(bdir, "runs", run_id, "scored.json")
        if not scored_path.is_file():
            raise FileNotFoundError(f"Scored run not found: {run_id}")

        target_scored = scored_path
        if ids:
            data = read_json_if_exists(scored_path, {})
            _sel, all_ranked, vet, _dcov = _extract_run_lists(data)
            want = {str(x).strip() for x in ids if str(x).strip()}
            filtered = [item for item in all_ranked if str(item.get("id")) in want]
            if not filtered:
                raise ValueError("None of the selected IDs were found in this run")
            filtered_path = safe_resolve_child(bdir, "runs", run_id, "scored-selected.json")
            new_ranking = {
                **(data.get("ranking") if isinstance(data.get("ranking"), dict) else {}),
                "selected_top_k": filtered,
                "all_ranked": filtered,
                "vetoed": vet,
                "dimension_coverage": _compute_dimension_coverage(filtered),
            }
            atomic_write_text(filtered_path, json.dumps({**data, "ranking": new_ranking}, ensure_ascii=False, indent=2) + "\n")
            target_scored = filtered_path
            lim = len(filtered)
        else:
            lim = lim_arg

        proc = _run_planner([
            sys.executable, str(pdir / "manage_topic_bank.py"),
            "promote",
            "--workspace", str(workspace),
            "--site", sid,
            "--scored", str(target_scored),
            "--month", m,
            "--limit", str(lim),
        ])
        if proc.returncode != 0:
            raise RuntimeError(sanitize_sensitive_text(proc.stderr.strip() or proc.stdout.strip() or "promote failed", workspace))
        promote_out = sanitize_obj(json.loads(proc.stdout), workspace) if proc.stdout.strip() else {}
        return {
            "ok": True,
            "promote": promote_out,
            "overview": get_planner_overview(workspace, sid, month=m, run_id=run_id),
        }


def export_run_to_batch(
    workspace: Path,
    site_id: str,
    run_id: str,
    start_date: str,
    cadence: str = "weekdays",
    count: int = 10,
    ids: list[str] | None = None,
    allow_refresh: bool = False,
    init_batch: bool = False,
    batch_id: str = "",
) -> dict:
    sid = validate_site_id(site_id)
    if not RUN_ID_RE.fullmatch(str(run_id or "")):
        raise ValueError(f"Invalid run_id: {run_id!r}")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(start_date or "")):
        raise ValueError("start_date must be YYYY-MM-DD")
    if cadence not in ("weekdays", "daily", "every-2-days", "same-day"):
        raise ValueError("Invalid cadence")
    cnt = parse_bounded_int(count, 10, 1, 60, "count")

    site_dir = assert_profile_sandboxed(workspace, sid)
    # Generate unique batch_id per export by default so repeated exports never clobber cluster-links.json
    effective_batch_id = batch_id.strip() if batch_id else f"plan-{start_date[:7]}-{uuid.uuid4().hex[:6]}"
    if not BATCH_ID_RE.fullmatch(effective_batch_id):
        raise ValueError(f"Invalid batch_id: {effective_batch_id!r}")
    existing_cluster_links = safe_resolve_child(site_dir, "batches", effective_batch_id, "cluster-links.json")
    if existing_cluster_links.is_file():
        raise ValueError(f"Batch '{effective_batch_id}' already exists; choose a new batch_id to avoid overwriting sibling link rules")

    pdir = find_planner_scripts_dir()
    if not pdir:
        raise RuntimeError("geo-topic-planner skill not installed")
    bdir = topic_bank_dir(workspace, sid)
    scored_path = safe_resolve_child(bdir, "runs", run_id, "scored.json")
    if not scored_path.is_file():
        raise FileNotFoundError(f"Scored run not found: {run_id}")
    out_path = safe_resolve_child(bdir, "runs", run_id, f"batch-plan-{effective_batch_id}.json")

    cmd = [
        sys.executable, str(pdir / "export_batch_plan.py"),
        "--workspace", str(workspace),
        "--site", sid,
        "--input", str(scored_path),
        "--count", str(cnt),
        "--start-date", start_date,
        "--cadence", cadence,
        "--batch-id", effective_batch_id,
        "--out", str(out_path),
    ]
    if ids:
        clean_ids = [str(x).strip() for x in ids if str(x).strip()]
        if clean_ids:
            cmd.extend(["--ids", ",".join(clean_ids)])
    if allow_refresh:
        cmd.append("--allow-refresh")
    if init_batch:
        cmd.append("--init-batch")

    proc = _run_planner(cmd)
    if proc.returncode != 0:
        raise RuntimeError(sanitize_sensitive_text(proc.stderr.strip() or proc.stdout.strip() or "export_batch_plan failed", workspace))
    res = sanitize_obj(json.loads(proc.stdout), workspace) if proc.stdout.strip() else {}
    plan = sanitize_obj(read_json_if_exists(out_path, {}), workspace)
    return {
        "ok": True,
        "batch_id": effective_batch_id,
        "result": res,
        "plan": plan,
        "out_rel_path": rel_workspace_path(workspace, out_path),
    }


def record_probe_entry(
    workspace: Path,
    site_id: str,
    month: str,
    checkpoint: str,
    probes: list[dict],
) -> dict:
    sid = validate_site_id(site_id)
    m = validate_month(month)
    if checkpoint not in ("t0", "t30"):
        raise ValueError("checkpoint must be t0 or t30")
    if not isinstance(probes, list) or not probes:
        raise ValueError("probes must be a non-empty list")
    pdir = find_planner_scripts_dir()
    if not pdir:
        raise RuntimeError("geo-topic-planner skill not installed")

    norm_probes = []
    for p in probes:
        if not isinstance(p, dict):
            continue
        item = dict(p)
        # Distinguish absent cited_url from explicitly cleared cited_url="" -> cited_urls=[]
        if "cited_url" in item and "cited_urls" not in item:
            raw_u = str(item.pop("cited_url") or "").strip()
            item["cited_urls"] = [raw_u] if raw_u else []
        norm_probes.append(item)

    with site_bank_lock(workspace, sid):
        bdir = topic_bank_dir(workspace, sid)
        bdir.mkdir(parents=True, exist_ok=True)
        probe_file = safe_resolve_child(bdir, f".probe-input-{checkpoint}-{uuid.uuid4().hex[:8]}.json")
        try:
            atomic_write_text(probe_file, json.dumps(norm_probes, ensure_ascii=False, indent=2) + "\n")
            proc = _run_planner([
                sys.executable, str(pdir / "manage_topic_bank.py"),
                "record-probe",
                "--workspace", str(workspace),
                "--site", sid,
                "--month", m,
                "--checkpoint", checkpoint,
                "--probes", str(probe_file),
            ])
            if proc.returncode != 0:
                raise RuntimeError(sanitize_sensitive_text(proc.stderr.strip() or proc.stdout.strip() or "record-probe failed", workspace))
            res = sanitize_obj(json.loads(proc.stdout), workspace) if proc.stdout.strip() else {}
        finally:
            try:
                probe_file.unlink(missing_ok=True)
            except OSError:
                pass
        return {
            "ok": True,
            "result": res,
            "monthly_sheet": read_json_if_exists(bdir / "monthly-samples" / f"{m}.json", None),
        }


def _validate_http_url(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        return ""
    parsed = urllib.parse.urlparse(u)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid live URL (expected http/https): {u!r}")
    return u


def update_article_publish_state(article_dir: Path, payload: dict, *, confirmation: dict | None = None) -> dict:
    """Safely record publishing status, locked live URLs, and notes in state.json['publish']."""
    state_path = article_dir / "state.json"
    state = read_json_if_exists(state_path, None)
    if not isinstance(state, dict):
        raise FileNotFoundError("state.json not found")

    status = str(payload.get("status") or "unpublished").strip()
    if status not in ("unpublished", "scheduled", "published", "needs_refresh"):
        raise ValueError("status must be unpublished, scheduled, published, or needs_refresh")

    live_urls_in = payload.get("live_urls")
    live_urls: dict[str, str] = {}
    if isinstance(live_urls_in, dict):
        for lang, raw_u in live_urls_in.items():
            lk = str(lang or "").strip()
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,16}", lk):
                continue
            cleaned = _validate_http_url(raw_u)
            if cleaned:
                live_urls[lk] = cleaned

    existing = state.get("publish") if isinstance(state.get("publish"), dict) else {}
    # Preserve existing published_at when editing notes/URLs on an already-published article
    explicit_pub_at = str(payload.get("published_at") or "").strip()
    if explicit_pub_at:
        pub_at = explicit_pub_at
    elif existing.get("published_at"):
        pub_at = str(existing["published_at"])
    elif status == "published":
        pub_at = now_iso()
    else:
        pub_at = ""

    slug = str(state.get("slug") or article_dir.name).strip().lower()
    profile = {}
    if status == "published":
        profile = load_profile(state.get("site") or state.get("profile_id"), workspace=article_dir.parent.parent,
                               profile_path=article_profile_path(state))
    langs = state.get("languages", profile.get("languages", list(live_urls)))
    url_keys = {publish_url_key(url) for url in live_urls.values()}
    computed_slug_verified = bool(slug and langs and set(live_urls) == set(langs)
                                  and "" not in url_keys and len(url_keys) == len(langs))
    if computed_slug_verified:
        for lang, url in live_urls.items():
            parsed = urllib.parse.urlsplit(url)
            expected = resolve_expected_url(state, profile, slug, lang)
            if (not parsed.hostname or parsed.username is not None
                    or (not expected and slug not in parsed.path.strip("/").lower().split("/"))
                    or (expected and expected != url)
                    or (not expected and profile.get("site_url") and not is_first_party_url(url, profile["site_url"]))):
                computed_slug_verified = False
                break
    if status == "published" and not computed_slug_verified:
        raise ValueError("Check the live URL for every article language and the locked slug.")

    # A manual change to the recorded release invalidates any prior CMS confirmation.
    if status != existing.get("status") or live_urls != existing.get("live_urls") or pub_at != existing.get("published_at"):
        existing.pop("confirmation", None)
    if confirmation is not None:
        existing["confirmation"] = confirmation

    state["publish"] = {
        **existing,
        "status": status,
        "live_urls": live_urls,
        "published_at": pub_at,
        "slug_verified": computed_slug_verified,
        "notes": str(payload.get("notes") or "").strip()[:1000],
        "updated_at": now_iso(),
    }
    atomic_write_text(state_path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    return state["publish"]


def article_view_profile(
    state: dict, workspace: Path, profile_map: dict[str, dict] | None = None,
) -> dict | None:
    """Legacy language inference must use export's lookup, even if an override is broken."""
    pid = state.get("site") or state.get("profile_id") or ""
    try:
        if profile_map is not None and state.get("languages"):
            indexed = profile_map.get(pid)
            path = state.get("profile_path")
            if not path or (indexed and path == indexed.get("_meta", {}).get("profile_path")):
                return indexed
        return load_profile(pid, workspace=workspace, profile_path=article_profile_path(state))
    except Exception:
        return None


def article_languages(state: dict, profile: dict | None, article_dir: Path) -> tuple[list[str], list[str]]:
    """Return required and visible languages. Drafts alone cannot establish the delivery set."""
    required = state.get("languages") or (profile["languages"] if profile else [])
    if required:
        return required, required
    drafts = [lang for lang in ("zh", "en") if (article_dir / f"draft.{lang}.md").is_file()]
    return [], drafts or ["zh"]


def copy_probe_for_view(workspace: Path) -> Callable[[], dict]:
    """Run one live probe per request, only if the view contains verified articles."""
    @cache
    def probe() -> dict:
        result = probe_copy(workspace=workspace)
        if result["available"]:
            try:
                result["digest"] = sha256_file(Path(result["source"]))
            except OSError:
                result["digest"] = None
        return result
    return probe


def article_verification(
    article_dir: Path, slug: str, langs: list[str], checker_probe: Callable[[], dict],
) -> tuple[bool, bool, list[str]]:
    """Reuse export_publish_bundle._check_verified_and_fresh across every required language."""
    if slug != article_dir.name:
        return False, False, ["文章目录与 slug 不一致，请核对后重新验收。"]
    if not langs:
        return False, False, ["无法确定文章的验收语言，请检查站点配置后重新验收。"]
    reasons: list[str] = []
    all_dist_exist = True
    for lang in langs:
        hf = article_dir / "dist" / f"{slug}-{lang}.html"
        if not hf.is_file():
            all_dist_exist = False
            reasons.append(f"missing dist/{slug}-{lang}.html")
            continue
        try:
            err = _check_verified_and_fresh(article_dir, hf, lang)
        except (OSError, TypeError, ValueError, KeyError, AttributeError):
            err = f"{slug} ({lang}) 的验收记录无法读取，请核对后重新验收。"
        if err:
            reasons.append(err)
    if not reasons:
        # Only an explicit pass can be shown as ready. Export can recheck legacy drafts.
        report = read_json_if_exists(article_dir / "dist" / "verify-report.json", {})
        rows = report.get("reports") if isinstance(report, dict) else None
        if not isinstance(rows, list) or not rows or report.get("completed") is not True:
            reasons.append("旧版验收记录缺少文案检查，请重新验收。")
        elif not (checker := checker_probe()).get("digest"):
            reasons.append("请先修复文案检查技能 anti-defensive-copy。")
        elif any(not isinstance(r, dict) or r.get("copy_checker_sha256") != checker["digest"] for r in rows):
            reasons.append("文案检查版本已变更，请用当前版本重新验收。")
        elif Path(checker["source"]).name != "check_defensive_copy.py":
            # A global command may dispatch to a different implementation without
            # changing the launcher itself. Its hash alone cannot certify this draft.
            for lang in langs:
                scan = check_copy(article_dir / f"draft.{lang}.md", workspace=article_dir.parent.parent)
                if not scan["passed"]:
                    reasons.append(f"{slug} ({lang}): " + " | ".join(scan["errors"]))
    return all_dist_exist, not reasons, reasons


def get_publish_overview(workspace: Path, site_id: str = "", month: str = "") -> dict:
    """Aggregate verified-and-fresh publish readiness, live URLs, publish guides, and t0/t30 probe lift."""
    sid = validate_site_id(site_id) if (site_id and site_id != "all") else ""
    articles_root = (workspace / "articles").resolve()
    profile_map = {p["id"]: p for p in list_profiles(workspace)}
    publisher_installed = find_companion("geo-cms-publisher") is not None
    checker_probe = copy_probe_for_view(workspace)

    rows = []
    counts = {"drafting": 0, "ready_to_publish": 0, "published": 0, "total": 0}
    if articles_root.is_dir():
        for d in sorted(articles_root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not d.is_dir():
                continue
            st = read_json_if_exists(d / "state.json", None)
            if not isinstance(st, dict):
                continue
            pid = st.get("profile_id") or st.get("site") or ""
            if sid and pid != sid:
                continue
            slug = st.get("slug") or d.name
            prof = article_view_profile(st, workspace, profile_map)
            required, langs = article_languages(st, prof, d)
            dist_ready, verified_fresh, verify_reasons = article_verification(d, slug, required, checker_probe)
            if not verified_fresh and st.get("phase") == "completed":
                st["phase"] = "pending_verification"
            pub = st.get("publish") if isinstance(st.get("publish"), dict) else {}
            pub_status = pub.get("status") or "unpublished"

            if pub_status == "published":
                stage = "published"
                counts["published"] += 1
            elif verified_fresh:
                stage = "ready_to_publish"
                counts["ready_to_publish"] += 1
            else:
                stage = "drafting"
                counts["drafting"] += 1
            counts["total"] += 1

            rows.append({
                "slug": slug,
                "site": pid,
                "profile_name": st.get("profile_name") or (prof["name"] if prof else pid),
                "titles": st.get("titles") or {},
                "languages": langs,
                "publish_date": st.get("publish_date") or "",
                "phase": st.get("phase") or "initialized",
                "state_sha256": sha256_file(d / "state.json") or "",
                "dist_ready": dist_ready,
                "verify_passed": verified_fresh,
                "verify_reasons": verify_reasons[:3],
                "publish": {
                    "status": pub_status,
                    "live_urls": pub.get("live_urls") or {},
                    "published_at": pub.get("published_at") or "",
                    "slug_verified": bool(pub.get("slug_verified", False)),
                    "notes": pub.get("notes") or "",
                },
                "stage": stage,
            })

    publish_guides = {}
    profiles_root = workspace / "profiles"
    if profiles_root.is_dir():
        for pdir in sorted(profiles_root.iterdir()):
            if pdir.is_dir() and not pdir.is_symlink() and (pdir / "publish-guide.md").is_file():
                publish_guides[pdir.name] = {
                    "exists": True,
                    "rel_path": rel_workspace_path(workspace, pdir / "publish-guide.md"),
                }

    probe_site = sid or (rows[0]["site"] if rows else (next(iter(profile_map.keys()), "")))
    monthly_sheet = None
    months: list[str] = []
    active_month = ""
    if probe_site and SITE_ID_RE.fullmatch(probe_site):
        ov = get_planner_overview(workspace, probe_site, month=month)
        monthly_sheet = ov.get("monthly_sheet")
        months = ov.get("months") or []
        active_month = ov.get("active_month") or ""

    probe_default_engine = ""
    if isinstance(monthly_sheet, dict) and monthly_sheet.get("primary_engine"):
        probe_default_engine = str(monthly_sheet["primary_engine"])
    elif probe_site and probe_site in profile_map:
        p_langs = [str(x).lower() for x in (profile_map[probe_site].get("languages") or [])]
        p_market = str(profile_map[probe_site].get("market") or "").lower()
        if p_market in ("overseas", "global", "en") or (p_langs and "zh" not in p_langs):
            probe_default_engine = "gpt"
        else:
            probe_default_engine = "doubao"
    else:
        probe_default_engine = "doubao"

    return {
        "site": sid or "all",
        "probe_site": probe_site,
        "probe_default_engine": probe_default_engine,
        "publisher_installed": publisher_installed,
        "counts": counts,
        "articles": rows,
        "publish_guides": publish_guides,
        "months": months,
        "active_month": active_month,
        "monthly_sheet": monthly_sheet,
    }


class JobManager:
    """Thread-safe non-blocking background job runner with per-key idempotency locking & log redaction."""

    def __init__(self, workspace: Path | None = None, max_jobs: int = 100) -> None:
        self._workspace = workspace
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._order: list[str] = []
        self._active_keys: dict[str, str] = {}
        self._max_jobs = max_jobs

    def _snapshot(self, job: dict) -> dict:
        out = dict(job)
        if out.get("started_ts"):
            end_ts = out.get("finished_ts") or time.monotonic()
            out["elapsed_sec"] = round(max(0.0, end_ts - out["started_ts"]), 1)
        else:
            out["elapsed_sec"] = 0.0
        out.pop("started_ts", None)
        out.pop("finished_ts", None)
        return out

    def list_jobs(self, limit: int = 30) -> list[dict]:
        with self._lock:
            ids = list(reversed(self._order[-limit:]))
            return [self._snapshot(self._jobs[jid]) for jid in ids if jid in self._jobs]

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j["status"] in ("queued", "running"))

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            j = self._jobs.get(job_id)
            return self._snapshot(j) if j else None

    def start(self, key: str, kind: str, site: str, label: str, runner) -> tuple[dict, bool]:
        with self._lock:
            existing_id = self._active_keys.get(key)
            if existing_id and existing_id in self._jobs:
                existing = self._jobs[existing_id]
                if existing["status"] in ("queued", "running"):
                    return self._snapshot(existing), False

            jid = f"job-{uuid.uuid4().hex[:10]}"
            job = {
                "id": jid,
                "key": key,
                "kind": kind,
                "site": site,
                "label": label,
                "status": "queued",
                "stage": "排队中",
                "log_tail": [],
                "result": None,
                "error": "",
                "created_at": now_iso(),
                "finished_at": "",
                "started_ts": time.monotonic(),
                "finished_ts": None,
            }
            self._jobs[jid] = job
            self._order.append(jid)
            self._active_keys[key] = jid
            while len(self._order) > self._max_jobs:
                old = self._order.pop(0)
                if old in self._jobs and self._jobs[old]["status"] not in ("queued", "running"):
                    self._jobs.pop(old, None)

        def _update(stage: str | None = None, log_line: str | None = None) -> None:
            with self._lock:
                if stage is not None:
                    job["stage"] = sanitize_sensitive_text(stage, self._workspace)
                if log_line:
                    clean = sanitize_sensitive_text(log_line, self._workspace).strip()
                    if clean:
                        job["log_tail"].append(clean[:300])
                        if len(job["log_tail"]) > 60:
                            job["log_tail"] = job["log_tail"][-60:]

        def _worker() -> None:
            with self._lock:
                job["status"] = "running"
                job["stage"] = "执行中"
            try:
                res = runner(_update)
                safe_res = sanitize_obj(res, self._workspace)
                with self._lock:
                    job["status"] = "done"
                    job["stage"] = "已完成"
                    job["result"] = safe_res
                    job["finished_at"] = now_iso()
                    job["finished_ts"] = time.monotonic()
            except Exception as exc:  # noqa: BLE001
                msg = sanitize_sensitive_text(str(exc), self._workspace)
                with self._lock:
                    job["status"] = "failed"
                    job["stage"] = "执行失败"
                    job["error"] = msg[:1200]
                    job["finished_at"] = now_iso()
                    job["finished_ts"] = time.monotonic()
            finally:
                with self._lock:
                    if self._active_keys.get(key) == jid:
                        self._active_keys.pop(key, None)

        threading.Thread(target=_worker, daemon=True).start()
        return self.get(jid), True  # type: ignore[return-value]


def run_cli_streaming(cmd: list[str], update_cb, timeout: int = 300) -> tuple[int, str, str]:
    """Run a child CLI process while streaming stderr lines into the job log tail."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_factory_env(),
        **windows_no_window_kwargs(),
    )
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    def _drain(stream, bucket: list[str], push_log: bool) -> None:
        if stream is None:
            return
        for line in stream:
            bucket.append(line)
            if push_log:
                update_cb(log_line=line)

    t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks, False), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks, True), daemon=True)
    t_out.start()
    t_err.start()
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
        raise RuntimeError(f"Command timed out after {timeout}s")
    finally:
        t_out.join(timeout=2)
        t_err.join(timeout=2)
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass
        if proc.stderr is not None:
            try:
                proc.stderr.close()
            except OSError:
                pass
    return rc, "".join(stdout_chunks), "".join(stderr_chunks)


def start_scoring_job(
    jobs: JobManager,
    workspace: Path,
    payload: dict,
) -> tuple[dict, bool]:
    """Normalize candidate input, reserve deduped job BEFORE writing files, and launch score_candidates.py."""
    sid = validate_site_id(payload.get("site") or "")
    assert_profile_sandboxed(workspace, sid)
    stage = str(payload.get("stage") or "questions").strip()
    if stage not in ("questions", "titles"):
        raise ValueError("stage must be questions or titles")
    market = str(payload.get("market") or "cn").strip()
    if market not in ("cn", "global"):
        raise ValueError("market must be cn or global")
    mode = str(payload.get("mode") or "gateway").strip()
    if mode not in ("gateway", "prompt-only"):
        raise ValueError("mode must be gateway or prompt-only")

    pdir = find_planner_scripts_dir()
    if not pdir:
        raise RuntimeError("geo-topic-planner skill not installed")

    candidates = _normalize_score_candidates_input(payload, stage)
    if not candidates:
        raise ValueError("At least 1 candidate question/title is required")

    top_k = parse_bounded_int(payload.get("top_k"), 20, 1, 100, "top_k")
    max_per_dim = parse_bounded_int(payload.get("max_per_dimension"), 0, 0, 50, "max_per_dimension")
    batch_size = parse_bounded_int(payload.get("batch_size"), 10, 1, 40, "batch_size")
    include_covered = bool(payload.get("include_covered", False))

    # Deterministic dedup key covering normalized candidates and scoring options
    sig_payload = json.dumps({
        "site": sid,
        "stage": stage,
        "market": market,
        "mode": mode,
        "top_k": top_k,
        "max_per_dim": max_per_dim,
        "batch_size": batch_size,
        "include_covered": include_covered,
        "candidates": candidates,
    }, ensure_ascii=False, sort_keys=True)
    sig_hash = hashlib.sha256(sig_payload.encode("utf-8")).hexdigest()[:16]
    dedup_key = f"score:{sid}:{stage}:{market}:{mode}:{sig_hash}"
    label = f"评审打分 ({sid} · {stage} · {market.upper()} · {len(candidates)} 条)"

    def _run(update_cb):
        # Create unique run directory and write candidates.json ONLY inside the reserved job
        bdir = topic_bank_dir(workspace, sid)
        run_id = f"{stage}-{market}-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        run_dir = safe_resolve_child(bdir, "runs", run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        input_path = run_dir / "candidates.json"
        atomic_write_text(
            input_path,
            json.dumps({"site": sid, "stage": stage, "candidates": candidates}, ensure_ascii=False, indent=2) + "\n",
        )

        update_cb(stage=f"调用 {market.upper()} 评审团评分 ({len(candidates)} 条)…", log_line=f"Run ID: {run_id}")
        cmd = [
            sys.executable, str(pdir / "score_candidates.py"),
            "--workspace", str(workspace),
            "--site", sid,
            "--stage", stage,
            "--input", str(input_path),
            "--market", market,
            "--mode", mode,
            "--batch-size", str(batch_size),
            "--top-k", str(top_k),
            "--out-dir", str(run_dir),
        ]
        if max_per_dim > 0:
            cmd.extend(["--max-per-dimension", str(max_per_dim)])
        if include_covered:
            cmd.append("--include-covered")
        rc, out, err = run_cli_streaming(cmd, update_cb, timeout=360)
        if rc != 0:
            raise RuntimeError(sanitize_sensitive_text(err.strip() or out.strip() or f"score_candidates exited with {rc}", workspace))
        if mode == "prompt-only":
            prompts = sorted(str(p.relative_to(run_dir)) for p in run_dir.rglob("*prompt*.md"))
            return {
                "run_id": run_id,
                "mode": "prompt-only",
                "run_rel_dir": rel_workspace_path(workspace, run_dir),
                "prompt_files": prompts,
            }
        scored_path = run_dir / "scored.json"
        scored = read_json_if_exists(scored_path, {})
        if not isinstance(scored, dict) or not scored:
            raise RuntimeError(sanitize_sensitive_text(err.strip() or "score_candidates produced no scored.json", workspace))
        run_status = str(scored.get("status") or "ok").lower()
        if run_status in ("error", "failed"):
            raise RuntimeError(sanitize_sensitive_text(err.strip() or f"Scoring failed with status={run_status}", workspace))
        safe_run = _allowlisted_run_payload(run_id, scored, workspace)
        return {
            "run_id": run_id,
            "mode": mode,
            "status": safe_run["status"],
            "selected_count": len(safe_run["selected"]),
            "vetoed_count": len(safe_run["vetoed"]),
            "scored": safe_run,
        }

    return jobs.start(dedup_key, "planner_score", sid, label, _run)


def _make_candidate_row(
    cid: str,
    stage: str,
    text: str,
    dim: str = "",
    cluster: str = "",
    purpose: str = "",
    en_title: str = "",
    source_question: str = "",
    extra: dict | None = None,
) -> dict:
    # Preserve upstream contract fields (slug, kb_files, kb_evidence_anchor, target_audience, pillar, etc.)
    row = dict(extra) if isinstance(extra, dict) else {}
    row.update({
        "id": cid,
        "text": text,
        "dimension": dim,
        "intent_cluster": cluster or str(row.get("intent_cluster") or row.get("pillar") or ""),
        "purpose": purpose or str(row.get("purpose") or row.get("core_purpose") or ""),
        "core_purpose": purpose or str(row.get("core_purpose") or row.get("purpose") or ""),
        "en_title": en_title or str(row.get("en_title") or ""),
        "source_question": source_question or str(row.get("source_question") or ""),
    })
    if stage == "questions":
        row["question"] = text
    else:
        row["title"] = text
    return row


def _normalize_score_candidates_input(payload: dict, stage: str) -> list[dict]:
    items = payload.get("candidates")
    out: list[dict] = []
    if isinstance(items, list) and items:
        for idx, row in enumerate(items, start=1):
            if isinstance(row, str):
                txt = row.strip()
                if not txt:
                    continue
                prefix = "Q" if stage == "questions" else "T"
                out.append(_make_candidate_row(f"{prefix}{idx:03d}", stage, txt))
            elif isinstance(row, dict):
                txt = str(row.get("text") or row.get("question") or row.get("title") or "").strip()
                if not txt:
                    continue
                prefix = "Q" if stage == "questions" else "T"
                cid = str(row.get("id") or f"{prefix}{idx:03d}").strip()
                dim = normalize_dimension(row.get("dimension"))
                out.append(_make_candidate_row(
                    cid,
                    stage,
                    txt,
                    dim=dim,
                    cluster=str(row.get("intent_cluster") or row.get("cluster") or row.get("pillar") or "").strip(),
                    purpose=str(row.get("core_purpose") or row.get("purpose") or "").strip(),
                    en_title=str(row.get("en_title") or row.get("english_title") or "").strip(),
                    source_question=str(row.get("source_question") or "").strip(),
                    extra=row,
                ))
        return out

    raw_text = str(payload.get("raw_text") or "").strip()
    if raw_text:
        prefix = "Q" if stage == "questions" else "T"
        seq = 1
        for line in raw_text.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = [p.strip() for p in s.split("|")]
            dim = ""
            txt = ""
            purpose = ""
            en_title = ""
            if len(parts) >= 2 and normalize_dimension(parts[0]):
                dim = normalize_dimension(parts[0])
                txt = parts[1]
                purpose = parts[2] if len(parts) >= 3 else ""
                en_title = parts[3] if len(parts) >= 4 else ""
            elif len(parts) >= 2:
                txt = parts[0]
                purpose = parts[1]
                en_title = parts[2] if len(parts) >= 3 else ""
            else:
                m = re.match(r"^(D[1-7])[\s:：\-]+(.+)$", s, flags=re.IGNORECASE)
                if m:
                    dim = m.group(1).upper()
                    txt = m.group(2).strip()
                else:
                    txt = re.sub(r"^\s*(?:[-*+]|\d+[.)、])\s*", "", s).strip()
            if txt:
                out.append(_make_candidate_row(f"{prefix}{seq:03d}", stage, txt, dim=dim, purpose=purpose, en_title=en_title))
                seq += 1
        return out

    if payload.get("content_base64"):
        raw = base64.b64decode(str(payload["content_base64"]))
        parsed = parse_topic_import_bytes(str(payload.get("filename") or "candidates.md"), raw)
        return [
            _make_candidate_row(
                item["id"],
                stage,
                item["text"],
                dim=item.get("dimension", ""),
                cluster=item.get("intent_cluster", ""),
                extra=item,
            )
            for item in parsed
        ]
    return []


def start_sitemap_sync_job(jobs: JobManager, workspace: Path, site_id: str) -> tuple[dict, bool]:
    sid = validate_site_id(site_id)
    assert_profile_sandboxed(workspace, sid)
    script = SCRIPTS_DIR / "sync_sitemap.py"
    if not script.is_file():
        raise RuntimeError("sync_sitemap.py not found")
    label = f"同步线上 Sitemap ({sid})"

    def _run(update_cb):
        assert_profile_sandboxed(workspace, sid)
        update_cb(stage=f"拉取 {sid} 线上 sitemap.xml…")
        rc, out, err = run_cli_streaming(
            [sys.executable, str(script), "--workspace", str(workspace), "--site", sid],
            update_cb,
            timeout=120,
        )
        if rc != 0:
            raise RuntimeError(sanitize_sensitive_text(err.strip() or out.strip() or f"sync_sitemap exited with {rc}", workspace))
        try:
            return sanitize_obj(json.loads(out), workspace)
        except json.JSONDecodeError:
            return {"ok": True, "output": sanitize_sensitive_text(out.strip()[:1000], workspace)}

    return jobs.start(f"sitemap:{sid}", "sync_sitemap", sid, label, _run)
