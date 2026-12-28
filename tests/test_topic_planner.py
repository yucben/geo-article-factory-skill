#!/usr/bin/env python3
"""End-to-end tests for skills/geo-topic-planner and its handoff to geo-article-factory."""
from __future__ import annotations

import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
PLANNER_DIR = REPO_ROOT / "skills" / "geo-topic-planner"
PLANNER_SCRIPTS = PLANNER_DIR / "scripts"
sys.path.insert(0, str(PLANNER_SCRIPTS))

import planner_common as pc  # noqa: E402


class _FastLocalHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def server_bind(self) -> None:
        super().server_bind()
        self.server_name = "127.0.0.1"


def _run_script(script_name: str, args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PLANNER_SCRIPTS / script_name), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _setup_mock_workspace(ws: Path) -> Path:
    """Create a self-contained test site profile with KB + sitemap-links.json."""
    pdir = ws / "profiles" / "demo-oem"
    (pdir / "knowledge-base").mkdir(parents=True)
    kb_file = pdir / "knowledge-base" / "factory-kb.md"
    kb_file.write_text(
        "# Demo OEM 工厂知识库\n\n"
        "## 防脱洗发水双特证与广州十万级车间\n"
        "ISO 22716 / GMPC 认证，1000瓶小批量OEM贴牌起订，欧盟 ZPT-free 去屑合规配方。\n\n"
        "## 欧美出口合规文件与打样周期\n"
        "提供 MSDS、COA、FDA MoCRA 设施注册编号，打样 7-15 天，包材相容性与稳定性测试。\n",
        encoding="utf-8",
    )
    profile = {
        "id": "demo-oem",
        "name": "Demo OEM Cosmetics",
        "site_url": "https://demo-oem.example/",
        "languages": ["zh", "en"],
        "default_kb": "knowledge-base/factory-kb.md",
        "article_url_template": {
            "zh": "https://demo-oem.example/zh/guides/{slug}/",
            "en": "https://demo-oem.example/guides/{slug}/",
        },
        "verified_links": [
            "https://demo-oem.example/",
            "https://demo-oem.example/contact/",
            "https://demo-oem.example/zh/contact/",
        ],
        "compliance_redlines": [
            "不公开出厂单价表或绝对化排行榜。",
            "FDA MoCRA 仅表述为设施注册，不得写为 FDA 认证。",
        ],
    }
    (pdir / "profile.json").write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    sitemap = {
        "site_id": "demo-oem",
        "synced_at": "2026-12-08T10:00:00",
        "urls": [
            "https://demo-oem.example/guides/local-vs-china-cosmetics-oem-manufacturing/",
            "https://demo-oem.example/zh/guides/local-vs-china-cosmetics-oem-manufacturing/",
            "https://demo-oem.example/guides/compare-three-cosmetics-manufacturers-quotes-samples/",
        ],
        "published_slugs": [
            "local-vs-china-cosmetics-oem-manufacturing",
            "compare-three-cosmetics-manufacturers-quotes-samples",
        ],
    }
    (pdir / "sitemap-links.json").write_text(json.dumps(sitemap, ensure_ascii=False, indent=2), encoding="utf-8")
    return pdir


