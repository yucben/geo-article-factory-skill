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


def _trusted_command(name: str, workspace: Path) -> str | None:
    found = shutil.which(name)
    if not found:
        return None
    path = Path(found)
    try:
        # The launcher may run from home or /, with trusted tools under it.
        cwd = Path.cwd().resolve()
        if not path.is_absolute() or path.parent.resolve() == cwd:
            return None
        target = path.resolve()
        if (target.parent != cwd and not path.is_relative_to(workspace)
                and not target.is_relative_to(workspace)):
            return found
    except (OSError, RuntimeError):
        pass
    return None


def _node_env() -> dict[str, str]:
    # NODE_OPTIONS can run arbitrary code even during a package probe.
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("NODE_")}


def _package_roots(workspace: Path) -> list[str]:
    roots = [SKILL_DIR]
    repo = SKILL_DIR.parent.parent
    try:
        if SKILL_DIR.parent.name == "skills" and (repo / "scripts/run_py.mjs").is_file():
            manifest = json.loads((repo / "package.json").read_text(encoding="utf-8"))
            if manifest.get("name") == "geo-article-factory-skill":
                roots.append(repo)
    except (OSError, ValueError, AttributeError, RecursionError):
        pass
    pkg = Path(os.environ.get("GEO_FACTORY_NODE_PKG", ""))
    if (pkg.is_absolute() and pkg.name == "package.json" and pkg.is_file()
            and not pkg.resolve().is_relative_to(workspace)):
        roots.insert(0, pkg.resolve().parent)
    return [str(root) for root in roots]


def _probe_node_packages(node_bin: str, workspace: Path, env: dict) -> dict:
    # Check the entry point, package identity and actual import separately. Never
    # load a dependency just because Node can find it in some ancestor directory.
    probe = """
    const fs = require('node:fs'), path = require('node:path');
    const {createRequire} = require('node:module');
    const roots = JSON.parse(process.argv[1]);
    const result = {};
    for (const name of ['sharp', 'markdown-it']) {
      const status = result[name] = {found: false, ok: false};
      for (const root of roots) {
        let lib;
        try {
          const req = createRequire(path.join(root, 'package.json'));
          const dir = path.join(root, 'node_modules', name);
          const entry = fs.realpathSync(req.resolve(name));
          if (!entry.startsWith(dir + path.sep)) continue;
          status.found = true;
          const manifest = path.join(dir, 'package.json');
          if (!fs.existsSync(manifest) || JSON.parse(fs.readFileSync(manifest, 'utf8')).name !== name) break;
          lib = req(name);
        } catch { continue; }
        // build_html retries falsy exports, but asset_tool takes the first sharp it loads.
        if (name === 'markdown-it' && !lib) continue;
        try {
          if (name === 'sharp') {
            const image = lib();
            status.ok = ['webp', 'png', 'resize', 'rotate', 'metadata', 'toBuffer']
              .every(method => typeof image[method] === 'function');
          } else {
            const md = new lib();
            status.ok = md.render('ok').includes('ok') &&
              md.renderer.render(md.parse('ok', {}), md.options, {}).includes('ok');
          }
        } catch {}
        break;  // A loaded but unusable export masks all later packages.
      }
    }
    console.log(JSON.stringify(result));
    """
    try:
        proc = run_utf8([node_bin, "-e", probe, json.dumps(_package_roots(workspace))],
                        timeout=15, cwd=SKILL_DIR, env=env)
        if proc.returncode == 0:
            result = json.loads(proc.stdout)
            if isinstance(result, dict) and all(isinstance(result.get(k), dict) for k in ("sharp", "markdown-it")):
                return result
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass
    return {}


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


_FACTORY = "geo-article-factory"
_SETUP = "setup-geo-factory-skill"
_PLANNER = "geo-topic-planner"
_PUBLISHER = "geo-cms-publisher"
_COPY = "anti-defensive-copy"


def _skill_present(root: Path, name: str, required: tuple[str, ...] = ()) -> bool:
    try:
        lines = (root / "SKILL.md").read_text(encoding="utf-8-sig").splitlines()
        return (bool(lines) and lines[0] == "---" and f"name: {name}" in lines[1:lines.index("---", 1)]
                and all((root / f).is_file() for f in required))
    except (OSError, ValueError):
        return False


