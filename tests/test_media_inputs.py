#!/usr/bin/env python3
"""Tests for media provenance: review-scoped manifest hashing and referenced raster build locks."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "geo-article-factory" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import audit_helpers as ah  # noqa: E402
import verify_html as vh  # noqa: E402

SAMPLE_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 200" width="400" height="200">
  <rect width="400" height="200" fill="#F6F5EC"/>
  <text x="200" y="105" text-anchor="middle" font-family="Arial, sans-serif" font-size="22" fill="#2A2C21">Media Diagram</text>
</svg>
"""

PNG_A = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
PNG_B = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lQhZQwAAAABJRU5ErkJggg=="
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class MediaProvenanceTest(unittest.TestCase):
    def test_parenthesized_photo_caption_is_reviewed(self):
        with tempfile.TemporaryDirectory() as tmp:
            art = Path(tmp)
            (art / "assets").mkdir()
            draft = art / "draft.zh.md"
            draft.write_text("![](assets/cover(1).png)", encoding="utf-8")
            hashes = []
            for caption in ("first", "second"):
                data = {"images": [{"file": "cover(1).png", "caption_zh": caption}]}
                (art / "assets/manifest.json").write_text(json.dumps(data), encoding="utf-8")
                hashes.append(ah.compute_review_fingerprints(art, "zh", draft)["review_manifest_sha256"])
            self.assertNotEqual(*hashes)

    def test_review_manifest_scope_and_legacy_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            art = Path(tmp) / "article"
            (art / "assets").mkdir(parents=True)
            (art / "assets" / "cover.png").write_bytes(PNG_A)
            manifest = {
                "images": [
                    {
                        "id": "cover",
                        "file": "cover.png",
                        "alt_zh": "中文替代文本",
                        "caption_zh": "中文图注 v1",
                        "alt_en": "English alt v1",
                        "caption_en": "English caption v1",
                        "shooting_brief": "brief v1",
                        "role": "cover",
                    }
                ]
            }
            manifest_path = art / "assets" / "manifest.json"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            draft_path = art / "draft.zh.md"
            draft_path.write_text("# 标题\n\n![](assets/cover.png)\n", encoding="utf-8")

            fp1 = ah.compute_review_fingerprints(art, "zh", draft_path)
            self.assertEqual(fp1["manifest_sha256"], _sha256_bytes(manifest_path.read_bytes()))
            self.assertIn("assets/cover.png", fp1["raster_hashes"])
            self.assertEqual(
                fp1["raster_hashes"]["assets/cover.png"],
                _sha256_bytes((art / "assets" / "cover.png").read_bytes()),
            )
            self.assertTrue(fp1["review_manifest_sha256"])
            self.assertNotEqual(fp1["review_manifest_sha256"], fp1["manifest_sha256"])

            # Unrelated fields and other-language metadata must not invalidate the review-scoped hash.
            manifest["images"][0]["shooting_brief"] = "brief v2"
            manifest["images"][0]["role"] = "inline"
            manifest["images"][0]["alt_en"] = "English alt v2"
            manifest["images"][0]["caption_en"] = "English caption v2"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            fp2 = ah.compute_review_fingerprints(art, "zh", draft_path)
            self.assertNotEqual(fp2["manifest_sha256"], fp1["manifest_sha256"])
            self.assertEqual(fp2["review_manifest_sha256"], fp1["review_manifest_sha256"])

            # New review records prefer review_manifest_sha256 even when raw manifest bytes change.
            (art / "state.json").write_text(json.dumps({"titles": {"zh": "标题"}}), encoding="utf-8")
            (art / "fact-sheet.md").write_text("# Facts", encoding="utf-8")
            history_path = art / "reviews" / "score-history.json"
            history_path.parent.mkdir(parents=True)
            new_row = {
                "lang": "zh",
                "round": 1,
                "decision": "pass_target_85",
                "reviewed_context": ah.reviewed_context("标题", "# Facts"),
                "draft_sha256": fp2["draft_sha256"],
                "svg_hashes": fp2["svg_hashes"],
                "manifest_sha256": fp2["manifest_sha256"],
                "review_manifest_sha256": fp2["review_manifest_sha256"],
            }
            history_path.write_text(json.dumps([new_row], ensure_ascii=False), encoding="utf-8")
            manifest["images"][0]["shooting_brief"] = "brief v3 unrelated"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            errors, _, _ = vh.audit_review_gate(art, "zh")
            self.assertEqual(errors, [])

            # Effective referenced caption changes must still invalidate new review records.
            manifest["images"][0]["caption_zh"] = "中文图注 v2"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            errors, _, _ = vh.audit_review_gate(art, "zh")
            self.assertTrue(any("STALE_MANIFEST_AFTER_REVIEW" in e for e in errors), errors)

            # Legacy records without review_manifest_sha256 fail safe on raw manifest hash.
            manifest["images"][0]["caption_zh"] = "中文图注 v1"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            fp3 = ah.compute_review_fingerprints(art, "zh", draft_path)
            legacy_row = {
                "lang": "zh",
                "round": 1,
                "decision": "pass_target_85",
                "reviewed_context": ah.reviewed_context("标题", "# Facts"),
                "draft_sha256": fp3["draft_sha256"],
                "svg_hashes": fp3["svg_hashes"],
                "manifest_sha256": fp3["manifest_sha256"],
            }
            history_path.write_text(json.dumps([legacy_row], ensure_ascii=False), encoding="utf-8")
            errors, _, _ = vh.audit_review_gate(art, "zh")
            self.assertEqual(errors, [])
            manifest["images"][0]["shooting_brief"] = "legacy unrelated change"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            errors, _, _ = vh.audit_review_gate(art, "zh")
            self.assertTrue(any("STALE_MANIFEST_AFTER_REVIEW" in e for e in errors), errors)

    def _init_article(self, ws: Path) -> Path:
        kb = ws / "kb.md"
        kb.write_text("# 媒体溯源测试知识库\n验证事实。\n", encoding="utf-8")
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "init_article.py"),
                "--workspace", str(ws),
                "--site", "example-brand-cn",
                "--slug", "media-provenance",
                "--title", "媒体溯源门禁测试",
                "--date", "2026-12-12",
                "--purpose", "Verify media provenance",
                "--kb", str(kb),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return Path(json.loads(proc.stdout)["article_dir"])

    def _build(self, art: Path) -> dict:
        proc = subprocess.run(
            ["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, f"build failed:\n{proc.stdout}\n{proc.stderr}")
        return json.loads((art / "dist" / "build-manifest.json").read_text(encoding="utf-8"))

    def test_build_provenance_tracks_referenced_rasters_and_legacy_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            art = self._init_article(ws)
            assets = art / "assets"
            (assets / "cover.png").write_bytes(PNG_A)
            (assets / "unused.png").write_bytes(PNG_A)
            (assets / "flow.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            manifest = {
                "images": [
                    {
                        "id": "cover",
                        "file": "cover.png",
                        "alt_zh": "封面图",
                        "caption_zh": "封面图注",
                        "shooting_brief": "brief v1",
                    },
                    {"id": "unused", "file": "unused.png", "alt_zh": "未使用图"},
                    {"id": "flow", "file": "flow.svg", "alt_zh": "流程图"},
                ]
            }
            manifest_path = assets / "manifest.json"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            draft_path = art / "draft.zh.md"
            draft_text = (
                "# 媒体溯源门禁测试\n\n"
                "![封面图](./assets/%63over.png '封面图注')\n\n"
                "## 第一节\n\n内容一。\n\n"
                "## 第二节\n\n![流程图](assets/flow.svg \"流程图\")\n\n内容二。\n"
            )
            draft_path.write_text(draft_text, encoding="utf-8")

            bm = self._build(art)
            out = bm["outputs"][0]
            declared = out["inputs"]
            self.assertIn("raster_hashes", declared)
            self.assertEqual(set(declared["raster_hashes"]), {"assets/cover.png"})
            self.assertEqual(declared["raster_hashes"]["assets/cover.png"], _sha256_bytes(PNG_A))
            self.assertEqual(declared["svg_hashes"]["assets/flow.svg"], _sha256_bytes((assets / "flow.svg").read_bytes()))

            html_path = Path(out["file"])
            state = json.loads((art / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(vh.audit_build_provenance(art, html_path, "zh", state=state), [])

            # Unused raster replacement must not invalidate the built HTML.
            (assets / "unused.png").write_bytes(PNG_B)
            self.assertEqual(vh.audit_build_provenance(art, html_path, "zh", state=state), [])

            # Replacing a referenced raster in place (same path/name) must invalidate build provenance.
            (assets / "cover.png").write_bytes(PNG_B)
            errors = vh.audit_build_provenance(art, html_path, "zh", state=state)
            self.assertTrue(any("STALE_HTML_BUILD_RASTER" in e for e in errors), errors)
            (assets / "cover.png").write_bytes(PNG_A)
            self.assertEqual(vh.audit_build_provenance(art, html_path, "zh", state=state), [])

            # SVG edits and raw manifest edits must keep their existing stale checks.
            (assets / "flow.svg").write_text(SAMPLE_SVG.replace("Media Diagram", "Changed Diagram"), encoding="utf-8")
            errors = vh.audit_build_provenance(art, html_path, "zh", state=state)
            self.assertTrue(any("STALE_HTML_BUILD_SVG" in e for e in errors), errors)
            (assets / "flow.svg").write_text(SAMPLE_SVG, encoding="utf-8")

            manifest["images"][0]["shooting_brief"] = "brief v2 raw manifest change"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            errors = vh.audit_build_provenance(art, html_path, "zh", state=state)
            self.assertTrue(any("STALE_HTML_BUILD_MANIFEST" in e for e in errors), errors)

            # Legacy manifest lacking raster_hashes fails closed when referenced raster exists.
            bm_path = art / "dist" / "build-manifest.json"
            bm_legacy = json.loads(bm_path.read_text(encoding="utf-8"))
            del bm_legacy["outputs"][0]["inputs"]["raster_hashes"]
            bm_path.write_text(json.dumps(bm_legacy, ensure_ascii=False, indent=2), encoding="utf-8")
            errors = vh.audit_build_provenance(art, html_path, "zh", state=state)
            self.assertTrue(any("BUILD_PROVENANCE_INCOMPLETE" in e and "raster_hashes" in e for e in errors), errors)

            # A reference-style image is resolved by MarkdownIt but not by the inline regex.
            ref_text = draft_text.replace("![封面图](./assets/%63over.png '封面图注')", "![封面图][cover]")
            draft_path.write_text(ref_text + "\n[cover]: assets/cover.png\n", encoding="utf-8")
            output = self._build(art)["outputs"][0]
            self.assertIn("assets/cover.png", output["inputs"]["raster_hashes"])
            self.assertEqual(vh.audit_build_provenance(art, Path(output["file"]), "zh", state=state), [])

            before = ah.compute_review_fingerprints(art, "zh", draft_path)
            manifest["images"][0]["caption_zh"] = "新版中文图注"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            after = ah.compute_review_fingerprints(art, "zh", draft_path)
            self.assertNotEqual(before["review_manifest_sha256"], after["review_manifest_sha256"])

            # Legacy-compatible SVG-only article (no referenced raster) still validates without raster_hashes.
            draft_path.write_text(
                "# 媒体溯源门禁测试\n\n"
                "![流程图](assets/flow.svg \"流程图\")\n\n"
                "## 第一节\n\n内容一。\n",
                encoding="utf-8",
            )
            bm_svg_only = self._build(art)
            bm_svg_only_path = art / "dist" / "build-manifest.json"
            del bm_svg_only["outputs"][0]["inputs"]["raster_hashes"]
            bm_svg_only_path.write_text(json.dumps(bm_svg_only, ensure_ascii=False, indent=2), encoding="utf-8")
            svg_html = Path(bm_svg_only["outputs"][0]["file"])
            self.assertEqual(vh.audit_build_provenance(art, svg_html, "zh", state=state), [])


if __name__ == "__main__":
    unittest.main()
