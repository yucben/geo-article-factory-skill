#!/usr/bin/env python3
"""Read-only, offline setup inventory. Only the installed factory is trusted code."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import sys

SETUP = Path(__file__).resolve().parents[1]
DEFAULT_FACTORY = SETUP.parent / "geo-article-factory"


def local_config(path: Path) -> str:
    if not path.is_file():
        return "invalid" if path.exists() or path.is_symlink() else "missing"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            sites = data.get("sites", {})
            if isinstance(sites, dict) and all(isinstance(s, dict) for s in sites.values()):
                return "ok"
    except (OSError, ValueError, RecursionError):
        pass
    return "invalid"


def is_link(path: Path) -> bool:
    """Include Windows junctions on Python versions before Path.is_junction()."""
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(info.st_mode) or (
        os.name == "nt" and info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    )


def kb_status(directory: Path, value: str) -> str:
    if not value:
        return "unconfigured"
    if os.name != "nt" and PureWindowsPath(value).drive:
        return "external"
    try:
        path = directory / value
        if not path.is_relative_to(directory):
            return "external"
        # Check every component before following it, including links back into this site.
        current = directory
        for part in path.relative_to(directory).parts:
            current = current.parent if part == ".." else current / part
            if not current.is_relative_to(directory) or is_link(current):
                return "external"
        if not path.is_file():
            return "missing"
        with path.open(encoding="utf-8-sig") as source:
            status = "empty"
            while chunk := source.read(8192):
                if chunk.strip():
                    status = "present"
            return status
    except (OSError, ValueError):
        return "unreadable"


def inspect_site(directory: Path, loader) -> dict:
    kb_dir = directory / "knowledge-base"
    linked = is_link(directory)
    site = {
        "id": directory.name,
        "kb_candidate": not linked and not is_link(kb_dir) and any(
            not is_link(p) and p.is_file() for p in kb_dir.glob("*.md")
        ),
        "profile": "unchecked",
    }
    path = directory / "profile.json"
    if linked or is_link(path):
        site["profile"] = "invalid"
    elif not path.is_file():
        site["profile"] = "invalid" if path.exists() else "missing"
    elif loader:
        try:
            # load_profile resolves symlinks before we can check the original binding.
            profile = loader.validate_profile(json.loads(path.read_text(encoding="utf-8")))
            if profile["id"] != directory.name:
                site["profile"] = "id_mismatch"
            else:
                site.update(
                    profile="ok", languages=profile["languages"],
                    geo_audience=profile.get("geo_audience", ""),
                    site_url=bool(profile["site_url"]),
                    kb=kb_status(directory, profile["default_kb"]),
                    verified_links=len(profile["verified_links"]),
                    allow_any_links=profile["allow_any_links"],
                )
        except (OSError, ValueError, TypeError, AttributeError, OverflowError, RuntimeError):
            # Loader exceptions may quote private input. Never forward them.
            site["profile"] = "invalid"
    return site


def inspect_factory(factory: Path, workspace: Path, report: dict):
    if not factory.exists():
        return None
    report["factory"] = "invalid"
    scripts = factory / "scripts"
    # Import only the explicitly trusted installation, never a namesake from cwd.
    if workspace == factory or not all((scripts / f).is_file() for f in (
        "doctor.py", "profile_loader.py", "runtime_env.py", "version_check.py",
    )):
        return None
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(scripts))
    try:
        import doctor
        import profile_loader

        ready = doctor.probe_readiness(workspace, setup_dir=SETUP)
        for key in ("ok", "installation_complete", "preview_ready", "skills", "missing_skills",
                    "check_defensive_copy", "next_actions"):
            report[key] = ready[key]
        # Keep installation paths and host configuration out of the inventory.
        report["copy_check"] = {k: v for k, v in ready["copy_check"].items() if k != "source"}
        report["companions"] = {
            "planner": ready["companion_planner_installed"],
            "publisher": ready["companion_publisher_installed"],
        }
        node = ready["node"]
        home = Path.home()
        report["environment"] = {
            "python_ok": ready["python"]["ok"],
            "node_ok": node["ok_for_build"],
            "npm": bool(node["npm_bin"]),
            "sharp": node["sharp_found"],
            "markdown_it": node["markdown_it_found"],
            "sharp_ok": node["sharp_ok"],
            "markdown_it_ok": node["markdown_it_ok"],
        }
        report["optional"] = {
            "review_tier": doctor._detect_review_tier(home)["recommended_tier"],
            "browser_drivers": doctor._detect_browser_drivers(home),
            "ts_cms_hook": node["ok_for_ts_cms_hook"],
        }
        if not ready["skills"]["geo-article-factory"] and not ready["preview_ready"]:
            return None
        report["builtin_sites"] = [site["id"] for site in profile_loader.list_profiles()]
        if ready["skills"]["geo-article-factory"]:
            report["factory"] = "ok"
        return profile_loader
    except (ImportError, SyntaxError, OSError, AttributeError, KeyError, TypeError, ValueError, RuntimeError):
        report.update(ok=False, installation_complete=False, preview_ready=False)
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--factory-dir", default=DEFAULT_FACTORY, type=Path,
                        help="Trusted installed geo-article-factory skill root")
    args = parser.parse_args()
    workspace = args.workspace.expanduser().resolve()
    factory = args.factory_dir.expanduser().resolve()
    report = {
        "ok": False, "installation_complete": False, "preview_ready": False,
        "skills": None, "missing_skills": ["geo-article-factory"],
        "check_defensive_copy": False, "copy_check": None,
        "next_actions": ["Install or repair geo-article-factory, or pass --factory-dir with its trusted directory."],
        "factory": "missing",
        "workspace": "missing", "local_config": "missing",
        "companions": {
            "planner": (factory.parent / "geo-topic-planner" / "SKILL.md").is_file(),
            "publisher": (factory.parent / "geo-cms-publisher" / "SKILL.md").is_file(),
        },
        "environment": None, "optional": None, "builtin_sites": [], "sites": [],
    }
    loader = inspect_factory(factory, workspace, report)
    root = workspace / "profiles"
    try:
        with os.scandir(workspace) as entries:
            has_profiles = any(Path(entry.path) == root for entry in entries)
        if workspace == factory or (workspace / "SKILL.md").is_file() or is_link(root):
            report["workspace"] = "invalid"
        else:
            report["workspace"] = "ok"
            report["local_config"] = local_config(workspace / ".geo-factory-local.json")
            if has_profiles:
                if not os.access(root, os.X_OK):
                    raise PermissionError
                # Path.is_dir() can silently hide inaccessible entries on Python 3.14.
                report["sites"] = [
                    inspect_site(p, loader) for p in sorted(root.iterdir())
                    if stat.S_ISDIR(p.stat().st_mode)
                ]
    except FileNotFoundError:
        # A directory disappearing mid-scan leaves an incomplete inventory.
        if report["workspace"] == "ok":
            report["workspace"] = "invalid"
    except OSError:
        report["workspace"] = "invalid"
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
