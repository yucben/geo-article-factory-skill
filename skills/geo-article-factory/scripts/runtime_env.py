#!/usr/bin/env python3
"""Cross-OS runtime helpers (UTF-8 stdio/subprocesses, Node version probe, detached spawn).

Zero external dependencies (Python 3.9+ stdlib only).
Prevents Windows cp1252/gbk and POSIX LC_ALL=C UnicodeEncodeError/UnicodeDecodeError crashes.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Mapping, Sequence


def configure_utf8_stdio() -> None:
    """Ensure stdout/stderr never crash when printing UTF-8 JSON or CJK paths on non-UTF8 consoles."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def utf8_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build an environment dict that forces UTF-8 mode in Python child processes."""
    env = dict(os.environ if base_env is None else base_env)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run_utf8(
    cmd: Sequence[str],
    *,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess with deterministic UTF-8 decoding across Windows, macOS, and Linux."""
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


def parse_node_version(
    node_bin: str | None = None, *, cwd: Path | None = None, env: Mapping[str, str] | None = None,
) -> tuple[tuple[int, int, int] | None, str]:
    """Return ((major, minor, patch), raw_version_str) for Node.js, or (None, '')."""
    exe = node_bin or shutil.which("node")
    if not exe:
        return None, ""
    try:
        proc = run_utf8([exe, "--version"], cwd=cwd, env=env, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None, ""
    if proc.returncode != 0:
        return None, ""
    raw = proc.stdout.strip().lstrip("v")
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", raw)
    if not m:
        return None, raw
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))), raw


def detached_popen_kwargs() -> dict:
    """Return OS-appropriate subprocess.Popen kwargs for launching a detached daemon process."""
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        return {"creationflags": flags, "close_fds": True}
    return {"start_new_session": True, "close_fds": True}


def windows_no_window_kwargs() -> dict:
    """Return subprocess kwargs that prevent a transient Windows console window."""
    if os.name != "nt":
        return {}
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
