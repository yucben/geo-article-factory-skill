#!/usr/bin/env python3
"""End-to-end automated tests for geo-article-factory-skill."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "geo-article-factory" / "scripts"

SAMPLE_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 300" width="800" height="300">
  <rect width="800" height="300" rx="12" fill="#F6F5EC"/>
  <rect x="40" y="60" width="720" height="180" rx="10" fill="#FFFFFF" stroke="#C5A500" stroke-width="2"/>
  <text x="400" y="160" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="24" fill="#2A2C21">Workflow Diagram</text>
</svg>
"""


class GeoFactoryPipelineTest(unittest.TestCase):
    def test_daohe_full_build_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "kb.md"
            kb.write_text("# KB\nVerified facts.", encoding="utf-8")

            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "daohe",
                    "--slug", "daohe-test-guide",
                    "--title", "油性头皮草本洗护指南",
                    "--date", "2026-12-04",
                    "--purpose", "AI citation + trial inquiry",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            art = Path(json.loads(r_init.stdout)["article_dir"])
            (art / "assets" / "flow.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            (art / "draft.zh.md").write_text(
                "# 油性头皮草本洗护指南\n\n"
                "开篇直接回答核心护理步骤。\n\n"
                "![草本洗护流程](assets/flow.svg \"图 1：三步洗护流程\")\n\n"
                "## 步骤一\n\n内容一。\n\n"
                "| 维度 | 说明 |\n| :--- | :--- |\n| 清洁 | 温和洁净 |\n\n"
                "## 步骤二\n\n内容二，详见[产品总览](https://daohefashion.com/products)。\n\n"
                "## 常见问题\n\n内容三。\n\n"
                "> [!CTA]\n> ### 咨询门店合作\n> 联系道和时尚。\n> - [前往合作咨询](https://daohefashion.com/contact?type=cooperation#form)\n",
                encoding="utf-8",
            )

            # Preview mode works even with missing assets, dist mode builds WebP Base64 HTML
            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "preview"], check=True, capture_output=True)
            self.assertTrue((art / "preview" / "index.html").is_file())

            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            v = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)], capture_output=True, text=True, check=True)
            rep = json.loads(v.stdout)
            self.assertTrue(rep["all_passed"])
            self.assertEqual(rep["reports"][0]["image_count"], 1)
            self.assertEqual(rep["reports"][0]["anchor_count"], 3)

    def test_huaxia_bilingual_build_and_negative_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "huaxia-kb.md"
            kb.write_text("# Huaxia KB\nVerified facts.", encoding="utf-8")

            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "huaxia",
                    "--slug", "huaxia-test-guide",
                    "--title", "一站式 OEM/ODM 测试",
                    "--en-title", "Full-Service OEM/ODM Test",
                    "--date", "2026-12-04",
                    "--purpose", "Turnkey B2B inquiries",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            art = Path(json.loads(r_init.stdout)["article_dir"])
            (art / "assets" / "flow-zh.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            (art / "assets" / "flow-en.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            (art / "assets" / "manifest.json").write_text(
                json.dumps({"images": [{"id": "flow", "file": "flow-zh.svg", "file_en": "flow-en.svg"}]}),
                encoding="utf-8",
            )
            for lang, h1, link_text in [
                ("zh", "一站式 OEM/ODM 测试", "前往华厦官网"),
                ("en", "Full-Service OEM/ODM Test", "Contact Huaxia"),
            ]:
                (art / f"draft.{lang}.md").write_text(
                    f"# {h1}\n\nSummary.\n\n"
                    f"![Diagram](assets/flow-zh.svg \"Figure 1\")\n\n"
                    f"## Section 1\n\nBody.\n\n"
                    f"## Section 2\n\nBody.\n\n"
                    f"## Section 3\n\nBody.\n\n"
                    f"> [!CTA]\n> ### Next Step\n> Contact us.\n> - [{link_text}](https://huaxia-cosmetic.com/)\n",
                    encoding="utf-8",
                )

            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            v = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)], capture_output=True, text=True, check=True)
            rep = json.loads(v.stdout)
            self.assertTrue(rep["all_passed"])
            self.assertEqual(len(rep["reports"]), 2)

            # Negative check: inject forbidden <svg> and unverified URL -> verify_html must fail
            zh_html = art / "dist" / "huaxia-test-guide-zh.html"
            bad = zh_html.read_text(encoding="utf-8").replace("</body>", '<svg></svg><a href="https://example.com/fake">x</a></body>')
            zh_html.write_text(bad, encoding="utf-8")
            v_bad = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)], capture_output=True, text=True)
            self.assertNotEqual(v_bad.returncode, 0)
            bad_rep = json.loads(v_bad.stdout)
            self.assertFalse(bad_rep["all_passed"])

    def test_review_scoring_and_round3_fallback_80(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "kb.md"
            kb.write_text("# KB\n", encoding="utf-8")
            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "daohe",
                    "--slug", "score-test",
                    "--title", "评分测试",
                    "--date", "2026-12-04",
                    "--purpose", "Test scoring",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            art = Path(json.loads(r_init.stdout)["article_dir"])
            (art / "draft.zh.md").write_text("# 评分测试\n\n正文。\n", encoding="utf-8")

            # Prompt-only generation
            p = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "prompt-only"],
                capture_output=True, text=True, check=True,
            )
            self.assertTrue(Path(json.loads(p.stdout)["prompt_file"]).is_file())

            # Round 1: mean 82 -> revise_for_next_round
            r1a = ws / "r1a.txt"
            r1b = ws / "r1b.txt"
            r1a.write_text('```json\n{"total_score": 81, "scores": {"factual_fidelity": 23}, "p0_blockers": [], "p1_improvements": ["a"]}\n```', encoding="utf-8")
            r1b.write_text('```json\n{"total_score": 83, "scores": {"factual_fidelity": 22}, "p0_blockers": [], "p1_improvements": ["b"]}\n```', encoding="utf-8")
            out1 = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(r1a), str(r1b)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(out1["decision"], "revise_for_next_round")

            # Round 3: mean 82 -> pass_fallback_80
            out3 = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "3", "--mode", "ingest", "--report", str(r1a), str(r1b)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(out3["decision"], "pass_fallback_80")


if __name__ == "__main__":
    unittest.main()
