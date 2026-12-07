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

    def test_pre_review_lint_terminology_svg_and_bilingual_urls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "kb.md"
            kb.write_text("# DualTech KB\nhttps://dualtech.example/zh/about/\nhttps://dualtech.example/about/\n", encoding="utf-8")

            p_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_profile.py"),
                    "--workspace", str(ws),
                    "--id", "dualtech",
                    "--name", "DualTech",
                    "--site-url", "https://dualtech.example/",
                    "--languages", "zh,en",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            prof_path = Path(json.loads(p_init.stdout)["profile_path"])
            prof = json.loads(prof_path.read_text(encoding="utf-8"))
            prof["verified_links"] = [
                "https://dualtech.example/zh/about/",
                "https://dualtech.example/about/",
                "https://partner.example/",
            ]
            prof["terminology_rules"] = [
                {"pattern": r"年产(?![能])", "expect": "年产能", "langs": ["zh"], "note": "区分产能与实际产量"},
                {"pattern": r"FDA\s+approved", "expect": "FDA facility registration", "langs": ["en"]},
            ]
            prof["lang_url_rules"] = {
                "zh": {"require_path_prefix": "/zh/", "exempt_hosts": ["partner.example"]},
                "en": {"forbid_path_prefix": "/zh/", "exempt_hosts": ["partner.example"]},
            }
            prof_path.write_text(json.dumps(prof, ensure_ascii=False, indent=2), encoding="utf-8")

            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "dualtech",
                    "--slug", "dualtech-lint-check",
                    "--title", "双语门禁测试",
                    "--en-title", "Bilingual Lint Check",
                    "--date", "2026-12-07",
                    "--purpose", "Verify pre-review lint",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            art = Path(json.loads(r_init.stdout)["article_dir"])
            bad_svg_zh = SAMPLE_SVG.replace("Workflow Diagram", "工厂年产 500 万件流程")
            bad_svg_en = SAMPLE_SVG.replace("Workflow Diagram", "FDA approved plant")
            (art / "assets" / "flow-zh.svg").write_text(bad_svg_zh, encoding="utf-8")
            (art / "assets" / "flow-en.svg").write_text(bad_svg_en, encoding="utf-8")
            (art / "assets" / "manifest.json").write_text(
                json.dumps({"images": [{"id": "flow", "file": "flow-zh.svg", "file_en": "flow-en.svg", "caption_zh": "年产实拍图"}]}),
                encoding="utf-8",
            )
            cluster_file = ws / "cluster-links.json"
            cluster_file.write_text(json.dumps({
                "required_by_slug": {
                    "dualtech-lint-check": {
                        "zh": ["https://dualtech.example/zh/guides/sibling/"],
                        "en": ["https://dualtech.example/guides/sibling/"],
                    }
                }
            }), encoding="utf-8")

            # Introduce terminology violations + bilingual URL leak + missing sibling link
            (art / "draft.zh.md").write_text(
                "# 双语门禁测试\n\n工厂年产 500 万件。见[英文页错链](https://dualtech.example/about/)与[合作站](https://partner.example/)。\n\n"
                "![图](assets/flow-zh.svg)\n",
                encoding="utf-8",
            )
            (art / "draft.en.md").write_text(
                "# Bilingual Lint Check\n\nSee [Wrong ZH Link](https://dualtech.example/zh/about/).\n\n"
                "![Diagram](assets/flow-zh.svg)\n",
                encoding="utf-8",
            )

            lint_bad = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"),
                    "--article-dir", str(art),
                    "--cluster-links", str(cluster_file),
                    "--skip-defensive-copy",
                ],
                capture_output=True, text=True,
            )
            self.assertNotEqual(lint_bad.returncode, 0)
            bad_out = json.loads(lint_bad.stdout)
            self.assertFalse(bad_out["all_passed"])
            zh_errs = "\n".join(bad_out["reports"][0]["errors"])
            en_errs = "\n".join(bad_out["reports"][1]["errors"])
            self.assertIn("draft.zh.md", zh_errs)
            self.assertIn("svg:assets/flow-zh.svg", zh_errs)
            self.assertIn("image-caption:flow", zh_errs)
            self.assertIn("Bilingual URL isolation (zh)", zh_errs)
            self.assertIn("Missing required cluster sibling link", zh_errs)
            self.assertIn("svg:assets/flow-en.svg", en_errs)
            self.assertIn("Bilingual URL isolation (en)", en_errs)

            # Fix prose, SVG text, captions, and URLs -> pre_review_lint must pass
            (art / "assets" / "flow-zh.svg").write_text(SAMPLE_SVG.replace("Workflow Diagram", "工厂年产能 500 万件流程"), encoding="utf-8")
            (art / "assets" / "flow-en.svg").write_text(SAMPLE_SVG.replace("Workflow Diagram", "FDA facility registration"), encoding="utf-8")
            (art / "assets" / "manifest.json").write_text(
                json.dumps({"images": [{"id": "flow", "file": "flow-zh.svg", "file_en": "flow-en.svg", "caption_zh": "年产能示意图"}]}),
                encoding="utf-8",
            )
            (art / "draft.zh.md").write_text(
                "# 双语门禁测试\n\n工厂年产能 500 万件。见[关于](https://dualtech.example/zh/about/)、[兄弟篇](https://dualtech.example/zh/guides/sibling/)与[合作站](https://partner.example/)。\n\n"
                "![图](assets/flow-zh.svg)\n",
                encoding="utf-8",
            )
            (art / "draft.en.md").write_text(
                "# Bilingual Lint Check\n\nSee [About](https://dualtech.example/about/), [Sibling](https://dualtech.example/guides/sibling/), and [Partner](https://partner.example/).\n\n"
                "![Diagram](assets/flow-zh.svg)\n",
                encoding="utf-8",
            )
            lint_ok = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"),
                    "--article-dir", str(art),
                    "--cluster-links", str(cluster_file),
                    "--skip-defensive-copy",
                ],
                capture_output=True, text=True, check=True,
            )
            self.assertTrue(json.loads(lint_ok.stdout)["all_passed"])

    def test_anti_stale_review_gate_degraded_mode_and_local_cms_hook(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "kb.md"
            kb.write_text("# KB\nVerified facts.\n", encoding="utf-8")

            # Mock local Python CMS hook configured solely in .geo-factory-local.json
            mock_cms = ws / "mock-cms"
            mock_cms.mkdir()
            (mock_cms / "content_document.py").write_text(
                "def inspect_document(html):\n    return {'valid': True, 'errors': [], 'warnings': []}\n"
                "def render_document(html):\n    return html\n",
                encoding="utf-8",
            )
            local_exports = ws / "local-exports"
            (ws / ".geo-factory-local.json").write_text(
                json.dumps({
                    "export_dir": str(local_exports),
                    "sites": {
                        "example-brand-cn": {
                            "cms_python_dir": str(mock_cms),
                        }
                    },
                }),
                encoding="utf-8",
            )

            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "example-brand-cn",
                    "--slug", "gate-guard-test",
                    "--title", "防假绿门禁测试",
                    "--date", "2026-12-07",
                    "--purpose", "Verify review gate & anti-stale lock",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            art = Path(json.loads(r_init.stdout)["article_dir"])
            svg_path = art / "assets" / "flow.svg"
            svg_path.write_text(SAMPLE_SVG.replace("Workflow Diagram", "Unique SVG Step Label"), encoding="utf-8")
            (art / "assets" / "manifest.json").write_text(
                json.dumps({"images": [{"id": "flow", "file": "flow.svg", "caption_zh": "图 1：唯一定位图注"}]}),
                encoding="utf-8",
            )
            draft_path = art / "draft.zh.md"
            draft_v1 = (
                "# 防假绿门禁测试\n\n开篇结论。\n\n"
                "![图](assets/flow.svg \"图 1：唯一定位图注\")\n\n"
                "## 第一节\n\n内容一。\n\n## 第二节\n\n内容二。\n\n## 第三节\n\n内容三。\n\n"
                "> [!CTA]\n> ### 咨询\n> 欢迎联系。\n> - [联系](https://sumu-living.example/contact)\n"
            )
            draft_path.write_text(draft_v1, encoding="utf-8")

            # 1. prompt-only injects SVG text and caption into blind-prompt.md
            rp = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "prompt-only"],
                capture_output=True, text=True, check=True,
            ).stdout)
            prompt_text = Path(rp["prompt_file"]).read_text(encoding="utf-8")
            self.assertIn("Unique SVG Step Label", prompt_text)
            self.assertIn("唯一定位图注", prompt_text)

            # 2. Single-reviewer ingest degrades transparently & escalate_to_human blocks verify_html
            rep_fail = ws / "r3-fail.txt"
            rep_fail.write_text('```json\n{"total_score": 84, "scores": {"factual_fidelity": 21}, "p0_blockers": ["Unverified spec"], "p1_improvements": []}\n```', encoding="utf-8")
            ing_fail = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "3", "--mode", "ingest", "--report", str(rep_fail)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(ing_fail["decision"], "escalate_to_human")
            self.assertEqual(ing_fail["review_mode"], "single_cross_vendor_degraded")

            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            v_blocked = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)], capture_output=True, text=True)
            self.assertNotEqual(v_blocked.returncode, 0)
            self.assertIn("escalate_to_human", v_blocked.stdout)

            # 3. Passing review unblocks verify_html, auto-loads local CMS hook, and advances state phase -> completed
            rep_ok_a = ws / "r4-a.txt"
            rep_ok_b = ws / "r4-b.txt"
            rep_ok_a.write_text('```json\n{"total_score": 87, "scores": {"factual_fidelity": 24}, "p0_blockers": [], "p1_improvements": []}\n```', encoding="utf-8")
            rep_ok_b.write_text('```json\n{"total_score": 88, "scores": {"factual_fidelity": 25}, "p0_blockers": [], "p1_improvements": []}\n```', encoding="utf-8")
            ing_ok = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "4", "--mode", "ingest", "--report", str(rep_ok_a), str(rep_ok_b)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(ing_ok["decision"], "pass_target_85")
            self.assertEqual(ing_ok["review_mode"], "multi_vendor")

            v_ok = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art), "--require-review-gate"],
                capture_output=True, text=True, check=True,
            )
            ok_rep = json.loads(v_ok.stdout)
            self.assertTrue(ok_rep["all_passed"])
            self.assertEqual(ok_rep["reports"][0]["cms_check"]["cms"], "external-python-content_document")
            self.assertEqual(json.loads((art / "state.json").read_text(encoding="utf-8"))["phase"], "completed")

            # 4. Editing draft after passing review MUST trigger STALE_DRAFT_AFTER_REVIEW
            draft_path.write_text(draft_v1 + "\n偷偷改了一句未复核。\n", encoding="utf-8")
            v_stale_draft = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)], capture_output=True, text=True)
            self.assertNotEqual(v_stale_draft.returncode, 0)
            self.assertIn("STALE_DRAFT_AFTER_REVIEW", v_stale_draft.stdout)

            # 5. Restoring draft and editing SVG MUST trigger STALE_SVG_AFTER_REVIEW
            draft_path.write_text(draft_v1, encoding="utf-8")
            svg_path.write_text(SAMPLE_SVG.replace("Workflow Diagram", "Modified SVG Unreviewed"), encoding="utf-8")
            v_stale_svg = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)], capture_output=True, text=True)
            self.assertNotEqual(v_stale_svg.returncode, 0)
            self.assertIn("STALE_SVG_AFTER_REVIEW", v_stale_svg.stdout)

            # 6. Explicit --skip-review-gate escape hatch still works
            v_skip = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art), "--skip-review-gate"],
                capture_output=True, text=True, check=True,
            )
            self.assertTrue(json.loads(v_skip.stdout)["all_passed"])


if __name__ == "__main__":
    unittest.main()
