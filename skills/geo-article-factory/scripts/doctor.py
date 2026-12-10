#!/usr/bin/env python3
"""Cross-host environment probe and one-shot dependency installer for geo-article-factory.

Helps any agent host (Claude Code, Codex, Cursor, Antigravity, WorkBuddy, Cindy, OpenClaw)
inspect Python, Node.js, sharp/markdown-it, anti-defensive CLI, multi-vendor review tier,
and browser automation drivers in a single deterministic JSON call.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
sys.path.insert(0, str(SCRIPTS_DIR))

from runtime_env import configure_utf8_stdio, parse_node_version, run_utf8  # noqa: E402
from version_check import check_for_update  # noqa: E402

configure_utf8_stdio()


def _probe_node_packages(node_bin: str, workspace: Path) -> tuple[bool, bool]:
    roots = [
        str(SKILL_DIR / "package.json"),
        str(SKILL_DIR.parent.parent / "package.json"),
        str(SKILL_DIR.parent.parent.parent / "package.json"),
        str(workspace / "package.json"),
    ]
    probe = (
        "import fs from 'node:fs'; import path from 'node:path'; import { createRequire } from 'node:module';\n"
        f"const roots = {json.dumps(roots)}; roots.push(path.resolve(process.cwd(), 'package.json'));\n"
        "if (process.env.GEO_FACTORY_NODE_PKG) roots.unshift(path.resolve(process.env.GEO_FACTORY_NODE_PKG));\n"
        "let sharp=false, mdit=false;\n"
        "for (const p of roots) {\n"
        "  if (!fs.existsSync(p)) continue;\n"
        "  const r = createRequire(p);\n"
        "  if (!sharp) { try { r('sharp'); sharp=true; } catch {} }\n"
        "  if (!mdit) { try { r('markdown-it'); mdit=true; } catch {} }\n"
        "}\n"
        "console.log(JSON.stringify({ sharp_ok: sharp, markdown_it_ok: mdit }));\n"
    )
    proc = run_utf8([node_bin, "--input-type=module", "-e", probe], timeout=15)
    if proc.returncode != 0:
        return False, False
    try:
        data = json.loads(proc.stdout.strip())
        return bool(data.get("sharp_ok")), bool(data.get("markdown_it_ok"))
    except json.JSONDecodeError:
        return False, False


def _is_wsl() -> bool:
    if platform.system().lower() != "linux":
        return False
    if "microsoft" in platform.release().lower():
        return True
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        return False


def _detect_review_tier(home: Path) -> dict:
    herdr_script = home / ".agents" / "skills" / "herdr-orch" / "scripts" / "run_cross_vendor_review.py"
    herdr_available = herdr_script.is_file()
    detected_clis = [cli for cli in ("codex", "claude", "agy", "gemini", "opencode") if shutil.which(cli)]
    detected_api_keys = [
        key for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY")
        if os.environ.get(key)
    ]

    if herdr_available:
        tier = "A"
        mode_hint = "run_panel_review.py --mode herdr-orch (automatic cross-vendor panel)"
    elif detected_clis or detected_api_keys:
        tier = "C"
        mode_hint = "run_panel_review.py --mode prompt-only -> invoke another vendor CLI/API (or host multi-model subagents if supported) -> --mode ingest"
    else:
        tier = "B_or_D"
        mode_hint = "If this host supports multi-vendor subagents use Tier B (--mode prompt-only + --mode ingest); otherwise use Tier D (human relay or explicit single_vendor_fallback)."

    return {
        "recommended_tier": tier,
        "herdr_orch": herdr_available,
        "detected_clis": detected_clis,
        "detected_api_keys": detected_api_keys,
        "mode_hint": mode_hint,
    }


def _detect_browser_drivers(home: Path) -> list[str]:
    drivers: list[str] = []
    if shutil.which("ego-browser") or (home / ".local" / "bin" / "ego-browser").is_file():
        drivers.append("ego-browser")
    if shutil.which("playwright"):
        drivers.append("playwright")
    if shutil.which("agent-browser"):
        drivers.append("agent-browser")
    if not drivers:
        drivers.append("host_mcp_or_manual")
    return drivers


def diagnose(workspace: Path, *, allow_network: bool = True) -> dict:
    ws = workspace.expanduser().resolve()
    home = Path.home()
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    node_bin = shutil.which("node")
    node_tuple, node_raw = parse_node_version(node_bin) if node_bin else (None, "")
    sharp_ok, mdit_ok = _probe_node_packages(node_bin, ws) if node_bin else (False, False)
    npm_bin = shutil.which("npm")
    install_cmd = f'npm --prefix "{SKILL_DIR}" install --no-audit --no-fund'

    review = _detect_review_tier(home)
    update_info = check_for_update(ws, allow_network=allow_network, background=False)
    companion_planner = SKILL_DIR.parent / "geo-topic-planner" / "SKILL.md"
    companion_publisher = SKILL_DIR.parent / "geo-cms-publisher" / "SKILL.md"

    next_actions: list[str] = []
    if sys.version_info < (3, 9):
        next_actions.append("Upgrade Python to 3.9+ (https://www.python.org/downloads/).")
    if not node_bin or not node_tuple or node_tuple < (18, 0, 0):
        next_actions.append("Install Node.js 18+ LTS (https://nodejs.org/).")
    elif not (sharp_ok and mdit_ok):
        next_actions.append(f"Install Node runtime packages inside the skill directory: {install_cmd}")
    if not shutil.which("check-defensive-copy"):
        next_actions.append("Optional (recommended): install check-defensive-copy from https://github.com/yucben/anti-defensive-copy-skill.")
    if update_info.get("has_update"):
        next_actions.append(
            f"Skill update available: v{update_info['current']} -> v{update_info['latest']} "
            f"({update_info['release_url']}). Run `{update_info['update_commands']['npx_skills']}` "
            f"or overwrite only skills/ directories (preserving profiles/, articles/, knowledge-bases/, .geo-factory-local.json)."
        )

    return {
        "ok": sys.version_info >= (3, 9) and bool(node_tuple and node_tuple >= (18, 0, 0)) and sharp_ok and mdit_ok,
        "version": update_info["current"],
        "update": update_info,
        "os": platform.system().lower(),
        "is_wsl": _is_wsl(),
        "skill_dir": str(SKILL_DIR),
        "workspace": str(ws),
        "companion_planner_installed": companion_planner.is_file(),
        "companion_publisher_installed": companion_publisher.is_file(),
        "python": {
            "executable": sys.executable,
            "version": py_ver,
            "ok": sys.version_info >= (3, 9),
        },
        "node": {
            "bin": node_bin,
            "npm_bin": npm_bin,
            "version": node_raw or None,
            "ok_for_build": bool(node_tuple and node_tuple >= (18, 0, 0)),
            "ok_for_ts_cms_hook": bool(node_tuple and node_tuple >= (22, 6, 0)),
            "sharp_ok": sharp_ok,
            "markdown_it_ok": mdit_ok,
            "install_cmd": install_cmd,
        },
        "check_defensive_copy": bool(shutil.which("check-defensive-copy")),
        "review": review,
        "browser_drivers": _detect_browser_drivers(home),
        "next_actions": next_actions,
    }


def install_node_deps() -> dict:
    npm_bin = shutil.which("npm")
    if not npm_bin:
        return {"ok": False, "error": "npm not found on PATH. Install Node.js 18+ LTS from https://nodejs.org/ first."}
    pkg_json = SKILL_DIR / "package.json"
    if not pkg_json.is_file():
        return {"ok": False, "error": f"package.json not found inside {SKILL_DIR}."}
    try:
        proc = run_utf8([npm_bin, "install", "--no-audit", "--no-fund"], cwd=SKILL_DIR, timeout=240)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "npm install timed out after 240s; check network or npm registry settings."}
    except OSError as exc:
        return {"ok": False, "error": f"Failed to launch npm ({npm_bin}): {exc}"}
    if proc.returncode != 0:
        return {
            "ok": False,
            "returncode": proc.returncode,
            "error": (proc.stderr or proc.stdout or "npm install failed").strip()[-800:],
        }
    return {"ok": True, "installed_in": str(SKILL_DIR)}


def write_local_config(workspace: Path, report: dict) -> Path:
    ws = workspace.expanduser().resolve()
    cfg_path = ws / ".geo-factory-local.json"
    existing: dict = {}
    if cfg_path.is_file():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Refusing to overwrite malformed {cfg_path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ValueError(f"Refusing to overwrite {cfg_path}: expected a JSON object at top level.")
        existing = loaded
    existing.setdefault("review_tier", report["review"]["recommended_tier"])
    existing.setdefault("browser_drivers", report["browser_drivers"])
    existing.setdefault("sites", {})
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect runtime readiness and host capabilities for geo-article-factory.")
    parser.add_argument("--workspace", default=".", help="Workspace directory (default: current directory)")
    parser.add_argument("--install-deps", action="store_true", help="Install sharp & markdown-it inside the skill directory via npm")
    parser.add_argument("--write-local", action="store_true", help="Create or update <workspace>/.geo-factory-local.json with detected host capabilities")
    parser.add_argument("--offline", action="store_true", help="Skip remote skill version check")
    args = parser.parse_args()

    ws = Path(args.workspace).expanduser().resolve()
    install_result = None
    if args.install_deps:
        install_result = install_node_deps()

    report = diagnose(ws, allow_network=not args.offline)
    if install_result is not None:
        report["install_result"] = install_result
    write_error = None
    if args.write_local:
        try:
            cfg_path = write_local_config(ws, report)
            report["local_config_path"] = str(cfg_path)
        except ValueError as exc:
            write_error = str(exc)
            report["local_config_error"] = write_error

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if write_error is not None:
        return 1
    if install_result is not None and not install_result.get("ok"):
        return 1
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
