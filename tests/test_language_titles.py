"""The article a reader sees must have the title supplied to its reviewers."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/geo-article-factory/scripts"


class LanguageTitleTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.ws = Path(workspace.name)
        kb = self.ws / "facts.md"
        kb.write_text("Confirm the batch code against the drawing.", encoding="utf-8")
        self.art = self.ws / "articles" / "sample"
        self.invoke("init_article.py", "--workspace", self.ws, "--slug", "sample",
                    "--site", "example-b2b-bilingual", "--date", "2026-12-25",
                    "--title", "如何核对批次号", "--kb", kb, "--purpose", "Quality checks")
        (self.art / "assets/manifest.json").write_text(json.dumps({"images": [
            {"id": "cover", "role": "cover", "file": "sample.webp",
             "alt_en": "Sample", "caption_en": "Batch code on the drawing"}
        ]}), encoding="utf-8")
        self.draft = self.art / "draft.en.md"
        self.body = ("![](assets/sample.webp)\n\nCheck the batch code on the drawing.\n\n"
                     "[View quality checks](https://apex-precision.example/quality/)\n")

    def invoke(self, script, *args, ok=True):
        command = ["node" if script.endswith(".mjs") else sys.executable, SCRIPTS / script, *args]
        result = subprocess.run(command, capture_output=True, encoding="utf-8", cwd=self.ws, timeout=60)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return result

    def test_optional_english_title_uses_leading_heading_in_preview_and_review(self):
        self.draft.write_text("\n# Check **batch** `ID_A` &amp; date ##\n\n" + self.body, encoding="utf-8")
        state_before = (self.art / "state.json").read_bytes()
        self.invoke("build_html.mjs", "--article-dir", self.art, "--mode", "preview")
        html = (self.art / "preview/preview-en.html").read_text(encoding="utf-8")
        self.assertIn('<h1 class="gf-title">Check batch ID_A &amp; date</h1>', html)
        self.assertEqual(html.count("<h1"), 1)
        self.assertEqual((self.art / "state.json").read_bytes(), state_before)
        self.invoke("run_panel_review.py", "--article-dir", self.art, "--lang", "en", "--round", "1",
                    "--mode", "prompt-only", "--author-model", "gemini-test")
        prompt = (self.art / "reviews/en-round-1/blind-prompt.md").read_text(encoding="utf-8")
        self.assertIn("- Article Title: Check batch ID_A & date\n", prompt)

    def test_missing_title_stops_before_an_english_review_or_build(self):
        self.draft.write_text(self.body + "\n```md\n# Only an example\n```\n", encoding="utf-8")
        for script, args in (("run_panel_review.py", ["--mode", "prompt-only", "--round", "1"]),
                             ("build_html.mjs", ["--mode", "preview"])):
            with self.subTest(script=script):
                result = self.invoke(script, "--article-dir", self.art, "--lang", "en", *args, ok=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("--en-title", result.stderr)
        self.assertFalse((self.art / "reviews/en-round-1").exists())
        self.assertFalse((self.art / "preview/preview-en.html").exists())
