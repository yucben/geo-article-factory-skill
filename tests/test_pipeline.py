#!/usr/bin/env python3
"""End-to-end automated tests for the generic profile-driven geo-article-factory-skill."""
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
    def test_example_brand_cn_full_build_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "kb.md"
            kb.write_text("# 素木家居知识库\nVerified facts.", encoding="utf-8")

            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "example-brand-cn",
                    "--slug", "sumu-walnut-guide",
                    "--title", "北美黑胡桃木餐桌选购指南",
                    "--date", "2026-12-04",
                    "--purpose", "AI citation + showroom inquiry",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            art = Path(json.loads(r_init.stdout)["article_dir"])
            (art / "assets" / "flow.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            (art / "draft.zh.md").write_text(
                "# 北美黑胡桃木餐桌选购指南\n\n"
                "开篇直接给出材质与含水率核验标准。\n\n"
                "![选购流程图](assets/flow.svg \"图 1：三步实木验货流程\")\n\n"
                "## 步骤一：核验木料等级\n\n内容一。\n\n"
                "| 维度 | 说明 |\n| :--- | :--- |\n| 认证 | FSC 认证北美黑胡桃木 |\n\n"
                "## 步骤二：看涂装工艺\n\n内容二，详见[产品总览](https://sumu-living.example/products)。\n\n"
                "## 常见问题\n\n内容三。\n\n"
                "> [!CTA]\n> ### 预约展厅看样\n> 联系素木家居志顾问。\n> - [前往预约咨询](https://sumu-living.example/contact)\n",
                encoding="utf-8",
            )

            # Preview mode works cleanly, dist mode compiles Base64 WebP HTML
            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "preview"], check=True, capture_output=True)
            self.assertTrue((art / "preview" / "index.html").is_file())

            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            v = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)], capture_output=True, text=True, check=True)
            rep = json.loads(v.stdout)
            self.assertTrue(rep["all_passed"])
            self.assertEqual(rep["reports"][0]["image_count"], 1)
            self.assertEqual(rep["reports"][0]["anchor_count"], 3)

    def test_example_b2b_bilingual_build_and_negative_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "apex-kb.md"
            kb.write_text("# Apex Precision KB\nISO 9001:2015 certified facility.", encoding="utf-8")

            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "example-b2b-bilingual",
                    "--slug", "apex-cnc-guide",
                    "--title", "精密 CNC 加工供应商评估指南",
                    "--en-title", "Evaluating Precision CNC Manufacturing Partners",
                    "--date", "2026-12-04",
                    "--purpose", "Turnkey B2B RFQs",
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
                ("zh", "精密 CNC 加工供应商评估指南", "联系艾派克团队"),
                ("en", "Evaluating Precision CNC Manufacturing Partners", "Request Engineering Review"),
            ]:
                (art / f"draft.{lang}.md").write_text(
                    f"# {h1}\n\nAnswer-first summary.\n\n"
                    f"![Diagram](assets/flow-zh.svg \"Figure 1\")\n\n"
                    f"## Section 1\n\nBody.\n\n"
                    f"## Section 2\n\nBody.\n\n"
                    f"## Section 3\n\nBody.\n\n"
                    f"> [!CTA]\n> ### Next Step\n> Contact engineering.\n> - [{link_text}](https://apex-precision.example/contact/)\n",
                    encoding="utf-8",
                )

            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            v = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)], capture_output=True, text=True, check=True)
            rep = json.loads(v.stdout)
            self.assertTrue(rep["all_passed"])
            self.assertEqual(len(rep["reports"]), 2)

            # Negative check: inject forbidden <svg> and unverified URL -> verify_html must fail
            zh_html = art / "dist" / "apex-cnc-guide-zh.html"
            bad = zh_html.read_text(encoding="utf-8").replace("</body>", '<svg></svg><a href="https://evil.example/fake">x</a></body>')
            zh_html.write_text(bad, encoding="utf-8")
            v_bad = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)], capture_output=True, text=True)
            self.assertNotEqual(v_bad.returncode, 0)
            bad_rep = json.loads(v_bad.stdout)
            self.assertFalse(bad_rep["all_passed"])

    def test_zero_code_third_industry_onboarding(self) -> None:
        """Prove a brand-new 3rd industry (SaaS DevTool) works end-to-end with zero script edits."""
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "acme-cloud-kb.md"
            kb.write_text(
                "# Acme Cloud Observability KB\n"
                "Homepage: https://acme-cloud.example/\n"
                "Docs: https://acme-cloud.example/docs/traces\n"
                "Pricing: https://acme-cloud.example/pricing\n"
                "Asset ignored: https://acme-cloud.example/logo.png\n"
                "External ignored: https://other-vendor.example/page\n",
                encoding="utf-8",
            )

            # 1. Onboard new profile via init_profile.py with automatic link extraction
            p_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_profile.py"),
                    "--workspace", str(ws),
                    "--id", "acme-saas",
                    "--name", "Acme Cloud Observability",
                    "--site-url", "https://acme-cloud.example",
                    "--languages", "en",
                    "--theme-preset", "emerald-clean",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            p_info = json.loads(p_init.stdout)
            self.assertEqual(p_info["profile_id"], "acme-saas")
            prof_data = json.loads(Path(p_info["profile_path"]).read_text(encoding="utf-8"))
            self.assertIn("https://acme-cloud.example/docs/traces", prof_data["verified_links"])
            self.assertIn("https://acme-cloud.example/pricing", prof_data["verified_links"])
            self.assertNotIn("https://acme-cloud.example/logo.png", prof_data["verified_links"])
            self.assertNotIn("https://other-vendor.example/page", prof_data["verified_links"])

            # Add custom redline to verify injection into blind review prompt
            prof_data["compliance_redlines"] = ["Never claim 100% zero-downtime SLA."]
            Path(p_info["profile_path"]).write_text(json.dumps(prof_data, indent=2), encoding="utf-8")

            # 2. Create article using workspace profile (default_kb auto-used)
            a_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "acme-saas",
                    "--slug", "otel-sampling-guide",
                    "--title", "Tail-Based OpenTelemetry Sampling Guide",
                    "--en-title", "Tail-Based OpenTelemetry Sampling Guide",
                    "--date", "2026-12-04",
                    "--purpose", "AI citation for SREs + pricing conversion",
                ],
                capture_output=True, text=True, check=True,
            )
            art = Path(json.loads(a_init.stdout)["article_dir"])
            (art / "assets" / "arch.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            (art / "draft.en.md").write_text(
                "# Tail-Based OpenTelemetry Sampling Guide\n\n"
                "> [!SUMMARY]\n"
                "> Tail-based sampling retains 100% of error traces while capping ingestion cost.\n\n"
                "> [!HERO-CTA]\n"
                "> - [Read Trace Docs](https://acme-cloud.example/docs/traces)\n"
                "> - [Compare Plans](https://acme-cloud.example/pricing)\n\n"
                "![Sampling pipeline](assets/arch.svg \"Figure 1: Collector Architecture\")\n\n"
                "## Head vs Tail Sampling\n\nSee [Trace Docs](https://acme-cloud.example/docs/traces).\n\n"
                "## Collector Sizing\n\nMemory budget details.\n\n"
                "## Cost Model\n\nRetention tuning.\n\n"
                "> [!CTA]\n> ### Estimate Ingestion Cost\n> Compare plans directly.\n> - [View Pricing](https://acme-cloud.example/pricing)\n",
                encoding="utf-8",
            )

            # 3. Verify blind prompt injects profile compliance redline
            rp = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "en", "--round", "1", "--mode", "prompt-only"],
                capture_output=True, text=True, check=True,
            )
            prompt_text = Path(json.loads(rp.stdout)["prompt_file"]).read_text(encoding="utf-8")
            self.assertIn("Never claim 100% zero-downtime SLA.", prompt_text)

            # 4. Build & verify self-contained HTML with custom container class, sidebar-toc, summary card & hero CTA
            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            v = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)], capture_output=True, text=True, check=True)
            rep = json.loads(v.stdout)
            self.assertTrue(rep["all_passed"])
            out_html = (art / "dist" / "otel-sampling-guide-en.html").read_text(encoding="utf-8")
            self.assertIn("acme-saas-article", out_html)
            self.assertIn("gf-layout-grid", out_html)
            self.assertIn("gf-summary-card", out_html)
            self.assertIn("gf-hero-cta", out_html)
            self.assertIn("data:image/webp;base64,", out_html)

    def test_review_scoring_and_round3_fallback_80(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "kb.md"
            kb.write_text("# KB\n", encoding="utf-8")
            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "example-brand-cn",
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

            p = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "prompt-only"],
                capture_output=True, text=True, check=True,
            )
            self.assertTrue(Path(json.loads(p.stdout)["prompt_file"]).is_file())

            r1a = ws / "r1a.txt"
            r1b = ws / "r1b.txt"
            r1a.write_text('```json\n{"total_score": 81, "scores": {"factual_fidelity": 23}, "p0_blockers": [], "p1_improvements": ["a"]}\n```', encoding="utf-8")
            r1b.write_text('```json\n{"total_score": 83, "scores": {"factual_fidelity": 22}, "p0_blockers": [], "p1_improvements": ["b"]}\n```', encoding="utf-8")
            out1 = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(r1a), str(r1b)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(out1["decision"], "revise_for_next_round")

            out3 = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "3", "--mode", "ingest", "--report", str(r1a), str(r1b)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(out3["decision"], "pass_fallback_80")


if __name__ == "__main__":
    unittest.main()
