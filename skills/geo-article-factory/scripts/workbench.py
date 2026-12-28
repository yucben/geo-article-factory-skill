#!/usr/bin/env python3
"""Generic Profile-Driven Companion Local Workbench for geo-article-factory-skill.

Zero external Python dependencies (Python 3.9+ stdlib only).
Security invariants:
- Binds strictly to 127.0.0.1.
- Enforces Host allowlist, Origin/Sec-Fetch-Site checks, and per-session CSRF token on writes.
- Enforces path sandboxing inside <workspace>/articles/<slug>, profiles/, and knowledge-bases/.
- Uses atomic writes (temp file + os.replace) and SHA-256 optimistic locking (409 on conflict).
- Delegates initialization, profiling, scoring, HTML compilation, and verification to canonical scripts.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import csv
from datetime import datetime
import hashlib
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable
from urllib.parse import parse_qs, unquote, urlparse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
import zipfile

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
UI_DIR = SCRIPTS_DIR / "workbench_ui"
sys.path.insert(0, str(SCRIPTS_DIR))
from audit_helpers import ALLOWED_IMAGE_EXTS, inspect_markdown, is_upload_filename  # noqa: E402
from copy_check import check_copy  # noqa: E402
from doctor import install_node_deps, probe_readiness  # noqa: E402
from export_publish_bundle import _check_verified_and_fresh, export_bundle  # noqa: E402
from profile_loader import GEO_AUDIENCES, LAYOUTS, PROFILE_ID_RE, list_profiles, list_profiles_with_errors, load_profile, resolve_site_local_hooks  # noqa: E402
from runtime_env import configure_utf8_stdio, detached_popen_kwargs, run_utf8, utf8_env, windows_no_window_kwargs  # noqa: E402
from version_check import check_for_update  # noqa: E402
from verify_html import review_status  # noqa: E402
import workbench_planner as wp  # noqa: E402

configure_utf8_stdio()

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,95}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ALLOWED_KB_EXTS = {".md", ".markdown", ".txt"}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_KB_BYTES = 15 * 1024 * 1024
MAX_JSON_BODY = 35 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED_BYTES = 40 * 1024 * 1024
# Bump when a viewer requires different behavior from a running Python process.
WORKBENCH_API_VERSION = 2

_ARTICLE_LOCKS_GUARD = threading.Lock()
_ARTICLE_LOCKS: dict[str, threading.Lock] = {}

WORKBENCH_HTML_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'self'"
)
SVG_SANDBOX_CSP = "sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'"


@contextmanager
def _article_write_lock(article_dir: Path):
    """Serialize per-article optimistic-lock check + atomic write across threads and processes."""
    key = str(article_dir.resolve())
    with _ARTICLE_LOCKS_GUARD:
        tlock = _ARTICLE_LOCKS.setdefault(key, threading.Lock())
    lock_path = article_dir / ".article.lock"
    with tlock:
        fh = lock_path.open("a+b")
        try:
            if os.name == "nt" and msvcrt is not None:
                fh.seek(0)
                if fh.tell() == 0:
                    fh.write(b"0")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            elif fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                if os.name == "nt" and msvcrt is not None:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                elif fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            finally:
                fh.close()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    return sha256_bytes(path.read_bytes())


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def safe_resolve_child(base_dir: Path, *parts: str) -> Path:
    base = base_dir.resolve()
    target = (base.joinpath(*parts)).resolve()
    if target != base and not target.is_relative_to(base):
        raise ValueError("Path escapes allowed workspace sandbox")
    return target


def sanitize_filename(name: str) -> str:
    base = Path(name).name.strip()
    stem = re.sub(r"[^a-zA-Z0-9._-]+", "-", Path(base).stem).strip("-.") or "asset"
    ext = Path(base).suffix.lower()
    if ext == ".jfif":
        ext = ".jpg"
    if ext not in ALLOWED_IMAGE_EXTS:
        raise ValueError(f"Unsupported image extension: {ext or '(none)'}")
    return f"{stem[:80]}{ext}"


def _prepare_upload(raw: bytes, filename: str, final_name: str) -> bytes:
    if Path(filename).suffix == ".svg":
        try:
            root = ET.fromstring(raw.decode("utf-8-sig"))
        except (ET.ParseError, LookupError) as exc:
            raise ValueError("请上传有效的 SVG 图片。") from exc
        if root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
            raise ValueError("请上传有效的 SVG 图片。")
        return raw

    with tempfile.TemporaryDirectory(prefix="geo-upload-") as tmp:
        src = Path(tmp) / ("input" + Path(filename).suffix)
        dst = Path(tmp) / ("output" + Path(final_name).suffix)
        src.write_bytes(raw)
        try:
            proc = run_utf8(
                ["node", str(SCRIPTS_DIR / "asset_tool.mjs"), "prepare-upload",
                 "--input", str(src), "--output", str(dst)], cwd=SCRIPTS_DIR, timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError("图片处理失败，请检查 Node.js 和 sharp 后重试。") from exc
        if proc.returncode or not dst.is_file() or not dst.stat().st_size:
            raise ValueError("图片处理失败，请检查图片内容、扩展名和 sharp 安装。")
        return dst.read_bytes()


def _upload_target(assets: Path, name: str) -> Path:
    if not is_upload_filename(name):
        raise ValueError("请检查清单中的图片文件名。")
    path = assets / name
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("请选择普通图片文件。")
    return path


def _save_asset_upload(d: Path, body: dict, filename: str, raw: bytes) -> tuple[str, int]:
    """Called under the same article lock as manifest and draft edits."""
    assets = d / "assets"
    mp = assets / "manifest.json"
    archive = assets / "raw"
    def check_paths():
        if any(p.is_symlink() or p.resolve() != p for p in (assets, archive, mp)):
            raise ValueError("Assets directory escapes article sandbox")

    check_paths()
    original = mp.read_bytes() if mp.exists() else None
    current_sha = sha256_bytes(original) if original is not None else ""
    if body.get("base_sha256", current_sha) != current_sha:
        raise FileExistsError("图片清单已更新，请刷新后重试。")
    manifest = (json.loads(original, parse_float=_finite_float, parse_constant=_finite_float)
                if original is not None else {"images": []})
    images = manifest.get("images") if isinstance(manifest, dict) else None
    if not isinstance(images, list) or any(not isinstance(item, dict) for item in images):
        raise ValueError("请检查 assets/manifest.json 的图片清单。")

    slot_id = str(body.get("slot_id") or "").strip()
    lang = str(body.get("lang_slot") or "zh").strip()
    if lang not in ("zh", "en"):
        raise ValueError("Invalid lang_slot")
    matches = [item for item in images if slot_id and item.get("id") == slot_id]
    if len(matches) > 1:
        raise ValueError("图片槽位 ID 重复，请先检查清单。")
    entry = matches[0] if matches else None
    field = "file_en" if lang == "en" and entry and entry.get("file_en") else "file"
    old_name = entry.get(field) if entry else None
    final_name = filename
    if old_name:
        old_path = _upload_target(assets, old_name)
        # Raster substitutions retain the reviewed path. Switching to/from SVG
        # changes review-visible content and must remain a distinct draft edit.
        svg_switch = (old_path.suffix.lower() == ".svg") != filename.endswith(".svg")
        final_name = old_path.with_suffix(Path(filename).suffix).name if svg_switch else old_name
    target = _upload_target(assets, final_name)
    for item in images:
        for key in ("file", "file_en"):
            name = item.get(key)
            if not name:
                continue
            if not isinstance(name, str):
                raise ValueError("请检查清单中的图片文件名。")
            if name.casefold() != final_name.casefold():
                continue
            if item is not entry:
                raise ValueError("该文件名已分配给其他图片槽位。")
            if key != field and name != old_name:
                raise ValueError("该文件名已分配给另一语言的图片。")
    if entry is None:
        new_id = slot_id or Path(final_name).stem
        if any(item.get("id") == new_id for item in images):
            raise ValueError("该图片 ID 已存在，请选择对应槽位。")
        entry = {
            "id": new_id, "role": "cover" if not images else "scene",
            **{key: body.get(key, "") for key in ("alt_zh", "alt_en", "caption_zh", "caption_en")},
        }
        images.append(entry)
    entry[field] = final_name
    entry["source"] = "human_upload"

    edits = []
    if old_name and old_name != final_name:
        # Changing SVG content is an editorial change. Only rewrite simple,
        # unambiguous image destinations. Leave reference definitions to the editor.
        pattern = re.compile(r"(?<=\]\()assets/" + re.escape(old_name) + r"(?=[\s)])")
        for lg in ("zh", "en"):
            dp = d / f"draft.{lg}.md"
            if dp.is_symlink():
                raise ValueError("请检查草稿路径。")
            if not dp.is_file():
                continue
            before = dp.read_bytes()
            text = before.decode("utf-8")
            if "![" not in text:
                continue
            srcs = [img["src"] for img in inspect_markdown(text)["images"]]
            count = srcs.count(f"assets/{old_name}")
            if not count and old_name not in srcs:
                continue
            updated, changed = pattern.subn(f"assets/{final_name}", text)
            remaining = [img["src"] for img in inspect_markdown(updated)["images"]]
            if changed != count or old_name in remaining or f"assets/{old_name}" in remaining:
                raise ValueError(f"请先将 {dp.name} 中的图片改成直接引用 ![](assets/{old_name})，再切换 SVG。")
            edits.append((dp, before, updated))

    previous = target.read_bytes() if target.is_file() else None
    data = _prepare_upload(raw, filename, final_name)
    check_paths()
    _upload_target(assets, final_name)
    previous_sha = sha256_bytes(previous) if previous is not None else None
    if (sha256_file(mp) or "") != current_sha or sha256_file(target) != previous_sha:
        raise FileExistsError("图片或清单已更新，请刷新后重试。")

    ts = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(5)
    entry["raw_archive_en" if field == "file_en" else "raw_archive"] = f"assets/raw/{ts}-{filename}"
    atomic_write_bytes(archive / f"{ts}-{filename}", raw)
    if previous is not None:
        atomic_write_bytes(archive / f"backup-{ts}-{final_name}", previous)
    atomic_write_bytes(target, data)
    written = []
    try:
        for dp, before, updated in edits:
            if dp.is_symlink() or dp.read_bytes() != before:
                raise FileExistsError("草稿已更新，请刷新后重试。")
            atomic_write_text(dp, updated)
            written.append((dp, before))
        atomic_write_text(mp, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    except (OSError, ValueError):
        for dp, before in reversed(written):
            atomic_write_bytes(dp, before)
        if previous is None:
            target.unlink(missing_ok=True)
        else:
            atomic_write_bytes(target, previous)
        raise
    return final_name, len(data)


def sanitize_kb_filename(name: str) -> str:
    base = Path(name).name.strip()
    ext = Path(base).suffix.lower()
    if ext not in ALLOWED_KB_EXTS:
        raise ValueError(f"Unsupported knowledge base extension: {ext or '(none)'} (use .md, .markdown, or .txt)")
    # Keep CJK + safe ASCII characters for readable Chinese/English KB filenames
    stem = re.sub(r"[^\w\u4e00-\u9fff.-]+", "-", Path(base).stem).strip("-.") or "knowledge-base"
    return f"{stem[:80]}{ext}"


def make_slug_from_title(title: str, en_title: str = "", rank: str = "") -> str:
    prefix = f"{int(rank):02d}-" if rank.isdigit() else ""
    source = en_title.strip() or title.strip()
    ascii_part = re.sub(r"[^a-z0-9]+", "-", source.lower()).strip("-")
    if len(ascii_part) < 3:
        ascii_part = f"article-{datetime.now().strftime('%m%d-%H%M')}"
    slug = f"{prefix}{ascii_part}"[:72].strip("-")
    if not SLUG_RE.fullmatch(slug):
        slug = f"geo-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    return slug


def parse_title_bank_bytes(filename: str, raw: bytes) -> list[dict]:
    ext = Path(filename).suffix.lower()
    rows: list[list[str]] = []
    if ext == ".csv":
        text = raw.decode("utf-8-sig", errors="replace")
        rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
    elif ext == ".xlsx":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            total_uncompressed = sum(info.file_size for info in z.infolist())
            if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
                raise ValueError(f"Uncompressed .xlsx exceeds {MAX_XLSX_UNCOMPRESSED_BYTES} byte safety limit")
            ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            sst: list[str] = []
            if "xl/sharedStrings.xml" in z.namelist():
                sst_root = ET.fromstring(z.read("xl/sharedStrings.xml"))
                for si in sst_root.findall("s:si", ns):
                    sst.append("".join(t.text or "" for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))
            sheet_name = "xl/worksheets/sheet1.xml"
            if sheet_name not in z.namelist():
                candidates = sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
                if not candidates:
                    raise ValueError("No worksheet found inside .xlsx file")
                sheet_name = candidates[0]
            sroot = ET.fromstring(z.read(sheet_name))
            col_maps: list[dict[str, str]] = []
            all_cols: list[str] = []
            for row in sroot.findall(".//s:sheetData/s:row", ns):
                rmap: dict[str, str] = {}
                for c in row.findall("s:c", ns):
                    ref = c.attrib.get("r", "")
                    col = "".join(ch for ch in ref if ch.isalpha())
                    t, v, isel = c.attrib.get("t"), c.find("s:v", ns), c.find("s:is", ns)
                    if t == "s" and v is not None and v.text is not None:
                        val = sst[int(v.text)]
                    elif t == "inlineStr" and isel is not None:
                        val = "".join(x.text or "" for x in isel.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t"))
                    elif v is not None and v.text is not None:
                        val = v.text
                    else:
                        val = ""
                    val = val.strip()
                    if col:
                        rmap[col] = val
                        if col not in all_cols:
                            all_cols.append(col)
                if any(rmap.values()):
                    col_maps.append(rmap)
            all_cols.sort(key=lambda s: (len(s), s))
            rows = [[rm.get(col, "") for col in all_cols] for rm in col_maps]
    else:
        raise ValueError("Only .xlsx and .csv title bank files are supported")

    if not rows:
        return []

    hdr_idx = 0
    for i, r in enumerate(rows[:15]):
        non_empty = [c for c in r if c]
        if len(non_empty) >= 2 and any(("标题" in c or "title" in c.lower() or "问题" in c) for c in non_empty):
            hdr_idx = i
            break
    headers = rows[hdr_idx]

    def find_col(pred) -> int | None:
        for idx, h in enumerate(headers):
            if pred(h, h.lower()):
                return idx
        return None

    col_rank = find_col(lambda h, l: "排名" in h or "序号" in h or l in ("rank", "no", "id", "#"))
    col_zh = find_col(lambda h, l: ("规划标题" in h) or ("标题" in h and "英文" not in h and "english" not in l) or l in ("title", "zh_title"))
    col_en = find_col(lambda h, l: "英文" in h or "english" in l or l == "en_title")
    col_purpose = find_col(lambda h, l: "目的" in h or "定位" in h or "意图" in h or "purpose" in l or "intent" in l)
    col_status = find_col(lambda h, l: "状态" in h or "status" in l)
    col_safety = find_col(lambda h, l: "合规" in h or "安全" in h or "note" in l)
    if col_zh is None:
        col_zh = 0

    items: list[dict] = []
    for r in rows[hdr_idx + 1:]:
        def get(idx: int | None) -> str:
            return r[idx].strip() if idx is not None and idx < len(r) else ""

        title = get(col_zh).strip("《》 ")
        if not title or "平均分" in title or "汇总" in title or "总计" in title:
            continue
        rank = get(col_rank)
        en_title = get(col_en)
        purpose = get(col_purpose)
        status = get(col_status) or "未开始"
        safety = get(col_safety)
        items.append({
            "rank": rank,
            "title": title,
            "en_title": en_title,
            "purpose": purpose,
            "status": status,
            "safety_note": safety,
            "suggested_slug": make_slug_from_title(title, en_title, rank),
        })
    return items


def workbench_readiness(workspace: Path) -> dict:
    """Keep the UI's field names while using the same offline checks as setup."""
    report = probe_readiness(workspace)
    node = report["node"]
    return {
        "installation_complete": report["installation_complete"],
        "preview_ready": report["preview_ready"],
        "python_ok": report["python"]["ok"],
        "missing_skills": report["missing_skills"],
        "skills": report["skills"],
        "check_defensive_copy_available": report["check_defensive_copy"],
        "copy_status": report["copy_check"]["status"],
        "companion_planner_installed": report["companion_planner_installed"],
        "companion_publisher_installed": report["companion_publisher_installed"],
        "node_available": node["ok_for_build"],
        "sharp_ok": node["sharp_ok"],
        "markdown_it_ok": node["markdown_it_ok"],
    }


