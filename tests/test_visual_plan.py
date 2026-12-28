"""Offline pre-review image planning checks for new and existing articles."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/geo-article-factory/scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS.parents[1] / "geo-workbench/scripts"))
from workbench import build_article_detail  # noqa: E402
from pre_review_lint import lint_article  # noqa: E402
from audit_helpers import compute_review_fingerprints  # noqa: E402


class VisualPlanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name)
        kb = self.ws / "kb.md"
        kb.write_text("# Sample", encoding="utf-8")
        subprocess.run([sys.executable, SCRIPTS / "init_article.py", "--site", "example-b2b-bilingual",
                        "--workspace", self.ws, "--slug", "sample", "--title", "检查表", "--en-title", "Checklist",
                        "--purpose", "Test", "--date", "2026-12-25", "--kb", kb], capture_output=True, check=True)
        self.article = self.ws / "articles/sample"
        self.state = json.loads((self.article / "state.json").read_bytes())
        self.assets = self.article / "assets"
        self.manifest = self.assets / "manifest.json"

    def write_plan(self, *entries):
        self.manifest.write_text(json.dumps({"images": entries}), encoding="utf-8")

    def lint(self, draft, lang="zh"):
        draft += "\n\n[Quality](https://apex-precision.example/quality/)\n"
        (self.article / f"draft.{lang}.md").write_text(draft, encoding="utf-8")
        return lint_article(self.article, self.state, lang, skip_defensive_copy=True)["reports"][0]

    def test_all_modes_stop_before_prompt_or_dispatch(self):
        # A manifest-only SVG is reviewable, but cannot serve as the first body image.
        self.write_plan(dict(id="cover", file="cover.svg", role="cover", alt_zh="检查表", caption_zh="核对步骤"))
        (self.assets / "cover.svg").write_text("<svg><text>Steps</text></svg>", encoding="utf-8")
        draft = "# 检查表\n\n```md\n![示例](assets/cover.svg)\n```\n"
        report = self.lint(draft)
        self.assertEqual(report["svg_text_count"], 1)
        self.assertIn("standalone cover", str(report["errors"]))
        for mode in ("prompt-only", "herdr-orch", "ingest"):
            with self.subTest(mode=mode):
                proc = subprocess.run([sys.executable, SCRIPTS / "run_panel_review.py", "--article-dir", self.article,
                                       "--mode", mode, "--round", "1", "--herdr-script", self.ws / "unused.py"],
                                      capture_output=True, encoding="utf-8")
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn("PRE_REVIEW_LINT: VISUAL_PLAN", proc.stderr)
                self.assertIn("assets/manifest.json", proc.stderr)
                self.assertFalse((self.article / "reviews/zh-round-1").exists())

    def test_pending_photo_and_reference_style_markdown(self):
        self.write_plan(dict(id="cover", file="scene.webp", role="cover", alt_zh="操作台"),
                        dict(id="spare", file="unused.webp"))
        draft = '![][scene]\n\n[scene]: assets/scene.webp "操作台上的检查表"\n'
        self.assertTrue(self.lint(draft)["passed"])
        self.assertFalse((self.assets / "scene.webp").exists())
        for extra in ("Inline ![x](assets/a.webp)", "> [!CTA]\n> ![x](assets/a.webp)"):
            self.assertIn("own body paragraph", str(self.lint(draft + "\n" + extra)["errors"]))

    def test_body_slot_is_unique_and_explicit_cover_comes_first(self):
        cover = dict(id="cover", file="scene.webp", role="cover")
        other = dict(id="other", file="other.webp")
        draft = '![操作台](assets/scene.webp "检查表")'
        for entries in ([], [other], [cover, dict(file="scene.webp")], [cover, dict(other, id="cover")]):
            self.write_plan(*entries)
            self.assertIn("manifest.json", str(self.lint(draft)["errors"]))
        self.write_plan(cover, other)
        self.assertFalse(self.lint(draft.replace("assets/", "assets/wrong/"))["passed"])
        self.assertIn("role=cover", str(self.lint('![图](assets/other.webp "示例")\n\n' + draft)["errors"]))

    def test_uploadable_photo_names_and_existing_special_filenames(self):
        self.write_plan(dict(file="scene.webp"))
        report = self.lint('![操作台](assets/scene.webp "检查表")')
        self.assertTrue(report["passed"])
        self.assertIn("Set an id", str(report["warnings"]))
        self.write_plan(dict(id="cover", file="scene.dat"))
        self.assertFalse(self.lint('![操作台](assets/scene.dat "检查表")')["passed"])
        self.write_plan(dict(id="flow", file="flow (1).svg"))
        (self.assets / "flow (1).svg").write_text("<svg/>", encoding="utf-8")
        self.assertTrue(self.lint(r'![操作台](assets/flow%20(1).svg "图 \"一\"")')["passed"])

    def test_language_fields_and_resolved_svg(self):
        self.write_plan(dict(id="flow", file="flow.svg", file_en="flow-en.svg", alt_zh="流程", caption_zh="检查步骤"))
        (self.assets / "flow.svg").write_text("<svg/>", encoding="utf-8")
        draft = "![](assets/flow.svg)"
        self.assertTrue(self.lint(draft)["passed"])
        errors = str(self.lint(draft, "en")["errors"])
        for hint in ("alt_en", "caption_en", "flow-en.svg"):
            self.assertIn(hint, errors)
        local = self.assets / "flow-en.svg"
        draft = '![Flow](assets/flow.svg "Inspection steps")'
        for content in ("", "<svg>", "<html/>"):
            local.write_text(content, encoding="utf-8")
            self.assertIn("flow-en.svg", str(self.lint(draft, "en")["errors"]))
        local.write_text('<svg xmlns="http://www.w3.org/2000/svg"><text>Inspect</text></svg>', encoding="utf-8")
        self.assertTrue(self.lint(draft, "en")["passed"])
        self.assertFalse(self.lint('![ ](assets/flow.svg "  ")', "en")["passed"])
        self.write_plan(dict(id="flow", file="flow.svg", file_en="flow-en.svg"), dict(file="flow-en.svg"))
        self.assertIn("one slot", str(self.lint(draft, "en")["errors"]))

    def test_optional_cover_and_legacy_articles(self):
        profile = json.loads(Path(self.state["profile_path"]).read_bytes())
        profile["cms_constraints"]["require_cover_image"] = False
        path = self.ws / "profile.json"
        path.write_text(json.dumps(profile), encoding="utf-8")
        self.state["profile_path"] = str(path)
        self.assertTrue(self.lint("正文。")["passed"])
        self.assertFalse(self.lint("![图](assets/missing.svg)")["passed"])
        self.state.pop("visual_plan_version")
        self.state.pop("profile_path")
        report = self.lint("正文。")
        self.assertTrue(report["passed"])
        self.assertIn("VISUAL_PLAN", str(report["warnings"]))
        self.write_plan(dict(file="old.svg"))
        report = self.lint('![流程](assets/old.svg "核对步骤")')
        self.assertTrue(report["passed"])
        self.assertIn("old.svg", str(report["warnings"]))

    def test_preview_available_language_only_and_reject_disguised_svg(self):
        self.write_plan(dict(id="cover", file="photo.webp", alt_zh="零件", caption_zh="零件尺寸"))
        self.assertTrue(self.lint("![](assets/photo.webp)")["passed"])
        build = ["node", SCRIPTS / "build_html.mjs", "--article-dir", self.article, "--mode"]
        subprocess.run([*build, "preview"], check=True, capture_output=True)
        self.assertTrue((self.article / "preview/preview-zh.html").is_file())
        self.assertFalse((self.article / "preview/preview-en.html").exists())
        missing = subprocess.run([*build, "preview", "--lang", "en"], capture_output=True)
        self.assertNotEqual(missing.returncode, 0)
        (self.assets / "photo.webp").write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"/>')
        for mode in ("preview", "dist"):
            result = subprocess.run([*build, mode], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"SVG content", result.stderr)

    def test_offline_status_distinguishes_missing_photos_from_changed_captions(self):
        from audit_helpers import reviewed_context

        entry = dict(id="cover", file="hero.png", file_en="hero-en.png", alt_zh="零件", caption_zh="零件外观",
                     alt_en="Part", caption_en="Part on a table")
        self.write_plan(entry)
        records = []
        facts = (self.article / "fact-sheet.md").read_text(encoding="utf-8")
        for lang in ("zh", "en"):
            self.assertTrue(self.lint("# Sample\n\n![](assets/hero.png)\n", lang)["passed"])
            draft = self.article / f"draft.{lang}.md"
            records.append({"lang": lang, "decision": "pass_target_85", "round": 1,
                            "reviewed_context": reviewed_context(self.state["titles"][lang], facts),
                            **compute_review_fingerprints(self.article, lang, draft)})
        history = self.article / "reviews/score-history.json"
        history.write_text(json.dumps(records), encoding="utf-8")
        watched = [history, self.article / "state.json", self.manifest]
        snapshot = [p.read_bytes() for p in watched]
        cmd = [sys.executable, SCRIPTS / "verify_html.py", "--article-dir", self.article, "--review-status"]
        proc = subprocess.run(cmd, capture_output=True, check=True)
        status = json.loads(proc.stdout)["reviews"]
        self.assertEqual(status["en"]["missing_assets"], ["assets/hero-en.png"])
        self.assertEqual([p.read_bytes() for p in watched], snapshot)
        self.assertFalse((self.article / "dist/verify-report.json").exists())

        subprocess.run(["node", SCRIPTS / "build_html.mjs", "--article-dir", self.article, "--mode", "preview"],
                       capture_output=True, check=True)
        detail = build_article_detail(self.article, self.ws)
        self.assertEqual(detail["reviews"]["status"], status)
        self.assertEqual(detail["preview"]["ready"], {"zh": True, "en": True})
        (self.assets / "hero.png").write_bytes(b"new file")
        detail = build_article_detail(self.article, self.ws)
        self.assertEqual(detail["preview"]["ready"], {"zh": False, "en": True})
        self.assertEqual(detail["reviews"]["status"]["zh"]["status"], "passed")
        self.write_plan(dict(entry, caption_en="Updated English caption"))
        proc = subprocess.run(cmd, capture_output=True)
        self.assertEqual(proc.returncode, 1)
        status = json.loads(proc.stdout)["reviews"]
        self.assertEqual(status["en"]["status"], "stale")
        self.assertEqual(status["zh"]["status"], "passed")
        self.assertEqual(history.read_bytes(), snapshot[0])
