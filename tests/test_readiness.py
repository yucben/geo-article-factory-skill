"""Exercise both readiness reports with the same isolated skill installation."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_copy_check import CHECKER, MANIFEST
else:
    from test_copy_check import CHECKER, MANIFEST

SKILLS = Path(__file__).resolve().parents[1] / "skills"
FACTORY = SKILLS / "geo-article-factory"
SETUP = SKILLS / "setup-geo-factory-skill"
COPY = "anti-defensive-copy"


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.ws = self.root / "测试 workspace"
        (self.ws / "profiles" / "中文站点").mkdir(parents=True)
        self.skills = self.root / "trusted"
        shutil.copytree(SKILLS, self.skills, ignore=shutil.ignore_patterns(
            "node_modules", "__pycache__", "geo-workbench", COPY))
        self.factory = self.skills / FACTORY.name
        self.copy = self.skills / COPY
        self.checker = self.copy / "scripts/check_defensive_copy.py"
        deps = FACTORY if (FACTORY / "node_modules/sharp").is_dir() else SKILLS.parent
        self.env = {
            **os.environ,
            "GEO_FACTORY_COPY_SKILL_DIR": str(self.copy),
            "GEO_FACTORY_NODE_PKG": str(deps / "package.json"),
            "GEO_FACTORY_SKILLS_DIR": "",
        }

    def install_copy(self):
        self.checker.parent.mkdir(parents=True)
        (self.copy / "SKILL.md").write_text(MANIFEST, encoding="utf-8")
        self.checker.write_text(CHECKER, encoding="utf-8")

    def reports(self, expected_exit, *, cwd=None):
        doctor = self.factory / "scripts/doctor.py"
        inspect = self.skills / SETUP.name / "scripts/inspect_setup.py"
        results = []
        for script, options, code in (
            (doctor, ["--offline"], expected_exit),
            (inspect, ["--factory-dir", str(self.factory)], 0),
        ):
            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(script), "--workspace", str(self.ws), *options],
                cwd=cwd or self.ws, env=self.env, capture_output=True, timeout=30,
            )
            self.assertEqual(proc.returncode, code, proc.stderr)
            self.assertNotIn(b"PRIVATE", proc.stdout + proc.stderr)
            results.append(json.loads(proc.stdout.decode("ascii")))
        doc, inventory = results
        for key in ("ok", "installation_complete", "preview_ready", "skills", "missing_skills",
                    "check_defensive_copy"):
            self.assertEqual(doc[key], inventory[key], key)
        self.assertEqual(doc["ok"], expected_exit == 0)
        self.assertEqual(doc["installation_complete"], doc["ok"])
        self.assertEqual(doc["copy_check"]["status"], inventory["copy_check"]["status"])
        self.assertEqual(inventory["sites"][0]["id"], "中文站点")
        self.assertNotIn(json.dumps(str(self.root))[1:-1], json.dumps(inventory))
        return doc, inventory

    def test_preview_without_checker_is_not_a_complete_installation(self):
        doc, inventory = self.reports(1)
        self.assertTrue(doc["preview_ready"])
        self.assertFalse(doc["check_defensive_copy"])
        self.assertEqual(doc["missing_skills"], [COPY])
        self.assertNotIn("check_defensive_copy", inventory["optional"])
        for report in (doc, inventory):
            self.assertTrue(any(COPY in action for action in report["next_actions"]))

    def test_complete_and_missing_skills_without_workbench(self):
        self.install_copy()
        self.assertFalse((self.skills / "geo-workbench").exists())
        doc, _ = self.reports(0)
        self.assertTrue(doc["installation_complete"])
        self.assertTrue(doc["check_defensive_copy"])
        self.assertEqual(doc["missing_skills"], [])
        self.assertEqual(set(doc["skills"]), {FACTORY.name, SETUP.name, "geo-topic-planner",
                                              "geo-cms-publisher", COPY})
        for name in doc["skills"]:
            with self.subTest(name=name):
                manifest = self.skills / name / "SKILL.md"
                content = manifest.read_bytes()
                manifest.unlink()
                incomplete, _ = self.reports(1)
                self.assertEqual(incomplete["missing_skills"], [name])
                self.assertEqual(incomplete["preview_ready"], name != FACTORY.name)
                manifest.write_bytes(content)

    def test_missing_production_script_does_not_block_converter(self):
        self.install_copy()
        (self.factory / "scripts/run_panel_review.py").unlink()
        doc, inventory = self.reports(1)
        self.assertTrue(doc["preview_ready"])
        self.assertEqual(doc["missing_skills"], [FACTORY.name])
        self.assertEqual(inventory["workspace"], "ok")
        self.assertEqual(inventory["factory"], "invalid")

    def test_missing_companion_files_preserves_generic_preview(self):
        self.install_copy()
        for skill, file in (
            (FACTORY.name, "scripts/publish_state.py"),
            ("geo-topic-planner", "scripts/configure_judges.py"),
            (SETUP.name, "assets/example.en.md"),
            (SETUP.name, "assets/example.zh.md"),
        ):
            with self.subTest(file=file):
                path = self.skills / skill / file
                path.unlink()
                doc, _ = self.reports(1)
                self.assertEqual(doc["missing_skills"], [skill])
                self.assertTrue(doc["preview_ready"])
                shutil.copyfile(SKILLS / skill / file, path)

    @unittest.skipIf(os.name == "nt", "POSIX symlink fixture")
    def test_absolute_node_bin_under_cwd_outside_workspace(self):
        self.install_copy()
        executable = self.root / "tools/bin/node"
        executable.parent.mkdir(parents=True)
        executable.symlink_to(shutil.which("node"))
        self.env["PATH"] = str(executable.parent)
        doc, _ = self.reports(0, cwd=self.root)
        self.assertEqual(doc["node"]["bin"], str(executable))
        (self.root / "node").symlink_to(executable)
        for entry in ("tools/bin", str(self.root)):
            with self.subTest(entry=entry):
                self.env["PATH"] = entry
                doc, _ = self.reports(1, cwd=self.root)
                self.assertIsNone(doc["node"]["bin"])

    def test_separate_installation_and_broken_checker(self):
        self.install_copy()
        custom = self.root / "separate skills"
        custom.mkdir()
        for skill in ("geo-topic-planner", "geo-cms-publisher"):
            (self.skills / skill).rename(custom / skill)
        self.copy.rename(custom / COPY)
        self.env["GEO_FACTORY_SKILLS_DIR"] = str(custom)
        self.env["GEO_FACTORY_COPY_SKILL_DIR"] = str(custom / COPY)
        self.reports(0)
        checker = custom / COPY / "scripts" / self.checker.name
        for status in ("missing_checker", "broken"):
            with self.subTest(status=status):
                if status == "missing_checker":
                    checker.unlink()
                else:
                    checker.write_text("print('PRIVATE')", encoding="utf-8")
                doc, _ = self.reports(1)
                self.assertTrue(doc["preview_ready"])
                self.assertEqual(doc["missing_skills"], [])
                self.assertEqual(doc["copy_check"]["status"], status)
                self.assertTrue(any(self.checker.name in action for action in doc["next_actions"]))

    def test_resolved_but_broken_packages_block_preview(self):
        self.install_copy()
        self.env.pop("GEO_FACTORY_NODE_PKG")
        for name in ("sharp", "markdown-it"):
            directory = self.factory / "node_modules" / name
            directory.mkdir(parents=True)
            (directory / "package.json").write_text(json.dumps({"name": name}), encoding="utf-8")
            (directory / "index.js").write_text("throw new Error('PRIVATE')", encoding="utf-8")
        doc, inventory = self.reports(1)
        self.assertFalse(doc["preview_ready"])
        self.assertEqual(doc["missing_skills"], [])
        for key in ("sharp", "markdown_it"):
            self.assertTrue(inventory["environment"][key])
            self.assertFalse(inventory["environment"][key + "_ok"])
            self.assertFalse(doc["node"][key + "_ok"])

    def test_loaded_override_takes_precedence_over_working_dependencies(self):
        self.install_copy()
        self.factory = FACTORY  # The real installation supplies both fallback packages.
        for name, export in (
            ("markdown-it", "module.exports = {}"),
            ("sharp", "module.exports = () => { throw new Error('PRIVATE') }"),
        ):
            with self.subTest(name=name):
                custom = self.root / name
                module = custom / "node_modules" / name
                module.mkdir(parents=True)
                (custom / "package.json").write_text("{}", encoding="utf-8")
                self.env["GEO_FACTORY_NODE_PKG"] = str(custom / "package.json")
                (module / "package.json").write_text(json.dumps({"name": name}), encoding="utf-8")
                entry = module / "index.js"
                entry.write_text("throw new Error('PRIVATE')", encoding="utf-8")
                self.reports(0)  # Both tools retry when require itself fails.
                entry.write_text("module.exports = null", encoding="utf-8")
                self.reports(1 if name == "sharp" else 0)  # asset_tool accepts the first sharp import.
                entry.write_text(export, encoding="utf-8")
                doc, inventory = self.reports(1)
                self.assertFalse(doc["preview_ready"])
                key = name.replace("-", "_")
                self.assertTrue(doc["node"][key + "_found"])
                self.assertFalse(inventory["environment"][key + "_ok"])
                self.assertTrue(any("GEO_FACTORY_NODE_PKG" in action for action in doc["next_actions"]))

    def test_workspace_packages_preloads_and_commands_are_never_run(self):
        marker = self.ws / "ran"
        (self.ws / "package.json").write_text("{}", encoding="utf-8")
        for name in ("sharp", "markdown-it"):
            module = self.ws / "node_modules" / name
            module.mkdir(parents=True)
            (module / "package.json").write_text(json.dumps({"name": name}), encoding="utf-8")
            script = module / "index.js"
            script.write_text("require('fs').writeFileSync(" + json.dumps(str(marker)) + ", 'x')",
                              encoding="utf-8")
        self.env.update(NODE_OPTIONS=f'--require "{script}"',
                        GEO_FACTORY_NODE_PKG=str(self.ws / "package.json"))
        doc, _ = self.reports(1)
        self.assertFalse(marker.exists())
        self.assertFalse(doc["preview_ready"])
        if os.name != "nt":
            for name in ("node", "check-defensive-copy"):
                exe = self.ws / name
                exe.write_text('#!/bin/sh\ntouch "' + str(marker) + '"\n', encoding="utf-8")
                exe.chmod(0o755)
            self.env["PATH"] = str(self.ws) + os.pathsep + os.environ["PATH"]
            self.env.pop("GEO_FACTORY_COPY_SKILL_DIR")
            doc, _ = self.reports(1)
            self.assertFalse(doc["node"]["ok_for_build"])
            self.assertFalse(marker.exists())