def compute_article_revision(article_dir: Path) -> str:
    h = hashlib.sha256()
    watched = [
        article_dir / "state.json",
        article_dir / "fact-sheet.md",
        article_dir / "draft.zh.md",
        article_dir / "draft.en.md",
        article_dir / "assets" / "manifest.json",
        article_dir / "reviews" / "score-history.json",
        article_dir / "dist" / "verify-report.json",
        article_dir / "dist" / "build-manifest.json",
        article_dir / "preview" / "build-manifest.json",
    ]
    for p in watched:
        if p.is_file():
            st = p.stat()
            h.update(f"{p.name}:{st.st_mtime_ns}:{st.st_size};".encode())
    assets_dir = article_dir / "assets"
    if assets_dir.is_dir():
        for p in sorted(assets_dir.iterdir()):
            if p.is_file():
                st = p.stat()
                h.update(f"asset/{p.name}:{st.st_mtime_ns}:{st.st_size};".encode())
    return h.hexdigest()[:16]


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite numbers cannot be represented in JSON.")
    return number


def read_json_if_exists(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"), parse_float=_finite_float, parse_constant=_finite_float)
    except (ValueError, OSError):
        return default


def list_workspace_kbs(workspace: Path) -> list[dict]:
    items: list[dict] = []
    seen: set[str] = set()
    kb_dir = workspace / "knowledge-bases"
    if kb_dir.is_dir():
        for p in sorted(kb_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file() and p.suffix.lower() in ALLOWED_KB_EXTS:
                rp = str(p.resolve())
                seen.add(rp)
                items.append({"name": p.name, "path": rp, "bytes": p.stat().st_size, "source": "workspace"})
    # Also include valid default_kb files and project knowledge-base/ folders referenced by profiles
    for prof in list_profiles(workspace):
        dkb = prof.get("default_kb") or ""
        if dkb and Path(dkb).is_file():
            rp = str(Path(dkb).resolve())
            if rp not in seen:
                seen.add(rp)
                p = Path(rp)
                items.append({"name": p.name, "path": rp, "bytes": p.stat().st_size, "source": f"profile:{prof['id']}"})
        p_kb_dir = prof.get("_meta", {}).get("kb_dir") or ""
        if p_kb_dir and Path(p_kb_dir).is_dir():
            for p in sorted(Path(p_kb_dir).iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
                if p.is_file() and p.suffix.lower() in ALLOWED_KB_EXTS:
                    rp = str(p.resolve())
                    if rp not in seen:
                        seen.add(rp)
                        items.append({"name": p.name, "path": rp, "bytes": p.stat().st_size, "source": f"project:{prof['id']}"})
    return items


def enrich_profiles_with_kb_info(profiles: list[dict]) -> list[dict]:
    enriched: list[dict] = []
    for prof in profiles:
        copy_p = dict(prof)
        dkb = str(prof.get("default_kb") or "").strip()
        if dkb:
            p = Path(dkb).expanduser()
            if p.is_file():
                mtime = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
                copy_p["default_kb_info"] = {"name": p.name, "path": str(p.resolve()), "mtime": mtime, "exists": True}
            else:
                copy_p["default_kb_info"] = {"name": p.name, "path": dkb, "mtime": "", "exists": False}
        else:
            copy_p["default_kb_info"] = None
        enriched.append(copy_p)
    return enriched


def build_agent_kickoff_prompt(state: dict, article_dir: Path) -> str:
    pid = state.get("profile_id") or state.get("site") or ""
    title = state.get("titles", {}).get("zh") or state.get("titles", {}).get("en") or ""
    en_title = state.get("titles", {}).get("en", "")
    kbs = state.get("knowledge_bases") or []
    kb_str = " / ".join(kbs) if kbs else "<填入知识库路径>"
    lines = [
        "请使用 geo-article-factory Skill 执行本文 Phase 1（已初始化工作区，直接读取 brief.md 与对应站点 Profile 推进）：",
        f"工作区目录：{article_dir}",
        f"站点 Profile：{pid}（{state.get('profile_name') or pid}）",
        f"知识库文件：{kb_str}",
        f"文章的标题：《{title}》",
    ]
    if en_title and en_title != title:
        lines.append(f"英文标题：{en_title}")
    lines.append(f"发布日期：{state.get('publish_date', '')}")
    lines.append(f"文章的核心目的（AI 引用定位 + 转化意图）：{state.get('purpose', '')}")
    lines.append("盲评前先写 assets/manifest.json 和 assets/image-brief.md。各语言正文用独立段落引用 ![](assets/cover.webp)，在清单里写好对应语言的 Alt 和图注，完成 SVG。照片可稍后按原文件名补齐。")
    lines.append("可随时生成本地预览。补图后用 verify_html.py --review-status 核对各语言盲评记录，保留有效结果，重新编译并验收。")
    lines.append("内链要求：正文核心论据处自然穿插 3–6 条当前站点白名单内链（用具体描述性锚文本支撑论点，严禁编造 URL），文末 CTA 附 1–2 条转化链接。")
    return "\n".join(lines)


def read_score_history(article_dir: Path) -> list[dict]:
    history = read_json_if_exists(article_dir / "reviews" / "score-history.json", [])
    if not isinstance(history, list):
        return []
    return [row for row in history if isinstance(row, dict) and isinstance(row.get("lang", "zh"), str)]


def current_verification(
    article_dir: Path, slug: str, langs: list[str], state: dict, checker_probe: Callable[[], dict],
) -> dict | None:
    """Reflect stale or pre-upgrade results in the view without editing the article."""
    report = read_json_if_exists(article_dir / "dist" / "verify-report.json", None)
    if isinstance(report, dict):
        if report.get("completed") is True:
            _, current, reasons = wp.article_verification(article_dir, slug, langs, checker_probe)
            if current:
                return report
            report["reasons"] = reasons
        report["completed"] = False
    if state.get("phase") == "completed":
        state["phase"] = "pending_verification"
    return report if isinstance(report, dict) else None


def build_article_summary(
    article_dir: Path, profile_map: dict[str, dict], checker_probe: Callable[[], dict],
) -> dict | None:
    state = read_json_if_exists(article_dir / "state.json", None)
    if not isinstance(state, dict):
        return None
    slug = state.get("slug") or article_dir.name
    pid = state.get("profile_id") or state.get("site") or ""
    prof = wp.article_view_profile(state, article_dir.parent.parent, profile_map)
    history = read_score_history(article_dir)
    latest_scores: dict[str, dict] = {}
    for row in history:
        lang = row.get("lang", "zh")
        latest_scores[lang] = {
            "round": row.get("round"),
            "mean_score": row.get("mean_score"),
            "decision": row.get("decision"),
            "min_factual_fidelity": row.get("min_factual_fidelity"),
        }
    manifest = read_json_if_exists(article_dir / "assets" / "manifest.json", {"images": []})
    images = manifest.get("images") or []
    missing_assets = 0
    for img in images:
        f = img.get("file", "")
        if f and not (article_dir / "assets" / f).is_file():
            missing_assets += 1
        fe = img.get("file_en", "")
        if fe and not (article_dir / "assets" / fe).is_file():
            missing_assets += 1

    required, langs = wp.article_languages(state, prof, article_dir)
    verify = current_verification(article_dir, slug, required, state, checker_probe)
    dist_files = [
        {"lang": l, "exists": (article_dir / "dist" / f"{slug}-{l}.html").is_file(),
         "bytes": (article_dir / "dist" / f"{slug}-{l}.html").stat().st_size if (article_dir / "dist" / f"{slug}-{l}.html").is_file() else 0}
        for l in langs
    ]
    pub = state.get("publish") if isinstance(state.get("publish"), dict) else {}
    return {
        "slug": slug,
        "site": pid,
        "profile_id": pid,
        "profile_name": state.get("profile_name") or (prof["name"] if prof else pid),
        "phase": state.get("phase", "initialized"),
        "publish_date": state.get("publish_date", ""),
        "languages": langs,
        "titles": state.get("titles", {}),
        "latest_scores": latest_scores,
        "image_slot_count": len(images),
        "missing_assets_count": missing_assets,
        "dist_files": dist_files,
        "verify_passed": verify["completed"] if verify else None,
        "publish": {
            "status": pub.get("status") or "unpublished",
            "live_urls": pub.get("live_urls") or {},
            "published_at": pub.get("published_at") or "",
        },
        "revision": compute_article_revision(article_dir),
        "created_at": state.get("created_at", ""),
    }


def preview_is_current(article_dir: Path, lang: str, manifest: dict | None, state: dict, title: str) -> bool:
    if not (article_dir / "preview" / f"preview-{lang}.html").is_file():
        return False
    try:
        output = next((o for o in (manifest or {}).get("outputs", []) if o.get("lang") == lang), {})
        inputs = output.get("inputs") or {}
        if not inputs:
            return False
        if (not title or inputs.get("draft_sha256") != sha256_file(article_dir / f"draft.{lang}.md")
                or inputs.get("manifest_sha256") != sha256_file(article_dir / "assets/manifest.json")
                or inputs.get("publish_date") != state.get("publish_date")
                or inputs.get("title") != title
                or inputs.get("explicit_meta_description") != ((state.get("meta_descriptions") or {}).get(lang) or "").strip()):
            return False
        # Only compare files used by this preview, including placeholders filled on disk.
        for name in output.get("missingFiles", []):
            if safe_resolve_child(article_dir, name).is_file():
                return False
        for field in ("raster_hashes", "svg_hashes"):
            for name, digest in inputs[field].items():
                if digest != sha256_file(safe_resolve_child(article_dir, name)):
                    return False
        return True
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError, subprocess.SubprocessError):
        return False


def build_article_detail(article_dir: Path, workspace: Path) -> dict:
    from audit_helpers import review_title

    state_path = article_dir / "state.json"
    state = read_json_if_exists(state_path, None)
    if not isinstance(state, dict):
        raise FileNotFoundError("state.json not found")
    slug = state.get("slug") or article_dir.name
    profile = wp.article_view_profile(state, workspace)
    required, langs = wp.article_languages(state, profile, article_dir)
    drafts = {}
    for lang in langs:
        dp = article_dir / f"draft.{lang}.md"
        drafts[lang] = {
            "exists": dp.is_file(),
            "content": dp.read_text(encoding="utf-8") if dp.is_file() else "",
            "sha256": sha256_file(dp) or "",
        }
        try:
            drafts[lang]["title"] = review_title(state, lang, drafts[lang]["content"]) if dp.is_file() else ""
        except (ValueError, OSError, subprocess.SubprocessError):
            # A broken Markdown installation must not make the draft itself unreadable.
            drafts[lang]["title"] = ""

    fs_path = article_dir / "fact-sheet.md"
    manifest_path = article_dir / "assets" / "manifest.json"
    manifest = read_json_if_exists(manifest_path, {"images": []})
    slots = []
    for idx, img in enumerate(manifest.get("images") or []):
        f_zh = img.get("file", "")
        f_en = img.get("file_en", "")
        p_zh = article_dir / "assets" / f_zh if f_zh else None
        p_en = article_dir / "assets" / f_en if f_en else None
        slots.append({
            **img,
            "index": idx,
            "exists": bool(p_zh and p_zh.is_file()),
            "bytes": p_zh.stat().st_size if (p_zh and p_zh.is_file()) else 0,
            "url": f"/api/articles/{slug}/asset/{f_zh}" if (p_zh and p_zh.is_file()) else None,
            "exists_en": bool(p_en and p_en.is_file()) if f_en else None,
            "bytes_en": p_en.stat().st_size if (p_en and p_en.is_file()) else 0,
            "url_en": f"/api/articles/{slug}/asset/{f_en}" if (p_en and p_en.is_file()) else None,
        })

    asset_files = []
    assets_dir = article_dir / "assets"
    if assets_dir.is_dir():
        for p in sorted(assets_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in ALLOWED_IMAGE_EXTS:
                asset_files.append({"name": p.name, "bytes": p.stat().st_size, "url": f"/api/articles/{slug}/asset/{p.name}"})

    history = read_score_history(article_dir)
    rounds = []
    reviews_dir = article_dir / "reviews"
    if reviews_dir.is_dir():
        for rd in sorted(reviews_dir.iterdir()):
            sp = rd / "summary.json"
            if rd.is_dir() and sp.is_file():
                s = read_json_if_exists(sp, None)
                if s:
                    rounds.append(s)

    preview_manifest = read_json_if_exists(article_dir / "preview" / "build-manifest.json", None)
    dist_manifest = read_json_if_exists(article_dir / "dist" / "build-manifest.json", None)
    verify_report = current_verification(article_dir, slug, required, state, wp.copy_probe_for_view(workspace))

    preview_ready = {l: preview_is_current(article_dir, l, preview_manifest, state, drafts[l]["title"]) for l in langs}
    dist_ready = {l: (article_dir / "dist" / f"{slug}-{l}.html").is_file() for l in langs}

    return {
        "slug": slug,
        "article_dir": str(article_dir),
        "state": {**state, "languages": langs},
        "state_sha256": sha256_file(state_path) or "",
        "profile": profile,
        "fact_sheet": {
            "exists": fs_path.is_file(),
            "content": fs_path.read_text(encoding="utf-8") if fs_path.is_file() else "",
            "sha256": sha256_file(fs_path) or "",
        },
        "drafts": drafts,
        "manifest_sha256": sha256_file(manifest_path) or "",
        "slots": slots,
        "asset_files": asset_files,
        "reviews": {"history": history, "rounds": rounds,
                    "status": {lang: review_status(article_dir, lang) for lang in langs}},
        "preview": {"ready": preview_ready, "manifest": preview_manifest},
        "dist": {"ready": dist_ready, "manifest": dist_manifest, "verify": verify_report},
        "agent_prompt": build_agent_kickoff_prompt(state, article_dir),
        "revision": compute_article_revision(article_dir),
    }


def resolve_export_root(workspace: Path, explicit_export_dir: str = "", site_id: str = "") -> Path:
    if explicit_export_dir.strip():
        root = Path(explicit_export_dir.strip()).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root
    local_export = resolve_site_local_hooks(workspace, site_id).get("export_dir", "")
    if local_export:
        root = Path(local_export).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root
    home_desktop = Path.home() / "Desktop"
    if home_desktop.is_dir() and os.access(home_desktop, os.W_OK):
        return home_desktop.resolve()
    wsl_users = Path("/mnt/c/Users")
    if wsl_users.is_dir():
        env_user = os.environ.get("USER") or ""
        if env_user:
            cand = wsl_users / env_user / "Desktop"
            if cand.is_dir() and os.access(cand, os.W_OK):
                return cand.resolve()
        skip = {"All Users", "Default", "Default User", "Public", "desktop.ini"}
        cands = [
            p / "Desktop"
            for p in sorted(wsl_users.iterdir())
            if p.is_dir() and p.name not in skip and (p / "Desktop").is_dir() and os.access(p / "Desktop", os.W_OK)
        ]
        if len(cands) == 1:
            return cands[0].resolve()
    fallback = (workspace / "exports").resolve()
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def format_display_path(path: Path) -> str:
    s = str(path)
    m = re.match(r"^/mnt/([a-zA-Z])/(.*)$", s)
    if m:
        win_tail = m.group(2).replace("/", "\\")
        return f"{m.group(1).upper()}:\\{win_tail}"
    return s


def make_handler(
    workspace: Path,
    csrf_token: str,
    cms_python_dir: str = "",
    cms_ts_sanitizer: str = "",
    export_dir: str = "",
    instance_id: str = "",
):
    articles_root = (workspace / "articles").resolve()
    kb_root = (workspace / "knowledge-bases").resolve()
    articles_root.mkdir(parents=True, exist_ok=True)
    kb_root.mkdir(parents=True, exist_ok=True)
    jobs = wp.JobManager(workspace)

    class WorkbenchHandler(BaseHTTPRequestHandler):
        server_version = "GeoFactoryWorkbench/2.2"

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            if os.environ.get("GEO_WORKBENCH_VERBOSE"):
                super().log_message(format, *args)

        def _check_host(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0].lower()
            if host not in ("127.0.0.1", "localhost"):
                self._send_json({"error": "Forbidden host header"}, HTTPStatus.FORBIDDEN)
                return False
            return True

        def _check_write_security(self) -> bool:
            if not self._check_host():
                return False
            origin = self.headers.get("Origin")
            if origin:
                parsed = urlparse(origin)
                if parsed.hostname not in ("127.0.0.1", "localhost"):
                    self._send_json({"error": "Cross-origin write rejected"}, HTTPStatus.FORBIDDEN)
                    return False
            sfs = (self.headers.get("Sec-Fetch-Site") or "").lower()
            if sfs and sfs not in ("same-origin", "none"):
                self._send_json({"error": "Cross-site fetch rejected"}, HTTPStatus.FORBIDDEN)
                return False
            token = self.headers.get("X-Workbench-Token") or ""
            if not hmac.compare_digest(token, csrf_token):
                self._send_json({"error": "Invalid or missing CSRF token"}, HTTPStatus.FORBIDDEN)
                return False
            return True

        def _send_json(self, payload: dict | list, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(self, data: bytes, content_type: str, status: int = HTTPStatus.OK, extra_headers: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> dict | None:
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send_json({"error": "Invalid Content-Length"}, HTTPStatus.BAD_REQUEST)
                return None
            if length < 0 or length > MAX_JSON_BODY:
                self._send_json({"error": "Request body too large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return None
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                obj = json.loads(raw.decode("utf-8"))
                if not isinstance(obj, dict):
                    raise ValueError("JSON body must be an object")
                return obj
            except Exception as exc:  # noqa: BLE001
                self._send_json({"error": f"Invalid JSON body: {exc}"}, HTTPStatus.BAD_REQUEST)
                return None

        def _article_dir(self, slug: str) -> Path | None:
            if not SLUG_RE.fullmatch(slug):
                self._send_json({"error": f"Invalid slug: {slug}"}, HTTPStatus.BAD_REQUEST)
                return None
            try:
                d = safe_resolve_child(articles_root, slug)
            except ValueError:
                self._send_json({"error": "Path escapes sandbox"}, HTTPStatus.BAD_REQUEST)
                return None
            if not d.is_dir():
                self._send_json({"error": f"Article not found: {slug}"}, HTTPStatus.NOT_FOUND)
                return None
            return d

        def do_GET(self) -> None:  # noqa: N802
            if not self._check_host():
                return
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            qs = parse_qs(parsed.query)

            if path == "/" or path == "/index.html":
                html = (UI_DIR / "index.html").read_text(encoding="utf-8").replace("__CSRF_TOKEN__", csrf_token)
                self._send_bytes(
                    html.encode("utf-8"),
                    "text/html; charset=utf-8",
                    extra_headers={"Content-Security-Policy": WORKBENCH_HTML_CSP},
                )
                return
            if path in ("/styles.css", "/app.js", "/planner.js", "/publish.js"):
                fp = safe_resolve_child(UI_DIR, path.lstrip("/"))
                ctype = "text/css; charset=utf-8" if path.endswith(".css") else "application/javascript; charset=utf-8"
                self._send_bytes(fp.read_bytes(), ctype)
                return

            if path == "/api/health":
                qs = parse_qs(urlparse(self.path).query)
                if qs.get("quick") == ["1"]:
                    self._send_json({
                        "ok": True,
                        "api_version": WORKBENCH_API_VERSION,
                        "workspace": str(workspace),
                        "pid": os.getpid(),
                        "instance_id": instance_id,
                    })
                    return
                readiness = workbench_readiness(workspace)
                count = sum(1 for p in articles_root.iterdir() if p.is_dir() and (p / "state.json").is_file())
                profiles, invalid_profiles = list_profiles_with_errors(workspace)
                judge_cfg = wp.summarize_judge_config(workspace)
                update_info = check_for_update(workspace, background=True)
                self._send_json({
                    "ok": readiness["installation_complete"],
                    "api_version": WORKBENCH_API_VERSION,
                    "version": update_info["current"],
                    "update": update_info,
                    "workspace": str(workspace),
                    "pid": os.getpid(),
                    "instance_id": instance_id,
                    "skill_dir": str(SKILL_DIR),
                    "articles_count": count,
                    "profiles_count": len(profiles),
                    "invalid_profiles": invalid_profiles,
                    "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
                    "judge_panel_configured": bool(judge_cfg.get("configured")),
                    "active_jobs_count": jobs.active_count(),
                    **readiness,
                })
                return

            if path == "/api/version-check":
                self._send_json(check_for_update(workspace, background=True))
                return

            if path == "/api/jobs":
                self._send_json({"jobs": jobs.list_jobs()})
                return

            m_job = re.fullmatch(r"/api/jobs/([^/]+)", path)
            if m_job:
                jid = m_job.group(1)
                if not wp.JOB_ID_RE.fullmatch(jid):
                    self._send_json({"error": f"Invalid job_id: {jid}"}, HTTPStatus.BAD_REQUEST)
                    return
                job = jobs.get(jid)
                if not job:
                    self._send_json({"error": f"Job not found: {jid}"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"job": job})
                return

            if path == "/api/planner/overview":
                site_id = (qs.get("site") or [""])[0].strip()
                month = (qs.get("month") or [""])[0].strip()
                run_id = (qs.get("run_id") or [""])[0].strip()
                if not site_id or site_id == "all":
                    profs = list_profiles(workspace)
                    site_id = profs[0]["id"] if profs else ""
                if not site_id:
                    self._send_json({"error": "No site profile available"}, HTTPStatus.BAD_REQUEST)
                    return
                try:
                    self._send_json(wp.get_planner_overview(workspace, site_id, month=month, run_id=run_id))
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/publish/overview":
                site_id = (qs.get("site") or ["all"])[0].strip()
                month = (qs.get("month") or [""])[0].strip()
                try:
                    self._send_json(wp.get_publish_overview(workspace, site_id=site_id, month=month))
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/profiles":
                profiles, invalid_profiles = list_profiles_with_errors(workspace)
                self._send_json({
                    "profiles": enrich_profiles_with_kb_info(profiles),
                    "invalid_profiles": invalid_profiles,
                })
                return

            if path == "/api/knowledge-bases":
                self._send_json({"knowledge_bases": list_workspace_kbs(workspace)})
                return

            if path == "/api/articles":
                profile_map = {p["id"]: p for p in list_profiles(workspace)}
                checker_probe = wp.copy_probe_for_view(workspace)
                items = []
                for p in sorted(articles_root.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
                    if p.is_dir():
                        summary = build_article_summary(p, profile_map, checker_probe)
                        if summary:
                            items.append(summary)
                self._send_json({"articles": items})
                return

            m_art = re.fullmatch(r"/api/articles/([^/]+)", path)
            if m_art:
                d = self._article_dir(m_art.group(1))
                if not d:
                    return
                try:
                    self._send_json(build_article_detail(d, workspace))
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                return

            m_html = re.fullmatch(r"/api/articles/([^/]+)/html", path)
            if m_html:
                d = self._article_dir(m_html.group(1))
                if not d:
                    return
                kind = (qs.get("kind") or ["dist"])[0]
                lang = (qs.get("lang") or ["zh"])[0]
                if kind not in ("preview", "dist") or lang not in ("zh", "en"):
                    self._send_json({"error": "Invalid kind or lang"}, HTTPStatus.BAD_REQUEST)
                    return
                slug = m_html.group(1)
                fname = f"preview-{lang}.html" if kind == "preview" else f"{slug}-{lang}.html"
                target = safe_resolve_child(d, kind, fname)
                if not target.is_file():
                    self._send_json({"error": f"HTML not built yet: {kind}/{fname}"}, HTTPStatus.NOT_FOUND)
                    return
                extra = {}
                if kind == "dist":
                    problem = _check_verified_and_fresh(d, target, lang)
                    if not problem:
                        scan = check_copy(d / f"draft.{lang}.md", workspace=workspace)
                        if not scan["passed"]:
                            problem = " | ".join(scan["errors"]) or scan["status"]
                    if problem:
                        self._send_json({"error": problem}, HTTPStatus.CONFLICT)
                        return
                if (qs.get("download") or ["0"])[0] == "1":
                    extra["Content-Disposition"] = f'attachment; filename="{slug}-{lang}.html"'
                self._send_bytes(target.read_bytes(), "text/html; charset=utf-8", extra_headers=extra)
                return

            m_asset = re.fullmatch(r"/api/articles/([^/]+)/asset/(.+)", path)
            if m_asset:
                d = self._article_dir(m_asset.group(1))
                if not d:
                    return
                try:
                    assets_root = safe_resolve_child(d, "assets")
                    target = safe_resolve_child(assets_root, m_asset.group(2))
                    if target != d.resolve() and not target.is_relative_to(d.resolve()):
                        raise ValueError("Asset escapes article sandbox")
                except ValueError:
                    self._send_json({"error": "Invalid asset path"}, HTTPStatus.BAD_REQUEST)
                    return
                if not target.is_file():
                    self._send_json({"error": "Asset not found"}, HTTPStatus.NOT_FOUND)
                    return
                ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                extra = {}
                if target.suffix.lower() == ".svg":
                    ctype = "image/svg+xml"
                    extra["Content-Security-Policy"] = SVG_SANDBOX_CSP
                elif target.suffix.lower() == ".webp":
                    ctype = "image/webp"
                self._send_bytes(target.read_bytes(), ctype, extra_headers=extra)
                return

            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

        def do_PUT(self) -> None:  # noqa: N802
            if not self._check_write_security():
                return
            path = unquote(urlparse(self.path).path)
            body = self._read_json_body()
            if body is None:
                return

            m_draft = re.fullmatch(r"/api/articles/([^/]+)/draft", path)
            if m_draft:
                d = self._article_dir(m_draft.group(1))
                if not d:
                    return
                lang = body.get("lang", "zh")
                if lang not in ("zh", "en"):
                    self._send_json({"error": "Invalid lang"}, HTTPStatus.BAD_REQUEST)
                    return
                content = body.get("content")
                if not isinstance(content, str):
                    self._send_json({"error": "Missing draft content"}, HTTPStatus.BAD_REQUEST)
                    return
                dp = safe_resolve_child(d, f"draft.{lang}.md")
                base_sha = body.get("base_sha256")
                if base_sha is None:
                    self._send_json({"error": "Missing base_sha256 for optimistic locking"}, HTTPStatus.BAD_REQUEST)
                    return
                with _article_write_lock(d):
                    current_sha = sha256_file(dp) or ""
                    if base_sha != current_sha:
                        self._send_json({
                            "error": "Conflict: file was modified externally (likely by your Agent). Refresh before saving.",
                            "code": "conflict",
                            "server_sha256": current_sha,
                            "server_content": dp.read_text(encoding="utf-8") if dp.is_file() else "",
                        }, HTTPStatus.CONFLICT)
                        return
                    atomic_write_text(dp, content)
                    new_sha = sha256_file(dp)
                    rev = compute_article_revision(d)
                self._send_json({"ok": True, "sha256": new_sha, "revision": rev})
                return

            m_meta = re.fullmatch(r"/api/articles/([^/]+)/meta", path)
            if m_meta:
                d = self._article_dir(m_meta.group(1))
                if not d:
                    return
                sp = d / "state.json"
                with _article_write_lock(d):
                    current_sha = sha256_file(sp) or ""
                    if body.get("base_sha256") != current_sha:
                        self._send_json({"error": "Conflict: state.json changed externally", "code": "conflict", "server_sha256": current_sha}, HTTPStatus.CONFLICT)
                        return
                    state = json.loads(sp.read_text(encoding="utf-8"))
                    pub_date = body.get("publish_date")
                    if pub_date is not None:
                        if not isinstance(pub_date, str) or not DATE_RE.fullmatch(pub_date.strip()):
                            self._send_json({"error": "publish_date must be YYYY-MM-DD"}, HTTPStatus.BAD_REQUEST)
                            return
                        state["publish_date"] = pub_date.strip()
                    if isinstance(body.get("titles"), dict):
                        for k in ("zh", "en"):
                            if k in body["titles"] and isinstance(body["titles"][k], str):
                                state.setdefault("titles", {})[k] = body["titles"][k].strip()
                    if isinstance(body.get("kickers"), dict):
                        for k in ("zh", "en"):
                            if k in body["kickers"] and isinstance(body["kickers"][k], str):
                                state.setdefault("kickers", {})[k] = body["kickers"][k].strip()
                    if isinstance(body.get("meta_extra"), dict):
                        for k in ("zh", "en"):
                            if k in body["meta_extra"] and isinstance(body["meta_extra"][k], str):
                                state.setdefault("meta_extra", {})[k] = body["meta_extra"][k].strip()
                    if isinstance(body.get("purpose"), str):
                        state["purpose"] = body["purpose"].strip()
                    atomic_write_text(sp, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
                    new_sha = sha256_file(sp)
                    rev = compute_article_revision(d)
                profile = None if state.get("languages") else wp.article_view_profile(state, workspace)
                required, langs = wp.article_languages(state, profile, d)
                verification = current_verification(
                    d, state.get("slug") or d.name, required, state, wp.copy_probe_for_view(workspace),
                )
                self._send_json({"ok": True, "state": {**state, "languages": langs}, "state_sha256": new_sha,
                                 "revision": rev, "verify": verification})
                return

            m_man = re.fullmatch(r"/api/articles/([^/]+)/manifest", path)
            if m_man:
                d = self._article_dir(m_man.group(1))
                if not d:
                    return
                mp = d / "assets" / "manifest.json"
                images = body.get("images")
                if not isinstance(images, list):
                    self._send_json({"error": "images must be a list"}, HTTPStatus.BAD_REQUEST)
                    return
                with _article_write_lock(d):
                    current_sha = sha256_file(mp) or ""
                    if body.get("base_sha256") != current_sha:
                        self._send_json({"error": "Conflict: manifest.json changed externally", "code": "conflict", "server_sha256": current_sha}, HTTPStatus.CONFLICT)
                        return
                    manifest = read_json_if_exists(mp, {"images": []})
                    previous = {item.get("id"): item for item in manifest.get("images", []) if isinstance(item, dict)}
                    cleaned = []
                    for item in images:
                        if not isinstance(item, dict):
                            continue
                        original = previous.get(item.get("id"), {})
                        keep = original if all(original.get(k) == item.get(k) for k in ("file", "file_en")) else {}
                        fields = {
                            k: v for k, v in item.items()
                            if k in ("id", "file", "file_en", "source", "role", "placement", "alt_zh", "alt_en", "caption_zh", "caption_en", "shooting_brief")
                        }
                        cleaned.append({**keep, **fields})
                    manifest["images"] = cleaned
                    atomic_write_text(mp, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
                    new_sha = sha256_file(mp)
                    rev = compute_article_revision(d)
                self._send_json({"ok": True, "manifest_sha256": new_sha, "revision": rev})
                return

            m_pub = re.fullmatch(r"/api/articles/([^/]+)/publish", path)
            if m_pub:
                d = self._article_dir(m_pub.group(1))
                if not d:
                    return
                sp = d / "state.json"
                base_sha = body.get("base_sha256")
                if base_sha is None:
                    self._send_json({"error": "Missing base_sha256 for optimistic locking"}, HTTPStatus.BAD_REQUEST)
                    return
                with _article_write_lock(d):
                    current_sha = sha256_file(sp) or ""
                    if base_sha != current_sha:
                        self._send_json({"error": "Conflict: state.json changed externally", "code": "conflict", "server_sha256": current_sha}, HTTPStatus.CONFLICT)
                        return
                    try:
                        pub_state = wp.update_article_publish_state(d, body)
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                        return
                    except FileNotFoundError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                        return
                    new_sha = sha256_file(sp)
                    rev = compute_article_revision(d)
                self._send_json({
                    "ok": True,
                    "publish": pub_state,
                    "state_sha256": new_sha,
                    "revision": rev,
                })
                return

            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_write_security():
                return
            path = unquote(urlparse(self.path).path)
            body = self._read_json_body()
            if body is None:
                return

            if path == "/api/env/install-node-deps":
                install = install_node_deps(workspace)
                readiness = workbench_readiness(workspace)
                if not install["ok"] or not readiness["preview_ready"]:
                    self._send_json({
                        "ok": False,
                        "error": install.get("error") or "请检查主技能、Node.js 版本和排版依赖。",
                        **readiness,
                    }, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, "skill_dir": str(SKILL_DIR), **readiness})
                return

            if path == "/api/knowledge-bases/upload":
                fname = str(body.get("filename") or "")
                b64 = str(body.get("content_base64") or "")
                try:
                    safe_name = sanitize_kb_filename(fname)
                    raw = base64.b64decode(b64, validate=True)
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"error": f"Invalid knowledge base file: {exc}"}, HTTPStatus.BAD_REQUEST)
                    return
                if len(raw) == 0 or len(raw) > MAX_KB_BYTES:
                    self._send_json({"error": "Knowledge base size must be between 1 byte and 15 MB"}, HTTPStatus.BAD_REQUEST)
                    return
                target = safe_resolve_child(kb_root, safe_name)
                atomic_write_bytes(target, raw)
                self._send_json({
                    "ok": True,
                    "name": safe_name,
                    "path": str(target),
                    "bytes": len(raw),
                    "knowledge_bases": list_workspace_kbs(workspace),
                }, HTTPStatus.CREATED)
                return

            if path == "/api/profiles":
                pid = str(body.get("id") or "").strip().lower()
                name = str(body.get("name") or "").strip()
                site_url = str(body.get("site_url") or "").strip()
                languages = str(body.get("languages") or "zh").strip()
                geo_audience = str(body.get("geo_audience") or "").strip()
                author_zh = str(body.get("author_zh") or "").strip()
                author_en = str(body.get("author_en") or "").strip()
                theme_preset = str(body.get("theme_preset") or "emerald-clean").strip()
                layout = str(body.get("layout") or "").strip()
                kb_path = str(body.get("kb") or "").strip()
                redlines = [str(x).strip() for x in (body.get("redlines") or []) if str(x).strip()]
                if not PROFILE_ID_RE.fullmatch(pid) or not name:
                    self._send_json({"error": "Valid lowercase id and display name are required"}, HTTPStatus.BAD_REQUEST)
                    return
                if geo_audience not in GEO_AUDIENCES:
                    self._send_json({"error": "geo_audience is required and must be one of c, b, b_primary_c_secondary, c_primary_b_secondary"}, HTTPStatus.BAD_REQUEST)
                    return
                cmd = [
                    sys.executable, str(SCRIPTS_DIR / "init_profile.py"),
                    "--workspace", str(workspace),
                    "--id", pid,
                    "--name", name,
                    "--languages", languages,
                    "--geo-audience", geo_audience,
                    "--theme-preset", theme_preset,
                ]
                for locale in ("zh", "en"):
                    template = str(body.get(f"article_url_{locale}") or "").strip()
                    if template:
                        cmd.extend([f"--article-url-{locale}", template])
                if layout in LAYOUTS:
                    cmd.extend(["--layout", layout])
                if site_url:
                    cmd.extend(["--site-url", site_url])
                if author_zh:
                    cmd.extend(["--author-zh", author_zh])
                if author_en:
                    cmd.extend(["--author-en", author_en])
                if kb_path:
                    cmd.extend(["--kb", kb_path])
                for r in redlines:
                    cmd.extend(["--redline", r])
                if body.get("force"):
                    cmd.append("--force")
                proc = run_utf8(cmd)
                if proc.returncode != 0:
                    self._send_json({"error": proc.stderr.strip() or proc.stdout.strip()}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({
                    "ok": True,
                    "created": json.loads(proc.stdout),
                    "profiles": list_profiles(workspace),
                }, HTTPStatus.CREATED)
                return

            if path == "/api/title-bank/parse":
                fname = str(body.get("filename") or "")
                b64 = str(body.get("content_base64") or "")
                try:
                    raw = base64.b64decode(b64, validate=True)
                    items = parse_title_bank_bytes(fname, raw)
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"error": f"Failed to parse title bank: {exc}"}, HTTPStatus.BAD_REQUEST)
                    return
                existing_titles = set()
                for p in articles_root.iterdir():
                    st = read_json_if_exists(p / "state.json", None)
                    if st:
                        existing_titles.add((st.get("titles", {}).get("zh") or "").strip("《》 "))
                for it in items:
                    it["already_in_workspace"] = it["title"] in existing_titles
                self._send_json({"items": items, "count": len(items)})
                return

            if path == "/api/articles":
                site = str(body.get("site") or body.get("profile_id") or "").strip().lower()
                title = str(body.get("title") or "").strip()
                en_title = str(body.get("en_title") or "").strip()
                pub_date = str(body.get("publish_date") or "today").strip()
                purpose = str(body.get("purpose") or "").strip()
                raw_slug = str(body.get("slug") or "").strip().lower()
                slug = raw_slug or make_slug_from_title(title, en_title)
                if not SLUG_RE.fullmatch(slug):
                    self._send_json({"error": f"Invalid slug: {slug}"}, HTTPStatus.BAD_REQUEST)
                    return
                kb_path = str(body.get("kb") or "").strip()
                if not site or not title or not purpose:
                    self._send_json({"error": "site profile id, title, and purpose are required"}, HTTPStatus.BAD_REQUEST)
                    return
                cmd = [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(workspace),
                    "--site", site,
                    "--slug", slug,
                    "--title", title,
                    "--date", pub_date,
                    "--purpose", purpose,
                ]
                if kb_path:
                    cmd.extend(["--kb", kb_path])
                if en_title:
                    cmd.extend(["--en-title", en_title])
                proc = run_utf8(cmd)
                if proc.returncode != 0:
                    self._send_json({"error": proc.stderr.strip() or proc.stdout.strip() or "init_article failed"}, HTTPStatus.BAD_REQUEST)
                    return
                d = articles_root / slug
                self._send_json(build_article_detail(d, workspace), HTTPStatus.CREATED)
                return

            m_upload = re.fullmatch(r"/api/articles/([^/]+)/assets/upload", path)
            if m_upload:
                d = self._article_dir(m_upload.group(1))
                if not d:
                    return
                fname_raw = str(body.get("filename") or "")
                b64 = str(body.get("content_base64") or "")
                try:
                    safe_name = sanitize_filename(fname_raw)
                    raw = base64.b64decode(b64, validate=True)
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"error": f"Invalid upload: {exc}"}, HTTPStatus.BAD_REQUEST)
                    return
                if len(raw) == 0 or len(raw) > MAX_UPLOAD_BYTES:
                    self._send_json({"error": "Image size must be between 1 byte and 25 MB"}, HTTPStatus.BAD_REQUEST)
                    return

                try:
                    if d.name != m_upload.group(1) or (d / ".article.lock").is_symlink():
                        raise ValueError("Invalid article path")
                    with _article_write_lock(d):
                        final_name, size = _save_asset_upload(d, body, safe_name, raw)
                except FileExistsError as exc:
                    self._send_json({"error": str(exc), "code": "conflict"}, HTTPStatus.CONFLICT)
                    return
                except (OSError, ValueError, RuntimeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return

                self._send_json({
                    "ok": True,
                    "file": final_name,
                    "bytes": size,
                    "url": f"/api/articles/{m_upload.group(1)}/asset/{final_name}",
                    "detail": build_article_detail(d, workspace),
                })
                return

            m_cdc = re.fullmatch(r"/api/articles/([^/]+)/check-copy", path)
            if m_cdc:
                d = self._article_dir(m_cdc.group(1))
                if not d:
                    return
                lang = str(body.get("lang") or "zh")
                if lang not in ("zh", "en"):
                    self._send_json({"error": "Invalid lang"}, HTTPStatus.BAD_REQUEST)
                    return
                dp = d / f"draft.{lang}.md"
                if not dp.is_file():
                    self._send_json({"error": f"Draft not found: draft.{lang}.md"}, HTTPStatus.NOT_FOUND)
                    return
                result = check_copy(dp, workspace=workspace)
                result.pop("source", None)
                result["output"] = "\n".join(result["errors"] + result["warnings"])
                if not result["available"]:
                    result["message"] = "文案检查未就绪，请在环境自检中查看补装方法。" + result["output"]
                self._send_json(result)
                return

            m_rprompt = re.fullmatch(r"/api/articles/([^/]+)/review/prompt", path)
            if m_rprompt:
                d = self._article_dir(m_rprompt.group(1))
                if not d:
                    return
                lang = str(body.get("lang") or "zh").strip()
                if lang not in ("zh", "en"):
                    self._send_json({"error": "Invalid lang (must be zh or en)"}, HTTPStatus.BAD_REQUEST)
                    return
                try:
                    rnd = wp.parse_bounded_int(body.get("round"), 1, 1, 10, "round")
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                proc = run_utf8(
                    [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"),
                     "--article-dir", str(d), "--lang", lang, "--round", str(rnd), "--mode", "prompt-only"],
                )
                if proc.returncode != 0:
                    self._send_json({"error": proc.stderr.strip() or proc.stdout.strip()}, HTTPStatus.BAD_REQUEST)
                    return
                meta = json.loads(proc.stdout)
                pf = Path(meta["prompt_file"])
                self._send_json({"ok": True, "prompt_file": str(pf), "prompt": pf.read_text(encoding="utf-8"),
                                 "warnings": meta["warnings"]})
                return

            m_ringest = re.fullmatch(r"/api/articles/([^/]+)/review/ingest", path)
            if m_ringest:
                d = self._article_dir(m_ringest.group(1))
                if not d:
                    return
                lang = str(body.get("lang") or "zh").strip()
                if lang not in ("zh", "en"):
                    self._send_json({"error": "Invalid lang (must be zh or en)"}, HTTPStatus.BAD_REQUEST)
                    return
                try:
                    rnd = wp.parse_bounded_int(body.get("round"), 1, 1, 10, "round")
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                review_mode = str(body.get("review_mode") or "multi_vendor")
                if review_mode not in ("multi_vendor", "single_vendor_fallback"):
                    self._send_json({"error": "Invalid review_mode"}, HTTPStatus.BAD_REQUEST)
                    return
                responses = body.get("responses") or []
                if not isinstance(responses, list) or not responses:
                    self._send_json({"error": "Provide at least one reviewer response"}, HTTPStatus.BAD_REQUEST)
                    return
                try:
                    rdir = safe_resolve_child(d, "reviews", f"{lang}-round-{rnd}")
                except ValueError:
                    self._send_json({"error": "Invalid review path"}, HTTPStatus.BAD_REQUEST)
                    return
                rdir.mkdir(parents=True, exist_ok=True)
                rep_paths = []
                for idx, item in enumerate(responses, 1):
                    if isinstance(item, dict):
                        label = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(item.get("model") or f"reviewer-{idx}")).strip("-") or f"reviewer-{idx}"
                        text = str(item.get("text") or "")
                    else:
                        label = f"reviewer-{idx}"
                        text = str(item)
                    if not text.strip():
                        continue
                    rp = safe_resolve_child(rdir, f"manual-{idx}-{label}.txt")
                    atomic_write_text(rp, text)
                    rep_paths.append(str(rp))
                if not rep_paths:
                    self._send_json({"error": "Reviewer responses cannot be empty"}, HTTPStatus.BAD_REQUEST)
                    return
                cmd = [
                    sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"),
                    "--article-dir", str(d), "--lang", lang, "--round", str(rnd),
                    "--mode", "ingest", "--review-mode", review_mode,
                    "--author-model", str(body.get("author_model") or "unknown-author"),
                    "--report", *rep_paths,
                ]
                proc = run_utf8(cmd)
                if proc.returncode != 0:
                    self._send_json({"error": proc.stderr.strip() or proc.stdout.strip() or "Failed to parse JSON score block"}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, "summary": json.loads(proc.stdout), "detail": build_article_detail(d, workspace)})
                return

            m_build = re.fullmatch(r"/api/articles/([^/]+)/build", path)
            if m_build:
                d = self._article_dir(m_build.group(1))
                if not d:
                    return
                mode = str(body.get("mode") or "dist")
                if mode not in ("preview", "dist"):
                    self._send_json({"error": "mode must be preview or dist"}, HTTPStatus.BAD_REQUEST)
                    return
                node_bin = shutil.which("node")
                if not node_bin:
                    self._send_json({"error": "Node.js not found in PATH"}, HTTPStatus.BAD_REQUEST)
                    return
                b_proc = run_utf8(
                    [node_bin, str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(d), "--mode", mode],
                )
                if b_proc.returncode != 0:
                    self._send_json({"ok": False, "stage": "build", "error": b_proc.stderr.strip() or b_proc.stdout.strip()}, HTTPStatus.BAD_REQUEST)
                    return
                build_out = json.loads(b_proc.stdout)
                verify_out = None
                if mode == "dist":
                    allow_unreviewed = bool(body.get("allow_unreviewed"))
                    v_cmd = [sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(d)]
                    if not allow_unreviewed:
                        v_cmd.append("--require-review-gate")
                    if cms_python_dir:
                        v_cmd.extend(["--cms-python-dir", cms_python_dir])
                    if cms_ts_sanitizer:
                        v_cmd.extend(["--cms-ts-sanitizer", cms_ts_sanitizer])
                    v_proc = run_utf8(v_cmd)
                    try:
                        verify_out = json.loads(v_proc.stdout)
                    except json.JSONDecodeError:
                        verify_out = {"all_passed": False, "error": v_proc.stderr.strip() or v_proc.stdout.strip()}
                self._send_json({
                    "ok": True,
                    "mode": mode,
                    "build": build_out,
                    "verify": verify_out,
                    "detail": build_article_detail(d, workspace),
                })
                return

            if path == "/api/export-html-folder":
                site_filter = str(body.get("site") or "all").strip()
                if site_filter != "all" and not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", site_filter):
                    self._send_json({"error": f"Invalid site filter: {site_filter}"}, HTTPStatus.BAD_REQUEST)
                    return
                slug_single = str(body.get("slug") or "").strip()
                slug_filter = None
                if slug_single:
                    if not SLUG_RE.fullmatch(slug_single):
                        self._send_json({"error": f"Invalid slug: {slug_single}"}, HTTPStatus.BAD_REQUEST)
                        return
                    slug_filter = {slug_single}

                export_root = resolve_export_root(workspace, export_dir, site_id="" if site_filter == "all" else site_filter)
                ts = datetime.now().strftime("%Y%m%d-%H%M%S")
                suffix = f"-{slug_single}" if slug_single else ""
                folder_name = f"geo-html-{site_filter}{suffix}-{ts}"
                dest_dir = safe_resolve_child(export_root, folder_name)
                try:
                    exported = export_bundle(workspace, dest_dir, site_filter=site_filter, slug_filter=slug_filter)
                except ValueError as exc:
                    self._send_json(
                        {"error": str(exc) or "当前筛选下暂无已编译验收的正式 HTML，请先在步骤 4 编译并校验正式版。"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return

                self._send_json({
                    "ok": True,
                    "site": site_filter,
                    "folder": exported["folder"],
                    "display_path": format_display_path(dest_dir),
                    "manifest_path": exported["manifest_path"],
                    "count": exported["count"],
                    "files": exported["files"],
                    "warnings": exported["warnings"],
                })
                return

            if path == "/api/planner/judges/probe":
                market = str(body.get("market") or "cn").strip()
                if market not in ("cn", "global"):
                    self._send_json({"error": "market must be cn or global"}, HTTPStatus.BAD_REQUEST)
                    return
                res = wp.probe_judge_panel(workspace, market=market)
                self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/planner/bank/import":
                site_id = str(body.get("site") or "").strip()
                filename = str(body.get("filename") or "topics.md").strip()
                b64 = str(body.get("content_base64") or "").strip()
                month = str(body.get("month") or "").strip()
                market = str(body.get("market") or "cn").strip()
                if not site_id or not b64:
                    self._send_json({"error": "site and content_base64 are required"}, HTTPStatus.BAD_REQUEST)
                    return
                try:
                    limit = wp.parse_bounded_int(body.get("limit"), 100, 1, 200, "limit")
                    raw = base64.b64decode(b64)
                    res = wp.import_questions_to_bank(workspace, site_id, filename, raw, month=month, market=market, limit=limit)
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"error": wp.sanitize_sensitive_text(str(exc), workspace)}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(res, HTTPStatus.CREATED)
                return

            if path == "/api/planner/bank/sync-coverage":
                site_id = str(body.get("site") or "").strip()
                month = str(body.get("month") or "").strip()
                try:
                    res = wp.sync_bank_coverage(workspace, site_id, month=month)
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"error": wp.sanitize_sensitive_text(str(exc), workspace)}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(res)
                return

            if path == "/api/planner/score":
                try:
                    job, created = wp.start_scoring_job(jobs, workspace, body)
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"error": wp.sanitize_sensitive_text(str(exc), workspace)}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, "created": created, "job": job}, HTTPStatus.ACCEPTED)
                return

            if path == "/api/planner/promote":
                site_id = str(body.get("site") or "").strip()
                run_id = str(body.get("run_id") or "").strip()
                month = str(body.get("month") or "").strip()
                ids = body.get("ids") if isinstance(body.get("ids"), list) else None
                try:
                    limit = wp.parse_bounded_int(body.get("limit"), 20, 1, 100, "limit")
                    res = wp.promote_run(workspace, site_id, run_id, month=month, limit=limit, ids=ids)
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                    return
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"error": wp.sanitize_sensitive_text(str(exc), workspace)}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(res)
                return

            if path == "/api/planner/export-batch":
                site_id = str(body.get("site") or "").strip()
                run_id = str(body.get("run_id") or "").strip()
                start_date = str(body.get("start_date") or datetime.now().strftime("%Y-%m-%d")).strip()
                cadence = str(body.get("cadence") or "weekdays").strip()
                ids = body.get("ids") if isinstance(body.get("ids"), list) else None
                allow_refresh = bool(body.get("allow_refresh", False))
                init_batch = bool(body.get("init_batch", False))
                batch_id = str(body.get("batch_id") or "").strip()
                try:
                    count = wp.parse_bounded_int(body.get("count"), 10, 1, 60, "count")
                    res = wp.export_run_to_batch(
                        workspace, site_id, run_id,
                        start_date=start_date, cadence=cadence, count=count,
                        ids=ids, allow_refresh=allow_refresh, init_batch=init_batch,
                        batch_id=batch_id,
                    )
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                    return
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"error": wp.sanitize_sensitive_text(str(exc), workspace)}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(res)
                return

            if path == "/api/planner/probes/record":
                site_id = str(body.get("site") or "").strip()
                month = str(body.get("month") or "").strip()
                checkpoint = str(body.get("checkpoint") or "").strip()
                probes = body.get("probes")
                try:
                    res = wp.record_probe_entry(workspace, site_id, month, checkpoint, probes)
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(res)
                return

            m_sync = re.fullmatch(r"/api/sites/([^/]+)/sync-sitemap", path)
            if m_sync:
                try:
                    job, created = wp.start_sitemap_sync_job(jobs, workspace, m_sync.group(1))
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, "created": created, "job": job}, HTTPStatus.ACCEPTED)
                return

            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    return WorkbenchHandler


