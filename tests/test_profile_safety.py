"""Exercise first-time onboarding and retries through the public profile CLI."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
INIT = ROOT / "skills/geo-article-factory/scripts/init_profile.py"


class ProfileSafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.workspace = self.root / "中文 workspace"
        self.site = self.workspace / "profiles/demo"
        self.kb = self.root / "产品 手册.md"
        self.kb.write_bytes("\ufeff# 产品\r\nhttps://tea.example/guide/\r\n".encode("utf-8"))

    def create(self, *args, succeeds=True):
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(INIT), "--workspace", str(self.workspace),
             "--id", "demo", "--name", "Demo", "--geo-audience", "b",
             "--site-url", "https://tea.example", *map(str, args)],
            cwd=self.root, capture_output=True, encoding="utf-8", timeout=30,
        )
        if succeeds:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(result.stdout.strip())
        return result.stderr

    def test_bad_kb_does_not_reserve_site_id_and_corrected_path_works(self):
        self.assertIn("--kb", self.create("--kb", "prodcut.md", succeeds=False))
        self.assertFalse(self.site.exists())
        report = self.create("--kb", self.kb.name, "--languages", "zh,en")
        saved = json.loads((self.site / "profile.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["default_kb"], "knowledge-base/" + self.kb.name)
        self.assertIn("https://tea.example/guide/", saved["verified_links"])
        self.assertEqual(Path(report["default_kb"]).read_bytes(), self.kb.read_bytes())

    def test_explicit_kb_requires_readable_nonempty_utf8_even_if_external(self):
        for value in ("", self.root, b"", b"\xef\xbb\xbf \t\n", b"valid " * 5000 + b"\xff"):
            with self.subTest(value=repr(value)[:30]):
                path = value
                if isinstance(value, bytes):
                    self.kb.write_bytes(value)
                    path = self.kb
                self.assertIn("--kb", self.create("--keep-external-kb", "--kb", path, succeeds=False))
                self.assertFalse(self.site.exists())
        self.assertEqual(self.create()["default_kb"], "")

    def test_profile_validation_precedes_copy_and_retry_preserves_local_edits(self):
        error = self.create("--kb", self.kb, "--languages", "zh-CN", succeeds=False)
        self.assertIn("languages", error)
        self.assertFalse(self.site.exists())
        edited = self.site / "knowledge-base" / self.kb.name
        edited.parent.mkdir(parents=True)
        edited.write_bytes(b"local corrections")
        error = self.create("--kb", self.kb, "--languages", "zh", succeeds=False)
        self.assertIn(edited.name, error)
        self.assertEqual(edited.read_bytes(), b"local corrections")
        self.assertFalse((self.site / "profile.json").exists())
        self.assertEqual(Path(self.create("--kb", edited)["default_kb"]), edited)
        self.assertEqual(edited.read_bytes(), b"local corrections")

    def test_valid_external_reference_and_existing_profile_are_preserved(self):
        report = self.create("--keep-external-kb", "--kb", self.kb)
        self.assertEqual(Path(report["default_kb"]), self.kb)
        self.assertFalse((self.site / "knowledge-base" / self.kb.name).exists())
        profile = self.site / "profile.json"
        previous = profile.read_bytes()
        self.create("--kb", self.kb, succeeds=False)
        self.assertEqual(profile.read_bytes(), previous)
        self.create("--force", "--kb", "missing.md", succeeds=False)
        self.assertEqual(profile.read_bytes(), previous)
        updated = self.create("--force", "--kb", self.kb)
        self.assertEqual(Path(updated["default_kb"]), self.site / "knowledge-base" / self.kb.name)

    def test_import_failure_cannot_replace_unfinished_project_files(self):
        photos = self.root / "photos"
        photos.mkdir()
        (photos / "hero.jpg").write_bytes(b"source photo")
        existing = self.site / "assets/hero.jpg"
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b"edited photo")
        self.create("--kb", self.kb, "--assets-dir", photos, succeeds=False)
        self.assertEqual(existing.read_bytes(), b"edited photo")
        self.assertFalse((self.site / "knowledge-base" / self.kb.name).exists())
        self.assertFalse((self.site / "profile.json").exists())

    def test_missing_or_invalid_optional_sources_fail_before_any_copy(self):
        xml = self.root / "sitemap.xml"
        xml.write_text("<urlset>", encoding="utf-8")
        for flag, path in (("--sitemap", xml), ("--sitemap", "missing.xml"), ("--assets-dir", self.kb)):
            with self.subTest(flag=flag, path=path):
                self.assertIn(flag, self.create("--kb", self.kb, flag, path, succeeds=False))
                self.assertFalse(self.site.exists())

    def test_known_assets_and_guides_survive_an_unfinished_profile(self):
        library = self.site / "assets/asset-library.json"
        library.parent.mkdir(parents=True)
        library.write_bytes(b'{"site_id":"demo","blocked_files":["render.jpg"],"items":[]}')
        guide = self.site / "editorial-guide.md"
        guide.write_bytes(b"existing writing rules")
        (self.root / "new.jpg").write_bytes(b"photo")
        self.create("--assets-dir", self.root, succeeds=False)
        self.assertFalse((library.parent / "new.jpg").exists())
        self.create("--kb", self.kb)
        self.assertEqual(guide.read_bytes(), b"existing writing rules")
        self.assertEqual(json.loads(library.read_bytes())["blocked_files"], ["render.jpg"])

    def test_cms_hooks_do_not_discard_private_settings_on_invalid_input(self):
        self.workspace.mkdir()
        config = self.workspace / ".geo-factory-local.json"
        for raw in (b"{malformed", b'{"sites":[]}', b'{"sites":{"demo":"preserve"}}'):
            with self.subTest(raw=raw):
                config.write_bytes(raw)
                error = self.create("--cms-python-dir", self.root, "--kb", self.kb, succeeds=False)
                self.assertIn(config.name, error)
                self.assertEqual(config.read_bytes(), raw)
                self.assertFalse(self.site.exists())
        config.write_bytes(b'{"sites":{"demo":{"export_dir":"other"}},"review_tier":"B"}')
        self.create("--cms-python-dir", self.root, "--kb", self.kb)
        current = json.loads(config.read_bytes())
        self.assertEqual(current["review_tier"], "B")
        self.assertEqual(current["sites"]["demo"], {"export_dir": "other", "cms_python_dir": str(self.root)})

    def test_setup_and_install_prompt_share_batched_stage_default(self):
        setup = (ROOT / "skills/setup-geo-factory-skill/SKILL.md").read_text(encoding="utf-8")
        prompt = (ROOT / "prompts/install-and-adapt-prompt-zh.txt").read_text(encoding="utf-8")
        self.assertIn("每个阶段把所有仍缺的信息一次列全", setup)
        self.assertIn("每个阶段把仍缺的信息一次列全", prompt)
        self.assertIn("一轮收齐本站接入信息", setup)
        self.assertIn("只想看示例时，交付预览即可", setup)
        self.assertNotIn("每次只问一个问题", setup)
        self.assertNotIn("每次只问一个问题", prompt)