def find_companion(name: str, *, setup_dir: Path | None = None) -> Path | None:
    """Locate only trusted GEO companions that contain their required entry points."""
    required = {
        _SETUP: ("scripts/inspect_setup.py", "assets/example.en.md", "assets/example.zh.md"),
        _PLANNER: ("scripts/planner_common.py", "scripts/score_candidates.py", "scripts/manage_topic_bank.py",
                   "scripts/collect_seeds.py", "scripts/export_batch_plan.py", "scripts/configure_judges.py"),
        _PUBLISHER: (),
    }
    if name not in required:
        return None
    candidates = [SKILL_DIR.parent / name]
    extra = Path(os.environ.get("GEO_FACTORY_SKILLS_DIR", ""))
    if extra.is_absolute():
        candidates.append(extra / name)
    if name == _SETUP and setup_dir:
        candidates.append(setup_dir)
    for root in candidates:
        if _skill_present(root, name, required[name]):
            return root.resolve()
    return None


def _factory_files() -> tuple[bool, bool]:
    """The standalone converter uses a subset of the production installation."""
    preview = (
        "profile_loader.py", "runtime_env.py", "audit_helpers.py", "init_profile.py", "convert_md_to_html.py",
        "verify_html.py", "build_html.mjs", "profile_loader.mjs", "pre_review_lint.py", "copy_check.py",
    )
    production = (
        "doctor.py", "version_check.py", "init_article.py", "init_batch.py", "asset_tool.mjs",
        "run_panel_review.py", "export_publish_bundle.py", "workbench.py", "workbench_planner.py",
        "workbench_ui/index.html", "workbench_ui/styles.css", "workbench_ui/app.js",
        "workbench_ui/planner.js", "workbench_ui/publish.js",
        "sync_publish.py", "sync_sitemap.py", "net_safety.py", "audit_site_links.py",
    )
    can_preview = _skill_present(SKILL_DIR, _FACTORY, ("package.json", *(f"scripts/{s}" for s in preview)))
    return can_preview, can_preview and all((SCRIPTS_DIR / f).is_file() for f in production)