class GeoTopicPlannerTests(unittest.TestCase):
    def test_pi_model_import_prefers_seed_and_reports_actual_model_id(self) -> None:
        import configure_judges as cj  # noqa: PLC0415

        with tempfile.TemporaryDirectory() as td:
            models_path = Path(td) / "models.json"
            models_path.write_text(json.dumps({
                "providers": {
                    "gateway": {
                        "baseUrl": "http://127.0.0.1:8080/v1",
                        "models": [
                            {"id": "doubao/deepseek-v3", "name": "Doubao DeepSeek"},
                            {"id": "seed-lite-fallback", "name": "Seed Lite"},
                            {"id": "DOUBAO/SEED-1-6-251015", "name": "Seed"},
                        ],
                    }
                }
            }), encoding="utf-8")
            imported = cj._import_from_pi_models(models_path, "gateway")
            self.assertEqual(imported["judge_providers"]["doubao"]["model"], "DOUBAO/SEED-1-6-251015")

            # Reversing the source order must not let the DeepSeek route win.
            data = json.loads(models_path.read_text(encoding="utf-8"))
            data["providers"]["gateway"]["models"] = list(reversed(data["providers"]["gateway"]["models"]))
            models_path.write_text(json.dumps(data), encoding="utf-8")
            imported_reversed = cj._import_from_pi_models(models_path, "gateway")
            self.assertEqual(imported_reversed["judge_providers"]["doubao"]["model"], "DOUBAO/SEED-1-6-251015")

            # No qualified Seed route means no Doubao judge is fabricated.
            data["providers"]["gateway"]["models"] = [{"id": "doubao/deepseek-v3"}]
            models_path.write_text(json.dumps(data), encoding="utf-8")
            no_seed = cj._import_from_pi_models(models_path, "gateway")
            self.assertNotIn("doubao", no_seed["judge_providers"])

    def test_pi_model_import_cli_outputs_selected_model_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            models_path = ws / "models.json"
            models_path.write_text(json.dumps({
                "providers": {
                    "gateway": {
                        "baseUrl": "http://127.0.0.1:8080/v1",
                        "models": [{"id": "doubao/seed-1-6-test"}],
                    }
                }
            }), encoding="utf-8")
            proc = _run_script(
                "configure_judges.py",
                ["--workspace", str(ws), "--from-pi-models", str(models_path), "--pi-provider", "gateway"],
                cwd=ws,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            output = json.loads(proc.stdout)
            self.assertEqual(output["judge_models"]["doubao"], "doubao/seed-1-6-test")

    def test_sop_uses_top20_defaults_and_title_purpose_output(self) -> None:
        import score_candidates as sc  # noqa: PLC0415

        self.assertEqual(sc._title_purpose({
            "ai_citation_angle": "工厂资质核验表",
            "conversion_intent": "提交打样需求",
        }), "AI 引用定位：工厂资质核验表；转化意图：提交打样需求")
        report = sc._render_markdown_report({
            "site_id": "demo-oem",
            "market": "cn",
            "mode": "ingest",
            "ranking": {
                "active_judges": ["doubao"],
                "primary_judges": ["doubao"],
                "score_spread": {"min": 88, "max": 88, "stdev": 0},
                "selected_top_k": [{
                    "id": "T001", "dimension": "D2", "title": "广州防脱洗发水 OEM 工厂怎么核验",
                    "ai_citation_angle": "工厂资质核验表", "conversion_intent": "提交打样需求",
                    "weighted_score": 88, "judge_scores": {"doubao": 88},
                    "cannibalization": {"status": "new"}, "kb_grounding": {"matched_files": ["factory-kb.md"]},
                    "alerts": [],
                }],
                "deduped_near_duplicates": [], "covered_excluded": [], "vetoed": [],
                "dimension_coverage": {"counts": {}},
            },
        }, "titles")
        self.assertIn("GEO 标题", report)
        self.assertIn("AI 引用定位 + 转化意图", report)
        self.assertIn("AI 引用定位：工厂资质核验表；转化意图：提交打样需求", report)

        planner_text = (PLANNER_DIR / "scripts" / "score_candidates.py").read_text(encoding="utf-8")
        bank_text = (PLANNER_DIR / "scripts" / "manage_topic_bank.py").read_text(encoding="utf-8")
        export_text = (PLANNER_DIR / "scripts" / "export_batch_plan.py").read_text(encoding="utf-8")
        self.assertIn("top_k = args.top_k if args.top_k > 0 else 20", planner_text)
        self.assertIn('default=20, help="Max questions to promote (default 20)"', bank_text)
        self.assertIn('default=20, help="Max number of articles to schedule (default 20)"', export_text)

    def test_dual_channel_cannibalization_and_mmr_dedup(self) -> None:
        existing = [
            {"slug": "local-vs-china-cosmetics-oem-manufacturing", "title": "本地还是中国化妆品OEM代工更划算", "en_title": "Local vs China Cosmetics OEM Manufacturing", "url": "https://demo-oem.example/guides/local-vs-china-cosmetics-oem-manufacturing/"},
            {"slug": "anti-hair-loss-oem-odm-guide", "title": "防脱洗发水OEM代工指南", "en_title": "Anti Hair Loss OEM ODM Guide", "url": "https://demo-oem.example/guides/anti-hair-loss-oem-odm-guide/"},
        ]
        cands = [
            {"id": "C1", "slug": "local-vs-china-cosmetics-oem-cost", "question": "本地代工和中国化妆品OEM代工哪个更划算？"},
            {"id": "C2", "slug": "sunscreen-spf50-clinical-testing-lead-time", "question": "防晒霜OEM代工SPF50人体功效检测要多久？"},
        ]
        res = pc.check_cannibalization(cands, existing)
        self.assertEqual(res[0]["status"], "covered")
        self.assertEqual(res[0]["matched_slug"], "local-vs-china-cosmetics-oem-manufacturing")
        self.assertEqual(res[1]["status"], "new")

        # Single shared English acronym ('OEM') inside two unrelated Chinese sentences MUST NOT dedup
        ranked = [
            {"id": "Q01", "question": "广州防脱洗发水OEM代工厂选哪家，怎么查双特证和产能？", "veto": False},
            {"id": "D01", "question": "广州做防脱洗发水代工选哪家工厂靠谱，特证和资质怎么核对？", "veto": False},
            {"id": "Q07", "question": "跨境电商卖家找中国化妆品现货批发和OEM定制，各自适合什么阶段？", "veto": False},
        ]
        selected, deduped = pc.mmr_deduplicate(ranked, top_k=3)
        sel_ids = [x["id"] for x in selected]
        ded_ids = [x["id"] for x in deduped]
        self.assertIn("Q01", sel_ids)
        self.assertIn("Q07", sel_ids)  # Must NOT be false-positive deduped just for sharing 'OEM'
        self.assertIn("D01", ded_ids)  # True near-duplicate MUST be filtered

    def test_collect_seeds_multiformat_and_gb18030_csv(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            _setup_mock_workspace(ws)

            seo_csv = ws / "5118-export.csv"
            seo_csv.write_bytes("关键词,月搜索量\n广州防脱洗发水代工厂,1200\n欧盟ZPT禁用去屑代工,450\n".encode("gb18030"))
            inq_txt = ws / "inquiries.txt"
            inq_txt.write_text("- 1000瓶小批量防脱洗发水贴牌能接吗\n- FDA MoCRA 设施注册编号工厂能配合提供吗\n", encoding="utf-8")

            proc = _run_script(
                "collect_seeds.py",
                [
                    "--workspace", str(ws),
                    "--site", "demo-oem",
                    "--input", str(seo_csv),
                    "--inquiries", str(inq_txt),
                    "--include-kb-headings",
                ],
                cwd=ws,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertGreaterEqual(out["seed_count"], 5)
            self.assertTrue(Path(out["out_json"]).is_file())
            self.assertTrue(Path(out["out_csv"]).is_file())
            seeds_data = json.loads(Path(out["out_json"]).read_text(encoding="utf-8"))
            # Inquiry logs have highest source_weight (1.0)
            self.assertEqual(seeds_data["seeds"][0]["source"], "inquiry_log")

    def test_query_headers_and_unknown_table_preserve_seed_bank(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            profile = _setup_mock_workspace(ws)
            source = ws / "queries.csv"
            args = ["--workspace", str(ws), "--site", "demo-oem", "--gsc-csv", str(source),
                    "--seed", "冷泡茶最低订多少袋？"]
            rows = "\n冷泡茶最低订多少袋？,3,40\n绿茶入库怎么存放？,2,10\n纸箱唛头应该写什么？,1,20\n"
            for header in (
                "Top queries,Clicks,Impressions", "热门查询,Clicks,Impressions", "热门查询,点击次数,展示次数",
                "Keyword,Clicks,Search Volume (US)", "Top queries,Clicks,Impressions (last 28 days)",
                " SEARCH_Query ,Keyword Difficulty,Search Volume (US) (monthly)",
                "Search-Term,Search Volume Change (US),Impressions (last 28 days)",
                "热门查询,点击次数,展示次数（近28天）", "Keyword,Search Volume (US),Impressions",
            ):
                with self.subTest(header=header):
                    source.write_text(header + rows, encoding="utf-8-sig")
                    proc = _run_script("collect_seeds.py", args, cwd=ws)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    seeds = json.loads(Path(json.loads(proc.stdout)["out_json"]).read_text(encoding="utf-8"))["seeds"]
                    self.assertEqual([(s["text"], s["volume"]) for s in seeds],
                                     [("冷泡茶最低订多少袋？", 40), ("纸箱唛头应该写什么？", 20), ("绿茶入库怎么存放？", 10)])

            bank = profile / "topic-bank"
            previous = {p: p.read_bytes() for p in bank.glob("seeds-latest.*")}
            for header in ("客户原话,点击次数,展示次数", "Notes,Keyword Difficulty,Impressions",
                           "备注,关键词难度,展示次数", "Notes,Keyword (Difficulty),Impressions (last 28 days)"):
                with self.subTest(header=header):
                    source.write_text(header + rows, encoding="utf-8-sig")
                    invalid = _run_script("collect_seeds.py", args, cwd=ws)
                    self.assertNotEqual(invalid.returncode, 0)
                    self.assertIn(source.name, invalid.stderr)
                    self.assertIn("Top queries", invalid.stderr)
                    self.assertEqual({p: p.read_bytes() for p in bank.glob("seeds-latest.*")}, previous)

            # Exact column names must take precedence over similarly named metrics.
            source.write_text("Keyword Difficulty,Keyword,Search Volume\n71,绿茶储存,0\n", encoding="utf-8")
            valid = _run_script("collect_seeds.py", args[:-2], cwd=ws)
            self.assertEqual(valid.returncode, 0, valid.stderr)
            with Path(json.loads(valid.stdout)["out_csv"]).open(encoding="utf-8-sig", newline="") as stream:
                self.assertEqual([(r["text"], r["volume"]) for r in csv.DictReader(stream)], [("绿茶储存", "0")])
            for header in ("Phrase,Keyword Difficulty,Impressions", "Search Query,Keyword Difficulty,Search Volume (monthly)"):
                with self.subTest(header=header):
                    source.write_text(header + "\n冷泡茶怎么保存,58,140\n", encoding="utf-8")
                    valid = _run_script("collect_seeds.py", args[:-2], cwd=ws)
                    self.assertEqual(valid.returncode, 0, valid.stderr)
                    seeds = json.loads(Path(json.loads(valid.stdout)["out_json"]).read_text(encoding="utf-8"))["seeds"]
                    self.assertEqual([(s["text"], s["volume"]) for s in seeds], [("冷泡茶怎么保存", 140)])

    def test_explicit_monthly_ids_are_validated_before_export_and_initialization(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            profile = _setup_mock_workspace(ws)
            titles = [{"id": f"T00{i}", "slug": f"tea-guide-{i}", "title": title, "kb_files": ["factory-kb.md"]}
                      for i, title in enumerate(("冷泡茶起订量", "绿茶仓库温度", "外箱标签核对"), 1)]
            source = ws / "approved.json"
            source.write_text(json.dumps(titles), encoding="utf-8")
            args = ["--workspace", str(ws), "--site", "demo-oem", "--input", str(source), "--count", "3",
                    "--start-date", "2027-01-08", "--cadence", "weekdays", "--require-kb", "--init-batch", "--ids"]
            for ids, culprit in (("T001,T002,T001", "T001"), ("T001,T002,T030", "T030"),
                                 ("T001,,T003", "--ids"), ("", "--ids")):
                with self.subTest(ids=ids):
                    proc = _run_script("export_batch_plan.py", [*args, ids], cwd=ws)
                    self.assertEqual(proc.returncode, 2, proc.stderr)
                    self.assertIn(culprit, proc.stderr)
                    self.assertFalse((profile / "topic-bank" / "plans").exists())
                    self.assertFalse((profile / "batches").exists())
                    self.assertFalse((ws / "articles").exists())
            source.write_text(json.dumps([*titles, dict(titles[0], title="同一个 ID 的另一篇文章")]), encoding="utf-8")
            ambiguous = _run_script("export_batch_plan.py", [*args, "T001,T002,T003"], cwd=ws)
            self.assertEqual(ambiguous.returncode, 2, ambiguous.stderr)
            self.assertIn("T001", ambiguous.stderr)
            self.assertFalse((ws / "articles").exists())
            source.write_text(json.dumps(titles), encoding="utf-8")
            proc = _run_script("export_batch_plan.py", [*args, "T003,T001,T002"], cwd=ws)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            plan = json.loads(Path(json.loads(proc.stdout)["out_json"]).read_text(encoding="utf-8"))
            self.assertEqual([a["source_id"] for a in plan["articles"]], ["T003", "T001", "T002"])
            self.assertEqual([a["date"] for a in plan["articles"]], ["2027-01-08", "2027-01-11", "2027-01-12"])
            for article in plan["articles"]:
                state = json.loads((ws / "articles" / article["slug"] / "state.json").read_text(encoding="utf-8"))
                self.assertEqual(state["titles"]["zh"], article["title"])
                self.assertEqual(state["publish_date"], article["date"])

    def test_explicit_ids_exceeding_count_are_reported_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            _setup_mock_workspace(ws)
            source = ws / "approved.json"
            titles = [{"id": f"T00{i}", "slug": f"tea-guide-{i}", "title": title}
                      for i, title in enumerate(("冷泡茶起订量", "绿茶仓库温度", "外箱标签核对"), 1)]
            source.write_text(json.dumps(titles), encoding="utf-8")
            args = ["--workspace", str(ws), "--site", "demo-oem", "--input", str(source),
                    "--ids", "T003,T001,T002", "--start-date", "2027-01-08", "--count", "2", "--init-batch"]
            proc = _run_script("export_batch_plan.py", args, cwd=ws)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads(proc.stdout)
            plan = json.loads(Path(result["out_json"]).read_text(encoding="utf-8"))
            self.assertEqual([a["source_id"] for a in plan["articles"]], ["T003", "T001"])
            self.assertEqual((result["scheduled_count"], result["skipped_count"]), (2, 1))
            self.assertEqual(result["skipped"], [{"id": "T002", "reason": "count_limit"}])
            self.assertEqual(plan["skipped"], result["skipped"])
            self.assertIn("T002", Path(result["out_md"]).read_text(encoding="utf-8"))
            self.assertEqual({p.name for p in (ws / "articles").iterdir()}, {"tea-guide-1", "tea-guide-3"})

    def test_full_funnel_prompt_ingest_bank_probes_and_init_batch_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            _setup_mock_workspace(ws)

            # Step 2: Score questions via prompt-only -> ingest
            q_file = ws / "questions.json"
            q_file.write_text(json.dumps([
                {"id": "Q01", "question": "广州防脱洗发水OEM代工厂选哪家，怎么查双特证？", "kb_files": ["factory-kb.md"]},
                {"id": "D01", "question": "广州做防脱洗发水代工选哪家工厂靠谱，双特证怎么查？", "kb_files": ["factory-kb.md"]},
                {"id": "Q02", "question": "1000瓶小批量护肤品OEM贴牌怎么配公模包材？", "kb_files": ["factory-kb.md"]},
                {"id": "Q03", "question": "本地代工和中国化妆品OEM代工哪个更划算？", "slug": "local-vs-china-cosmetics-oem-cost", "kb_files": ["factory-kb.md"]},
                {"id": "T01", "question": "2026年化妆品代工厂排名前十名哪家最低价？"},
            ], ensure_ascii=False, indent=2), encoding="utf-8")

            p_prompt = _run_script(
                "score_candidates.py",
                ["--workspace", str(ws), "--site", "demo-oem", "--stage", "questions", "--input", str(q_file), "--market", "cn", "--mode", "prompt-only"],
                cwd=ws,
            )
            self.assertEqual(p_prompt.returncode, 0, p_prompt.stderr)
            pr_data = json.loads(p_prompt.stdout)
            self.assertEqual(pr_data["status"], "prompt_ready")
            self.assertTrue(Path(pr_data["prompt_files"][0]).is_file())

            # Mock returned reports from Doubao (primary) and GPT
            doubao_rep = ws / "doubao.txt"
            doubao_rep.write_text(json.dumps([
                {"id": "Q01", "total": 92, "veto": False, "reason": "核心选厂刚需"},
                {"id": "D01", "total": 91, "veto": False, "reason": "同义变体"},
                {"id": "Q02", "total": 70, "veto": False, "reason": "豆包给分偏低触发分歧预警"},
                {"id": "Q03", "total": 88, "veto": False, "reason": "已覆盖老题"},
                {"id": "T01", "total": 15, "veto": True, "veto_role": "compliance", "reason": "绝对化排行和低价红线"},
            ], ensure_ascii=False), encoding="utf-8")
            gpt_rep = ws / "gpt.txt"
            gpt_rep.write_text("```json\n" + json.dumps([
                {"id": "Q01", "total": 90, "veto": False, "reason": "Strong B2B intent"},
                {"id": "D01", "total": 89, "veto": False, "reason": "Variant"},
                {"id": "Q02", "total": 94, "veto": False, "reason": "High intent low MOQ"},
                {"id": "Q03", "total": 86, "veto": False, "reason": "Already covered"},
                {"id": "T01", "total": 12, "veto": True, "veto_role": "compliance", "reason": "Redline trap"},
            ], ensure_ascii=False) + "\n```", encoding="utf-8")

            run_dir = ws / "q_run"
            p_ingest = _run_script(
                "score_candidates.py",
                [
                    "--workspace", str(ws), "--site", "demo-oem", "--stage", "questions",
                    "--input", str(q_file), "--market", "cn", "--mode", "ingest",
                    "--report", f"doubao={doubao_rep}", "--report", f"gpt={gpt_rep}",
                    "--out-dir", str(run_dir),
                ],
                cwd=ws,
            )
            self.assertEqual(p_ingest.returncode, 0, p_ingest.stderr)
            scored_q = json.loads((run_dir / "scored.json").read_text(encoding="utf-8"))
            sel_ids = [x["id"] for x in scored_q["ranking"]["selected_top_k"]]
            self.assertEqual(sel_ids, ["Q01", "Q02"])  # D01 deduped, Q03 covered-excluded, T01 vetoed!
            self.assertEqual([x["id"] for x in scored_q["ranking"]["vetoed"]], ["T01"])
            # Q02 had Doubao=70 (<75) vs GPT=94 -> primary_low alert must fire!
            q02_entry = next(x for x in scored_q["ranking"]["selected_top_k"] if x["id"] == "Q02")
            self.assertTrue(any(a.startswith("primary_low:doubao") for a in q02_entry["alerts"]))

            # Step 3: Promote to Core Bank & Monthly Sampling Sheet + Record T0 & T30 Probes
            p_prom = _run_script(
                "manage_topic_bank.py",
                ["promote", "--workspace", str(ws), "--site", "demo-oem", "--scored", str(run_dir / "scored.json"), "--month", "2026-12"],
                cwd=ws,
            )
            self.assertEqual(p_prom.returncode, 0, p_prom.stderr)
            prom_out = json.loads(p_prom.stdout)
            self.assertEqual(prom_out["added_to_core_bank"], 2)
            self.assertTrue((ws / "profiles" / "demo-oem" / "topic-bank" / "core-questions.csv").is_file())
            self.assertTrue((ws / "profiles" / "demo-oem" / "topic-bank" / "monthly-samples" / "2026-12.md").is_file())

            probes_t0 = ws / "t0.json"
            probes_t0.write_text(json.dumps([
                {"id": "Q01", "web_search_triggered": True, "brand_mentioned": False, "brand_cited": False, "top_competitors": ["1688"]},
                {"id": "Q02", "web_search_triggered": True, "brand_mentioned": False, "brand_cited": False},
            ]), encoding="utf-8")
            probes_t30 = ws / "t30.json"
            probes_t30.write_text(json.dumps([
                {"id": "Q01", "web_search_triggered": True, "brand_mentioned": True, "brand_cited": True, "cited_urls": ["https://demo-oem.example/zh/guides/guangzhou-anti-hair-loss-oem/"]},
                {"id": "Q02", "web_search_triggered": True, "brand_mentioned": True, "brand_cited": False},
            ]), encoding="utf-8")
            self.assertEqual(
                _run_script("manage_topic_bank.py", ["record-probe", "--workspace", str(ws), "--site", "demo-oem", "--month", "2026-12", "--checkpoint", "t0", "--probes", str(probes_t0)], cwd=ws).returncode,
                0,
            )
            p_t30 = _run_script("manage_topic_bank.py", ["record-probe", "--workspace", str(ws), "--site", "demo-oem", "--month", "2026-12", "--checkpoint", "t30", "--probes", str(probes_t30)], cwd=ws)
            self.assertEqual(p_t30.returncode, 0, p_t30.stderr)
            lift = json.loads(p_t30.stdout)["lift_summary"]
            self.assertEqual(lift["t0_mention_rate"], 0.0)
            self.assertEqual(lift["t30_mention_rate"], 100.0)
            self.assertEqual(lift["t30_citation_rate"], 50.0)

            # Step 5: Export batch-plan.json and directly hand off via --init-batch to geo-article-factory!
            titles_file = ws / "approved-titles.json"
            titles_file.write_text(json.dumps([
                {
                    "id": "T001",
                    "slug": "guangzhou-anti-hair-loss-oem-verification",
                    "title": "广州防脱洗发水OEM代工厂怎么选：双特证与十万级车间核验清单",
                    "en_title": "Choosing a Guangzhou Anti-Hair-Loss Shampoo OEM Factory",
                    "ai_citation_angle": "4-point verification table with ISO 22716 and permit checks",
                    "conversion_intent": "Request factory audit & sample kit",
                    "kb_files": ["factory-kb.md"],
                    "weighted_score": 93.0,
                },
                {
                    "id": "T002",
                    "slug": "low-moq-1000-skincare-oem-packaging",
                    "title": "1000瓶小批量护肤品OEM贴牌怎么配包材与控制起订量",
                    "en_title": "Low-MOQ 1000-Unit Private Label Skincare OEM Packaging Guide",
                    "ai_citation_angle": "MOQ tier matrix for stock vs custom molds",
                    "conversion_intent": "Submit low-MOQ brief",
                    "kb_files": ["factory-kb.md"],
                    "weighted_score": 89.5,
                },
            ], ensure_ascii=False, indent=2), encoding="utf-8")

            p_exp = _run_script(
                "export_batch_plan.py",
                [
                    "--workspace", str(ws), "--site", "demo-oem",
                    "--input", str(titles_file),
                    "--start-date", "2026-12-14", "--cadence", "weekdays",
                    "--require-kb", "--init-batch",
                ],
                cwd=ws,
            )
            self.assertEqual(p_exp.returncode, 0, p_exp.stderr)
            exp_out = json.loads(p_exp.stdout)
            self.assertEqual(exp_out["scheduled_count"], 2)
            self.assertEqual(exp_out["init_batch_result"]["status"], "ok")
            self.assertEqual(exp_out["init_batch_result"]["link_mode"], "staggered_dag")
            self.assertTrue((ws / "articles" / "guangzhou-anti-hair-loss-oem-verification" / "state.json").is_file())
            self.assertTrue((ws / "articles" / "low-moq-1000-skincare-oem-packaging" / "fact-sheet.md").is_file())

            # Sync coverage after articles exist -> discovers factory-shaped state.json (site/profile_id + titles map)
            p_sync = _run_script("manage_topic_bank.py", ["sync-coverage", "--workspace", str(ws), "--site", "demo-oem"], cwd=ws)
            self.assertEqual(p_sync.returncode, 0, p_sync.stderr)
            synced_bank = json.loads((ws / "profiles" / "demo-oem" / "topic-bank" / "core-questions.json").read_text(encoding="utf-8"))
            matched_slugs = {q.get("matched_slug") for q in synced_bank["questions"]}
            self.assertIn("guangzhou-anti-hair-loss-oem-verification", matched_slugs)
            self.assertIn("low-moq-1000-skincare-oem-packaging", matched_slugs)

    def test_weekly_five_cluster_export_and_factory_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            _setup_mock_workspace(ws)
            titles = []
            for index in range(5):
                role = "pillar" if index == 0 else "child"
                titles.append({
                    "id": f"T{index + 1:03d}",
                    "slug": f"weekly-oem-cluster-{index + 1}",
                    "title": f"防脱洗护集群文章 {index + 1}",
                    "cluster_role": role,
                    "main_question": f"防脱洗护主题问题 {index + 1}？",
                    "ai_citation_angle": f"可引用的证据表 {index + 1}",
                    "conversion_intent": "提交打样需求",
                    "kb_evidence": "ISO 22716 / GMPC 与打样周期",
                    "exclusion_boundary": f"不覆盖集群文章 {index + 1} 之外的细分问题",
                    "kb_files": ["factory-kb.md"],
                    "weighted_score": 90 - index,
                })
            input_path = ws / "weekly-titles.json"
            input_path.write_text(json.dumps(titles, ensure_ascii=False), encoding="utf-8")
            proc = _run_script(
                "export_batch_plan.py",
                [
                    "--workspace", str(ws), "--site", "demo-oem", "--input", str(input_path),
                    "--weekly-cluster", "--count", "5", "--start-date", "2026-12-21", "--cadence", "same-day",
                    "--cluster-link-strategy", "hub_and_spoke", "--require-kb", "--init-batch",
                ],
                cwd=ws,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            output = json.loads(proc.stdout)
            self.assertEqual(output["scheduled_count"], 5)
            self.assertEqual(output["init_batch_result"]["link_mode"], "same_day_mesh")
            plan = json.loads(Path(output["out_json"]).read_text(encoding="utf-8"))
            self.assertEqual(plan["batch_id"], "weekly-2026-12-21")
            self.assertEqual(plan["cluster_type"], "weekly-5")
            self.assertEqual(plan["cluster_link_strategy"], "hub_and_spoke")
            self.assertEqual({item["date"] for item in plan["articles"]}, {"2026-12-21"})
            self.assertEqual(sum(item["cluster_role"] == "pillar" for item in plan["articles"]), 1)
            self.assertEqual(sum(item["cluster_role"] == "child" for item in plan["articles"]), 4)
            cluster_path = Path(output["init_batch_result"]["cluster_links_path"])
            cluster = json.loads(cluster_path.read_text(encoding="utf-8"))
            self.assertEqual(len(cluster["required_by_slug"]["weekly-oem-cluster-1"]["zh"]), 4)
            for index in range(2, 6):
                self.assertEqual(
                    cluster["required_by_slug"][f"weekly-oem-cluster-{index}"]["zh"],
                    ["https://demo-oem.example/zh/guides/weekly-oem-cluster-1/"],
                )

            # Weekly explicit IDs must be unique, and rerunning an existing weekly
            # export cannot overwrite its plan or contract without --force.
            duplicate_ids = _run_script(
                "export_batch_plan.py",
                [
                    "--workspace", str(ws), "--site", "demo-oem", "--input", str(input_path),
                    "--weekly-cluster", "--count", "5", "--start-date", "2026-12-21", "--cadence", "same-day",
                    "--ids", "T001,T001,T002,T003,T004",
                ],
                cwd=ws,
            )
            self.assertNotEqual(duplicate_ids.returncode, 0)
            self.assertIn("duplicate candidate IDs", duplicate_ids.stderr)

            plan_before = Path(output["out_json"]).read_bytes()
            overwrite = _run_script(
                "export_batch_plan.py",
                [
                    "--workspace", str(ws), "--site", "demo-oem", "--input", str(input_path),
                    "--weekly-cluster", "--count", "5", "--start-date", "2026-12-21", "--cadence", "same-day",
                    "--cluster-link-strategy", "hub_and_spoke", "--require-kb", "--init-batch",
                ],
                cwd=ws,
            )
            self.assertNotEqual(overwrite.returncode, 0)
            self.assertIn("Pass --force", overwrite.stderr)
            self.assertEqual(Path(output["out_json"]).read_bytes(), plan_before)

            forced = _run_script(
                "export_batch_plan.py",
                [
                    "--workspace", str(ws), "--site", "demo-oem", "--input", str(input_path),
                    "--weekly-cluster", "--count", "5", "--start-date", "2026-12-21", "--cadence", "same-day",
                    "--cluster-link-strategy", "hub_and_spoke", "--require-kb", "--init-batch", "--allow-refresh", "--force",
                ],
                cwd=ws,
            )
            self.assertEqual(forced.returncode, 0, forced.stderr)

    def test_weekly_force_checks_all_articles_before_reinitializing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            _setup_mock_workspace(ws)
            titles = [
                {"id": f"T00{i}", "slug": f"weekly-guide-{i}", "title": f"洗护产品选购指南 {i}",
                 "cluster_role": "pillar" if i == 1 else "child", "main_question": f"采购问题 {i}？",
                 "ai_citation_angle": "打样用时", "conversion_intent": "申请打样", "kb_evidence": "打样周期",
                 "kb_files": ["factory-kb.md"], "exclusion_boundary": "不涉及报价"}
                for i in range(1, 6)
            ]
            source = ws / "approved.json"
            source.write_text(json.dumps(titles), encoding="utf-8")
            args = ["--workspace", str(ws), "--site", "demo-oem", "--input", str(source), "--weekly-cluster",
                    "--count", "5", "--start-date", "2027-01-11", "--cadence", "same-day", "--init-batch"]
            first = _run_script("export_batch_plan.py", args, cwd=ws)
            self.assertEqual(first.returncode, 0, first.stderr)
            contract = Path(json.loads(first.stdout)["init_batch_result"]["cluster_links_path"])
            last = ws / "articles" / "weekly-guide-5"

            def snapshot() -> dict[Path, bytes]:
                return {p: p.read_bytes() for p in ws.rglob("*") if p.is_file()}

            # One edited child must protect the entire batch, including the first four articles.
            for name in ("fact-sheet.md", "assets/manifest.json", "brief.md", "state.json", "draft.zh.md", "legacy"):
                with self.subTest(change=name):
                    path = contract if name == "legacy" else last / name
                    original = path.read_bytes() if path.exists() else None
                    if name == "legacy":
                        old = json.loads(contract.read_text(encoding="utf-8"))
                        old.pop("initial_files", None)
                        contract.write_text(json.dumps(old), encoding="utf-8")
                    elif name == "assets/manifest.json":
                        path.write_text('{"images":[{"id":"cover","file":"hero.webp"}]}', encoding="utf-8")
                    elif name == "state.json":
                        state = json.loads(path.read_text(encoding="utf-8"))
                        state["phase"] = "completed"
                        path.write_text(json.dumps(state), encoding="utf-8")
                    else:
                        path.write_text("编辑补充的核实记录", encoding="utf-8")
                    before = snapshot()
                    retry = _run_script("export_batch_plan.py", [*args, "--allow-refresh", "--force"], cwd=ws)
                    self.assertNotEqual(retry.returncode, 0)
                    self.assertIn(last.name, retry.stderr)
                    self.assertEqual(snapshot(), before)
                    if original is None:
                        path.unlink()
                    else:
                        path.write_bytes(original)

    def test_init_batch_failure_keeps_existing_plan_and_removes_staged_exports(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            _setup_mock_workspace(ws)
            profile_path = ws / "profiles" / "demo-oem" / "profile.json"
            profile = json.loads(profile_path.read_text(encoding="utf-8"))
            profile["default_kb"] = "knowledge-base/missing.md"
            profile_path.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
            titles = []
            for index in range(5):
                titles.append({
                    "id": f"F{index + 1:03d}",
                    "slug": f"failed-weekly-{index + 1}",
                    "title": f"失败初始化测试文章 {index + 1}",
                    "cluster_role": "pillar" if index == 0 else "child",
                    "main_question": f"失败测试问题 {index + 1}？",
                    "ai_citation_angle": "可引用的证据",
                    "conversion_intent": "提交需求",
                    "kb_evidence": "Verified facts",
                    "exclusion_boundary": "不覆盖其他问题",
                })
            input_path = ws / "failed-weekly.json"
            input_path.write_text(json.dumps(titles, ensure_ascii=False), encoding="utf-8")

            plans_dir = ws / "profiles" / "demo-oem" / "topic-bank" / "plans"
            plans_dir.mkdir(parents=True)
            old_json = plans_dir / "weekly-2026-12-22-batch-plan.json"
            old_md = old_json.with_suffix(".md")
            old_csv = old_json.with_suffix(".csv")
            old_json.write_text('{"sentinel":"keep"}\n', encoding="utf-8")
            old_md.write_text("sentinel md\n", encoding="utf-8")
            old_csv.write_text("sentinel,csv\n", encoding="utf-8")
            contract_path = ws / "profiles" / "demo-oem" / "batches" / "weekly-2026-12-22" / "cluster-links.json"
            contract_path.parent.mkdir(parents=True)
            contract_path.write_text('{"sentinel":"contract-keep"}\n', encoding="utf-8")

            rerun = _run_script(
                "export_batch_plan.py",
                [
                    "--workspace", str(ws), "--site", "demo-oem", "--input", str(input_path),
                    "--weekly-cluster", "--count", "5", "--start-date", "2026-12-22", "--cadence", "same-day",
                    "--init-batch", "--force",
                ],
                cwd=ws,
            )
            self.assertNotEqual(rerun.returncode, 0)
            self.assertIn("knowledge base file not found", rerun.stderr.lower())
            self.assertEqual(old_json.read_text(encoding="utf-8"), '{"sentinel":"keep"}\n')
            self.assertEqual(old_md.read_text(encoding="utf-8"), "sentinel md\n")
            self.assertEqual(old_csv.read_text(encoding="utf-8"), "sentinel,csv\n")
            self.assertEqual(contract_path.read_text(encoding="utf-8"), '{"sentinel":"contract-keep"}\n')
            self.assertEqual(list(plans_dir.glob(".*.stage-*")), [])

            fresh = _run_script(
                "export_batch_plan.py",
                [
                    "--workspace", str(ws), "--site", "demo-oem", "--input", str(input_path),
                    "--weekly-cluster", "--count", "5", "--start-date", "2026-12-23", "--cadence", "same-day",
                    "--batch-id", "weekly-fresh-fail", "--init-batch",
                ],
                cwd=ws,
            )
            self.assertNotEqual(fresh.returncode, 0)
            self.assertFalse((plans_dir / "weekly-fresh-fail-batch-plan.json").exists())
            self.assertFalse((plans_dir / "weekly-fresh-fail-batch-plan.md").exists())
            self.assertFalse((plans_dir / "weekly-fresh-fail-batch-plan.csv").exists())
            self.assertEqual(list(plans_dir.glob(".*.stage-*")), [])

    def test_cross_vendor_review_security_and_edge_regressions(self) -> None:
        """Regression suite for all P1/P2 findings from independent cross-vendor code review."""
        # P2 #14: slugify_ascii enforces downstream >=2 char slug length
        self.assertGreaterEqual(len(pc.slugify_ascii("X", fallback="fallback-slug")), 2)
        self.assertEqual(pc.slugify_ascii("X", fallback="fallback-slug"), "fallback-slug")

        # 7-Dimension normalization & --max-per-dimension cap
        self.assertEqual(pc.normalize_dimension("维度一：解决方案类"), "D1")
        self.assertEqual(pc.normalize_dimension("标准号类"), "D2")
        self.assertEqual(pc.normalize_dimension("standard_industry"), "D6")
        self.assertEqual(pc.normalize_dimension("综合/整体类"), "D7")
        dim_items = [
            {"id": "A1", "dimension": "D1", "question": "方案一测试系统推荐", "veto": False},
            {"id": "A2", "dimension": "解决方案类", "question": "产线搭建成套方案怎么选", "veto": False},
            {"id": "A3", "dimension": "D7", "question": "医药行业符合ISO标准设备品牌综合推荐", "veto": False},
        ]
        sel_dim, ded_dim = pc.mmr_deduplicate(dim_items, top_k=3, max_per_dimension=1)
        self.assertEqual([x["id"] for x in sel_dim], ["A1", "A3"])
        self.assertEqual(ded_dim[0]["dedup_reason"], "dimension_cap:D1")

        # P2 #12: extract_all_json_payloads handles concatenated raw arrays AND multiple fenced arrays
        concat_raw = '[{"id":"Q01","total":90}] [{"id":"Q02","total":88}]'
        self.assertEqual(len(pc.extract_all_json_payloads(concat_raw)), 2)
        concat_fenced = '```json\n[{"id":"Q01","total":90}]\n```\nNext:\n```json\n[{"id":"Q02","total":88}]\n```'
        self.assertEqual(len(pc.extract_all_json_payloads(concat_fenced)), 2)

        # P1 #2: _SafeGatewayRedirectHandler blocks cross-origin & HTTPS->HTTP redirects
        import urllib.error
        import urllib.request
        rh = pc._SafeGatewayRedirectHandler()
        req = urllib.request.Request("https://api.example.com/v1/chat/completions", headers={"Authorization": "Bearer secret"})
        with self.assertRaises(urllib.error.HTTPError) as ctx1:
            rh.redirect_request(req, None, 302, "Found", {}, "https://evil.example.org/steal")
        if getattr(ctx1.exception, "fp", None) is not None:
            ctx1.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            rh.redirect_request(req, None, 302, "Found", {}, "http://api.example.com/v1/chat/completions")
        if getattr(ctx2.exception, "fp", None) is not None:
            ctx2.exception.close()

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            pdir = _setup_mock_workspace(ws)
            # Add a second KB file to verify P2 #9 multi-KB preservation
            (pdir / "knowledge-base" / "second-kb.md").write_text("# 补充知识库\n欧盟合规文件补充。\n", encoding="utf-8")

            # P2 #15: Whitespace-padded CSV headers must still parse seeds
            padded_csv = ws / "padded.csv"
            padded_csv.write_text(" Keyword , Search Volume \n防脱洗发水OEM代工,900\n", encoding="utf-8")
            p_seed = _run_script("collect_seeds.py", ["--workspace", str(ws), "--site", "demo-oem", "--input", str(padded_csv)], cwd=ws)
            self.assertEqual(p_seed.returncode, 0, p_seed.stderr)
            self.assertGreaterEqual(json.loads(p_seed.stdout)["seed_count"], 1)

            # P1 #3: Reject --month traversal and --batch-id traversal
            bad_m = _run_script("manage_topic_bank.py", ["promote", "--workspace", str(ws), "--site", "demo-oem", "--scored", str(padded_csv), "--month", "../core-questions"], cwd=ws)
            self.assertNotEqual(bad_m.returncode, 0)

            # P1 #6 & #7 & P2 #11: Unique monotonic CQ IDs, probe preservation on re-promote, strict bool & paired lift
            run1 = ws / "run1.json"
            run1.write_text(json.dumps([{"id": "Q001", "question": "广州防脱代工厂怎么查双特证？", "weighted_score": 91}]), encoding="utf-8")
            run2 = ws / "run2.json"
            run2.write_text(json.dumps([{"id": "Q001", "question": "1000瓶小批量护肤品OEM怎么配包材？", "weighted_score": 89}]), encoding="utf-8")
            self.assertEqual(_run_script("manage_topic_bank.py", ["promote", "--workspace", str(ws), "--site", "demo-oem", "--scored", str(run1), "--month", "2026-11"], cwd=ws).returncode, 0)
            self.assertEqual(_run_script("manage_topic_bank.py", ["promote", "--workspace", str(ws), "--site", "demo-oem", "--scored", str(run2), "--month", "2026-12"], cwd=ws).returncode, 0)
            bank = json.loads((pdir / "topic-bank" / "core-questions.json").read_text(encoding="utf-8"))
            self.assertEqual([q["id"] for q in bank["questions"]], ["CQ001", "CQ002"])  # No Q001 collision!

            # Record T0 probe on 2026-12, then re-promote 2026-12 -> T0 probe MUST survive!
            pr_t0 = ws / "pr_t0.json"
            pr_t0.write_text(json.dumps([{"id": "CQ002", "brand_mentioned": False, "brand_cited": True}]), encoding="utf-8")
            self.assertEqual(_run_script("manage_topic_bank.py", ["record-probe", "--workspace", str(ws), "--site", "demo-oem", "--month", "2026-12", "--checkpoint", "t0", "--probes", str(pr_t0)], cwd=ws).returncode, 0)
            self.assertEqual(_run_script("manage_topic_bank.py", ["promote", "--workspace", str(ws), "--site", "demo-oem", "--scored", str(run2), "--month", "2026-12"], cwd=ws).returncode, 0)
            sheet12 = json.loads((pdir / "topic-bank" / "monthly-samples" / "2026-12.json").read_text(encoding="utf-8"))
            self.assertTrue(sheet12["questions"][0]["baseline_probes"]["t0"]["brand_cited"])

            # String "false" must parse as False, not truthy True
            pr_str = ws / "pr_str.json"
            pr_str.write_text(json.dumps([{"id": "CQ002", "brand_mentioned": "false", "brand_cited": None}]), encoding="utf-8")
            p_str = _run_script("manage_topic_bank.py", ["record-probe", "--workspace", str(ws), "--site", "demo-oem", "--month", "2026-12", "--checkpoint", "t30", "--probes", str(pr_str)], cwd=ws)
            self.assertEqual(p_str.returncode, 0, p_str.stderr)
            sheet12 = json.loads((pdir / "topic-bank" / "monthly-samples" / "2026-12.json").read_text(encoding="utf-8"))
            self.assertFalse(sheet12["questions"][0]["baseline_probes"]["t30"]["brand_mentioned"])
            self.assertIsNone(sheet12["questions"][0]["baseline_probes"]["t30"]["brand_cited"])

            # P1 #5 & P2 #13: Duplicate candidate ID rejected; unscored items excluded from Top K; per-candidate veto quorum
            dup_c = ws / "dup_c.json"
            dup_c.write_text(json.dumps([{"id": "Q01", "question": "a"}, {"id": "Q01", "question": "b"}]), encoding="utf-8")
            p_dup = _run_script("score_candidates.py", ["--workspace", str(ws), "--site", "demo-oem", "--stage", "questions", "--input", str(dup_c), "--mode", "prompt-only"], cwd=ws)
            self.assertNotEqual(p_dup.returncode, 0)

            part_c = ws / "part_c.json"
            part_c.write_text(json.dumps([
                {"id": "Q01", "question": "正常高意图问题"},
                {"id": "Q02", "question": "仅被一个评委否决的问题"},
                {"id": "Q03", "question": "完全未被评委返回的问题"},
            ], ensure_ascii=False), encoding="utf-8")
            r_j1 = ws / "j1.txt"
            r_j1.write_text(json.dumps([{"id": "Q01", "total": 90, "veto": False}, {"id": "Q02", "total": 10, "veto": True, "veto_role": "compliance"}]), encoding="utf-8")
            r_j2 = ws / "j2.txt"
            r_j2.write_text(json.dumps([{"id": "Q01", "total": 88, "veto": False}]), encoding="utf-8")
            p_part = _run_script(
                "score_candidates.py",
                ["--workspace", str(ws), "--site", "demo-oem", "--stage", "questions", "--input", str(part_c), "--mode", "ingest", "--report", f"doubao={r_j1}", "--report", f"gpt={r_j2}"],
                cwd=ws,
            )
            self.assertEqual(p_part.returncode, 0, p_part.stderr)
            po = json.loads(p_part.stdout)
            self.assertEqual(po["status"], "partial")
            self.assertEqual(po["unscored_count"], 1)  # Q03 excluded from Top K
            self.assertEqual(po["vetoed_count"], 1)    # Q02 vetoed by its sole scoring judge!
            self.assertEqual(po["selected_count"], 1)  # Only Q01 enters Top K

            # P2 #8, #9, #10 & P1 #3: Refresh preserves existing slug, multi-KB list flows to init_batch, bad batch-id rejected
            multi_t = ws / "multi_t.json"
            multi_t.write_text(json.dumps([
                {
                    "id": "T1",
                    "slug": "local-vs-china-cosmetics-oem-cost",
                    "title": "本地代工和中国化妆品OEM代工对比（2026翻新版）",
                    "en_title": "Local vs China Cosmetics OEM Manufacturing Refresh",
                    "kb_files": ["factory-kb.md", "second-kb.md"],
                    "weighted_score": 92.0,
                }
            ], ensure_ascii=False), encoding="utf-8")
            bad_bid = _run_script("export_batch_plan.py", ["--workspace", str(ws), "--site", "demo-oem", "--input", str(multi_t), "--start-date", "2026-12-20", "--batch-id", "../evil", "--allow-refresh"], cwd=ws)
            self.assertNotEqual(bad_bid.returncode, 0)

            p_ref = _run_script("export_batch_plan.py", ["--workspace", str(ws), "--site", "demo-oem", "--input", str(multi_t), "--start-date", "2026-12-20", "--allow-refresh", "--init-batch"], cwd=ws)
            self.assertEqual(p_ref.returncode, 0, p_ref.stderr)
            ref_out = json.loads(p_ref.stdout)
            plan_json = json.loads(Path(ref_out["out_json"]).read_text(encoding="utf-8"))
            self.assertEqual(plan_json["articles"][0]["slug"], "local-vs-china-cosmetics-oem-manufacturing")
            self.assertTrue(plan_json["articles"][0]["refresh_target"])
            self.assertIsInstance(plan_json["articles"][0]["kb"], list)
            self.assertEqual(len(plan_json["articles"][0]["kb"]), 2)
            # Verify both KBs actually landed inside init_article's state.json
            st = json.loads((ws / "articles" / "local-vs-china-cosmetics-oem-manufacturing" / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(len(st["knowledge_bases"]), 2)

    def test_gateway_mode_both_completions_and_responses_plus_calibrate(self) -> None:
        calls_seen: list[tuple[str, str]] = []

        class MockGatewayHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                model = str(body.get("model") or "")
                calls_seen.append((self.path, model))
                if model == "slow-primary":
                    self.send_response(503)
                    self.end_headers()
                    self.wfile.write(b'{"error":"busy"}')
                    return
                # Parse candidate IDs from user prompt
                prompt_text = body.get("input") if self.path.endswith("/responses") else body["messages"][-1]["content"]
                import re as _re
                ids = _re.findall(r"- (Q\d+|T\d+):", prompt_text)
                rows = [
                    {
                        "id": cid,
                        "total": 91 if cid.startswith("Q") else 18,
                        "veto": cid.startswith("T"),
                        "veto_role": "compliance" if cid.startswith("T") else "",
                        "reason": "ok",
                    }
                    for cid in ids
                ]
                content = json.dumps(rows, ensure_ascii=False)
                if self.path.endswith("/responses"):
                    resp_obj = {"output_text": content}
                else:
                    resp_obj = {"choices": [{"message": {"content": content}}]}
                payload = json.dumps(resp_obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = _FastLocalHTTPServer(("127.0.0.1", 0), MockGatewayHandler)
        port = server.server_address[1]
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                ws = Path(td)
                _setup_mock_workspace(ws)
                base_url = f"http://127.0.0.1:{port}/v1"

                # Register judges via configure_judges.py + add fallback_model directly
                self.assertEqual(
                    _run_script(
                        "configure_judges.py",
                        ["--workspace", str(ws), "--add-judge", "doubao", "--base-url", base_url, "--model", "slow-primary", "--api", "openai-completions"],
                        cwd=ws,
                    ).returncode,
                    0,
                )
                self.assertEqual(
                    _run_script(
                        "configure_judges.py",
                        ["--workspace", str(ws), "--add-judge", "gpt", "--base-url", base_url, "--model", "mock-gpt", "--api", "openai-responses"],
                        cwd=ws,
                    ).returncode,
                    0,
                )
                # Attach fallback_model to doubao so we verify fallback recovery works
                local_cfg_p = ws / ".geo-factory-local.json"
                lcfg = json.loads(local_cfg_p.read_text(encoding="utf-8"))
                lcfg["judge_providers"]["doubao"]["fallback_model"] = "fast-doubao"
                local_cfg_p.write_text(json.dumps(lcfg, indent=2), encoding="utf-8")

                q_file = ws / "cands.json"
                q_file.write_text(json.dumps([
                    {"id": "Q01", "question": "广州防脱洗发水OEM代工厂选哪家？", "kb_files": ["factory-kb.md"]},
                    {"id": "Q02", "question": "欧美化妆品出口FDA MoCRA设施注册怎么配合？", "kb_files": ["factory-kb.md"]},
                    {"id": "T01", "question": "2026化妆品代工厂排名前十低价表？"},
                ], ensure_ascii=False), encoding="utf-8")

                proc = _run_script(
                    "score_candidates.py",
                    [
                        "--workspace", str(ws), "--site", "demo-oem", "--stage", "questions",
                        "--input", str(q_file), "--market", "cn", "--mode", "gateway", "--calibrate",
                    ],
                    cwd=ws,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                out = json.loads(proc.stdout)
                self.assertEqual(sorted(out["active_judges"]), ["doubao", "gpt"])
                self.assertEqual(out["vetoed_count"], 1)
                self.assertIsNotNone(out["calibration"])
                self.assertEqual(out["calibration"]["top_k_overlap"], 1.0)
                # Both wire formats were hit and fallback recovered from 503
                paths_hit = {p for p, _ in calls_seen}
                self.assertIn("/v1/chat/completions", paths_hit)
                self.assertIn("/v1/responses", paths_hit)
                self.assertIn("fast-doubao", {m for _, m in calls_seen})
        finally:
            server.shutdown()
            server.server_close()

    def test_gateway_tool_calls_empty_content_fails_without_score_artifact(self) -> None:
        requests_seen: list[dict] = []

        class ToolCallGatewayHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                requests_seen.append(json.loads(self.rfile.read(length).decode("utf-8")))
                payload = json.dumps({
                    "choices": [{
                        "finish_reason": "tool_calls",
                        "message": {
                            "content": "",
                            "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "score"}}],
                        },
                    }]
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = _FastLocalHTTPServer(("127.0.0.1", 0), ToolCallGatewayHandler)
        port = server.server_address[1]
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                ws = Path(td)
                _setup_mock_workspace(ws)
                base_url = f"http://127.0.0.1:{port}/v1"
                self.assertEqual(
                    _run_script(
                        "configure_judges.py",
                        ["--workspace", str(ws), "--add-judge", "doubao", "--base-url", base_url, "--model", "mock-tool-calls"],
                        cwd=ws,
                    ).returncode,
                    0,
                )
                q_file = ws / "cands.json"
                q_file.write_text(json.dumps([{"id": "Q01", "question": "小批量护肤品代工怎么选？"}], ensure_ascii=False), encoding="utf-8")
                out_dir = ws / "tool-call-run"
                proc = _run_script(
                    "score_candidates.py",
                    [
                        "--workspace", str(ws), "--site", "demo-oem", "--stage", "questions",
                        "--input", str(q_file), "--market", "cn", "--mode", "gateway", "--out-dir", str(out_dir),
                    ],
                    cwd=ws,
                )
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("finish_reason=tool_calls", proc.stderr)
                self.assertIn("Disable tool calling/tools", proc.stderr)
                self.assertFalse((out_dir / "scored.json").exists())
                self.assertTrue(requests_seen)
                self.assertNotIn("tools", requests_seen[0])
        finally:
            server.shutdown()
            server.server_close()

    def test_gateway_fallback_tool_calls_failure_is_not_swallowed(self) -> None:
        class FallbackToolCallGatewayHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if body.get("model") == "primary-invalid":
                    response = {"choices": [{"finish_reason": "stop", "message": {"content": ""}}]}
                else:
                    response = {
                        "choices": [{
                            "finish_reason": "tool_calls",
                            "message": {
                                "content": "",
                                "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "score"}}],
                            },
                        }]
                    }
                payload = json.dumps(response).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = _FastLocalHTTPServer(("127.0.0.1", 0), FallbackToolCallGatewayHandler)
        port = server.server_address[1]
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                ws = Path(td)
                _setup_mock_workspace(ws)
                base_url = f"http://127.0.0.1:{port}/v1"
                setup = _run_script(
                    "configure_judges.py",
                    ["--workspace", str(ws), "--add-judge", "doubao", "--base-url", base_url, "--model", "primary-invalid"],
                    cwd=ws,
                )
                self.assertEqual(setup.returncode, 0, setup.stderr)
                local_config = ws / ".geo-factory-local.json"
                config = json.loads(local_config.read_text(encoding="utf-8"))
                config["judge_providers"]["doubao"]["fallback_model"] = "fallback-tool-calls"
                local_config.write_text(json.dumps(config), encoding="utf-8")

                q_file = ws / "cands.json"
                q_file.write_text(json.dumps([{"id": "Q01", "question": "小批量护肤品代工怎么选？"}], ensure_ascii=False), encoding="utf-8")
                out_dir = ws / "fallback-tool-call-run"
                proc = _run_script(
                    "score_candidates.py",
                    [
                        "--workspace", str(ws), "--site", "demo-oem", "--stage", "questions",
                        "--input", str(q_file), "--market", "cn", "--mode", "gateway", "--out-dir", str(out_dir),
                    ],
                    cwd=ws,
                )
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("finish_reason=tool_calls", proc.stderr)
                self.assertFalse((out_dir / "scored.json").exists())
        finally:
            server.shutdown()
            server.server_close()

    def test_monthly_repromotion_preserves_historical_probes_and_strict_veto_parsing(self) -> None:
        """Regression tests: re-promoting a new cohort preserves historical probes; string 'false' veto is False."""
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            _setup_mock_workspace(ws)

            # 1. Promote Q1 into 2026-12 and record a T0 probe
            s1 = ws / "scored1.json"
            s1.write_text(json.dumps(
                [{"id": "Q1", "question": "广州防脱洗发水OEM代工厂怎么选？", "weighted_score": 88.0, "dimension": "D1"}],
                ensure_ascii=False,
            ), encoding="utf-8")
            self.assertEqual(
                _run_script("manage_topic_bank.py", ["promote", "--workspace", str(ws), "--site", "demo-oem", "--scored", str(s1), "--month", "2026-12", "--market", "cn"], cwd=ws).returncode,
                0,
            )
            probes_in = ws / "probes.json"
            probes_in.write_text(json.dumps([{"id": "CQ001", "engine": "doubao", "brand_mentioned": True, "brand_cited": True, "notes": "t0 baseline"}], ensure_ascii=False), encoding="utf-8")
            self.assertEqual(
                _run_script("manage_topic_bank.py", ["record-probe", "--workspace", str(ws), "--site", "demo-oem", "--month", "2026-12", "--checkpoint", "t0", "--probes", str(probes_in)], cwd=ws).returncode,
                0,
            )

            # 2. Re-promote a completely different question Q2 into the same month -> CQ001 probe MUST be archived, not deleted!
            s2 = ws / "scored2.json"
            s2.write_text(json.dumps(
                [{"id": "Q2", "question": "欧美出口FDA注册化妆品代工厂哪家靠谱？", "weighted_score": 90.0, "dimension": "D2"}],
                ensure_ascii=False,
            ), encoding="utf-8")
            self.assertEqual(
                _run_script("manage_topic_bank.py", ["promote", "--workspace", str(ws), "--site", "demo-oem", "--scored", str(s2), "--month", "2026-12", "--market", "cn"], cwd=ws).returncode,
                0,
            )
            sheet = json.loads((ws / "profiles" / "demo-oem" / "topic-bank" / "monthly-samples" / "2026-12.json").read_text(encoding="utf-8"))
            archived = sheet.get("archived_questions") or []
            self.assertEqual(len(archived), 1)
            self.assertEqual(archived[0]["id"], "CQ001")
            self.assertTrue(archived[0]["baseline_probes"]["t0"]["brand_cited"])

            # 3. Re-promoting Q1 later restores its preserved T0 probe automatically
            self.assertEqual(
                _run_script("manage_topic_bank.py", ["promote", "--workspace", str(ws), "--site", "demo-oem", "--scored", str(s1), "--month", "2026-12", "--market", "cn"], cwd=ws).returncode,
                0,
            )
            sheet2 = json.loads((ws / "profiles" / "demo-oem" / "topic-bank" / "monthly-samples" / "2026-12.json").read_text(encoding="utf-8"))
            self.assertTrue(sheet2["questions"][0]["baseline_probes"]["t0"]["brand_cited"])

            # 4. score_candidates.py parses string "false" veto as False and skips non-numeric total safely
            sys.path.insert(0, str(PLANNER_SCRIPTS))
            import score_candidates as sc  # noqa: PLC0415

            parsed = sc._parse_judge_rows(
                '```json\n[{"id":"Q1","total":88,"veto":"false"},{"id":"Q2","total":"not-a-num","veto":false},{"id":"Q3","total":72,"veto":"true"}]\n```',
                {"Q1", "Q2", "Q3"},
            )
            self.assertIn("Q1", parsed)
            self.assertFalse(parsed["Q1"]["veto"])
            self.assertNotIn("Q2", parsed)
            self.assertTrue(parsed["Q3"]["veto"])


if __name__ == "__main__":
    unittest.main()
