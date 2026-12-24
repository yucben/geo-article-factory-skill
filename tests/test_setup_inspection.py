"""Offline CLI checks against disposable workspaces and installed skill copies."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SKILLS = Path(__file__).resolve().parents[1] / "skills"
FACTORY = SKILLS / "geo-article-factory"
INSPECT = SKILLS / "setup-geo-factory-skill" / "scripts" / "inspect_setup.py"


class SetupInspectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "我的 workspace"
        self.ws.mkdir()

    def inspect(self, *args, **env):
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(INSPECT), "--workspace", str(self.ws), *args],
            cwd=self.ws if self.ws.is_dir() and os.access(self.ws, os.X_OK) else self.root,
            env={**os.environ, **env},
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("PRIVATE", result.stdout + result.stderr)
        return json.loads(result.stdout)

    def profile(self, name, **fields):
        directory = self.ws / "profiles" / name
        directory.mkdir(parents=True, exist_ok=True)
        data = {"id": name, "name": "PRIVATE", "languages": ["zh"], **fields}
        (directory / "profile.json").write_text(json.dumps(data), encoding="utf-8")
        return directory

    def test_empty_and_missing_workspace(self):
        report = self.inspect()
        self.assertEqual(report["workspace"], "ok")
        self.assertEqual(report["sites"], [])
        self.assertIn("example-brand-cn", report["builtin_sites"])
        self.assertEqual(report["local_config"], "missing")
        self.assertEqual(report["companions"], {"planner": True, "publisher": True})
        (self.ws / "SKILL.md").touch()
        self.assertEqual(self.inspect()["workspace"], "invalid")
        (self.ws / "SKILL.md").unlink()
        self.ws.rmdir()
        self.assertEqual(self.inspect()["workspace"], "missing")
        self.assertFalse(self.ws.exists())
        self.ws.touch()
        self.assertEqual(self.inspect()["workspace"], "invalid")

    def test_workspace_override_multiple_sites_and_read_only_reruns(self):
        brand = self.profile("example-brand-cn", default_kb="knowledge-base/PRIVATE.md",
                             languages=["en"], site_url="https://PRIVATE.example/", geo_audience="b")
        (brand / "knowledge-base").mkdir()
        (brand / "knowledge-base/PRIVATE.md").write_text("PRIVATE", encoding="utf-8")
        self.profile("second", allow_any_links=True)
        (self.ws / ".geo-factory-local.json").write_text(
            '{"sites":{"second":{"cms_python_dir":"PRIVATE"}}}', encoding="utf-8")

        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.ws.rglob("*")}

        before = snapshot()
        result = self.inspect()
        self.assertEqual(result, self.inspect())
        self.assertEqual(snapshot(), before)
        self.assertEqual(result["local_config"], "ok")
        first, second = result["sites"]
        self.assertEqual((first["id"], first["languages"]), ("example-brand-cn", ["en"]))
        self.assertEqual(first["geo_audience"], "b")
        self.assertTrue(first["site_url"])
        self.assertEqual(first["kb"], "present")
        self.assertFalse(second["site_url"])
        self.assertTrue(second["allow_any_links"])
        self.assertEqual(second["kb"], "unconfigured")

    def test_partial_profiles_malformed_input_and_recovery(self):
        config = self.ws / ".geo-factory-local.json"
        config.write_text('{"sites":[]}', encoding="utf-8")
        partial = self.ws / "profiles" / "partial" / "knowledge-base"
        partial.mkdir(parents=True)
        (partial / "facts.md").write_text("PRIVATE", encoding="utf-8")
        broken = self.profile("broken", output_format="PRIVATE")
        self.profile("mismatch", id="other")
        valid = self.profile("valid", default_kb="facts.md")
        result = self.inspect()
        self.assertEqual(result["local_config"], "invalid")
        bad, mismatch, missing, ok = result["sites"]
        self.assertEqual(bad["profile"], "invalid")
        self.assertEqual(mismatch["profile"], "id_mismatch")
        self.assertEqual(missing["profile"], "missing")
        self.assertTrue(missing["kb_candidate"])
        self.assertEqual(ok["kb"], "missing")
        (broken / "profile.json").write_text("{PRIVATE", encoding="utf-8")
        (valid / "facts.md").write_text("\ufeff \t\n", encoding="utf-8")
        config.write_text("{PRIVATE", encoding="utf-8")
        result = self.inspect()
        self.assertEqual(result["sites"][0]["profile"], "invalid")
        self.assertEqual(result["local_config"], "invalid")
        self.assertEqual(result["sites"][-1]["kb"], "empty")
        shutil.copyfile(partial / "facts.md", broken / "recovered.md")
        self.profile("broken", default_kb=str((broken / "recovered.md").resolve()))
        (valid / "facts.md").write_bytes(b"valid start" * 2000 + b"\xff")
        config.write_text("{}", encoding="utf-8")
        result = self.inspect()
        self.assertEqual(result["local_config"], "ok")
        self.assertEqual(result["sites"][0]["kb"], "present")
        self.assertEqual(result["sites"][-1]["kb"], "unreadable")

    def test_external_kb_requires_owner_check_then_can_be_copied_locally(self):
        bravo = self.profile("bravo", default_kb="knowledge-base/post.md")
        post = bravo / "knowledge-base" / "post.md"
        post.parent.mkdir()
        post.write_text("PRIVATE", encoding="utf-8")
        alpha = self.profile("alpha", default_kb="../bravo/knowledge-base/post.md")
        self.profile("another", default_kb=str(post.resolve()))
        shared = self.root / "shared.md"
        shared.write_bytes(b"\xff")
        self.profile("legacy", default_kb=str(shared.resolve()))
        sites = {s["id"]: s for s in self.inspect()["sites"]}
        for name in ("alpha", "another", "legacy"):
            self.assertEqual(sites[name]["profile"], "ok")
            self.assertEqual(sites[name]["kb"], "external")
        self.assertEqual(sites["bravo"]["kb"], "present")
        (alpha / "knowledge-base").mkdir()
        shutil.copyfile(post, alpha / "knowledge-base" / "post.md")
        self.profile("alpha", default_kb="knowledge-base/post.md")
        self.assertEqual(self.inspect()["sites"][0]["kb"], "present")

    def test_kb_links_are_external_even_when_the_target_is_local(self):
        source = self.profile("source") / "knowledge-base"
        source.mkdir()
        (source / "facts.md").write_text("PRIVATE", encoding="utf-8")
        folder = self.profile("folder", default_kb="knowledge-base/facts.md") / "knowledge-base"
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(folder), str(source)], check=True)
        else:
            folder.symlink_to(source, target_is_directory=True)
            local = self.profile("local", default_kb="knowledge-base/alias.md")
            (local / "facts.md").write_text("PRIVATE", encoding="utf-8")
            (local / "knowledge-base").mkdir()
            (local / "knowledge-base/alias.md").symlink_to(local / "facts.md")
        for site in self.inspect()["sites"]:
            if site["id"] != "source":
                self.assertEqual(site["kb"], "external")
                self.assertFalse(site["kb_candidate"])

    def test_missing_factory_and_missing_node(self):
        self.profile("existing")
        factory = self.root / "standalone"
        result = self.inspect("--factory-dir", str(factory))
        self.assertEqual(result["factory"], "missing")
        self.assertFalse(result["preview_ready"])
        self.assertFalse(result["installation_complete"])
        self.assertIn(FACTORY.name, result["missing_skills"])
        self.assertTrue(result["next_actions"])
        self.assertEqual(result["sites"][0]["profile"], "unchecked")
        self.assertIsNone(result["environment"])
        factory.mkdir()
        self.assertEqual(self.inspect("--factory-dir", str(factory))["factory"], "invalid")
        result = self.inspect(PATH=str(self.root))
        self.assertFalse(result["environment"]["node_ok"])
        self.assertFalse(result["environment"]["sharp"])
        self.assertFalse(result["preview_ready"])
        self.assertFalse(result["installation_complete"])
        self.assertEqual(result["sites"][0]["profile"], "ok")

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "requires POSIX permissions")
    def test_inaccessible_workspace_or_profiles_is_not_empty(self):
        site = self.profile("existing")
        for path in (self.ws, self.ws / "profiles", site):
            original = path.stat().st_mode
            for mode in (0, 0o400):
                with self.subTest(path=path, mode=oct(mode)):
                    try:
                        path.chmod(mode)
                        self.assertEqual(self.inspect()["workspace"], "invalid")
                    finally:
                        path.chmod(original)
        self.assertEqual(self.inspect()["sites"][0]["profile"], "ok")

    def test_incomplete_factory(self):
        factory = self.root / "standalone"
        shutil.copytree(FACTORY, factory, ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
        for name in ("scripts/build_html.mjs", "scripts/audit_helpers.py", "package.json"):
            with self.subTest(name=name):
                (factory / name).unlink()
                self.assertEqual(self.inspect("--factory-dir", str(factory))["factory"], "invalid")
                shutil.copyfile(FACTORY / name, factory / name)

    @unittest.skipIf(os.name == "nt", "POSIX executable and symlink fixture")
    def test_workspace_executable_and_link_to_builtin_profiles(self):
        node = self.ws / "node"
        marker = self.ws / "ran"
        node.write_text('#!/bin/sh\ntouch "' + str(marker) + '"\n', encoding="utf-8")
        node.chmod(0o755)
        (self.ws / "profiles").symlink_to(FACTORY / "profiles", target_is_directory=True)
        result = self.inspect(PATH=str(self.ws) + os.pathsep + os.environ["PATH"])
        self.assertFalse(marker.exists())
        self.assertFalse(result["environment"]["node_ok"])
        self.assertEqual(result["sites"], [])
        self.assertEqual(result["workspace"], "invalid")

    @unittest.skipUnless(shutil.which("node"), "requires Node.js")
    def test_no_execution_of_workspace_modules_or_node_preloads(self):
        factory = self.root / "separate" / "geo-article-factory"
        shutil.copytree(FACTORY, factory, ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
        marker = self.ws / "ran"
        (self.ws / "package.json").write_text("{}", encoding="utf-8")
        script = self.ws / "node_modules" / "sharp" / "index.js"
        script.parent.mkdir(parents=True)
        script.write_text("require('fs').writeFileSync(" + json.dumps(str(marker)) + ", 'x')",
                          encoding="utf-8")
        shutil.copytree(script.parent, factory / "node_modules" / "markdown-it")
        result = self.inspect("--factory-dir", str(factory), NODE_OPTIONS=f'--require "{script}"',
                              GEO_FACTORY_NODE_PKG="", GEO_FACTORY_SKILLS_DIR="")
        self.assertFalse(marker.exists())
        self.assertEqual(result["factory"], "ok")
        self.assertFalse(result["companions"]["publisher"])
        self.assertTrue(result["environment"]["markdown_it"])
        self.assertFalse(result["environment"]["markdown_it_ok"])
        self.assertFalse(result["preview_ready"])
        self.assertFalse(list(factory.rglob("__pycache__")))
