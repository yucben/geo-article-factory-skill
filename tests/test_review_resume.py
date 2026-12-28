#!/usr/bin/env python3
"""Offline tests for herdr-orch retry reuse and full-round scoring gates."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "geo-article-factory" / "scripts"

AUTHOR = "gemini-4-neon-high"
REVIEWER_A = "gpt-6.3-astra-high"
REVIEWER_B = "claude-opus-5-5-medium"


class ReviewResumeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        kb = self.ws / "kb.md"
        kb.write_text("# Review KB\nVerified offline facts.\n", encoding="utf-8")
        init = subprocess.run(
            [
                sys.executable, str(SCRIPTS_DIR / "init_article.py"),
                "--workspace", str(self.ws),
                "--site", "example-brand-cn",
                "--slug", "review-resume",
                "--title", "盲评重试测试",
                "--date", "2026-12-18",
                "--purpose", "Offline retry verification",
                "--kb", str(kb),
            ],
            capture_output=True, text=True, check=True,
        )
        self.art = Path(json.loads(init.stdout)["article_dir"])
        self.write_cover()
        self.write_draft("正文第一版。")

        self.config_path = self.ws / "stub-config.json"
        self.log_path = self.ws / "stub-calls"
        self.log_path.mkdir()
        self.stub = self.ws / "offline_runner.py"
        self.stub.write_text(
            "import argparse, json, pathlib, sys\n"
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
            f"calls = pathlib.Path({repr(str(self.log_path))})\n"
            "(calls / pathlib.Path(args.report_out).name).write_text(args.reviewer_model, encoding='utf-8')\n"
            f"cfg = json.loads(pathlib.Path({repr(str(self.config_path))}).read_text(encoding='utf-8'))\n"
            "b = cfg.get(args.reviewer_model, {'mode': 'fail'})\n"
            "if b.get('mode') == 'quota':\n"
            "    sys.stderr.write(\"ERROR: You've hit your usage limit.\\n\")\n"
            "    raise SystemExit(1)\n"
            "if b.get('mode') != 'success':\n"
            "    sys.stderr.write('synthetic reviewer failure\\n')\n"
            "    raise SystemExit(1)\n"
            "payload = {\n"
            "    'reviewer': args.reviewer_model,\n"
            "    'total_score': b.get('score', 88),\n"
            "    'scores': {'factual_fidelity': b.get('factual', 24)},\n"
            "    'p0_blockers': b.get('p0', []),\n"
            "    'p1_improvements': b.get('p1', []),\n"
            "}\n"
            "pathlib.Path(args.report_out).write_text(\n"
            "    '```json\\n' + json.dumps(payload, ensure_ascii=False) + '\\n```\\n',\n"
            "    encoding='utf-8',\n"
            ")\n",
            encoding="utf-8",
        )
        self.set_behaviors({
            REVIEWER_A: {"mode": "fail"},
            REVIEWER_B: {"mode": "success", "score": 88, "factual": 24},
        })

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write_cover(self, *, caption_zh: str = "评审表各项得分", caption_en: str = "Review scores") -> None:
        image = {"id": "cover", "role": "cover", "file": "cover.webp",
                 "caption_zh": caption_zh, "caption_en": caption_en}
        (self.art / "assets/manifest.json").write_text(json.dumps({"images": [image]}), encoding="utf-8")

    def write_draft(self, body: str) -> None:
        (self.art / "draft.zh.md").write_text(
            f"# 盲评重试测试\n\n![评审表](assets/cover.webp)\n\n{body}\n\n[产品](https://sumu-living.example/products)\n",
            encoding="utf-8"
        )

    def set_behaviors(self, config: dict) -> None:
        self.config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")

    def calls(self) -> list[str]:
        return [file.read_text(encoding="utf-8") for file in self.log_path.iterdir()]

    def run_panel(
        self,
        round_no: int,
        *,
        author: str = AUTHOR,
        reviewers: tuple[str, ...] = (REVIEWER_A, REVIEWER_B),
        extra: tuple[str, ...] = (),
    ) -> dict:
        proc = subprocess.run(
            [
                sys.executable, str(SCRIPTS_DIR / "run_panel_review.py"),
                "--article-dir", str(self.art),
                "--lang", "zh",
                "--round", str(round_no),
                "--mode", "herdr-orch",
                "--author-model", author,
                "--reviewers", *reviewers,
                "--herdr-script", str(self.stub),
                *extra,
            ],
            capture_output=True, text=True, check=True,
        )
        return json.loads(proc.stdout)

    def test_retry_same_round_reuses_first_report_and_only_calls_missing_reviewer(self) -> None:
        out1 = self.run_panel(1)
        self.assertEqual(out1["decision"], "needs_second_vendor")
        self.assertEqual(out1["valid_reviewer_count"], 1)
        self.assertEqual(sorted(self.calls()), sorted([REVIEWER_A, REVIEWER_B]))

        round1_summary = self.art / "reviews" / "zh-round-1" / "summary.json"
        first_summary = json.loads(round1_summary.read_text(encoding="utf-8"))
        self.assertFalse(first_summary["panel_complete"])
        first_reused_result = next(r for r in first_summary["results"] if r["reviewer_model"] == REVIEWER_B)
        first_reused_path = Path(first_reused_result["report_path"])
        self.assertTrue(first_reused_path.is_file())

        # Even if the previously successful reviewer would now return a very different
        # score, retry must reuse its exact first report instead of picking a new/best score.
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 10, "factual": 10},
        })
        out2 = self.run_panel(1)
        self.assertEqual(out2["decision"], "pass_target_85")
        self.assertEqual(out2["valid_reviewer_count"], 2)
        self.assertEqual(out2["mean_score"], 89.0)
        self.assertEqual(out2["reused_reviewers"], [REVIEWER_B])
        self.assertEqual(self.calls().count(REVIEWER_A), 2)
        self.assertEqual(self.calls().count(REVIEWER_B), 1)

        second_summary = json.loads(round1_summary.read_text(encoding="utf-8"))
        self.assertTrue(second_summary["panel_complete"])
        reused_result = next(r for r in second_summary["results"] if r["reviewer_model"] == REVIEWER_B)
        self.assertTrue(reused_result["reused"])
        self.assertEqual(reused_result["report_path"], str(first_reused_path))
        archived = round1_summary.parent / "attempts" / "attempt-0001" / "summary.json"
        self.assertTrue(archived.is_file())
        self.assertEqual(json.loads(archived.read_text(encoding="utf-8"))["decision"], "needs_second_vendor")
        self.assertTrue((archived.parent / "blind-prompt.md").is_file())

    def test_sequential_retries_next_round_preserve_evidence_and_reuse_again(self) -> None:
        out1 = self.run_panel(1)
        self.assertEqual(out1["decision"], "needs_second_vendor")
        out2 = self.run_panel(2)
        self.assertEqual(out2["decision"], "needs_second_vendor")
        self.assertEqual(out2["reused_reviewers"], [REVIEWER_B])
        self.assertEqual(self.calls().count(REVIEWER_A), 2)
        self.assertEqual(self.calls().count(REVIEWER_B), 1)

        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 86, "factual": 24},
            REVIEWER_B: {"mode": "success", "score": 10, "factual": 10},
        })
        out3 = self.run_panel(3)
        self.assertEqual(out3["decision"], "pass_target_85")
        self.assertEqual(out3["mean_score"], 87.0)
        self.assertEqual(out3["reused_reviewers"], [REVIEWER_B])
        self.assertEqual(self.calls().count(REVIEWER_A), 3)
        self.assertEqual(self.calls().count(REVIEWER_B), 1)

        # Earlier round evidence stays intact and round 3 references the original report.
        s1 = json.loads((self.art / "reviews" / "zh-round-1" / "summary.json").read_text(encoding="utf-8"))
        s2 = json.loads((self.art / "reviews" / "zh-round-2" / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(s1["decision"], "needs_second_vendor")
        self.assertEqual(s2["decision"], "needs_second_vendor")
        s3 = json.loads((self.art / "reviews" / "zh-round-3" / "summary.json").read_text(encoding="utf-8"))
        reused = next(r for r in s3["results"] if r["reviewer_model"] == REVIEWER_B)
        self.assertEqual(reused["reused_from_round"], 1)
        self.assertTrue(Path(reused["report_path"]).is_file())

    def test_two_incomplete_needs_second_vendor_then_first_full_82_does_not_pass(self) -> None:
        self.set_behaviors({
            REVIEWER_A: {"mode": "fail"},
            REVIEWER_B: {"mode": "success", "score": 82, "factual": 24},
        })
        for rnd in (1, 2):
            out = self.run_panel(rnd)
            self.assertEqual(out["decision"], "needs_second_vendor")
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 82, "factual": 24},
            REVIEWER_B: {"mode": "success", "score": 82, "factual": 24},
        })
        out3 = self.run_panel(3)
        self.assertEqual(out3["valid_reviewer_count"], 2)
        self.assertEqual(out3["mean_score"], 82.0)
        self.assertNotEqual(out3["decision"], "pass_fallback_80")
        self.assertEqual(out3["decision"], "revise_for_next_round")
        history = json.loads((self.art / "reviews" / "score-history.json").read_text(encoding="utf-8"))
        self.assertEqual([row["panel_complete"] for row in history], [False, False, True])

        self.assertEqual(self.run_panel(4)["decision"], "revise_for_next_round")
        self.assertEqual(self.run_panel(5)["decision"], "pass_fallback_80")
        self.assertEqual(self.calls().count(REVIEWER_B), 3)

    def test_two_true_complete_panels_unlock_round3_fallback_80(self) -> None:
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 82, "factual": 24},
            REVIEWER_B: {"mode": "success", "score": 82, "factual": 24},
        })
        self.write_draft("正文第一版。")
        out1 = self.run_panel(1)
        self.assertEqual(out1["decision"], "revise_for_next_round")
        self.write_draft("正文第二版。")
        out2 = self.run_panel(2)
        self.assertEqual(out2["decision"], "revise_for_next_round")
        self.write_draft("正文第三版。")
        out3 = self.run_panel(3)
        self.assertEqual(out3["decision"], "pass_fallback_80")
        self.assertEqual(out3["mean_score"], 82.0)
        history = json.loads((self.art / "reviews" / "score-history.json").read_text(encoding="utf-8"))
        self.assertEqual([row["panel_complete"] for row in history], [True, True, True])
        self.assertEqual(self.calls().count(REVIEWER_A), 3)
        self.assertEqual(self.calls().count(REVIEWER_B), 3)

    def test_round_gap_guard_still_blocks_skipped_round(self) -> None:
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 82, "factual": 24},
            REVIEWER_B: {"mode": "success", "score": 82, "factual": 24},
        })
        out1 = self.run_panel(1)
        self.assertEqual(out1["decision"], "revise_for_next_round")
        out3 = self.run_panel(3)
        self.assertEqual(out3["decision"], "escalate_to_human")

    def test_changed_draft_prevents_reuse(self) -> None:
        self.run_panel(1)
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        self.write_draft("正文已变更。")
        out2 = self.run_panel(2)
        self.assertEqual(out2["reused_reviewers"], [])
        self.assertEqual(self.calls().count(REVIEWER_A), 2)
        self.assertEqual(self.calls().count(REVIEWER_B), 2)
        self.assertEqual(out2["decision"], "pass_target_85")

    def test_changed_author_prevents_reuse(self) -> None:
        # Author change alone (prompt digest is otherwise identical).
        self.run_panel(1)
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        out_author = self.run_panel(2, author="gemini-4-neon-high-alt")
        self.assertEqual(out_author["reused_reviewers"], [])
        self.assertEqual(self.calls().count(REVIEWER_B), 2)

    def test_changed_scoring_policy_prevents_reuse(self) -> None:
        self.run_panel(1)
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        state_path = self.art / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["scoring_policy"]["target_score"] = 86.0
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        out = self.run_panel(2)
        self.assertEqual(out["reused_reviewers"], [])
        self.assertEqual(self.calls().count(REVIEWER_B), 2)

    def test_reschedule_with_equivalent_score_spelling_keeps_pending_report(self) -> None:
        self.run_panel(1)
        state_path = self.art / "state.json"
        state = json.loads(state_path.read_bytes())
        state["publish_date"] = "2026-12-27"
        state["scoring_policy"].update(target_score=85, factual_fidelity_floor=22, max_rounds=3.0)
        state_path.write_text(json.dumps(state), encoding="utf-8")
        self.assertEqual(self.run_panel(2)["reused_reviewers"], [REVIEWER_B])
        self.assertEqual(self.calls().count(REVIEWER_B), 1)

    def test_changed_prompt_digest_prevents_reuse(self) -> None:
        self.run_panel(1)
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        # Prompt-only field changes digest while draft/SVG/manifest/policy/author stay identical.
        state_path = self.art / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["purpose"] = "Changed blind prompt purpose"
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        out = self.run_panel(2)
        self.assertEqual(out["reused_reviewers"], [])
        self.assertEqual(self.calls().count(REVIEWER_B), 2)

    def test_tampered_summary_language_and_reviewer_identity_prevent_reuse(self) -> None:
        self.set_behaviors({
            REVIEWER_A: {"mode": "fail"},
            REVIEWER_B: {"mode": "success", "score": 88, "factual": 24},
        })
        out1 = self.run_panel(1)
        self.assertEqual(out1["decision"], "needs_second_vendor")
        summary_path = self.art / "reviews" / "zh-round-1" / "summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        summary["lang"] = "en"
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        out2 = self.run_panel(2)
        self.assertEqual(out2["reused_reviewers"], [])

        # Fresh scenario for reviewer identity tampering.
        self.set_behaviors({
            REVIEWER_A: {"mode": "fail"},
            REVIEWER_B: {"mode": "success", "score": 88, "factual": 24},
        })
        self.write_draft("身份测试版。")
        out3 = self.run_panel(1)
        self.assertEqual(out3["decision"], "needs_second_vendor")
        summary_path = self.art / "reviews" / "zh-round-1" / "summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        for res in summary["results"]:
            if res.get("reviewer_model") == REVIEWER_B:
                res["reviewer_model"] = "claude-opus-other"
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        before_b = self.calls().count(REVIEWER_B)
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        out4 = self.run_panel(2)
        self.assertEqual(out4["reused_reviewers"], [])
        self.assertEqual(self.calls().count(REVIEWER_B), before_b + 1)

    def test_english_caption_does_not_cancel_pending_chinese_report(self) -> None:
        for rnd in (1, 2):
            self.write_cover(caption_en=f"Review scores, round {rnd}")
            out = self.run_panel(rnd)
        self.assertEqual(out["reused_reviewers"], [REVIEWER_B])

    def test_changed_input_fingerprint_prevents_reuse(self) -> None:
        self.run_panel(1)
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        self.write_cover(caption_zh="评审表最新得分")
        out = self.run_panel(2)
        self.assertEqual(out["reused_reviewers"], [])
        self.assertEqual(self.calls().count(REVIEWER_B), 2)

    def test_corrupt_raw_report_or_tampered_cached_parsed_prevents_reuse(self) -> None:
        self.run_panel(1)
        summary_path = self.art / "reviews" / "zh-round-1" / "summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        claude_result = next(r for r in summary["results"] if r["reviewer_model"] == REVIEWER_B)
        raw_path = Path(claude_result["report_path"])

        # Case 1: raw report changed after the recorded run.
        raw_path.write_text(
            '```json\n{"total_score": 99, "scores": {"factual_fidelity": 25}, "p0_blockers": [], "p1_improvements": []}\n```\n',
            encoding="utf-8",
        )
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        out = self.run_panel(2)
        self.assertEqual(out["reused_reviewers"], [])
        self.assertEqual(self.calls().count(REVIEWER_B), 2)
        # Fresh run archived the old round-1 summary under the next round? Reuse scan found
        # round-2's own previous attempt? No: round 2 had none; round 1 summary still there.
        # Now start a new fixture scenario in the same article: corrupt round-summary cached parsed.
        # Restore raw from a fresh attempt then tamper only the cached parsed score.
        self.set_behaviors({
            REVIEWER_A: {"mode": "fail"},
            REVIEWER_B: {"mode": "success", "score": 88, "factual": 24},
        })
        self.write_draft("另一版草稿。")
        out_needs = self.run_panel(1)
        self.assertEqual(out_needs["decision"], "needs_second_vendor")
        summary_path = self.art / "reviews" / "zh-round-1" / "summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        claude_result = next(r for r in summary["results"] if r["reviewer_model"] == REVIEWER_B)
        claude_result["parsed"]["total_score"] = 99
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        before_b = self.calls().count(REVIEWER_B)
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        out2 = self.run_panel(2)
        self.assertEqual(out2["reused_reviewers"], [])
        self.assertEqual(self.calls().count(REVIEWER_B), before_b + 1)

    def test_prior_report_with_rc_failure_or_p0_is_not_reused(self) -> None:
        # First attempt: B succeeds, but a synthetic cached P0 report must not be reused.
        self.run_panel(1)
        # Rewrite summary so the successful B entry claims rc=1 while raw report is intact.
        summary_path = self.art / "reviews" / "zh-round-1" / "summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        b_res = next(r for r in summary["results"] if r["reviewer_model"] == REVIEWER_B)
        b_res["returncode"] = 1
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        out = self.run_panel(2)
        self.assertEqual(out["reused_reviewers"], [])
        self.assertEqual(self.calls().count(REVIEWER_B), 2)

        # Fresh scenario: report carrying a P0 is valid raw JSON but never reusable.
        self.write_draft("P0 版本。")
        self.set_behaviors({
            REVIEWER_A: {"mode": "fail"},
            REVIEWER_B: {"mode": "success", "score": 88, "factual": 24, "p0": ["Unsupported claim"]},
        })
        out_p0 = self.run_panel(1)
        self.assertEqual(out_p0["p0_count"], 1)
        before_b = self.calls().count(REVIEWER_B)
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        out_retry = self.run_panel(2)
        self.assertEqual(out_retry["reused_reviewers"], [])
        self.assertEqual(self.calls().count(REVIEWER_B), before_b + 1)

    def test_precise_scores_are_distinct_in_both_arrival_orders(self):
        sys.path.insert(0, str(SCRIPTS_DIR))
        from run_panel_review import evaluate_results, _report_parsed_sha256
        for reverse in (False, True):
            results = []
            for model, score, fact in [(REVIEWER_A, 85, 22), (REVIEWER_B, 84.999, 21.999), (AUTHOR, 86, 23)]:
                parsed = {"total_score": score, "scores": {"factual_fidelity": fact}, "p0_blockers": []}
                results.append({"reviewer_model": model, "parsed": parsed,
                                "parsed_sha256": _report_parsed_sha256(parsed)})
            out = evaluate_results(results[::-1] if reverse else results, {}, "zh", 1, "unknown-author")
            self.assertEqual(out["valid_reviewer_count"], 3)
            self.assertEqual(out["decision"], "revise_p0_or_fact_floor")

    def test_scores_below_threshold_are_not_rounded_up(self):
        for rnd, score in ((1, 84.01), (2, 84.01), (3, 79.01)):
            self.set_behaviors({REVIEWER_A: {"mode": "success", "score": score},
                                REVIEWER_B: {"mode": "success", "score": score + 1.97}})
            result = self.run_panel(rnd)
            self.assertFalse(result["decision"].startswith("pass_"))

    def test_duplicate_reviewer_cannot_inflate_score_or_lower_the_floor(self):
        state_path = self.art / "state.json"
        state = json.loads(state_path.read_bytes())
        state["scoring_policy"].update(max_rounds=1, factual_fidelity_floor=20)
        state_path.write_text(json.dumps(state), encoding="utf-8")
        self.run_panel(1)
        self.set_behaviors({REVIEWER_A: {"mode": "success", "score": 76}})
        result = self.run_panel(1, reviewers=(REVIEWER_A, REVIEWER_B, REVIEWER_B))
        self.assertEqual(result["mean_score"], 82)
        self.assertEqual(result["decision"], "revise_for_next_round")
        self.set_behaviors({REVIEWER_A: {"mode": "success", "score": 99, "factual": 21},
                            REVIEWER_B: {"mode": "success", "score": 94}})
        self.assertEqual(self.run_panel(2)["decision"], "revise_p0_or_fact_floor")
        self.set_behaviors({REVIEWER_A: {"mode": "success", "p0": [{"item": "wrong fact"}]},
                            REVIEWER_B: {"mode": "success"}})
        malformed = self.run_panel(3)
        self.assertFalse(malformed["panel_complete"])
        self.assertGreater(malformed["p0_count"], 0)

    def test_quota_breaker_and_distinct_vendor_gates_preserved_on_retry(self) -> None:
        self.set_behaviors({
            REVIEWER_A: {"mode": "quota"},
            REVIEWER_B: {"mode": "success", "score": 88, "factual": 24},
        })
        out1 = self.run_panel(1)
        self.assertEqual(out1["decision"], "needs_second_vendor")
        self.assertEqual(self.calls().count(REVIEWER_A), 1)
        self.assertEqual(self.calls().count(REVIEWER_B), 1)

        # Quota breaker still skips the exhausted vendor without invoking the runner.
        self.set_behaviors({
            REVIEWER_A: {"mode": "success", "score": 90, "factual": 25},
            REVIEWER_B: {"mode": "success", "score": 87, "factual": 24},
        })
        out2 = self.run_panel(2)
        self.assertEqual(out2["decision"], "needs_second_vendor")
        self.assertEqual(out2["reused_reviewers"], [REVIEWER_B])
        self.assertEqual(self.calls().count(REVIEWER_A), 1)
        self.assertEqual(self.calls().count(REVIEWER_B), 1)

        # Explicitly ignoring the breaker allows only the missing reviewer to run; B stays reused.
        out3 = self.run_panel(3, extra=("--ignore-quota-breaker",))
        self.assertEqual(out3["decision"], "pass_target_85")
        self.assertEqual(out3["reused_reviewers"], [REVIEWER_B])
        self.assertEqual(self.calls().count(REVIEWER_A), 2)
        self.assertEqual(self.calls().count(REVIEWER_B), 1)

        # Distinct-vendor gate: a same-vendor panel still fails closed and is never marked complete.
        out_same = self.run_panel(
            4,
            reviewers=("gpt-6.3-astra-high", "gpt-5"),
            extra=("--ignore-quota-breaker",),
        )
        self.assertNotEqual(out_same["decision"], "pass_target_85")
        self.assertNotEqual(out_same["decision"], "pass_fallback_80")
        history = json.loads((self.art / "reviews" / "score-history.json").read_text(encoding="utf-8"))
        self.assertFalse(history[-1]["panel_complete"])


if __name__ == "__main__":
    unittest.main()
