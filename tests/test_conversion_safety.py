"""Regression coverage for the standalone Markdown-to-HTML CLI."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CONVERT = Path(__file__).resolve().parents[1] / "skills/geo-article-factory/scripts/convert_md_to_html.py"
SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20"><rect width="40" height="20"/></svg>'


class DirectConversionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "原稿 1.md"
        self.output = self.root / "article.html"
        self.images = self.root / "配图"
        self.images.mkdir()
        (self.images / "cover.svg").write_text(SVG, encoding="utf-8")

    def convert(self, body, *args, output=None):
        self.source.write_text("# Sample guide\n\n" + body + "\n", encoding="utf-8")
        original = self.source.read_bytes()
        result = subprocess.run(
            [sys.executable, str(CONVERT), "--md", self.source.name, "--images-dir", self.images.name,
             "--out", str(output or self.output), *args],
            cwd=self.root, capture_output=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(self.source.read_bytes(), original, "The original Markdown changed")
        return result

    def test_output_cannot_be_the_source(self):
        result = self.convert("Original text.", output=self.source)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("--out", result.stderr)

    def test_output_cannot_alias_the_source(self):
        self.source.touch()
        try:
            os.link(self.source, self.output)
        except OSError as exc:
            self.skipTest(f"Hard links not supported here: {exc}")
        result = self.convert("Original text.")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertTrue(self.source.samefile(self.output))

    def test_output_cannot_overwrite_a_source_image(self):
        image = self.images / "cover.svg"
        result = self.convert("![Cover](cover.svg)", output=image)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("--out", result.stderr)
        self.assertEqual(image.read_text(encoding="utf-8"), SVG)

    def test_unwritable_destination_is_reported_as_a_failed_export(self):
        self.output.write_bytes(b"existing file")
        result = self.convert("Valid article.", output=self.output / "new.html")
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "failed")
        self.assertFalse(report["output_written"])
        self.assertEqual(self.output.read_bytes(), b"existing file")

    def test_failed_audit_never_publishes_and_retry_keeps_the_last_valid_file(self):
        invalid = "![](cover.svg)"
        first = self.convert(invalid)
        self.assertEqual(first.returncode, 1, first.stderr)
        self.assertFalse(self.output.exists())
        self.assertFalse(json.loads(first.stdout)["output_written"])

        good = self.convert("![Cover](cover.svg)")
        self.assertEqual(good.returncode, 0, good.stderr)
        previous = self.output.read_bytes()
        for body in (invalid, "See [the missing section](#missing)."):
            with self.subTest(body=body):
                failed = self.convert(body)
                self.assertEqual(failed.returncode, 1, failed.stderr)
                self.assertEqual(self.output.read_bytes(), previous)
                self.assertFalse(json.loads(failed.stdout)["output_written"])

        retry = self.convert("![Updated](cover.svg)")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        report = json.loads(retry.stdout)
        self.assertTrue(report["output_written"])
        self.assertEqual(report["file"], str(self.output))
        self.assertEqual(report["output_html"], str(self.output))
        self.assertNotEqual(self.output.read_bytes(), previous)
        self.assertEqual(report["html_sha256"], hashlib.sha256(self.output.read_bytes()).hexdigest())
        self.assertEqual(set(self.root.iterdir()), {self.images, self.source, self.output})

    def test_external_cms_rejection_preserves_existing_output(self):
        self.output.write_bytes(b"last good export")
        (self.root / "content_document.py").write_text(
            "def inspect_document(html): return {'valid': False, 'errors': ['rejected']}\n"
            "def render_document(html): return html\n", encoding="utf-8",
        )
        result = self.convert("Updated content.", "--cms-python-dir", str(self.root))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("rejected", result.stdout)
        self.assertEqual(self.output.read_bytes(), b"last good export")

    def test_code_examples_are_text_even_if_the_named_image_exists(self):
        result = self.convert(
            "![Cover](cover.svg)\n\nInline `![Example](cover.svg)`.\n\n"
            "~~~markdown\n![Example](cover.svg)\n~~~"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        html = self.output.read_text(encoding="utf-8")
        self.assertIn("<code>![Example](cover.svg)</code>", html)
        self.assertIn('<pre><code class="language-markdown">![Example](cover.svg)', html)
        self.assertEqual(html.count("data:image/webp;base64,"), 1)

    def test_code_only_needs_neither_an_image_file_nor_a_cover(self):
        result = self.convert("~~~markdown\n![Example](missing.svg)\n~~~")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["image_count"], 0)
        self.assertIn("![Example](missing.svg)", self.output.read_text(encoding="utf-8"))

    def test_reference_images_parentheses_and_duplicate_basenames(self):
        for folder, color in (("a", "red"), ("b", "blue")):
            dest = self.images / folder
            dest.mkdir()
            (dest / "photo(1).svg").write_text(SVG.replace("<rect", f'<rect fill="{color}"'), encoding="utf-8")
        result = self.convert(
            "![First](a/photo(1).svg)\n\n![Second][detail]\n\n"
            "[detail]: b/photo(1).svg 'Second picture'\n\n![Again][detail]"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        html = self.output.read_text(encoding="utf-8")
        images = [chunk.split('"', 1)[0] for chunk in html.split('src="data:image/webp;base64,')[1:]]
        self.assertEqual(len(images), 3)
        self.assertNotEqual(images[0], images[1])
        self.assertEqual(images[1], images[2])
        self.assertEqual(html.count("<figcaption>Second picture</figcaption>"), 2)

    def test_inline_image_error_identifies_the_fix_and_preserves_output(self):
        self.output.write_bytes(b"last good export")
        result = self.convert("![Cover](cover.svg)\n\nSee ![detail](cover.svg) for details.")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("paragraph", result.stderr)
        self.assertEqual(self.output.read_bytes(), b"last good export")
