"""Offline anti-defensive-copy checks for doctor, lint and the workbench."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

_SIBLING = Path(__file__).resolve().parents[2] / "anti-defensive-copy"
_TIMEOUT = 5


def _windows_no_window_kwargs() -> dict:
    """Return subprocess kwargs that prevent a transient Windows console window."""
    if os.name != "nt":
        return {}
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


def _valid_skill(root: Path) -> bool:
    manifest = root / "SKILL.md"
    if not manifest.is_file() or not manifest.resolve().is_relative_to(root):
        return False
    lines = manifest.read_text(encoding="utf-8-sig").splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        return False
    return any(re.fullmatch(r"""name:\s*(['"]?)anti-defensive-copy\1\s*""", line)
               for line in lines[1:lines.index("---", 1)])


def _global_command(env: dict, excluded: list[Path]) -> Path | None:
    # An absolute PATH may include ~/.local/bin even when the caller starts in ~.
    cwd = Path.cwd().resolve()

    def trusted(directory: Path) -> bool:
        return directory != cwd and not any(directory.is_relative_to(p) for p in excluded)

    # Do not let Windows implicitly search cwd, or a launcher inherit a relative PATH.
    dirs = []
    for entry in env.get("PATH", "").split(os.pathsep):
        if os.name == "nt" and len(entry) >= 2 and entry[0] == entry[-1] == '"':
            entry = entry[1:-1]
        path = Path(entry)
        if path.is_absolute():
            try:
                path = path.resolve(strict=True)
                if path.is_dir() and trusted(path):
                    dirs.append(path)
            except (OSError, RuntimeError, ValueError):
                continue
    env["PATH"] = os.pathsep.join(map(str, dirs))
    env.pop("PYTHONPATH", None)
    extensions = (".exe", ".cmd", ".bat", ".com") if os.name == "nt" else ("",)
    for directory in dirs:
        for ext in extensions:
            cmd = directory / ("check-defensive-copy" + ext)
            try:
                if cmd.is_file() and os.access(cmd, os.X_OK) and trusted(cmd.resolve(strict=True).parent):
                    return cmd
            except (OSError, RuntimeError, ValueError):
                continue
    return None


def _invalid_number(value: str):
    raise ValueError("Non-finite JSON number")


def _unique_object(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def _scan(command: list[str], root: Path, env: dict, text: str, name: str = "draft.md") -> tuple[list, list]:
    proc = subprocess.run(
        [*command, "--stdin", "--name", name, "--include-legal", "--format", "json"],
        input=text.encode("utf-8"), cwd=root, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, timeout=_TIMEOUT, **_windows_no_window_kwargs(),
    )
    data = json.loads(proc.stdout.decode("utf-8"), object_pairs_hook=_unique_object,
                      parse_constant=_invalid_number)
    docs = data["documents"]
    if not isinstance(docs, list) or len(docs) != 1:
        raise ValueError("Expected one document")
    doc = docs[0]
    if doc["source"] != name or doc["zone"] != "BODY" or not isinstance(doc["findings"], list):
        raise ValueError("Document was not scanned")
    errors, warnings = [], []
    for finding in doc["findings"]:
        code, line = finding["code"], finding.get("line")
        if not re.fullmatch("[A-Z][A-Z0-9_]{0,63}", code):
            raise ValueError("Invalid finding code")
        if line is not None and (type(line) is not int or not 1 <= line <= 2**31):
            raise ValueError("Invalid finding line")
        bucket = {"ERROR": errors, "WARNING": warnings}[finding["severity"]]
        bucket.append(f"{code}:{line}" if line else code)

    for key, count in (("errors", len(errors)), ("warnings", len(warnings))):
        if any(type(obj[key]) is not int or obj[key] != count for obj in (data, doc)):
            raise ValueError("Inconsistent finding counts")
    passed = not errors
    if data["ok"] is not passed or proc.returncode != int(not passed):
        raise ValueError("Inconsistent checker exit status")
    return errors, warnings


def _check(draft: Path | None, workspace: Path | None) -> dict:
    report = dict(skill_installed=False, available=False, passed=False, status="broken",
                  source="", errors=[], warnings=[])
    try:
        configured = os.environ.get("GEO_FACTORY_COPY_SKILL_DIR")
        excluded = [p.resolve() for p in (workspace, draft and draft.parent) if p]
        root = _SIBLING if configured is None else Path(configured)
        extra = Path(os.environ.get("GEO_FACTORY_SKILLS_DIR", ""))
        if configured is None and extra.is_absolute() and not root.exists() and not root.is_symlink():
            root = extra / "anti-defensive-copy"
        if configured is None and root.is_symlink():
            target = root.resolve()
            if target == Path.cwd().resolve() or any(target.is_relative_to(p) for p in excluded):
                return dict(report, status="missing_skill", errors=["Untrusted anti-defensive-copy workspace link."])
        if not root.is_absolute() or not _valid_skill(root.resolve()):
            return dict(report, status="missing_skill", errors=["Missing or invalid anti-defensive-copy/SKILL.md."])
        report["skill_installed"] = True
        root = root.resolve()
        script = root / "scripts" / "check_defensive_copy.py"
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        if script.is_file() and script.resolve().is_relative_to(root):
            command = [sys.executable, "-I", "-B", "-X", "utf8", str(script)]
        else:
            checker = None
            if configured is None and not script.exists() and not script.is_symlink():
                checker = _global_command(env, excluded)
            if not checker:
                return dict(report, status="missing_checker", errors=["Missing check-defensive-copy checker."])
            command = [str(checker)]
        report["source"] = command[-1]

        clean, _ = _scan(command, root, env, "Customer support replies within 24 hours.")
        bad, _ = _scan(command, root, env, "提交预约不构成服务承诺。")
        if clean or not bad:
            return dict(report, errors=["check-defensive-copy failed its sample checks."])
        if draft is None:
            return dict(report, available=True, passed=True, status="ready")
        if not draft.is_file():
            return dict(report, errors=["Missing draft file."])
        name = "draft" + (draft.suffix if re.fullmatch(r"\.[a-zA-Z0-9]+", draft.suffix) else ".md")
        errors, warnings = _scan(command, root, env, draft.read_text(encoding="utf-8"), name)
        return dict(report, available=True, passed=not errors, status="failed" if errors else "passed",
                    errors=errors[:12], warnings=warnings)
    except subprocess.TimeoutExpired:
        return dict(report, errors=["check-defensive-copy timed out."])
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
        # Checker streams and exceptions can contain private draft text or local paths.
        return dict(report, errors=[f"check-defensive-copy could not complete ({type(exc).__name__})."])


def probe_copy(*, workspace: Path | None = None) -> dict:
    """Require an installed skill and a checker that accepts good copy and rejects bad copy."""
    return _check(None, workspace)


def check_copy(draft: Path, *, workspace: Path | None = None) -> dict:
    """Run the same checks before giving the checker any draft content."""
    return _check(draft, workspace)
