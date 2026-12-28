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


def write_cover_manifest(article: Path, filename: str, **fields: str) -> None:
    image = {"id": "cover", "role": "cover", "file": filename, **fields}
    (article / "assets/manifest.json").write_text(json.dumps({"images": [image]}), encoding="utf-8")


def write_zh_draft_with_cover(article: Path, title: str, body: str) -> None:
    write_cover_manifest(article, "cover.webp", caption_zh=f"图 1：{title}流程")
    (article / "draft.zh.md").write_text(
        f"# {title}\n\n![工作流程](assets/cover.webp)\n\n{body}\n", encoding="utf-8"
    )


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
                    "--geo-audience", "b",
                    "--theme-preset", "emerald-clean",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            p_info = json.loads(p_init.stdout)
            self.assertEqual(p_info["profile_id"], "acme-saas")
            prof_data = json.loads(Path(p_info["profile_path"]).read_text(encoding="utf-8"))
            self.assertEqual(prof_data["geo_audience"], "b")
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
            write_cover_manifest(art, "arch.svg")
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
            write_zh_draft_with_cover(art, "评分测试", "正文。[产品](https://sumu-living.example/products)")

            p = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "prompt-only"],
                capture_output=True, text=True, check=True,
            )
            self.assertTrue(Path(json.loads(p.stdout)["prompt_file"]).is_file())

            r1a = ws / "gpt-6.1-sol.txt"
            r1b = ws / "claude-opus-5-5.txt"
            r1a.write_text('```json\n{"total_score": 81, "scores": {"factual_fidelity": 23}, "p0_blockers": [], "p1_improvements": ["a"]}\n```', encoding="utf-8")
            r1b.write_text('```json\n{"total_score": 83, "scores": {"factual_fidelity": 22}, "p0_blockers": [], "p1_improvements": ["b"]}\n```', encoding="utf-8")
            out1 = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(r1a), str(r1b)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(out1["decision"], "revise_for_next_round")

            # Jumping straight to round 3 without round 2 cannot exploit the 80-point fallback
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "3", "--mode", "prompt-only"],
                capture_output=True, text=True, check=True,
            )
            replay = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art),
                 "--lang", "zh", "--round", "3", "--mode", "ingest", "--report", str(r1a), str(r1b)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(replay.returncode, 0)
            self.assertEqual(json.loads(replay.stdout)["valid_reviewer_count"], 0)

            def new_reports(tag):
                for path, score in [(r1a, 81), (r1b, 83)]:
                    data = {"total_score": score, "scores": {"factual_fidelity": 23},
                            "p0_blockers": [], "p1_improvements": [tag]}
                    path.write_text("```json\n" + json.dumps(data) + "\n```", encoding="utf-8")

            new_reports("skipped round")
            out3_skip = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "3", "--mode", "ingest", "--report", str(r1a), str(r1b)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(out3_skip["decision"], "escalate_to_human")

            # After round 2 is recorded, fresh round 3 reports unlock the 80-point fallback.
            new_reports("round 2")
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "2", "--mode", "prompt-only"],
                capture_output=True, text=True, check=True,
            )
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "2", "--mode", "ingest", "--report", str(r1a), str(r1b)],
                capture_output=True, text=True, check=True,
            )
            new_reports("round 3")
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
                    "--geo-audience", "b",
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
            flow = {"id": "flow", "file_en": "flow-en.svg", "caption_en": "Production capacity"}
            write_cover_manifest(art, "flow-zh.svg", caption_zh="年产实拍图", **flow)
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
            write_cover_manifest(art, "flow-zh.svg", caption_zh="年产能示意图", **flow)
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
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "3", "--mode", "prompt-only"],
                capture_output=True, text=True, check=True,
            )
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
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "4", "--mode", "prompt-only"],
                capture_output=True, text=True, check=True,
            )
            rep_ok_a = ws / "gpt-6.1-sol.txt"
            rep_ok_b = ws / "claude-opus-5-5.txt"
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

    def test_project_folder_onboarding_sync_sitemap_and_asset_tool(self) -> None:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import profile_loader  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ext_kb = ws / "external-kb.md"
            ext_kb.write_text("# NovaLab KB\nhttps://novalab.example/about/\n", encoding="utf-8")
            ext_photos = ws / "raw-photos"
            ext_photos.mkdir()
            # Generate a valid tiny PNG via asset_tool rasterize-svg first
            tmp_svg = ws / "seed.svg"
            tmp_svg.write_text(SAMPLE_SVG, encoding="utf-8")
            subprocess.run(
                ["node", str(SCRIPTS_DIR / "asset_tool.mjs"), "rasterize-svg", "--input", str(tmp_svg), "--output", str(ext_photos / "real-lab.png")],
                check=True, capture_output=True,
            )
            (ext_photos / "fake-ai-render.png").write_bytes((ext_photos / "real-lab.png").read_bytes())

            p_out = json.loads(subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_profile.py"),
                    "--workspace", str(ws),
                    "--id", "novalab",
                    "--name", "NovaLab",
                    "--site-url", "https://novalab.example/",
                    "--languages", "zh,en",
                    "--geo-audience", "b",
                    "--kb", str(ext_kb),
                    "--assets-dir", str(ext_photos),
                    "--article-url-zh", "https://novalab.example/zh/guides/{slug}/",
                    "--article-url-en", "https://novalab.example/guides/{slug}/",
                ],
                capture_output=True, text=True, check=True,
            ).stdout)
            pdir = Path(p_out["profile_dir"])
            copied_kb = Path(p_out["default_kb"])
            self.assertTrue(copied_kb.is_file())
            self.assertFalse(copied_kb.is_symlink())
            self.assertEqual(copied_kb.parent, pdir / "knowledge-base")
            self.assertTrue((pdir / "publish-guide.md").is_file())
            self.assertTrue((pdir / "assets" / "real-lab.png").is_file())
            self.assertFalse((pdir / "assets" / "real-lab.png").is_symlink())

            # Block fake-ai-render.png in asset-library.json
            subprocess.run(
                ["node", str(SCRIPTS_DIR / "asset_tool.mjs"), "library-block", "--profile-dir", str(pdir), "--file", "fake-ai-render.png"],
                check=True, capture_output=True,
            )

            # Sync local sitemap.xml -> separate sitemap-links.json (does NOT mutate profile.json)
            prof_before = (pdir / "profile.json").read_text(encoding="utf-8")
            sm_file = ws / "sitemap.xml"
            sm_file.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                '  <url><loc>https://novalab.example/products/</loc></url>\n'
                '  <url><loc>https://novalab.example/guides/existing-guide/</loc></url>\n'
                '  <url><loc>https://novalab.example/zh/guides/existing-guide/</loc></url>\n'
                '</urlset>\n',
                encoding="utf-8",
            )
            sm_res = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "sync_sitemap.py"), "--workspace", str(ws), "--site", "novalab", "--sitemap-file", str(sm_file)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(sm_res["published_slugs"], ["existing-guide"])
            self.assertEqual((pdir / "profile.json").read_text(encoding="utf-8"), prof_before)
            loaded = profile_loader.load_profile("novalab", workspace=ws)
            self.assertIn("https://novalab.example/products/", loaded["verified_links"])
            self.assertIn("https://novalab.example/about/", loaded["verified_links"])

            # Initialize article and verify asset_tool ingest blocks blacklisted image and succeeds on real image
            a_out = json.loads(subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws), "--site", "novalab", "--slug", "asset-check",
                    "--title", "素材测试", "--en-title", "Asset Check", "--date", "2026-12-08", "--purpose", "Test assets",
                ],
                capture_output=True, text=True, check=True,
            ).stdout)
            art = Path(a_out["article_dir"])

            blocked_run = subprocess.run(
                ["node", str(SCRIPTS_DIR / "asset_tool.mjs"), "ingest", "--article-dir", str(art), "--input", str(ext_photos / "fake-ai-render.png"), "--slot", "cover"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(blocked_run.returncode, 0)
            self.assertIn("blocked_files", blocked_run.stderr)

            ok_run = subprocess.run(
                [
                    "node", str(SCRIPTS_DIR / "asset_tool.mjs"), "ingest",
                    "--article-dir", str(art), "--input", str(pdir / "assets" / "real-lab.png"),
                    "--slot", "cover", "--source", "real_photo", "--alt-zh", "实验室实拍",
                ],
                capture_output=True, text=True, check=True,
            )
            ing_info = json.loads(ok_run.stdout)
            self.assertTrue(Path(ing_info["file"]).is_file())
            self.assertTrue(Path(ing_info["raw_backup"]).is_file())
            mf = json.loads((art / "assets" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(mf["images"][0]["file"], "cover.webp")
            self.assertEqual(mf["images"][0]["source"], "real_photo")

    def test_init_batch_staggered_dag_same_day_mesh_and_publish_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "kb.md"
            kb.write_text("# BatchCo KB\nhttps://batchco.example/zh/about/\nhttps://batchco.example/about/\n", encoding="utf-8")
            subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_profile.py"),
                    "--workspace", str(ws), "--id", "batchco", "--name", "BatchCo",
                    "--site-url", "https://batchco.example/", "--languages", "zh", "--geo-audience", "b",
                    "--kb", str(kb), "--article-url-zh", "https://batchco.example/zh/guides/{slug}/",
                ],
                capture_output=True, text=True, check=True,
            )

            # 1. Staggered dates -> auto selects staggered_dag (forbids Day 1 linking to Day 2)
            spec1 = ws / "staggered.json"
            spec1.write_text(json.dumps([
                {"slug": "day-one", "title": "第一天文章", "date": "2026-12-08", "purpose": "Day 1"},
                {"slug": "day-two", "title": "第二天文章", "date": "2026-12-09", "purpose": "Day 2"},
            ]), encoding="utf-8")
            b1 = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "init_batch.py"), "--workspace", str(ws), "--site", "batchco", "--spec", str(spec1)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(b1["link_mode"], "staggered_dag")

            art1 = ws / "articles" / "day-one"
            art2 = ws / "articles" / "day-two"
            # Day 1 accidentally links to future Day 2 -> pre_review_lint MUST fail
            write_zh_draft_with_cover(art1, "第一天文章", "误链未来[第二天](https://batchco.example/zh/guides/day-two/)。")
            l1_bad = subprocess.run([sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"), "--article-dir", str(art1), "--skip-defensive-copy"], capture_output=True, text=True)
            self.assertNotEqual(l1_bad.returncode, 0)
            self.assertIn("Forbidden future-dated sibling URL", l1_bad.stdout)

            # Day 2 links back to Day 1 + live site page -> pre_review_lint MUST pass
            write_zh_draft_with_cover(
                art2, "第二天文章", "参考[关于页](https://batchco.example/zh/about/)和[第一天](https://batchco.example/zh/guides/day-one/)。",
            )
            l2_ok = subprocess.run([sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"), "--article-dir", str(art2), "--skip-defensive-copy"], capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(l2_ok.stdout)["all_passed"])

            # 2. Same day -> auto selects same_day_mesh (mutual links allowed)
            spec2 = ws / "sameday.json"
            spec2.write_text(json.dumps([
                {"slug": "mesh-a", "title": "同日甲", "date": "2026-12-10", "purpose": "Mesh A"},
                {"slug": "mesh-b", "title": "同日乙", "date": "2026-12-10", "purpose": "Mesh B"},
            ]), encoding="utf-8")
            b2 = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "init_batch.py"), "--workspace", str(ws), "--site", "batchco", "--spec", str(spec2)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(b2["link_mode"], "same_day_mesh")
            links = json.loads(Path(b2["cluster_links_path"]).read_text(encoding="utf-8"))
            self.assertFalse(links["recommended_by_slug"]["mesh-a"]["zh"])
            self.assertIn("mesh-a", links["recommended_by_slug"]["mesh-b"]["zh"][0])

            art_a = ws / "articles" / "mesh-a"
            (art_a / "assets" / "fig.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            write_cover_manifest(art_a, "fig.svg", caption_zh="文章发布流程")
            (art_a / "draft.zh.md").write_text(
                "# 同日甲\n\n![图](assets/fig.svg)\n\n## 一\n\n见[同日乙](https://batchco.example/zh/guides/mesh-b/)。\n\n## 二\n\n内容。\n\n## 三\n\n内容。\n",
                encoding="utf-8",
            )
            subprocess.run([sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"), "--article-dir", str(art_a), "--skip-defensive-copy"], check=True, capture_output=True)
            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art_a), "--mode", "dist"], check=True, capture_output=True)
            subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art_a)], check=True, capture_output=True)

            # 3. Export bundle blocks unreviewed article by default, succeeds with explicit --allow-unreviewed
            out_dir = ws / "bundle-out"
            exp_blocked = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "export_publish_bundle.py"), "--workspace", str(ws), "--site", "batchco", "--slugs", "mesh-a", "--out-dir", str(out_dir)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(exp_blocked.returncode, 0)
            self.assertIn("Missing blind review history", exp_blocked.stderr)

            # Even a diagnostic export cannot silently point to an unpublished sibling.
            unconfirmed = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "export_publish_bundle.py"), "--workspace", str(ws),
                 "--site", "batchco", "--slugs", "mesh-a", "--out-dir", str(out_dir), "--allow-unreviewed"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(unconfirmed.returncode, 0)
            self.assertIn("UNCONFIRMED_LIVE_TARGET", unconfirmed.stderr)
            sibling = ws / "articles" / "mesh-b" / "state.json"
            sibling_state = json.loads(sibling.read_text(encoding="utf-8"))
            sibling_state["publish"] = {"status": "published", "live_urls": sibling_state["expected_urls"]}
            sibling.write_text(json.dumps(sibling_state), encoding="utf-8")

            exp = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "export_publish_bundle.py"), "--workspace", str(ws), "--site", "batchco", "--slugs", "mesh-a", "--out-dir", str(out_dir), "--allow-unreviewed"],
                capture_output=True, text=True, check=True,
            ).stdout)
            manifest = json.loads(Path(exp["manifest_path"]).read_text(encoding="utf-8"))
            self.assertTrue(manifest["unreviewed_override"])
            self.assertEqual(manifest["articles"][0]["slug"], "mesh-a")
            self.assertEqual(manifest["articles"][0]["expected_url"], "https://batchco.example/zh/guides/mesh-a/")

    def test_weekly_five_cluster_requires_pillar_child_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "kb.md"
            kb.write_text("# Weekly cluster KB\nVerified factory facts.\n", encoding="utf-8")
            subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_profile.py"),
                    "--workspace", str(ws), "--id", "weeklyco", "--name", "WeeklyCo",
                    "--site-url", "https://weeklyco.example/", "--languages", "zh", "--geo-audience", "b",
                    "--kb", str(kb), "--article-url-zh", "https://weeklyco.example/zh/guides/{slug}/",
                ],
                capture_output=True, text=True, check=True,
            )
            articles = []
            for index in range(5):
                role = "pillar" if index == 0 else "child"
                articles.append({
                    "slug": f"weekly-{index + 1}",
                    "title": f"每周主题集群文章 {index + 1}",
                    "date": "2026-12-20",
                    "purpose": "AI citation + qualified inquiry",
                    "kb": str(kb),
                    "cluster_role": role,
                    "main_question": f"每周主题问题 {index + 1}？",
                    "ai_citation_angle": f"可抽取的基准结论 {index + 1}",
                    "conversion_intent": "提交咨询需求",
                    "kb_evidence": "Verified factory facts",
                    "exclusion_boundary": f"不重复覆盖文章 {index + 1} 以外的细分问题",
                })
            spec = ws / "weekly.json"
            spec.write_text(json.dumps({
                "batch_id": "weekly-2026-12-20",
                "cluster_type": "weekly-5",
                "cluster_link_strategy": "hub_and_spoke",
                "articles": articles,
            }, ensure_ascii=False), encoding="utf-8")
            result = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "init_batch.py"), "--workspace", str(ws), "--site", "weeklyco", "--spec", str(spec)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(result["link_mode"], "same_day_mesh")
            self.assertEqual(result["cluster_type"], "weekly-5")
            self.assertEqual(result["cluster_link_strategy"], "hub_and_spoke")
            cluster = json.loads(Path(result["cluster_links_path"]).read_text(encoding="utf-8"))
            self.assertEqual(cluster["cluster_type"], "weekly-5")
            self.assertEqual(cluster["cluster_link_strategy"], "hub_and_spoke")
            repeat = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "init_batch.py"), "--workspace", str(ws), "--site", "weeklyco", "--spec", str(spec)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(repeat.returncode, 0)
            self.assertIn("already exists", repeat.stderr)
            pillar_required = cluster["required_by_slug"]["weekly-1"]["zh"]
            self.assertEqual(len(pillar_required), 4)
            for index in range(2, 6):
                child_required = cluster["required_by_slug"][f"weekly-{index}"]["zh"]
                self.assertEqual(child_required, ["https://weeklyco.example/zh/guides/weekly-1/"])
                state = json.loads((ws / "articles" / f"weekly-{index}" / "state.json").read_text(encoding="utf-8"))
                self.assertEqual(state["cluster_role"], "child")
                self.assertEqual(state["cluster_id"], "weekly-2026-12-20")

            child = ws / "articles" / "weekly-2"
            write_zh_draft_with_cover(child, "每周主题集群文章 2", "尚未回链支柱页。")
            lint_bad = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"), "--article-dir", str(child), "--skip-defensive-copy"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(lint_bad.returncode, 0)
            self.assertIn("Missing required cluster sibling link", lint_bad.stdout)

            write_zh_draft_with_cover(
                child, "每周主题集群文章 2", "回到[主题总览](https://weeklyco.example/zh/guides/weekly-1/)。",
            )
            lint_ok = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"), "--article-dir", str(child), "--skip-defensive-copy"],
                capture_output=True, text=True, check=True,
            )
            self.assertTrue(json.loads(lint_ok.stdout)["all_passed"])

    def test_weekly_preflight_auto_id_dense_mesh_bilingual_urls_and_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "weekly-kb.md"
            kb.write_text("# Weekly KB\nVerified facts.\n", encoding="utf-8")
            subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_profile.py"),
                    "--workspace", str(ws), "--id", "weekly-bilingual", "--name", "Weekly Bilingual",
                    "--site-url", "https://weekly-bilingual.example/", "--languages", "zh,en", "--geo-audience", "b",
                    "--kb", str(kb),
                    "--article-url-zh", "https://weekly-bilingual.example/zh/guides/{slug}/",
                    "--article-url-en", "https://weekly-bilingual.example/guides/{slug}/",
                ],
                capture_output=True, text=True, check=True,
            )

            def weekly_items(kb_value: str | None = str(kb)) -> list[dict[str, str]]:
                rows = []
                for index in range(5):
                    row = {
                        "slug": f"dense-weekly-{index + 1}",
                        "title": f"Dense weekly article {index + 1}",
                        "date": "2026-12-25",
                        "cluster_role": "pillar" if index == 0 else "child",
                        "main_question": f"Question {index + 1}",
                        "ai_citation_angle": f"Citation {index + 1}",
                        "conversion_intent": "Request a quote",
                        "kb_evidence": "Verified facts",
                        "exclusion_boundary": f"Boundary {index + 1}",
                    }
                    if kb_value is not None:
                        row["kb"] = kb_value
                    rows.append(row)
                return rows

            spec = ws / "dense-weekly.json"
            spec.write_text(json.dumps({
                "cluster_type": "weekly-5",
                "cluster_link_strategy": "dense_mesh",
                "articles": weekly_items(),
            }), encoding="utf-8")
            result = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "init_batch.py"), "--workspace", str(ws), "--site", "weekly-bilingual", "--spec", str(spec)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(result["batch_id"], "weekly-2026-12-25")
            cluster = json.loads(Path(result["cluster_links_path"]).read_text(encoding="utf-8"))
            self.assertEqual(cluster["cluster_link_strategy"], "dense_mesh")
            self.assertEqual(len(cluster["required_by_slug"]["dense-weekly-1"]["zh"]), 4)
            self.assertEqual(len(cluster["required_by_slug"]["dense-weekly-1"]["en"]), 4)
            self.assertEqual(cluster["articles"][0]["urls"], {
                "zh": "https://weekly-bilingual.example/zh/guides/dense-weekly-1/",
                "en": "https://weekly-bilingual.example/guides/dense-weekly-1/",
            })

            # Invalid slug and missing KB are rejected before any article or batch directory is created.
            invalid_spec = ws / "invalid-weekly.json"
            invalid_rows = weekly_items()
            invalid_rows[1]["slug"] = "bad_slug"
            invalid_spec.write_text(json.dumps({"cluster_type": "weekly-5", "articles": invalid_rows}), encoding="utf-8")
            invalid = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "init_batch.py"), "--workspace", str(ws), "--site", "weekly-bilingual", "--spec", str(invalid_spec), "--batch-id", "weekly-invalid"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn("Invalid slug", invalid.stderr)
            self.assertFalse((ws / "articles" / "bad_slug").exists())
            self.assertFalse((ws / "profiles" / "weekly-bilingual" / "batches" / "weekly-invalid").exists())

            missing_spec = ws / "missing-kb-weekly.json"
            missing_rows = weekly_items()
            for index, row in enumerate(missing_rows):
                row["slug"] = f"missing-weekly-{index + 1}"
            missing_rows[2]["kb"] = str(ws / "does-not-exist.md")
            missing_spec.write_text(json.dumps({"cluster_type": "weekly-5", "articles": missing_rows}), encoding="utf-8")
            missing = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "init_batch.py"), "--workspace", str(ws), "--site", "weekly-bilingual", "--spec", str(missing_spec), "--batch-id", "weekly-missing"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("Knowledge base file not found", missing.stderr)
            self.assertFalse((ws / "profiles" / "weekly-bilingual" / "batches" / "weekly-missing").exists())

            conflict_spec = ws / "conflict-weekly.json"
            conflict_rows = weekly_items()
            conflict_spec.write_text(json.dumps({"cluster_type": "weekly-5", "articles": conflict_rows}), encoding="utf-8")
            (ws / "articles" / "dense-weekly-1").mkdir(parents=True, exist_ok=True)
            conflict = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "init_batch.py"), "--workspace", str(ws), "--site", "weekly-bilingual", "--spec", str(conflict_spec), "--batch-id", "weekly-conflict"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(conflict.returncode, 0)
            self.assertIn("Article workspace already exists", conflict.stderr)
            self.assertFalse((ws / "profiles" / "weekly-bilingual" / "batches" / "weekly-conflict").exists())

    def test_audit_site_links_internal_error_vs_external_warning(self) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import socketserver
        import threading

        class FastHTTPServer(ThreadingHTTPServer):
            def server_bind(self):
                socketserver.TCPServer.server_bind(self)
                host, port = self.server_address[:2]
                self.server_name = str(host)
                self.server_port = port

        routes: dict[str, tuple[int, str, bytes]] = {}

        class MockSite(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_HEAD(self):
                code, ctype, _ = routes.get(self.path, (404, "text/plain", b"not found"))
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.end_headers()

            def do_GET(self):
                code, ctype, body = routes.get(self.path, (404, "text/plain", b"not found"))
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.end_headers()
                self.wfile.write(body)

        srv = FastHTTPServer(("127.0.0.1", 0), MockSite)
        port = srv.server_address[1]
        base = f"http://127.0.0.1:{port}"
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            routes["/about/"] = (200, "text/html", b"<html><body><h1>About</h1></body></html>")
            routes["/img/ok.webp"] = (200, "image/webp", b"RIFFWEBP")
            routes["/guides/good/"] = (
                200,
                "text/html",
                (
                    f'<html><body><h2 id="sec-1">S1</h2>'
                    f'<a href="#sec-1">jump</a>'
                    f'<a href="{base}/about/">about</a>'
                    f'<a href="http://external.invalid/dead">ext</a>'
                    f'<img src="{base}/img/ok.webp" alt="ok">'
                    f'</body></html>'
                ).encode("utf-8"),
            )
            routes["/guides/bad/"] = (
                200,
                "text/html",
                (
                    f'<html><body><a href="#missing-id">bad</a>'
                    f'<a href="{base}/missing-internal/">broken</a>'
                    f'</body></html>'
                ).encode("utf-8"),
            )

            with tempfile.TemporaryDirectory() as tmp:
                ws = Path(tmp)
                kb = ws / "kb.md"
                kb.write_text("# LocalSite\n", encoding="utf-8")
                subprocess.run(
                    [
                        sys.executable, str(SCRIPTS_DIR / "init_profile.py"),
                        "--workspace", str(ws), "--id", "localsite", "--name", "LocalSite",
                        "--site-url", f"{base}/", "--languages", "en", "--geo-audience", "b", "--kb", str(kb),
                    ],
                    capture_output=True, text=True, check=True,
                )

                # Good page: broken 3rd-party external link is WARNING only (all_passed=True)
                ok_manifest = ws / "good-manifest.json"
                ok_manifest.write_text(json.dumps({"articles": [{"expected_url": f"{base}/guides/good/", "lang": "en"}]}), encoding="utf-8")
                r_good = subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "audit_site_links.py"), "--workspace", str(ws), "--site", "localsite", "--manifest", str(ok_manifest), "--allow-private-network", "--timeout", "3"],
                    capture_output=True, text=True, check=True,
                )
                good_rep = json.loads(r_good.stdout)
                self.assertTrue(good_rep["all_passed"])
                self.assertEqual(good_rep["error_count"], 0)
                self.assertEqual(good_rep["warning_count"], 1)

                # Bad page: broken internal link + broken #anchor -> ERROR (exit 1)
                bad_manifest = ws / "bad-manifest.json"
                bad_manifest.write_text(json.dumps({"articles": [{"expected_url": f"{base}/guides/bad/", "lang": "en"}]}), encoding="utf-8")
                r_bad = subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "audit_site_links.py"), "--workspace", str(ws), "--site", "localsite", "--manifest", str(bad_manifest), "--allow-private-network", "--timeout", "3"],
                    capture_output=True, text=True,
                )
                self.assertNotEqual(r_bad.returncode, 0)
                bad_rep = json.loads(r_bad.stdout)
                self.assertFalse(bad_rep["all_passed"])
                err_types = {e["type"] for e in bad_rep["errors"]}
                self.assertIn("broken_anchor", err_types)
                self.assertIn("broken_internal_link", err_types)
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=3)

    def test_convert_md_to_html_direct_standalone_and_profile_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            img_dir = ws / "配图文件夹"
            img_dir.mkdir()
            svg_file = img_dir / "流程图.svg"
            svg_file.write_text(SAMPLE_SVG, encoding="utf-8")
            png_file = img_dir / "封面实拍.png"
            subprocess.run(
                ["node", str(SCRIPTS_DIR / "asset_tool.mjs"), "rasterize-svg", "--input", str(svg_file), "--output", str(png_file)],
                check=True, capture_output=True,
            )

            # 1. Zero-profile standalone mode (no state.json, no profile.json, Chinese filenames, external --images-dir)
            raw_md = ws / "standalone-guide.md"
            raw_md.write_text(
                "# 零配置直出静态 HTML 测试\n\n"
                "> [!SUMMARY]\n> 不依赖 state.json，直接把 Markdown 和图片编成离线 Base64 WebP HTML。\n\n"
                "![封面图](封面实拍.png \"图 1：实拍封面\")\n\n"
                "## 第一节\n\n| 指标 | 数值 |\n| :--- | :--- |\n| 格式 | Base64 WebP |\n\n"
                "![流程图](流程图.svg \"图 2：SVG 栅格化\")\n\n"
                "## 第二节\n\n更多说明见[示例站](https://example.org/docs)。\n\n"
                "## 第三节\n\n> [!CTA]\n> ### 立即导入\n> - [查看文档](https://example.org/docs)\n",
                encoding="utf-8",
            )
            out_standalone = ws / "out-standalone.html"
            res1 = json.loads(subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "convert_md_to_html.py"),
                    "--md", str(raw_md),
                    "--images-dir", str(img_dir),
                    "--theme", "emerald-clean",
                    "--date", "2026-12-07",
                    "--out", str(out_standalone),
                ],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertTrue(res1["passed"])
            self.assertEqual(res1["lang"], "zh")
            self.assertEqual(res1["image_count"], 2)
            self.assertEqual(res1["table_count"], 1)
            self.assertEqual(res1["anchor_count"], 3)
            html1 = out_standalone.read_text(encoding="utf-8")
            self.assertIn("geo-direct-article", html1)
            self.assertIn("data:image/webp;base64,", html1)
            self.assertNotIn("<svg", html1.lower())

            # 2. Site Profile mode (--site reuses profile container_class + .geo-factory-local.json CMS hook)
            mock_cms = ws / "mock-cms"
            mock_cms.mkdir()
            (mock_cms / "content_document.py").write_text(
                "def inspect_document(html):\n    return {'valid': True, 'errors': [], 'warnings': []}\n"
                "def render_document(html):\n    return html\n",
                encoding="utf-8",
            )
            (ws / ".geo-factory-local.json").write_text(
                json.dumps({"sites": {"example-brand-cn": {"cms_python_dir": str(mock_cms)}}}),
                encoding="utf-8",
            )
            out_profile = ws / "out-profile.html"
            res2 = json.loads(subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "convert_md_to_html.py"),
                    "--md", str(raw_md),
                    "--images-dir", str(img_dir),
                    "--site", "example-brand-cn",
                    "--workspace", str(ws),
                    "--allow-any-links",
                    "--date", "2026-12-07",
                    "--out", str(out_profile),
                ],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertTrue(res2["passed"])
            self.assertEqual(res2["cms_check"]["cms"], "external-python-content_document")
            self.assertIn("sumu-article", out_profile.read_text(encoding="utf-8"))

            # 3. Standard Markdown paths with spaces (%20 and <angle brackets>)
            space_png = img_dir / "cover photo.png"
            space_svg = img_dir / "my flow diagram.svg"
            space_png.write_bytes(png_file.read_bytes())
            space_svg.write_text(SAMPLE_SVG, encoding="utf-8")
            space_md = ws / "space-guide.md"
            space_md.write_text(
                "# Space Path Test\n\n"
                "![cover](cover%20photo.png \"Cover\")\n\n"
                "## Section 1\n\n![flow](<my flow diagram.svg> \"Diagram\")\n\n"
                "## Section 2\n\nBody.\n\n## Section 3\n\nDone.\n",
                encoding="utf-8",
            )
            out_space = ws / "out-space.html"
            res3 = json.loads(subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "convert_md_to_html.py"),
                    "--md", str(space_md), "--images-dir", str(img_dir),
                    "--date", "2026-12-07", "--out", str(out_space),
                ],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertTrue(res3["passed"])
            self.assertEqual(res3["image_count"], 2)

    def test_cross_vendor_security_and_staleness_regressions(self) -> None:
        """Regression suite for all P1/P2 findings from cross-vendor review."""
        sys.path.insert(0, str(SCRIPTS_DIR))
        import profile_loader  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "kb.md"
            kb.write_text("# SecCo KB\nhttps://secco.example/zh/about/\n", encoding="utf-8")
            p_out = json.loads(subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_profile.py"),
                    "--workspace", str(ws), "--id", "secco", "--name", "SecCo",
                    "--site-url", "https://secco.example/", "--languages", "zh", "--geo-audience", "b",
                    "--kb", str(kb), "--allow-any-links",
                    "--article-url-zh", "https://secco.example/zh/guides/{slug}/",
                ],
                capture_output=True, text=True, check=True,
            ).stdout)
            pdir = Path(p_out["profile_dir"])
            # P2-2: profile.json stores relative default_kb and survives moving the folder
            raw_prof = json.loads((pdir / "profile.json").read_text(encoding="utf-8"))
            self.assertEqual(raw_prof["default_kb"], "knowledge-base/kb.md")
            loaded_prof = profile_loader.load_profile("secco", workspace=ws)
            self.assertTrue(Path(loaded_prof["default_kb"]).is_file())

            # P1-5: batch_id traversal rejected
            spec = ws / "batch.json"
            spec.write_text(json.dumps([
                {"slug": "d1", "title": "第一天", "date": "2026-12-08", "purpose": "D1"},
                {"slug": "d2", "title": "第二天", "date": "2026-12-09", "purpose": "D2"},
            ]), encoding="utf-8")
            bad_batch = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "init_batch.py"), "--workspace", str(ws), "--site", "secco", "--spec", str(spec), "--batch-id", "../../escape"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(bad_batch.returncode, 0)

            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "init_batch.py"), "--workspace", str(ws), "--site", "secco", "--spec", str(spec), "--batch-id", "wk1"],
                capture_output=True, text=True, check=True,
            )
            art1 = ws / "articles" / "d1"

            # P1-6: asset_tool.mjs out-name traversal rejected
            seed_svg = ws / "s.svg"
            seed_svg.write_text(SAMPLE_SVG, encoding="utf-8")
            seed_png = ws / "s.png"
            subprocess.run(["node", str(SCRIPTS_DIR / "asset_tool.mjs"), "rasterize-svg", "--input", str(seed_svg), "--output", str(seed_png)], check=True, capture_output=True)
            bad_asset = subprocess.run(
                ["node", str(SCRIPTS_DIR / "asset_tool.mjs"), "ingest", "--article-dir", str(art1), "--input", str(seed_png), "--slot", "cover", "--out-name", "../../../escape.webp"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(bad_asset.returncode, 0)

            # P1-4: relative future sibling link blocked EVEN when allow_any_links=True
            write_zh_draft_with_cover(art1, "第一天", "[误链明天](/zh/guides/d2/)")
            lint_rel = subprocess.run([sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"), "--article-dir", str(art1), "--skip-defensive-copy"], capture_output=True, text=True)
            self.assertNotEqual(lint_rel.returncode, 0)
            self.assertIn("Forbidden future-dated sibling URL", lint_rel.stdout)

            # P1-1: prompt-to-ingest drift rejected
            (art1 / "assets" / "cover.webp").write_bytes(seed_png.read_bytes())
            write_zh_draft_with_cover(art1, "第一天", "## 一\n\n正文。\n\n## 二\n\n正文。\n\n## 三\n\n正文。")
            clean_md = (art1 / "draft.zh.md").read_text(encoding="utf-8")
            subprocess.run([sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art1), "--lang", "zh", "--round", "1", "--mode", "prompt-only"], check=True, capture_output=True)
            (art1 / "draft.zh.md").write_text(clean_md + "\n偷改一句\n", encoding="utf-8")
            rep_ok = ws / "ok.txt"
            rep_ok.write_text('```json\n{"total_score": 88, "scores": {"factual_fidelity": 24}, "p0_blockers": [], "p1_improvements": []}\n```', encoding="utf-8")
            drift_ing = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art1), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(rep_ok), str(rep_ok)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(drift_ing.returncode, 0)
            self.assertIn("INGEST_INPUT_DRIFT", drift_ing.stderr)

            # P1-2: fresh prompt+ingest with empty SVG baseline, then manifest-only edit & new SVG addition must fail verify_html
            (art1 / "draft.zh.md").write_text(clean_md, encoding="utf-8")
            rep_ok_a = ws / "gpt-6.1-sol.txt"
            rep_ok_b = ws / "claude-opus-5-5.txt"
            rep_ok_a.write_text('```json\n{"total_score": 88, "scores": {"factual_fidelity": 24}, "p0_blockers": [], "p1_improvements": []}\n```', encoding="utf-8")
            rep_ok_b.write_text('```json\n{"total_score": 89, "scores": {"factual_fidelity": 25}, "p0_blockers": [], "p1_improvements": []}\n```', encoding="utf-8")
            subprocess.run([sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art1), "--lang", "zh", "--round", "2", "--mode", "prompt-only"], check=True, capture_output=True)
            subprocess.run([sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art1), "--lang", "zh", "--round", "2", "--mode", "ingest", "--report", str(rep_ok_a), str(rep_ok_b)], check=True, capture_output=True)
            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art1), "--mode", "dist"], check=True, capture_output=True)
            subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art1)], check=True, capture_output=True)

            # Modify manifest.json caption only -> STALE_MANIFEST_AFTER_REVIEW + export_publish_bundle blocks export!
            write_cover_manifest(art1, "cover.webp", caption_zh="未审新图注")
            v_mf = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art1)], capture_output=True, text=True)
            self.assertNotEqual(v_mf.returncode, 0)
            self.assertIn("STALE_MANIFEST_AFTER_REVIEW", v_mf.stdout)
            exp_bad = subprocess.run([sys.executable, str(SCRIPTS_DIR / "export_publish_bundle.py"), "--workspace", str(ws), "--site", "secco", "--out-dir", str(ws / "exp")], capture_output=True, text=True)
            self.assertNotEqual(exp_bad.returncode, 0)

            # Empty-to-nonempty SVG addition -> STALE_SVG_AFTER_REVIEW
            (art1 / "assets" / "new.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            (art1 / "assets" / "manifest.json").write_text(json.dumps({"images": [{"id": "s", "file": "new.svg"}]}), encoding="utf-8")
            v_svg_add = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art1)], capture_output=True, text=True)
            self.assertNotEqual(v_svg_add.returncode, 0)
            self.assertIn("STALE_SVG_AFTER_REVIEW", v_svg_add.stdout)

            # P1-7 & P1-8: SSRF child sitemap blocked AND preserves previous cache
            good_sm = ws / "good-sm.xml"
            good_sm.write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://secco.example/zh/existing/</loc></url></urlset>', encoding="utf-8")
            subprocess.run([sys.executable, str(SCRIPTS_DIR / "sync_sitemap.py"), "--workspace", str(ws), "--site", "secco", "--sitemap-file", str(good_sm)], check=True, capture_output=True)
            cache_before = (pdir / "sitemap-links.json").read_text(encoding="utf-8")

            ssrf_sm = ws / "ssrf-sm.xml"
            ssrf_sm.write_text('<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><sitemap><loc>http://169.254.169.254/internal.xml</loc></sitemap></sitemapindex>', encoding="utf-8")
            ssrf_run = subprocess.run([sys.executable, str(SCRIPTS_DIR / "sync_sitemap.py"), "--workspace", str(ws), "--site", "secco", "--sitemap-file", str(ssrf_sm)], capture_output=True, text=True)
            self.assertNotEqual(ssrf_run.returncode, 0)
            self.assertEqual((pdir / "sitemap-links.json").read_text(encoding="utf-8"), cache_before)

            # P2-1: built-in profile reads workspace sitemap-links.json overlay
            bi_sm = ws / "bi-sm.xml"
            bi_sm.write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://sumu-living.example/guides/overlay-test/</loc></url></urlset>', encoding="utf-8")
            subprocess.run([sys.executable, str(SCRIPTS_DIR / "sync_sitemap.py"), "--workspace", str(ws), "--site", "example-brand-cn", "--sitemap-file", str(bi_sm)], check=True, capture_output=True)
            bi_prof = profile_loader.load_profile("example-brand-cn", workspace=ws)
            self.assertIn("https://sumu-living.example/guides/overlay-test/", bi_prof["verified_links"])

    def test_builtin_daohe_and_huaxia_themes_and_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            img_dir = root / "imgs"
            img_dir.mkdir()
            (img_dir / "cover.svg").write_text(SAMPLE_SVG, encoding="utf-8")

            # 1. Built-in --site daohe (including #form fragment verified_links)
            daohe_md = root / "daohe.md"
            daohe_md.write_text(
                "# 道和时尚测试\n\n![封面](imgs/cover.svg)\n\n"
                "## 产品与申请\n\n查看 [产品矩阵](https://daohefashion.com/products)、"
                "[品牌研发](https://daohefashion.com/news/daohe-brand-rd-certifications) 与 "
                "[申请体验](https://daohefashion.com/contact?type=trial#form)。\n",
                encoding="utf-8",
            )
            daohe_out = root / "daohe.html"
            p_daohe = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "convert_md_to_html.py"), "--md", str(daohe_md), "--site", "daohe", "--out", str(daohe_out)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(p_daohe.returncode, 0, f"daohe site build failed: {p_daohe.stdout}\n{p_daohe.stderr}")
            self.assertIn("daohe-article", daohe_out.read_text(encoding="utf-8"))

            # 2. Built-in --site huaxia & standalone --theme presets
            huaxia_md = root / "huaxia.md"
            huaxia_md.write_text(
                "# 华厦测试\n\n![封面](imgs/cover.svg)\n\n"
                "## 工厂能力\n\n查看 [制造能力](https://huaxia-cosmetic.com/zh/capabilities/)、"
                "[FAQ](https://huaxia-cosmetic.com/zh/faq/) 与 "
                "[联系评估](https://huaxia-cosmetic.com/zh/contact/)。\n",
                encoding="utf-8",
            )
            huaxia_out = root / "huaxia.html"
            p_huaxia = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "convert_md_to_html.py"), "--md", str(huaxia_md), "--site", "huaxia", "--out", str(huaxia_out)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(p_huaxia.returncode, 0, f"huaxia site build failed: {p_huaxia.stdout}\n{p_huaxia.stderr}")
            self.assertIn("hx-article", huaxia_out.read_text(encoding="utf-8"))

            for preset, accent in (("daohefashion", "#84592E"), ("huaxia-cosmetic", "#C5A500")):
                out_f = root / f"{preset}.html"
                p_pre = subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "convert_md_to_html.py"), "--md", str(daohe_md), "--theme", preset, "--out", str(out_f)],
                    capture_output=True, text=True, encoding="utf-8",
                )
                self.assertEqual(p_pre.returncode, 0, f"preset {preset} failed: {p_pre.stdout}\n{p_pre.stderr}")
                self.assertIn(accent, out_f.read_text(encoding="utf-8"))

    def test_panel_hardening_provenance_schema_and_vendor_independence(self) -> None:
        """Regression suite for multi-vendor panel P0/P1 findings (build provenance, review schema/vendor, asset sandbox)."""
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "kb.md"
            kb.write_text("# KB\n", encoding="utf-8")
            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "example-brand-cn",
                    "--slug", "prov-guard",
                    "--title", "溯源门禁测试",
                    "--date", "2026-12-10",
                    "--purpose", "Verify provenance and review schema",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            art = Path(json.loads(r_init.stdout)["article_dir"])
            (art / "assets" / "fig.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            write_cover_manifest(art, "fig.svg", caption_zh="评审流程")
            draft_a = (
                "# 溯源门禁测试\n\n![图](assets/fig.svg)\n\n"
                "## 一\n\n参考[素木官网](https://sumu-living.example/)、[产品目录](https://sumu-living.example/products)与[联系咨询](https://sumu-living.example/contact)。\n\n"
                "## 二\n\n草稿 A 正文。\n"
            )
            (art / "draft.zh.md").write_text(draft_a, encoding="utf-8")

            # 1. Incomplete reviewer JSON (missing factual_fidelity) and out-of-range total_score fail closed
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "prompt-only"],
                check=True, capture_output=True,
            )
            bad_missing_fact = ws / "gpt-6.1-sol.txt"
            bad_missing_fact.write_text('```json\n{"total_score": 99}\n```', encoding="utf-8")
            bad_oor = ws / "claude-opus-5-5.txt"
            bad_oor.write_text('```json\n{"total_score": 999, "scores": {"factual_fidelity": 25}, "p0_blockers": []}\n```', encoding="utf-8")
            p_bad = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(bad_missing_fact), str(bad_oor)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(p_bad.returncode, 0)
            self.assertEqual(json.loads(p_bad.stdout)["decision"], "review_failed_no_valid_json")

            # 2. Same-vendor pair (two OpenAI models) is rejected; duplicated single file degrades
            v_same_1 = ws / "gpt-5.txt"
            v_same_2 = ws / "gpt-6.1-sol.txt"
            v_same_1.write_text('```json\n{"total_score": 90, "scores": {"factual_fidelity": 25}, "p0_blockers": [], "p1_improvements": ["x"]}\n```', encoding="utf-8")
            v_same_2.write_text('```json\n{"total_score": 91, "scores": {"factual_fidelity": 26}, "p0_blockers": [], "p1_improvements": ["y"]}\n```', encoding="utf-8")
            p_same = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(v_same_1), str(v_same_2)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(p_same.returncode, 0)
            self.assertEqual(json.loads(p_same.stdout)["decision"], "review_failed_same_vendor")

            p_dup = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(v_same_1), str(v_same_1)],
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(json.loads(p_dup.stdout)["review_mode"], "single_cross_vendor_degraded")

            # 2b. Report declaring contradictory vendor ("anthropic" on a GPT model) and anonymous unknown-vendor stems fail closed
            v_spoof = ws / "gpt-6.2-spoof.txt"
            v_spoof.write_text('```json\n{"vendor": "anthropic", "total_score": 92, "scores": {"factual_fidelity": 25}, "p0_blockers": []}\n```', encoding="utf-8")
            p_spoof = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(v_same_1), str(v_spoof)],
                capture_output=True, text=True,
            )
            self.assertEqual(json.loads(p_spoof.stdout)["valid_reviewer_count"], 1)

            anon_a = ws / "anon-a.txt"
            anon_b = ws / "anon-b.txt"
            anon_a.write_text('```json\n{"total_score": 90, "scores": {"factual_fidelity": 25}, "p0_blockers": [], "p1_improvements": ["a"]}\n```', encoding="utf-8")
            anon_b.write_text('```json\n{"total_score": 91, "scores": {"factual_fidelity": 26}, "p0_blockers": [], "p1_improvements": ["b"]}\n```', encoding="utf-8")
            p_anon = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(anon_a), str(anon_b)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(p_anon.returncode, 0)
            self.assertEqual(json.loads(p_anon.stdout)["decision"], "review_failed_unverified_vendor")

            # 2c. Malformed score report (both invalid score and missing total_score) carrying a P0 blocker MUST still block passing reviewer
            bad_with_p0 = ws / "claude-bad-score.txt"
            bad_with_p0.write_text('```json\n{"total_score": 999, "p0_blockers": ["Fabricated certification claim"]}\n```', encoding="utf-8")
            p_p0 = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(v_same_1), str(bad_with_p0)],
                capture_output=True, text=True, check=True,
            )
            p0_out = json.loads(p_p0.stdout)
            self.assertGreaterEqual(p0_out["p0_count"], 1)
            self.assertNotEqual(p0_out["decision"], "pass_target_85")

            no_score_p0 = ws / "claude-no-score.txt"
            no_score_p0.write_text('```json\n{"p0_blockers": ["Missing required compliance caveat"]}\n```', encoding="utf-8")
            p_p0_noscore = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(v_same_1), str(no_score_p0)],
                capture_output=True, text=True, check=True,
            )
            p0_ns_out = json.loads(p_p0_noscore.stdout)
            self.assertGreaterEqual(p0_ns_out["p0_count"], 1)
            self.assertNotEqual(p0_ns_out["decision"], "pass_target_85")

            # 3. Approve Draft A, build & verify HTML A
            v_anthropic = ws / "claude-opus-5-5.txt"
            v_anthropic.write_text('```json\n{"total_score": 89, "scores": {"factual_fidelity": 25}, "p0_blockers": [], "p1_improvements": []}\n```', encoding="utf-8")
            p_ok = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(v_same_1), str(v_anthropic)],
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(json.loads(p_ok.stdout)["review_mode"], "multi_vendor")
            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art), "--require-review-gate"], check=True, capture_output=True)

            # 3b. Missing or incomplete build-manifest.json fails export closed
            bm_path = art / "dist" / "build-manifest.json"
            bm_backup = bm_path.read_text(encoding="utf-8")
            bm_path.unlink()
            exp_no_bm = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "export_publish_bundle.py"), "--workspace", str(ws), "--site", "example-brand-cn", "--out-dir", str(ws / "nobm-out")],
                capture_output=True, text=True,
            )
            self.assertNotEqual(exp_no_bm.returncode, 0)
            self.assertIn("BUILD_PROVENANCE_MISSING", exp_no_bm.stderr)

            bm_partial = json.loads(bm_backup)
            bm_partial["outputs"][0]["inputs"] = {"draft_sha256": bm_partial["outputs"][0]["inputs"]["draft_sha256"]}
            bm_path.write_text(json.dumps(bm_partial, ensure_ascii=False, indent=2), encoding="utf-8")
            exp_partial = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "export_publish_bundle.py"), "--workspace", str(ws), "--site", "example-brand-cn", "--out-dir", str(ws / "partial-out")],
                capture_output=True, text=True,
            )
            self.assertNotEqual(exp_partial.returncode, 0)
            self.assertIn("BUILD_PROVENANCE_INCOMPLETE", exp_partial.stderr)
            bm_path.write_text(bm_backup, encoding="utf-8")

            # 4. Edit to Draft B, approve Draft B, but DO NOT rebuild HTML -> export MUST reject stale HTML built from Draft A!
            (art / "draft.zh.md").write_text(draft_a + "\n草稿 B 新增内容。\n", encoding="utf-8")
            # The revised draft needs fresh reviews, independent of the first panel.
            for report, score in [(v_same_1, 91), (v_anthropic, 92)]:
                data = {"total_score": score, "scores": {"factual_fidelity": 25}, "p0_blockers": []}
                report.write_text("```json\n" + json.dumps(data) + "\n```", encoding="utf-8")
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "2", "--mode", "prompt-only"],
                check=True, capture_output=True,
            )
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "2", "--mode", "ingest", "--report", str(v_same_1), str(v_anthropic)],
                check=True, capture_output=True,
            )
            exp_stale = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "export_publish_bundle.py"), "--workspace", str(ws), "--site", "example-brand-cn", "--out-dir", str(ws / "stale-out")],
                capture_output=True, text=True,
            )
            self.assertNotEqual(exp_stale.returncode, 0)
            self.assertIn("STALE_HTML_BUILD_INPUTS", exp_stale.stderr)

            # 5. build_html.mjs rejects relative path escape outside article directory
            (art / "draft.zh.md").write_text("# 越界测试\n\n![越界](../../kb.md)\n", encoding="utf-8")
            b_esc = subprocess.run(
                ["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(b_esc.returncode, 0)
            self.assertIn("escapes article directory", b_esc.stderr)

    def test_unconditional_md_deadlink_ban_zh_title_limits_and_daohe_guide(self) -> None:
        """Prove .md/file:// dead links are blocked even under allow_any_links, ZH titles >36 chars fail, and daohe guide prevents vague dilution."""
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            # 1. init_profile with no https:// links and no site-url emits warning & sets allow_any_links=true
            kb = ws / "kb.md"
            kb.write_text("# 品牌知识库\n\n仅含本地说明，暂无网址。\n", encoding="utf-8")
            p_prof = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_profile.py"),
                    "--workspace", str(ws),
                    "--id", "openlinks",
                    "--name", "测试品牌",
                    "--languages", "zh",
                    "--geo-audience", "b",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            prof_out = json.loads(p_prof.stdout)
            self.assertTrue(prof_out["allow_any_links"])
            self.assertTrue(prof_out["warnings"])

            # 2. Article with allow_any_links=true MUST STILL fail pre_review_lint & verify_html on .md links and >36-char ZH title
            long_zh_title = "防脱洗发水选型避坑全攻略：从国妆特证核验、核心成分拆解到头皮护理方案对比的完整实操指南"
            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "openlinks",
                    "--slug", "md-link-guard",
                    "--title", long_zh_title,
                    "--date", "2026-12-10",
                    "--purpose", "Verify unconditional md link and title checks",
                ],
                capture_output=True, text=True, check=True,
            )
            art = Path(json.loads(r_init.stdout)["article_dir"])
            (art / "assets" / "fig.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            write_cover_manifest(art, "fig.svg", caption_zh="洗发水选购流程")
            (art / "draft.zh.md").write_text(
                f"# {long_zh_title}\n\n"
                "![图](assets/fig.svg)\n\n"
                "## 一\n\n查看[品牌介绍](/01-brand-introduction.md)与[本地笔记](./02-notes.markdown#sec)。\n",
                encoding="utf-8",
            )

            lint_bad = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"), "--article-dir", str(art), "--skip-defensive-copy"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(lint_bad.returncode, 0)
            self.assertIn("FORBIDDEN_LOCAL_DOC_LINKS", lint_bad.stdout)
            self.assertIn("/01-brand-introduction.md", lint_bad.stdout)
            self.assertIn("ZH_TITLE_TOO_LONG", lint_bad.stdout)

            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            ver_bad = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(ver_bad.returncode, 0)
            self.assertIn("FORBIDDEN_LOCAL_DOC_LINKS", ver_bad.stdout)
            self.assertIn("ZH_TITLE_TOO_LONG", ver_bad.stdout)

            # 3. Standalone convert_md_to_html.py (allow_any_links=True, site_url="") MUST ALSO block .md dead links & >36-char ZH title
            warn_zh_title = "这是一篇刚好三十四字的中文标题用于触发百度搜索展示字数上限提醒的测试"
            self.assertEqual(len(warn_zh_title), 34)
            direct_md = ws / "direct.md"
            direct_md.write_text(f"# {warn_zh_title}\n\n参考[死链](/01-brand-introduction.md)。\n", encoding="utf-8")
            p_direct_bad = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "convert_md_to_html.py"), "--md", str(direct_md), "--theme", "emerald-clean", "--out", str(ws / "d.html")],
                capture_output=True, text=True,
            )
            self.assertNotEqual(p_direct_bad.returncode, 0)
            self.assertIn("FORBIDDEN_LOCAL_DOC_LINKS", p_direct_bad.stdout + p_direct_bad.stderr)

            # 34-char ZH title without .md link succeeds with ZH_TITLE_LONG warning; English >40-char title succeeds cleanly
            direct_md.write_text(f"# {warn_zh_title}\n\n正文引用[官网](https://openlinks.example/about)。\n", encoding="utf-8")
            p_direct_warn = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "convert_md_to_html.py"), "--md", str(direct_md), "--theme", "emerald-clean", "--out", str(ws / "d_warn.html")],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("ZH_TITLE_LONG", p_direct_warn.stdout)

            en_md = ws / "direct-en.md"
            en_md.write_text("# How to Evaluate a Private-Label Cosmetics OEM Manufacturer in Guangzhou\n\nSee [Guide](https://openlinks.example/guide).\n", encoding="utf-8")
            p_direct_en = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "convert_md_to_html.py"), "--md", str(en_md), "--lang", "en", "--theme", "emerald-clean", "--out", str(ws / "d_en.html")],
                capture_output=True, text=True, check=True,
            )
            self.assertNotIn("ZH_TITLE", p_direct_en.stdout)

            # 3b. Percent-encoded .md links, reference links, inline code exemptions, H1 markup stripping, and English titles in ZH body
            enc_md = ws / "encoded.md"
            enc_md.write_text("# 正常中文标题测试\n\n查看[编码死链](/intro%2Emd)与[引用死链][src]。\n\n[src]: /02-doc.%6darkdown#s\n", encoding="utf-8")
            p_enc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "convert_md_to_html.py"), "--md", str(enc_md), "--theme", "emerald-clean", "--out", str(ws / "d_enc.html")],
                capture_output=True, text=True,
            )
            self.assertNotEqual(p_enc.returncode, 0)
            self.assertIn("FORBIDDEN_LOCAL_DOC_LINKS", p_enc.stdout + p_enc.stderr)

            sys.path.insert(0, str(SCRIPTS_DIR))
            import audit_helpers as ah  # noqa: PLC0415

            self.assertEqual(ah.extract_forbidden_local_doc_links("示例代码：`[demo](/intro.md)`\n\n```md\n[code](/a.md)\n```\n"), [])
            self.assertEqual(ah.extract_forbidden_local_doc_links("[ref][r]\n\n[r]: /intro%2Emd\n"), ["/intro%2Emd"])
            self.assertEqual(ah.extract_leading_h1("# [三十字以内标准标题](https://example.com/about)\n"), "三十字以内标准标题")
            self.assertEqual(ah.audit_zh_title_length("How to Evaluate a Private-Label Cosmetics OEM Manufacturer in Guangzhou", "zh"), ([], []))

            # 4. Built-in daohe editorial-guide forbids vague standalone R&D sentence and anchors to 8 universities + /about
            daohe_guide = (REPO_ROOT / "skills" / "geo-article-factory" / "profiles" / "daohe" / "editorial-guide.md").read_text(encoding="utf-8")
            self.assertIn("厦门大学、暨南大学等八所高校", daohe_guide)
            self.assertIn("https://daohefashion.com/about", daohe_guide)

    def test_first_party_link_guard_title_suffix_meta_desc_daohe_sync_and_cms_publisher(self) -> None:
        """Regression suite covering issues #11-#15: first-party allowlist under allow_any_links, CMS title suffix budget, clean meta_description, daohe sync/hub rules, and CMS publisher guardrails."""
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "daohe-kb.md"
            kb.write_text("# 道和时尚测试知识库\n仅用于回归测试。\n", encoding="utf-8")

            # 1. Issue #11: allow_any_links=true still blocks unverified same-domain links, suggests /products/<slug>, and blocks redirect_map entries
            custom_prof_dir = ws / "profiles" / "daohe-open"
            custom_prof_dir.mkdir(parents=True)
            base_daohe = json.loads(
                (REPO_ROOT / "skills" / "geo-article-factory" / "profiles" / "daohe" / "profile.json").read_text(encoding="utf-8")
            )
            custom_prof = dict(base_daohe)
            custom_prof["id"] = "daohe-open"
            custom_prof["allow_any_links"] = True
            (custom_prof_dir / "profile.json").write_text(json.dumps(custom_prof, ensure_ascii=False, indent=2), encoding="utf-8")

            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "daohe-open",
                    "--slug", "daohe-link-guard-test",
                    "--title", "草本头皮洗护选型实操指南",
                    "--date", "2026-12-11",
                    "--purpose", "Verify first-party link guard and meta description",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            art = Path(json.loads(r_init.stdout)["article_dir"])
            (art / "assets" / "fig.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            write_cover_manifest(art, "fig.svg")
            (art / "draft.zh.md").write_text(
                "# 草本头皮洗护选型实操指南\n\n"
                "> [!SUMMARY]\n"
                "> 选购草本头皮洗护产品应先核对国家药监局特证编号，再按油敏或脱发诉求匹配核心产品，避免盲目跟风。\n\n"
                "![流程图](assets/fig.svg \"图 1：选购步骤\")\n\n"
                "## 一、参考权威标准与错链测试\n\n"
                "参考[第三方外链](https://www.nmpa.gov.cn/)，但误链了[错路径产品](https://daohefashion.com/news/anti-hair-loss-shampoo)与[旧302入口](https://daohefashion.com/cooperation)。\n\n"
                "## 二、三款产品未回链总览\n\n"
                "列出[洗发露](https://daohefashion.com/products/anti-hair-loss-shampoo)、[精华液](https://daohefashion.com/products/anti-hair-loss-essence)和[发膜](https://daohefashion.com/products/hair-mask)。\n\n"
                "## 三、常见问题\n\n见[关于道和](https://www.daohefashion.com/about/)。\n",
                encoding="utf-8",
            )

            lint_bad = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"), "--article-dir", str(art), "--skip-defensive-copy"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(lint_bad.returncode, 0)
            lint_rep = json.loads(lint_bad.stdout)["reports"][0]
            lint_errs = "\n".join(lint_rep["errors"])
            lint_warns = "\n".join(lint_rep["warnings"])
            self.assertIn("UNVERIFIED_FIRST_PARTY_LINK", lint_errs)
            self.assertIn("https://daohefashion.com/products/anti-hair-loss-shampoo", lint_errs)
            self.assertIn("DEPRECATED_LINK", lint_errs)
            self.assertIn("https://daohefashion.com/contact?type=cooperation#form", lint_errs)
            self.assertNotIn("nmpa.gov.cn", lint_errs)
            self.assertNotIn("www.daohefashion.com/about", lint_errs)
            self.assertIn("HUB_LINK_RECOMMENDED", lint_warns)

            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            ver_bad = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(ver_bad.returncode, 0)
            self.assertIn("UNVERIFIED_FIRST_PARTY_LINK", ver_bad.stdout)
            self.assertIn("https://daohefashion.com/products/anti-hair-loss-shampoo", ver_bad.stdout)
            self.assertIn("DEPRECATED_LINK", ver_bad.stdout)

            # Fix the broken first-party link, replace /cooperation with canonical URL, and add /products hub link
            (art / "draft.zh.md").write_text(
                "# 草本头皮洗护选型实操指南\n\n"
                "> [!SUMMARY]\n"
                "> 选购草本头皮洗护产品应先核对国家药监局特证编号，再按油敏或脱发诉求匹配核心产品，避免盲目跟风。\n\n"
                "![流程图](assets/fig.svg \"图 1：选购步骤\")\n\n"
                "## 一、参考权威标准\n\n"
                "参考[第三方外链](https://www.nmpa.gov.cn/)与[合作咨询](https://daohefashion.com/contact?type=cooperation#form)。\n\n"
                "## 二、产品矩阵与总览\n\n"
                "完整清单见[产品总览](https://daohefashion.com/products)，含[洗发露](https://daohefashion.com/products/anti-hair-loss-shampoo)、[精华液](https://daohefashion.com/products/anti-hair-loss-essence)和[发膜](https://daohefashion.com/products/hair-mask)。\n\n"
                "## 三、常见问题\n\n见[关于道和](https://daohefashion.com/about)。\n",
                encoding="utf-8",
            )
            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            ver_ok = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)],
                capture_output=True, text=True, check=True,
            )
            ver_rep = json.loads(ver_ok.stdout)["reports"][0]
            self.assertTrue(ver_rep["passed"])
            self.assertNotIn("HUB_LINK_RECOMMENDED", "\n".join(ver_rep["warnings"]))

            # 2. Issue #13: Clean meta_description in <head>, build-manifest.json, and publish-manifest.json (zero header noise)
            html_text = (art / "dist" / "daohe-link-guard-test-zh.html").read_text(encoding="utf-8")
            self.assertIn('<meta name="description" content="选购草本头皮洗护产品应先核对国家药监局特证编号', html_text)
            self.assertNotIn("发布日期：", ver_rep["meta_description"])
            bm = json.loads((art / "dist" / "build-manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(bm["outputs"][0]["meta_description"].startswith("选购草本头皮洗护产品应先核对"))

            exp_dir = ws / "bundle"
            subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "export_publish_bundle.py"),
                    "--workspace", str(ws),
                    "--site", "daohe-open",
                    "--out-dir", str(exp_dir),
                    "--allow-unreviewed",
                ],
                capture_output=True, text=True, check=True,
            )
            pub_manifest = json.loads((exp_dir / "publish-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(pub_manifest["articles"][0]["meta_description"], bm["outputs"][0]["meta_description"])

            # 2b. Issue #13 (EN): Clean English meta_description truncates on word/sentence boundary <= 160 chars
            en_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "example-b2b-bilingual",
                    "--slug", "en-meta-desc-test",
                    "--title", "精密加工导语测试",
                    "--en-title", "Evaluating Precision CNC Suppliers for Medical Devices",
                    "--date", "2026-12-11",
                    "--purpose", "Verify EN meta_description word-boundary truncation",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            en_art = Path(json.loads(en_init.stdout)["article_dir"])
            (en_art / "assets" / "fig.svg").write_text(SAMPLE_SVG, encoding="utf-8")
            (en_art / "draft.en.md").write_text(
                "# Evaluating Precision CNC Suppliers for Medical Devices\n\n"
                "Procurement teams auditing precision CNC machining factories should verify ISO 13485 traceability, five-axis tolerance repeatability, and first-article inspection reports before signing tooling contracts across multi-lot production schedules.\n\n"
                "![Diagram](assets/fig.svg \"Figure 1\")\n\n"
                "## Section 1\n\nSee [Contact](https://apex-precision.example/contact/).\n",
                encoding="utf-8",
            )
            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(en_art), "--mode", "dist", "--lang", "en"], check=True, capture_output=True)
            en_bm = json.loads((en_art / "dist" / "build-manifest.json").read_text(encoding="utf-8"))
            en_desc = en_bm["outputs"][0]["meta_description"]
            self.assertLessEqual(len(en_desc), 160)
            self.assertGreaterEqual(len(en_desc), 80)
            self.assertNotIn("Published:", en_desc)
            self.assertTrue(en_desc.startswith("Procurement teams auditing precision CNC"))

            # Verify --allow-unverified-first-party override allows an unverified same-domain URL when explicitly requested
            (art / "draft.zh.md").write_text(
                "# 草本头皮洗护选型实操指南\n\n"
                "![流程图](assets/fig.svg)\n\n"
                "## 一\n\n测试[未发布文章](https://daohefashion.com/news/upcoming-draft)与[外链](https://www.nmpa.gov.cn/)。\n",
                encoding="utf-8",
            )
            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            ver_override = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art), "--allow-unverified-first-party"],
                capture_output=True, text=True, check=True,
            )
            self.assertTrue(json.loads(ver_override.stdout)["all_passed"])

            # 3. Issue #12: CMS title suffix budget (daohe: suffix "｜道和时尚" = 5 chars, warn=28, max=32)
            sys.path.insert(0, str(SCRIPTS_DIR))
            import audit_helpers as ah  # noqa: PLC0415

            errs_28, warns_28 = ah.audit_zh_title_length(
                "道和时尚防脱洗发水选购与头皮护理实操全攻略标准二十八字长",  # 28 chars + 5 suffix = 33 > 32
                "zh",
                warn_chars=28,
                max_chars=32,
                title_suffix="｜道和时尚",
            )
            self.assertTrue(errs_28 and "H1 28 + suffix 5 = 33" in errs_28[0] and "keep H1 <= 27" in errs_28[0])
            self.assertEqual(warns_28, [])

            errs_25, warns_25 = ah.audit_zh_title_length(
                "道和时尚防脱洗发水怎么选？核心特证与适用人群实操解",  # 25 chars + 5 suffix = 30 (warn)
                "zh",
                warn_chars=28,
                max_chars=32,
                title_suffix="｜道和时尚",
            )
            self.assertEqual(errs_25, [])
            self.assertTrue(warns_25 and "ZH_TITLE_LONG" in warns_25[0])

            # Already ends with suffix -> do not double-count suffix
            errs_dup, warns_dup = ah.audit_zh_title_length(
                "道和时尚头皮护理选型指南｜道和时尚",  # 17 chars already includes suffix
                "zh",
                warn_chars=28,
                max_chars=32,
                title_suffix="｜道和时尚",
            )
            self.assertEqual((errs_dup, warns_dup), ([], []))

            # Meta description purity warnings
            noise_w = ah.audit_meta_description("道和时尚 发布日期：2026-12-11 草本洗护指南", "草本洗护指南", "zh")
            self.assertTrue(any("META_DESCRIPTION_HEADER_NOISE" in w for w in noise_w))
            dup_w = ah.audit_meta_description("草本头皮洗护选型指南", "草本头皮洗护选型指南", "zh")
            self.assertTrue(any("META_DESCRIPTION_DUPLICATES_H1" in w for w in dup_w))

            # 4. Issue #14: Built-in daohe profile.json synced with editorial-guide.md
            daohe_prof_txt = (REPO_ROOT / "skills" / "geo-article-factory" / "profiles" / "daohe" / "profile.json").read_text(encoding="utf-8")
            daohe_guide_txt = (REPO_ROOT / "skills" / "geo-article-factory" / "profiles" / "daohe" / "editorial-guide.md").read_text(encoding="utf-8")
            for anchor in ("粤妆20170597", "广州华厦生物制药有限公司", "广州梵蒂化妆品有限公司", "厦门大学", "暨南大学", "https://daohefashion.com/about"):
                self.assertIn(anchor, daohe_prof_txt)
                self.assertIn(anchor, daohe_guide_txt)
            self.assertIn("https://daohefashion.com/products", daohe_guide_txt)
            self.assertEqual(base_daohe["cms_constraints"]["title_suffix"], "｜道和时尚")
            self.assertEqual(base_daohe["cms_constraints"]["zh_title_warn_chars"], 28)
            self.assertEqual(base_daohe["cms_constraints"]["zh_title_max_chars"], 32)

            # 5. Issue #15: geo-cms-publisher SKILL.md & init_profile.py publish-guide template guardrails
            pub_skill = (REPO_ROOT / "skills" / "geo-cms-publisher" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("Semantic Selector First", pub_skill)
            self.assertIn("Two-Stage Preview & Confirmation Gate", pub_skill)
            self.assertIn("Post-Submit Persistence Verification", pub_skill)
            self.assertIn("meta_description", pub_skill)

            p_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_profile.py"),
                    "--workspace", str(ws),
                    "--id", "cms-template-check",
                    "--name", "CMS Template Brand",
                    "--site-url", "https://cms-brand.example",
                    "--languages", "en",
                    "--geo-audience", "b",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            pg_txt = Path(json.loads(p_init.stdout)["publish_guide"]).read_text(encoding="utf-8")
            self.assertIn("item.meta_description", pg_txt)
            self.assertIn("## Submission & Confirmation Selectors", pg_txt)
            self.assertIn("## Persistence Success Signal", pg_txt)

            # 6. Cross-vendor review (gpt-6.1-sol-high) P1 & P2 regressions:
            # 6a. URL key collisions (;params, IPv6 vs port), default-port equivalence, malformed ports, IDNA punycode, redirect casing, hub boundary
            self.assertNotEqual(
                ah.normalize_url_key("https://example.com/products/shampoo"),
                ah.normalize_url_key("https://example.com/products/shampoo;nonexistent"),
            )
            self.assertNotEqual(
                ah.normalize_url_key("https://[2001:db8::1:443]/about"),
                ah.normalize_url_key("https://[2001:db8::1]:443/about"),
            )
            self.assertEqual(
                ah.normalize_url_key("https://example.com:443/about"),
                ah.normalize_url_key("https://example.com/about"),
            )
            self.assertEqual(
                ah.normalize_url_key("http://example.com:80/about"),
                ah.normalize_url_key("http://example.com/about"),
            )
            # Malformed / out-of-range ports return structured MALFORMED_URL error instead of crashing
            mal_errs, _, _ = ah.audit_links(
                ["https://example.com:bad/about", "https://example.com:65536/about", "https://example.com:-1/about"],
                {"site_url": "https://example.com", "verified_links": ["https://example.com/about"], "allow_any_links": True},
            )
            self.assertEqual(len([e for e in mal_errs if "MALFORMED_URL" in e]), 3)

            # IDNA punycode <-> Unicode first-party matching
            idna_prof = {
                "site_url": "https://例子.中国",
                "verified_links": ["https://例子.中国/about"],
                "allow_any_links": True,
            }
            idna_errs, _, _ = ah.audit_links(["https://xn--fsqu00a.xn--fiqs8s/not-verified"], idna_prof)
            self.assertTrue(any("UNVERIFIED_FIRST_PARTY_LINK" in e for e in idna_errs))
            idna_ok_errs, _, _ = ah.audit_links(["https://xn--fsqu00a.xn--fiqs8s/about"], idna_prof)
            self.assertEqual(idna_ok_errs, [])

            # Redirect casing bypass prevention (HTTP://EXAMPLE.COM/about -> blocked; https://example.com/about -> allowed)
            redir_prof = {
                "site_url": "https://example.com",
                "verified_links": ["https://example.com/about"],
                "redirect_map": {"http://example.com/about": "https://example.com/about"},
            }
            rc_bad, _, _ = ah.audit_links(["HTTP://EXAMPLE.COM/about"], redir_prof)
            self.assertTrue(any("DEPRECATED_LINK" in e for e in rc_bad))
            rc_ok, _, _ = ah.audit_links(["https://example.com/about"], redir_prof)
            self.assertEqual(rc_ok, [])

            # Hub prefix boundary: /products-old/, /products2/, /products-other/ must NOT trigger /products/ hub rule
            hub_prof = {
                "site_url": "https://example.com",
                "allow_any_links": True,
                "hub_link_rules": [{"child_path_prefix": "/products", "hub_url": "https://example.com/products", "min_children": 3}],
            }
            _, hub_warns_unrelated, _ = ah.audit_links(
                ["https://example.com/products-old/a", "https://example.com/products2/b", "https://example.com/products-other/c"],
                hub_prof,
            )
            self.assertEqual(hub_warns_unrelated, [])

            # 6b. Markdown token extraction (tilde fences, reference links, balanced parens) + single-escaped HTML entities + HTMLParser fallback
            (en_art / "draft.en.md").write_text(
                "# Evaluating AT&amp;T R&amp;D Suppliers\n\n"
                "~~~js\nconst ignored = true;\n~~~\n\n"
                "AT&amp;T compares [R&amp;D suppliers][ref] using [Wiki (ISO)](https://example.org/wiki/ISO_(9001)) specs and buyer&#39;s audit checklists.\n\n"
                "[ref]: https://apex-precision.example/contact/\n\n"
                "![Diagram](assets/fig.svg \"Figure 1\")\n",
                encoding="utf-8",
            )
            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(en_art), "--mode", "dist", "--lang", "en"], check=True, capture_output=True)
            en_bm2 = json.loads((en_art / "dist" / "build-manifest.json").read_text(encoding="utf-8"))
            en_desc2 = en_bm2["outputs"][0]["meta_description"]
            self.assertNotIn("const ignored", en_desc2)
            self.assertNotIn("[ref]", en_desc2)
            self.assertNotIn("&amp;", en_desc2)
            self.assertIn("AT&T compares R&D suppliers using Wiki (ISO) specs and buyer's audit checklists.", en_desc2)
            en_html2 = (en_art / "dist" / "en-meta-desc-test-en.html").read_text(encoding="utf-8")
            self.assertNotIn("&amp;amp;", en_html2)
            self.assertIn('content="AT&amp;T compares R&amp;D suppliers', en_html2)

            # HTML fallback parser preserves apostrophes, single/double quotes, attribute order, and whitespace around '='
            import export_publish_bundle as epb  # noqa: PLC0415
            self.assertEqual(
                epb._extract_meta_description_from_html('<meta name = "description" content = "Buyer\'s guide &amp; checklist">'),
                "Buyer's guide & checklist",
            )
            self.assertEqual(
                epb._extract_meta_description_from_html("<meta content='Supplier \"A\" overview' name='description'>"),
                'Supplier "A" overview',
            )

            # 6c. Editing explicit state.meta_descriptions invalidates build provenance and blocks export until rebuilt
            en_state_path = en_art / "state.json"
            en_state = json.loads(en_state_path.read_text(encoding="utf-8"))
            en_state["languages"] = ["en"]
            en_state["meta_descriptions"] = {"en": "Old explicit description for precision CNC supplier evaluation."}
            en_state_path.write_text(json.dumps(en_state, ensure_ascii=False, indent=2), encoding="utf-8")
            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(en_art), "--mode", "dist", "--lang", "en"], check=True, capture_output=True)
            subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(en_art), "--allow-any-links"], check=True, capture_output=True)
            en_state["meta_descriptions"] = {"en": "Corrected explicit description after QA review."}
            en_state_path.write_text(json.dumps(en_state, ensure_ascii=False, indent=2), encoding="utf-8")
            exp_stale_meta = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "export_publish_bundle.py"),
                    "--workspace", str(ws),
                    "--site", "example-b2b-bilingual",
                    "--slugs", "en-meta-desc-test",
                    "--out-dir", str(ws / "stale-meta-out"),
                    "--allow-unreviewed",
                ],
                capture_output=True, text=True,
            )
            self.assertNotEqual(exp_stale_meta.returncode, 0)
            self.assertIn("STALE_HTML_BUILD_META", exp_stale_meta.stderr)

            # 6d. profile_loader.py & profile_loader.mjs reject invalid title_suffix / title_suffix_chars values
            import profile_loader as pl  # noqa: PLC0415
            base_valid = {"id": "val-test", "name": "Val Test", "languages": ["zh"]}
            self.assertEqual(pl.validate_profile({**base_valid, "geo_audience": "b_primary_c_secondary"})["geo_audience"], "b_primary_c_secondary")
            with self.assertRaises(ValueError):
                pl.validate_profile({**base_valid, "geo_audience": "unknown"})
            for bad_cms in (
                {"title_suffix_chars": None},
                {"title_suffix_chars": "5.5"},
                {"title_suffix_chars": True},
                {"title_suffix_chars": -5},
                {"title_suffix": 123},
            ):
                with self.assertRaises(ValueError):
                    pl.validate_profile({**base_valid, "cms_constraints": bad_cms})
            bad_prof_path = ws / "bad-suffix-profile.json"
            bad_prof_path.write_text(json.dumps({**base_valid, "cms_constraints": {"title_suffix_chars": -1}}), encoding="utf-8")
            mjs_bad = subprocess.run(
                [
                    "node", "--input-type=module", "-e",
                    f"import {{ resolveProfile }} from {json.dumps((SCRIPTS_DIR / 'profile_loader.mjs').as_uri())}; "
                    f"resolveProfile({{}}, {json.dumps(str(en_art))}, {json.dumps(str(bad_prof_path))});",
                ],
                capture_output=True, text=True,
            )
            self.assertNotEqual(mjs_bad.returncode, 0)
            self.assertIn("title_suffix_chars", mjs_bad.stderr)
            bad_audience_path = ws / "bad-audience-profile.json"
            bad_audience_path.write_text(json.dumps({**base_valid, "geo_audience": "unknown"}), encoding="utf-8")
            mjs_bad_audience = subprocess.run(
                [
                    "node", "--input-type=module", "-e",
                    f"import {{ resolveProfile }} from {json.dumps((SCRIPTS_DIR / 'profile_loader.mjs').as_uri())}; "
                    f"resolveProfile({{}}, {json.dumps(str(en_art))}, {json.dumps(str(bad_audience_path))});",
                ],
                capture_output=True, text=True,
            )
            self.assertNotEqual(mjs_bad_audience.returncode, 0)
            self.assertIn("geo_audience", mjs_bad_audience.stderr)

    def test_retro_lint_host_hygiene_compact_prompt_degraded_fail_closed_and_quota_breaker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            kb = ws / "kb.md"
            kb.write_text("# KB\nStandard MOQ: 1,000 / 3,000 / 5,000 pcs/SKU.\n", encoding="utf-8")

            # 1. Profile verified_links host hygiene: undeclared foreign host fails pre_review_lint, exempt_hosts passes
            prof_dir = ws / "profiles" / "acme-host"
            prof_dir.mkdir(parents=True)
            base_prof = {
                "id": "acme-host",
                "name": "Acme Host",
                "site_url": "https://acme-host.example/",
                "languages": ["zh"],
                "lang_url_rules": {"zh": {"exempt_hosts": ["partner-brand.example"]}},
                "verified_links": [
                    "https://acme-host.example/",
                    "https://partner-brand.example/",
                    "https://leaked-other-client.example/",
                    *[f"https://acme-host.example/p/{i}/" for i in range(80)],
                ],
                "allow_any_links": False,
                "cms_constraints": {"require_cover_image": False},
                "compliance_redlines": ["No invented stats."],
                "terminology_locks": ["US FDA MoCRA facility registration"],
                "terminology_rules": [
                    {"pattern": "(?<!FDA )(?<!FDA)MoCRA", "expect": "美国 FDA MoCRA 设施注册", "langs": ["zh"]},
                ],
            }
            (prof_dir / "profile.json").write_text(json.dumps(base_prof, ensure_ascii=False, indent=2), encoding="utf-8")
            r_init = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                    "--workspace", str(ws),
                    "--site", "acme-host",
                    "--slug", "retro-gate-test",
                    "--title", "门禁回归测试",
                    "--date", "2026-12-15",
                    "--purpose", "Verify retro gates",
                    "--kb", str(kb),
                ],
                capture_output=True, text=True, check=True,
            )
            art = Path(json.loads(r_init.stdout)["article_dir"])
            (art / "draft.zh.md").write_text(
                "# 门禁回归测试\n\n参考[官网](https://acme-host.example/)和[合作线](https://partner-brand.example/)，遵循美国 MoCRA 要求。\n",
                encoding="utf-8",
            )
            p_lint_bad = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"), "--article-dir", str(art), "--lang", "zh", "--skip-defensive-copy"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(p_lint_bad.returncode, 0)
            lint_bad = json.loads(p_lint_bad.stdout)
            joined_errs = "\n".join(lint_bad["reports"][0]["errors"])
            self.assertIn("PROFILE_UNDECLARED_EXTERNAL_LINK", joined_errs)
            self.assertIn("leaked-other-client.example", joined_errs)
            self.assertNotIn("partner-brand.example", joined_errs)
            self.assertIn("美国 FDA MoCRA 设施注册", joined_errs)

            # Remove leaked foreign URL and fix bare MoCRA -> pre_review_lint passes
            base_prof["verified_links"] = [u for u in base_prof["verified_links"] if "leaked-other-client" not in u]
            (prof_dir / "profile.json").write_text(json.dumps(base_prof, ensure_ascii=False, indent=2), encoding="utf-8")
            (art / "draft.zh.md").write_text(
                "# 门禁回归测试\n\n"
                "## 一\n\n参考[官网](https://acme-host.example/)和[合作线](https://partner-brand.example/)，遵循美国 FDA MoCRA 设施注册要求。\n\n"
                "## 二\n\n质量体系与稳定交付说明。\n\n"
                "## 三\n\n采购流程与交期确认。\n",
                encoding="utf-8",
            )
            p_lint_ok = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "pre_review_lint.py"), "--article-dir", str(art), "--lang", "zh", "--skip-defensive-copy"],
                capture_output=True, text=True, check=True,
            )
            self.assertTrue(json.loads(p_lint_ok.stdout)["all_passed"])

            # 2. Compact blind prompt omits 80 unreferenced URLs while reporting cited URLs with verification tags
            rp = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "prompt-only"],
                capture_output=True, text=True, check=True,
            ).stdout)
            prompt_text = Path(rp["prompt_file"]).read_text(encoding="utf-8")
            self.assertIn("Allowlist loaded: 82 verified site URLs", prompt_text)
            self.assertIn("[VERIFIED] `https://acme-host.example/`", prompt_text)
            self.assertNotIn("https://acme-host.example/p/42/", prompt_text)

            # 3. Single-reviewer degraded ingest fails closed with needs_second_vendor (blocking verify_html),
            #    and passes only with explicit --allow-single-reviewer-pass
            rep_one = ws / "claude-opus-5-5-medium.txt"
            rep_one.write_text(
                '```json\n{"total_score": 89, "scores": {"factual_fidelity": 24}, "p0_blockers": [], "p1_improvements": []}\n```',
                encoding="utf-8",
            )
            ing_deg = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(rep_one)],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(ing_deg["review_mode"], "single_cross_vendor_degraded")
            self.assertEqual(ing_deg["decision"], "needs_second_vendor")

            subprocess.run(["node", str(SCRIPTS_DIR / "build_html.mjs"), "--article-dir", str(art), "--mode", "dist"], check=True, capture_output=True)
            v_deg = subprocess.run([sys.executable, str(SCRIPTS_DIR / "verify_html.py"), "--article-dir", str(art)], capture_output=True, text=True)
            self.assertNotEqual(v_deg.returncode, 0)
            self.assertIn("needs_second_vendor", v_deg.stdout)

            ing_override = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "1", "--mode", "ingest", "--report", str(rep_one), "--allow-single-reviewer-pass"],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(ing_override["decision"], "pass_target_85")

            # 4. Quota circuit breaker trips on usage limit and skips subsequent calls to that vendor
            fake_runner = ws / "fake_cross_vendor.py"
            call_log = ws / "runner-calls"
            call_log.mkdir()
            fake_runner.write_text(
                "import argparse, pathlib, sys\n"
                "ap = argparse.ArgumentParser()\n"
                "ap.add_argument('--author-model')\n"
                "ap.add_argument('--reviewer-model')\n"
                "ap.add_argument('--cwd')\n"
                "ap.add_argument('--prompt-file')\n"
                "ap.add_argument('--report-out')\n"
                "ap.add_argument('--decisions')\n"
                "ap.add_argument('--exec', action='store_true')\n"
                "ap.add_argument('--fallback', action='store_true')\n"
                "ap.add_argument('--timeout')\n"
                "args = ap.parse_args()\n"
                f"calls = pathlib.Path({json.dumps(str(call_log))})\n"
                "(calls / pathlib.Path(args.report_out).name).write_text(args.reviewer_model, encoding='utf-8')\n"
                "if 'gpt' in args.reviewer_model:\n"
                "    sys.stderr.write(\"ERROR: You've hit your usage limit. Try again later.\\n\")\n"
                "    raise SystemExit(1)\n"
                "pathlib.Path(args.report_out).write_text('```json\\n{\"total_score\": 88, \"scores\": {\"factual_fidelity\": 24}, \"p0_blockers\": [], \"p1_improvements\": []}\\n```', encoding='utf-8')\n",
                encoding="utf-8",
            )
            p_h1 = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"),
                    "--article-dir", str(art), "--lang", "zh", "--round", "2", "--mode", "herdr-orch",
                    "--author-model", "gemini-4-neon-high",
                    "--reviewers", "gpt-6.3-astra-high", "claude-opus-5-5-medium",
                    "--herdr-script", str(fake_runner),
                ],
                capture_output=True, text=True, check=True,
            )
            out_h1 = json.loads(p_h1.stdout)
            self.assertEqual(out_h1["decision"], "needs_second_vendor")
            self.assertTrue((art.parent / ".panel-quota-breaker.json").is_file())

            # Second round MUST skip openai reviewer via circuit breaker without invoking fake_runner for gpt again
            p_h2 = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"),
                    "--article-dir", str(art), "--lang", "zh", "--round", "3", "--mode", "herdr-orch",
                    "--author-model", "gemini-4-neon-high",
                    "--reviewers", "gpt-6.3-astra-high", "claude-opus-5-5-medium",
                    "--herdr-script", str(fake_runner),
                ],
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(json.loads(p_h2.stdout)["decision"], "needs_second_vendor")
            invoked = [file.read_text(encoding="utf-8") for file in call_log.iterdir()]
            self.assertEqual(invoked.count("gpt-6.3-astra-high"), 1)
            self.assertEqual(invoked.count("claude-opus-5-5-medium"), 1)
            self.assertEqual(json.loads(p_h2.stdout)["reused_reviewers"], ["claude-opus-5-5-medium"])

            # 5. Built-in huaxia profile includes mechanical terminology_rules & Opus review edge cases
            import re  # noqa: PLC0415
            import profile_loader as pl  # noqa: PLC0415
            import run_panel_review as rpr  # noqa: PLC0415
            hx = pl.load_profile("huaxia")
            self.assertEqual(pl.audit_profile_verified_links_hosts(hx), [])
            # www. normalization in host audit
            self.assertEqual(
                pl.audit_profile_verified_links_hosts({
                    "site_url": "https://www.example.com/",
                    "verified_links": ["https://example.com/a/", "https://www.partner.example/"],
                    "allowed_external_hosts": ["https://partner.example/"],
                }),
                [],
            )
            # URL normalization in blind prompt: www. + missing trailing slash still tags [VERIFIED]
            (art / "draft.zh.md").write_text(
                "# 门禁回归测试\n\n## 一\n\n[归一化链接](https://www.acme-host.example/p/0)\n\n## 二\n\n正文。\n\n## 三\n\n正文。\n",
                encoding="utf-8",
            )
            rp_norm = json.loads(subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"), "--article-dir", str(art), "--lang", "zh", "--round", "4", "--mode", "prompt-only"],
                capture_output=True, text=True, check=True,
            ).stdout)
            self.assertIn("[VERIFIED] `https://www.acme-host.example/p/0`", Path(rp_norm["prompt_file"]).read_text(encoding="utf-8"))

            # Huaxia terminology rules: catch FDA-approved & 小批次; allow 最小单位, 不是 FDA 认证, (MoCRA), FDA\nMoCRA
            pats = [r["pattern"] for r in hx.get("terminology_rules") or []]
            self.assertGreaterEqual(len(pats), 4)
            zh_small_rx = re.compile(pats[0])
            fda_rx = re.compile(pats[3])
            mocra_rx = re.compile(pats[2])
            self.assertIsNone(zh_small_rx.search("包装最小单位与缩小单品线规划"))
            self.assertIsNotNone(zh_small_rx.search("支持小批次和小单试产"))
            self.assertIsNotNone(fda_rx.search("Claiming FDA-approved or approved by the FDA"))
            self.assertIsNone(fda_rx.search("MoCRA 注册不是 FDA 认证，and is not FDA approved"))
            self.assertIsNone(mocra_rx.search("Cosmetics Regulation Act (MoCRA) and FDA\nMoCRA and FDA的MoCRA"))
            self.assertIsNotNone(mocra_rx.search("遵循美国 MoCRA 要求"))

            # Quota error regex: catch rate_limit_error / insufficient_quota; do not false-positive on bare "429"
            self.assertTrue(rpr.is_quota_or_rate_limit_error(1, "", "rate_limit_error: slow down"))
            self.assertTrue(rpr.is_quota_or_rate_limit_error(1, "", "insufficient_quota"))
            self.assertTrue(rpr.is_quota_or_rate_limit_error(1, "", "HTTP 429 Too Many Requests"))
            self.assertFalse(rpr.is_quota_or_rate_limit_error(1, "", "used 429 tokens in failed lint"))


if __name__ == "__main__":
    unittest.main()
