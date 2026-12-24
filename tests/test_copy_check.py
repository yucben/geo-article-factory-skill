"""Exercise the adapter with isolated installations, without any host skill or CLI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ADAPTER = Path(__file__).resolve().parents[1] / "skills/geo-article-factory/scripts/copy_check.py"
MANIFEST = "---\nname: anti-defensive-copy\n---\n"
CHECKER = """
import json, sys
name = sys.argv[sys.argv.index('--name') + 1]
assert '--stdin' in sys.argv and '--include-legal' in sys.argv
text = sys.stdin.read()
assert '<article>' not in text or name == 'draft.html'
error = '不构成服务承诺' in text or 'error' in text
warn = 'warning' in text
items = []
if error:
    items.append(dict(severity='ERROR', code='HARD_DISCLAIMER', line=1))
if warn:
    items.append(dict(severity='WARNING', code='META_REFUSAL', line=2))
counts = dict(errors=int(error), warnings=int(warn))
doc = dict(source=name, zone='BODY', findings=items, **counts)
data = dict(ok=not error, documents=[doc], **counts)
print(json.dumps(data))
sys.exit(int(error))
"""
RUN = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import copy_check
copy_check._TIMEOUT = float(sys.argv[2])
workspace = Path(sys.argv[3])
if len(sys.argv) > 4:
    result = copy_check.check_copy(Path(sys.argv[4]), workspace=workspace)
else:
    result = copy_check.probe_copy(workspace=workspace)
print(json.dumps(result))
"""


class CopyCheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.workspace = self.base / "客户材料"
        self.workspace.mkdir()
        self.cwd = self.base / "cwd"
        self.cwd.mkdir()
        self.scripts = self.base / "skills/geo-article-factory/scripts"
        self.scripts.mkdir(parents=True)
        shutil.copyfile(ADAPTER, self.scripts / ADAPTER.name)
        self.skill = self.base / "skills/anti-defensive-copy"
        self.checker = self.skill / "scripts/check_defensive_copy.py"
        self.checker.parent.mkdir(parents=True)
        self.manifest = self.skill / "SKILL.md"
        self.manifest.write_text(MANIFEST, encoding="utf-8")
        self.env = dict(os.environ, PATH="")
        self.env.pop("GEO_FACTORY_COPY_SKILL_DIR", None)
        self.env.pop("GEO_FACTORY_SKILLS_DIR", None)

    def run_copy(self, draft=None, timeout=5):
        args = [sys.executable, "-IB", "-X", "utf8", "-c", RUN, str(self.scripts), str(timeout), str(self.workspace)]
        if draft is not None:
            args.append(str(draft))
        proc = subprocess.run(args, env=self.env, cwd=self.cwd, capture_output=True, timeout=20, check=True)
        result = json.loads(proc.stdout)
        self.assertEqual(result["available"], result["status"] in ("ready", "passed", "failed"))
        self.assertEqual(result["passed"], result["status"] in ("ready", "passed"))
        self.assertEqual(bool(result["errors"]), not result["passed"])
        return result

    def make_cli(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        script = directory / "checker.py"
        script.write_text(CHECKER, encoding="utf-8")
        if os.name == "nt":
            command = directory / "check-defensive-copy.cmd"
            self.env["GEO_TEST_PYTHON"] = sys.executable
            command.write_text('@echo off\n"%GEO_TEST_PYTHON%" -IB -X utf8 "%~dp0checker.py" %*\n'
                               'exit /b %errorlevel%\n', encoding="ascii")
        else:
            command = directory / "check-defensive-copy"
            command.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -IB -X utf8 "$0.py" "$@"\n',
                               encoding="utf-8")
            script.rename(str(command) + ".py")
            command.chmod(0o755)
        return command

    def test_script_without_path_and_private_html_draft(self):
        self.checker.write_text(CHECKER, encoding="utf-8")
        self.assertEqual(self.run_copy()["status"], "ready")
        draft = self.workspace / "client-brief-7b24.html"
        draft.write_text("<article>客户报价-81a3\nwarning</article>", encoding="utf-8")
        report = self.run_copy(draft)
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["warnings"], ["META_REFUSAL:2"])
        self.assertEqual(report["source"], str(self.checker))
        self.assertNotIn(draft.stem, str(report))
        self.assertNotIn("客户报价-81a3", str(report))
        draft.write_text("error\nwarning", encoding="utf-8")
        report = self.run_copy(draft)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["errors"], ["HARD_DISCLAIMER:1"])
        self.assertEqual(report["warnings"], ["META_REFUSAL:2"])
        self.assertEqual(self.run_copy(self.workspace)["status"], "broken")

    def test_cli_requires_valid_skill_and_cannot_replace_broken_script(self):
        cmd = self.make_cli(self.base / "bin")
        self.env["PATH"] = str(cmd.parent)
        self.manifest.write_text("---\nname: wrong\n---\n", encoding="utf-8")
        self.assertEqual(self.run_copy()["status"], "missing_skill")
        self.manifest.write_text(MANIFEST, encoding="utf-8")
        report = self.run_copy()
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["source"], str(cmd))
        self.checker.write_text("print('not json')", encoding="utf-8")
        self.assertEqual(self.run_copy()["status"], "broken")

    def test_explicit_installation_is_authoritative(self):
        self.make_cli(self.base / "bin")
        self.env["PATH"] = str(self.base / "bin")
        self.checker.write_text(CHECKER, encoding="utf-8")
        external = self.base / "external"
        external.mkdir()
        for path in ("", "../skills/anti-defensive-copy", str(external)):
            self.env["GEO_FACTORY_COPY_SKILL_DIR"] = path
            self.assertEqual(self.run_copy()["status"], "missing_skill")
        (external / "SKILL.md").write_text(MANIFEST, encoding="utf-8")
        self.assertEqual(self.run_copy()["status"], "missing_checker")
        shutil.copytree(self.checker.parent, external / "scripts")
        self.assertEqual(self.run_copy()["status"], "ready")

    def test_shared_skills_dir_supplements_missing_sibling_only(self):
        self.checker.write_text(CHECKER, encoding="utf-8")
        extra = self.base / "shared"
        self.env["GEO_FACTORY_SKILLS_DIR"] = str(extra)
        self.assertEqual(self.run_copy()["source"], str(self.checker))
        extra.mkdir()
        self.skill.rename(extra / self.skill.name)
        self.assertEqual(self.run_copy()["status"], "ready")
        self.env["GEO_FACTORY_COPY_SKILL_DIR"] = str(self.skill)
        self.assertEqual(self.run_copy()["status"], "missing_skill")
        self.env.pop("GEO_FACTORY_COPY_SKILL_DIR")
        self.env["GEO_FACTORY_SKILLS_DIR"] = "../shared"
        self.assertEqual(self.run_copy()["status"], "missing_skill")

    def test_absolute_user_bin_below_cwd_is_global(self):
        command = self.make_cli(self.cwd / ".local/bin")
        self.env["PATH"] = str(command.parent)
        self.assertEqual(self.run_copy()["status"], "ready")
        self.env["PATH"] = ".local/bin"
        self.assertEqual(self.run_copy()["status"], "missing_checker")

    def test_quoted_windows_path_still_requires_trusted_absolute_directory(self):
        command = self.make_cli(self.base / "Program Files/tools")
        self.make_cli(self.workspace / "bin")
        self.make_cli(self.cwd)
        self.make_cli(self.base / "bin")
        entries = [self.cwd, self.workspace / "bin", "../bin", command.parent]
        self.env["PATH"] = os.pathsep.join(f'"{entry}"' for entry in entries)
        report = self.run_copy()
        if os.name == "nt":
            self.assertEqual(report["status"], "ready")
            self.assertEqual(report["source"], str(command))
        else:
            self.assertEqual(report["status"], "missing_checker")

    def test_draft_subtree_outside_workspace_is_not_global(self):
        draft = self.cwd / "article/draft.md"
        command = self.make_cli(draft.parent / "bin")
        draft.write_text("Draft", encoding="utf-8")
        self.env["PATH"] = str(command.parent)
        self.assertEqual(self.run_copy(draft)["status"], "missing_checker")

    @unittest.skipIf(os.name == "nt", "Symlinks require special permissions on Windows")
    def test_path_loop_does_not_hide_a_later_trusted_command(self):
        loop = self.base / "loop"
        loop.symlink_to(loop)
        command = self.make_cli(self.base / "bin")
        self.make_cli(self.workspace / "bin")
        self.env["PATH"] = os.pathsep.join((str(loop), "../bin", str(self.workspace / "bin")))
        self.assertEqual(self.run_copy()["status"], "missing_checker")
        self.env["PATH"] += os.pathsep + str(command.parent)
        report = self.run_copy()
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["source"], str(command))

    @unittest.skipIf(os.name == "nt", "Symlinks require special permissions on Windows")
    def test_global_command_cannot_point_back_to_cwd_or_workspace(self):
        directory = self.cwd / ".local/bin"
        directory.mkdir(parents=True)
        self.env["PATH"] = str(directory)
        command = directory / "check-defensive-copy"
        for target in (self.make_cli(self.cwd), self.make_cli(self.workspace / "bin")):
            command.symlink_to(target)
            self.assertEqual(self.run_copy()["status"], "missing_checker")
            command.unlink()

    def test_workspace_cwd_and_relative_path_are_not_global(self):
        for path in (self.workspace / "bin", self.cwd, self.base / "bin"):
            self.make_cli(path)
        self.env["PATH"] = os.pathsep.join(("", ".", "../bin", str(self.cwd), str(self.workspace / "bin")))
        self.assertEqual(self.run_copy()["status"], "missing_checker")

    @unittest.skipIf(os.name == "nt", "Symlinks require special permissions on Windows")
    def test_workspace_symlink_is_not_a_trusted_sibling(self):
        self.checker.write_text(CHECKER, encoding="utf-8")
        moved = self.workspace / self.skill.name
        self.skill.rename(moved)
        self.skill.symlink_to(moved, target_is_directory=True)
        self.assertEqual(self.run_copy()["status"], "missing_skill")

    def test_inconsistent_or_fake_responses_are_broken(self):
        for code in (
            CHECKER.replace("不构成服务承诺", "never-reject"),
            CHECKER.replace("sys.exit(int(error))", "sys.exit(0)"),
            CHECKER.replace("documents=[doc]", "documents=[]"),
            CHECKER.replace("documents=[doc]", "documents=[None]"),
            CHECKER.replace("findings=items", "findings=[None]"),
            CHECKER.replace("errors=int(error)", "errors=error"),
            CHECKER.replace("findings=items", "findings=[]"),
            CHECKER.replace("ok=not error", "ok=True"),
            "print('private' * 20000)",
        ):
            with self.subTest(code=code[:80]):
                self.checker.write_text(code, encoding="utf-8")
                report = self.run_copy()
                self.assertEqual(report["status"], "broken")
                self.assertTrue(report["skill_installed"])
                self.assertNotIn("private", str(report["errors"]))
                self.assertLess(len(str(report["errors"])), 256)

    def test_timeout(self):
        self.checker.write_text("import time; time.sleep(30)", encoding="utf-8")
        report = self.run_copy(timeout=0.1)
        self.assertEqual(report["status"], "broken")
        self.assertIn("timed out", report["errors"][0])