def find_free_port(preferred: int) -> int:
    if preferred > 0:
        for port in range(preferred, preferred + 30):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    s.bind(("127.0.0.1", port))
                    return port
                except OSError:
                    continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class LocalThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer bound to loopback without slow reverse-DNS socket.getfqdn() stalls on macOS."""

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = port


def create_server(
    workspace: Path,
    port: int = 8788,
    csrf_token: str | None = None,
    cms_python_dir: str = "",
    cms_ts_sanitizer: str = "",
    export_dir: str = "",
    instance_id: str = "",
) -> tuple[ThreadingHTTPServer, str]:
    token = csrf_token or secrets.token_urlsafe(32)
    inst = instance_id or secrets.token_hex(8)
    handler = make_handler(workspace.expanduser().resolve(), token, cms_python_dir, cms_ts_sanitizer, export_dir, inst)
    actual_port = port if port == 0 else find_free_port(port)
    srv = LocalThreadingHTTPServer(("127.0.0.1", actual_port), handler)
    return srv, token


@contextmanager
def _workspace_startup_lock(workspace: Path):
    lock_file = workspace / ".geo-workbench.lock"
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with lock_file.open("a+b") as fh:
        locked_win = False
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        elif msvcrt is not None:
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"0")
                fh.flush()
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            locked_win = True
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            elif locked_win and msvcrt is not None:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass


def open_browser_url(url: str) -> bool:
    """Open URL in user's browser, with WSL Windows browser fallback."""
    if shutil.which("wslview"):
        try:
            subprocess.Popen(["wslview", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **windows_no_window_kwargs())
            return True
        except OSError:
            pass
    try:
        proc_ver = Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        proc_ver = ""
    if ("microsoft" in proc_ver or "wsl" in proc_ver) and shutil.which("cmd.exe"):
        try:
            subprocess.Popen(["cmd.exe", "/c", "start", "", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **windows_no_window_kwargs())
            return True
        except OSError:
            pass
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def _probe_running_workbench(workspace: Path, expected_instance_id: str = "") -> dict | None:
    lock_path = workspace / ".geo-workbench.json"
    if not lock_path.is_file():
        return None
    try:
        info = json.loads(lock_path.read_text(encoding="utf-8"))
        port = int(info.get("port") or 0)
        if port <= 0:
            return None
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/health?quick=1")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if not data.get("ok"):
            return None
        if Path(str(data.get("workspace") or "")).resolve() != workspace.resolve():
            return None
        recorded_inst = str(info.get("instance_id") or "")
        live_inst = str(data.get("instance_id") or "")
        if expected_instance_id and live_inst != expected_instance_id:
            return None
        if recorded_inst and live_inst and recorded_inst != live_inst:
            return None
        return {
            "pid": data.get("pid") or info.get("pid"),
            "api_version": data.get("api_version"),
            "instance_id": live_inst or recorded_inst,
            "port": port,
            "url": f"http://127.0.0.1:{port}/",
            "workspace": str(workspace),
        }
    except Exception:
        return None


def ensure_running_workbench(
    workspace: Path,
    port: int = 8788,
    open_browser: bool = False,
    cms_python_dir: str = "",
    cms_ts_sanitizer: str = "",
    export_dir: str = "",
) -> dict:
    """Idempotently reuse an existing workbench for this workspace or launch one detached in the background."""
    ws = workspace.expanduser().resolve()
    with _workspace_startup_lock(ws):
        existing = _probe_running_workbench(ws)
        if existing and existing.get("api_version") == WORKBENCH_API_VERSION:
            if open_browser:
                open_browser_url(existing["url"])
            return {"status": "already_running", **existing}

        instance_id = secrets.token_hex(8)
        log_path = ws / ".geo-workbench.log"
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--workspace", str(ws),
            "--port", str(port),
            "--instance-id", instance_id,
        ]
        if cms_python_dir:
            cmd.extend(["--cms-python-dir", cms_python_dir])
        if cms_ts_sanitizer:
            cmd.extend(["--cms-ts-sanitizer", cms_ts_sanitizer])
        if export_dir:
            cmd.extend(["--export-dir", export_dir])

        child_env = utf8_env()
        child_env["PYTHONUNBUFFERED"] = "1"
        with log_path.open("ab") as log_f:
            proc = subprocess.Popen(
                cmd,
                stdout=log_f,
                stderr=log_f,
                stdin=subprocess.DEVNULL,
                env=child_env,
                **detached_popen_kwargs(),
            )

        deadline = time.monotonic() + 12.0
        verified: dict | None = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            verified = _probe_running_workbench(ws, expected_instance_id=instance_id)
            if verified:
                break
            time.sleep(0.15)

        if not verified:
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=2)
                    except Exception:
                        pass
            log_tail = ""
            if log_path.is_file():
                try:
                    log_tail = log_path.read_text(encoding="utf-8", errors="replace").strip()[-400:]
                except OSError:
                    pass
            detail = f" ({log_tail})" if log_tail else ""
            raise RuntimeError(f"Workbench failed to start cleanly for {ws}; check {log_path}{detail}")

        if open_browser:
            open_browser_url(verified["url"])
        return {"status": "started", **verified}