def probe_readiness(workspace: Path, *, setup_dir: Path | None = None) -> dict:
    """Read-only offline installation checks for doctor, setup and workbench."""
    ws = workspace.expanduser().resolve()
    can_preview, factory_installed = _factory_files()
    skills = {
        _SETUP: find_companion(_SETUP, setup_dir=setup_dir) is not None,
        _PLANNER: find_companion(_PLANNER) is not None,
        _FACTORY: factory_installed,
        _PUBLISHER: find_companion(_PUBLISHER) is not None,
    }
    try:
        if not (SCRIPTS_DIR / "copy_check.py").is_file():
            raise ImportError
        from copy_check import probe_copy
        copy = probe_copy(workspace=ws)
    except (ImportError, SyntaxError):
        can_preview = skills[_FACTORY] = False
        copy = {"skill_installed": False, "available": False, "passed": False, "status": "broken",
                "errors": ["Restore geo-article-factory/scripts/copy_check.py."], "warnings": [], "source": ""}
    skills[_COPY] = copy["skill_installed"]
    missing = [name for name, installed in skills.items() if not installed]

    py_ok = sys.version_info >= (3, 9)
    node_bin = _trusted_command("node", ws)
    env = _node_env()
    version, raw = parse_node_version(node_bin, cwd=SKILL_DIR, env=env) if node_bin else (None, "")
    node_ok = bool(version and version >= (18, 0, 0))
    packages = _probe_node_packages(node_bin, ws, env) if node_ok else {}
    sharp = packages.get("sharp", {})
    markdown_it = packages.get("markdown-it", {})
    packages_ok = sharp.get("ok", False) and markdown_it.get("ok", False)
    preview_ready = can_preview and py_ok and node_ok and packages_ok
    complete = preview_ready and not missing and copy["available"] and copy["passed"]

    next_actions: list[str] = []
    for name in missing:
        if name == _COPY:
            next_actions.append("Install anti-defensive-copy from https://github.com/yucben/anti-defensive-copy-skill "
                                "alongside the factory or set GEO_FACTORY_COPY_SKILL_DIR to its absolute directory.")
        else:
            action = f"Install or repair {name} from https://github.com/yucben/geo-article-factory-skill."
            if name != _FACTORY:
                action += " For a separate installation, set GEO_FACTORY_SKILLS_DIR to the trusted skills directory."
            next_actions.append(action)
    if skills[_COPY] and not copy["available"]:
        next_actions.append("Restore anti-defensive-copy/scripts/check_defensive_copy.py and rerun the check.")
    if not py_ok:
        next_actions.append("Upgrade Python to 3.9+ (https://www.python.org/downloads/).")
    if not node_ok:
        next_actions.append("Install Node.js 18+ LTS (https://nodejs.org/).")
    elif not packages_ok:
        if os.environ.get("GEO_FACTORY_NODE_PKG"):
            next_actions.append("Repair sharp and markdown-it in the project selected by GEO_FACTORY_NODE_PKG "
                                "or unset the variable to use the factory packages.")
        else:
            next_actions.append("Install sharp and markdown-it in geo-article-factory with npm install --no-audit --no-fund.")

    return {
        "ok": complete,
        "installation_complete": complete,
        "preview_ready": preview_ready,
        "skills": skills,
        "missing_skills": missing,
        "copy_check": copy,
        "check_defensive_copy": copy["available"],
        "companion_planner_installed": skills[_PLANNER],
        "companion_publisher_installed": skills[_PUBLISHER],
        "python": {"executable": sys.executable, "version": platform.python_version(), "ok": py_ok},
        "node": {
            "bin": node_bin,
            "npm_bin": _trusted_command("npm", ws),
            "version": raw or None,
            "ok_for_build": node_ok,
            "ok_for_ts_cms_hook": bool(version and version >= (22, 6, 0)),
            "sharp_found": sharp.get("found", False),
            "markdown_it_found": markdown_it.get("found", False),
            "sharp_ok": sharp.get("ok", False),
            "markdown_it_ok": markdown_it.get("ok", False),
            "install_cmd": f'npm --prefix "{SKILL_DIR}" install --no-audit --no-fund',
        },
        "next_actions": next_actions,
    }


def diagnose(workspace: Path, *, allow_network: bool = True) -> dict:
    ws = workspace.expanduser().resolve()
    home = Path.home()
    readiness = probe_readiness(ws)
    update_info = check_for_update(ws, allow_network=allow_network, background=False)
    if update_info.get("has_update"):
        commands = " then ".join(f"`{cmd}`" for cmd in update_info["update_commands"]["npx_skills"].splitlines())
        readiness["next_actions"].append(
            f"Skill update available: v{update_info['current']} -> v{update_info['latest']} "
            f"({update_info['release_url']}). Check local changes first. Run {commands} "
            "or merge the skill directories manually, preserving project files and private settings."
        )
    return {
        **readiness,
        "version": update_info["current"],
        "update": update_info,
        "os": platform.system().lower(),
        "is_wsl": _is_wsl(),
        "skill_dir": str(SKILL_DIR),
        "workspace": str(ws),
        "review": _detect_review_tier(home),
        "browser_drivers": _detect_browser_drivers(home),
    }


def install_node_deps(workspace: Path | None = None) -> dict:
    npm_bin = _trusted_command("npm", workspace) if workspace else shutil.which("npm")
    if workspace and not _trusted_command("node", workspace):
        return {"ok": False, "error": "Install Node.js 18+ LTS on PATH outside the workspace."}
    if not npm_bin:
        return {"ok": False, "error": "npm not found on PATH. Install Node.js 18+ LTS from https://nodejs.org/ first."}
    pkg_json = SKILL_DIR / "package.json"
    if not pkg_json.is_file():
        return {"ok": False, "error": f"package.json not found inside {SKILL_DIR}."}
    try:
        proc = run_utf8([npm_bin, "install", "--no-audit", "--no-fund"], cwd=SKILL_DIR, env=_node_env(), timeout=240)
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
        install_result = install_node_deps(ws)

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

    if write_error is not None or (install_result is not None and not install_result.get("ok")):
        report["ok"] = False
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
