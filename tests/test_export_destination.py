"""Check on-disk bundle contents when an export destination is reused."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


EXPORT = Path(__file__).resolve().parents[1] / "skills/geo-article-factory/scripts/export_publish_bundle.py"


class ExportDestinationTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name)
        self.bundle = self.ws / "bundle"
        for slug in ("bags", "boxes"):
            article = self.ws / "articles" / slug
            (article / "dist").mkdir(parents=True)
            state = {"site": "example-b2b-bilingual", "slug": slug, "languages": ["zh", "en"],
                     "titles": {"zh": "包装", "en": slug}}
            (article / "state.json").write_text(json.dumps(state), encoding="utf-8")
            for lang in state["languages"]:
                (article / f"draft.{lang}.md").write_text(f"# {slug}", encoding="utf-8")
                (article / f"dist/{slug}-{lang}.html").write_text(f"<h1>{slug}</h1>", encoding="utf-8")

    def export(self, *slugs: str, success: bool = True) -> subprocess.CompletedProcess:
        result = subprocess.run(
            [sys.executable, EXPORT, "--workspace", self.ws, "--allow-unverified",
             "--out-dir", self.bundle, "--slugs", *slugs],
            capture_output=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0 if success else 1, result.stderr + result.stdout)
        return result

    def snapshot(self) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in self.bundle.iterdir()}

    def test_narrower_selection_preserves_previous_bundle_and_manifest(self) -> None:
        self.export("bags", "boxes")
        original = self.snapshot()
        self.assertEqual(len(original), 5)
        (self.ws / "articles/bags/dist/bags-en.html").write_text("<h1>Updated</h1>", encoding="utf-8")
        blocked = self.export("bags", success=False)
        self.assertIn("boxes-en.html", blocked.stderr)
        self.assertIn("--out-dir", blocked.stderr)
        self.assertEqual(self.snapshot(), original)

    def test_wider_selection_preserves_the_smaller_bundle(self) -> None:
        self.export("bags")
        original = self.snapshot()
        (self.ws / "articles/bags/dist/bags-en.html").write_text("<h1>Updated</h1>", encoding="utf-8")
        blocked = self.export("bags", "boxes", success=False)
        self.assertIn("publish-manifest.json", blocked.stderr)
        self.assertIn("--out-dir", blocked.stderr)
        self.assertEqual(self.snapshot(), original)

    def test_existing_manifest_is_protected_even_if_its_html_was_moved(self) -> None:
        self.bundle.mkdir()
        manifest = {"articles": [{"html_file": "boxes-en.html"}]}
        (self.bundle / "publish-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        before = self.snapshot()
        blocked = self.export("bags", success=False)
        self.assertIn("publish-manifest.json", blocked.stderr)
        self.assertIn("--out-dir", blocked.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_uppercase_html_is_not_silently_bundled(self) -> None:
        self.bundle.mkdir()
        (self.bundle / "older.HTML").write_text("Keep", encoding="utf-8")
        blocked = self.export("bags", success=False)
        self.assertIn("older.HTML", blocked.stderr)
        self.assertEqual(self.snapshot(), {"older.HTML": b"Keep"})

    def test_matching_filename_without_a_manifest_is_not_owned_by_this_export(self) -> None:
        self.bundle.mkdir()
        (self.bundle / "bags-en.html").write_text("Keep this draft", encoding="utf-8")
        blocked = self.export("bags", success=False)
        self.assertIn("bags-en.html", blocked.stderr)
        self.assertIn("--out-dir", blocked.stderr)
        self.assertEqual(self.snapshot(), {"bags-en.html": b"Keep this draft"})

    def test_same_name_belonging_to_another_site_is_protected(self) -> None:
        self.bundle.mkdir()
        (self.bundle / "bags-en.html").write_text("Original site", encoding="utf-8")
        manifest = {"articles": [
            {"site_id": "other", "slug": "bags", "lang": lang, "html_file": f"bags-{lang}.html"}
            for lang in ("zh", "en")
        ]}
        (self.bundle / "publish-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        before = self.snapshot()
        blocked = self.export("bags", success=False)
        self.assertIn("publish-manifest.json", blocked.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_same_selection_can_be_refreshed_without_touching_other_files(self) -> None:
        self.export("bags")
        (self.bundle / "notes.txt").write_text("Keep", encoding="utf-8")
        updated = b"<h1>bags</h1><p>Revised.</p>"
        (self.ws / "articles/bags/dist/bags-en.html").write_bytes(updated)
        result = json.loads(self.export("bags").stdout)
        self.assertEqual(set(result["files"]), {"bags-en.html", "bags-zh.html"})
        self.assertEqual((self.bundle / "bags-en.html").read_bytes(), updated)
        self.assertEqual((self.bundle / "notes.txt").read_bytes(), b"Keep")

    def test_diagnostic_export_cannot_use_the_zh_title_for_en(self) -> None:
        article = self.ws / "articles/bags"
        state_file = article / "state.json"
        state = json.loads(state_file.read_bytes())
        del state["titles"]["en"]
        state_file.write_text(json.dumps(state), encoding="utf-8")
        (article / "draft.en.md").write_text("No title supplied.", encoding="utf-8")
        blocked = self.export("bags", success=False)
        self.assertIn("draft.en.md", blocked.stderr)
        self.assertFalse(self.bundle.exists())