def main() -> int:
    parser = argparse.ArgumentParser(description="Start the local GEO Article Factory Workbench.")
    parser.add_argument("--workspace", default=".", help="Workspace containing articles/ & profiles/ (default: current directory)")
    parser.add_argument("--port", type=int, default=8788, help="Preferred localhost port (default: 8788)")
    parser.add_argument("--open", action="store_true", help="Open the workbench in your default browser")
    parser.add_argument("--ensure-running", action="store_true", help="Reuse running workbench for this workspace or launch detached in background")
    parser.add_argument("--instance-id", default="", help=argparse.SUPPRESS)
    parser.add_argument("--cms-python-dir", default=os.environ.get("GEO_CMS_PYTHON_DIR", ""), help="Optional external CMS dir containing content_document.py")
    parser.add_argument("--cms-ts-sanitizer", default=os.environ.get("GEO_CMS_TS_SANITIZER", ""), help="Optional external TS sanitizer path")
    parser.add_argument("--export-dir", default=os.environ.get("GEO_EXPORT_DIR", ""), help="Optional export root directory (defaults to Desktop or workspace/exports)")
    args = parser.parse_args()

    ws = Path(args.workspace).expanduser().resolve()
    if args.ensure_running:
        info = ensure_running_workbench(
            ws,
            port=args.port,
            open_browser=args.open,
            cms_python_dir=args.cms_python_dir,
            cms_ts_sanitizer=args.cms_ts_sanitizer,
            export_dir=args.export_dir,
        )
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    instance_id = args.instance_id.strip() or secrets.token_hex(8)
    srv, _ = create_server(
        ws,
        args.port,
        cms_python_dir=args.cms_python_dir,
        cms_ts_sanitizer=args.cms_ts_sanitizer,
        export_dir=args.export_dir,
        instance_id=instance_id,
    )
    actual_port = srv.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    lock_path = ws / ".geo-workbench.json"
    try:
        atomic_write_text(
            lock_path,
            json.dumps(
                {"pid": os.getpid(), "instance_id": instance_id, "port": actual_port, "url": url, "workspace": str(ws)},
                ensure_ascii=False,
                indent=2,
            ) + "\n",
        )
    except OSError:
        pass
    print(f"GEO Article Factory Workbench running at {url}", flush=True)
    print(f"Workspace: {ws}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    if args.open:
        open_browser_url(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        srv.server_close()
        try:
            cur = read_json_if_exists(lock_path, {})
            if isinstance(cur, dict) and cur.get("pid") == os.getpid():
                lock_path.unlink(missing_ok=True)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
