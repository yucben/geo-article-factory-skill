"""Exercise production copy gates through the public CLIs, without dispatching reviewers."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "geo-article-factory" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from audit_helpers import reviewed_context  # noqa: E402
from copy_check import probe_copy  # noqa: E402
import verify_html  # noqa: E402


class ProductionCopyGateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        self.article = self.ws / "articles/sample"
        self.article.mkdir(parents=True)
        self.state = self.article / "state.json"
        self.state.write_text(json.dumps({
            "site": "example-brand-cn", "slug": "sample", "languages": ["zh"],
            "titles": {"zh": "检查表"}, "phase": "initialized", "publish_date": "2026-12-20",
        }), encoding="utf-8")
        (self.article / "fact-sheet.md").write_text("# Facts", encoding="utf-8")
        self.draft = self.article / "draft.zh.md"
        self.draft.write_text("# 检查表\n\n![Cover](assets/cover.svg)\n\n"
                              "[产品](https://sumu-living.example/products)\n", encoding="utf-8")
        (self.article / "assets").mkdir()
        (self.article / "assets/cover.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="120"></svg>', encoding="utf-8"
        )
        self.panel = ["run_panel_review.py", "--article-dir", self.article, "--round", "1"]
        self.verify = ["verify_html.py", "--article-dir", self.article]
        self.bundle = self.ws / "exports"
        self.export = ["export_publish_bundle.py", "--workspace", self.ws, "--out-dir", self.bundle]

    def call(self, script, *args, isolated=False, ok=True):
        env = os.environ.copy()
        if isolated:
            env["GEO_FACTORY_COPY_SKILL_DIR"] = str(self.ws / "isolated-skill")
        proc = subprocess.run(["node" if script.endswith(".mjs") else sys.executable,
                               SCRIPTS / script, *args], capture_output=True, encoding="utf-8", env=env)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr + proc.stdout[:1000])
        return proc

    def build(self):
        self.call("build_html.mjs", "--article-dir", self.article, "--mode", "dist")

    def legacy_pass(self):
        reviews = self.article / "reviews"
        reviews.mkdir(exist_ok=True)
        state = json.loads(self.state.read_bytes())
        facts = (self.article / "fact-sheet.md").read_text(encoding="utf-8")
        rows = [{
            "lang": lang, "round": 1, "decision": "pass_target_85", "p0_count": 0,
            "reviewed_context": reviewed_context(state["titles"][lang], facts),
            "draft_sha256": sha256((self.article / f"draft.{lang}.md").read_bytes()).hexdigest(),
        } for lang in state["languages"]]
        (reviews / "score-history.json").write_text(json.dumps(rows), encoding="utf-8")

    def test_missing_skill_stops_every_panel_mode_before_creating_round(self):
        for mode in ("prompt-only", "ingest", "herdr-orch"):
            with self.subTest(mode=mode):
                proc = self.call(*self.panel, "--mode", mode, "--herdr-script", self.ws / "absent",
                                 isolated=True, ok=False)
                self.assertIn("PRE_REVIEW_LINT", proc.stderr)
                self.assertIn("anti-defensive-copy", proc.stderr)
                self.assertFalse((self.article / "reviews").exists())

    def test_unreviewed_preview_does_not_complete(self):
        self.build()
        result = json.loads(self.call(*self.verify, isolated=True).stdout)
        self.assertFalse(result["completed"])
        self.assertNotEqual(json.loads(self.state.read_bytes())["phase"], "completed")
        self.legacy_pass()
        self.call(*self.verify)
        self.assertEqual(json.loads(self.state.read_bytes())["phase"], "completed")
        result = json.loads(self.call(*self.verify, "--skip-review-gate", isolated=True).stdout)
        self.assertFalse(result["completed"])
        self.assertNotEqual(json.loads(self.state.read_bytes())["phase"], "completed")
        self.assertIn("preview only", self.call(*self.export, ok=False).stderr)

    def test_legacy_pass_needs_current_check_for_verification_and_export(self):
        self.build()
        self.legacy_pass()
        self.call(*self.verify, "--require-review-gate")
        self.assertEqual(json.loads(self.state.read_bytes())["phase"], "completed")
        for args in ([], ["--allow-unreviewed"], ["--allow-unverified"]):
            with self.subTest(args=args):
                proc = self.call(*self.export, *args, isolated=True, ok=False)
                self.assertIn("anti-defensive-copy", proc.stderr)
                self.assertFalse(self.bundle.exists())
        before = self.state.read_bytes()
        self.call(*self.verify, "--require-review-gate", "--no-update-state", isolated=True, ok=False)
        self.assertEqual(self.state.read_bytes(), before)
        self.call(*self.verify, "--require-review-gate", isolated=True, ok=False)
        state = json.loads(self.state.read_bytes())
        self.assertNotEqual(state["phase"], "completed")
        self.assertNotIn("verified_at", state)

    def test_broken_checker_cannot_clear_review(self):
        skill = self.ws / "isolated-skill"
        (skill / "scripts").mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: anti-defensive-copy\n---\n", encoding="utf-8")
        (skill / "scripts/check_defensive_copy.py").write_text("print('{}')", encoding="utf-8")
        failed = self.call(*self.panel, isolated=True, ok=False)
        self.assertIn("PRE_REVIEW_LINT", failed.stderr)
        self.assertIn("check-defensive-copy", failed.stderr)
        self.assertFalse((self.article / "reviews").exists())

    def test_copy_warnings_reach_panel_verification_and_bundle(self):
        with self.draft.open("a", encoding="utf-8") as draft:
            draft.write("\n以下数据已由负责人确认可公开。\n")
        result = json.loads(self.call(*self.panel).stdout)
        self.assertIn("INTERNAL_LEAK", str(result["warnings"]))
        self.build()
        self.legacy_pass()
        verified = json.loads(self.call(*self.verify).stdout)
        self.assertTrue(verified["completed"])
        source = Path(probe_copy(workspace=self.ws)["source"])
        saved = json.loads((self.article / "dist/verify-report.json").read_bytes())
        self.assertEqual(saved["reports"][0]["copy_checker_sha256"], sha256(source.read_bytes()).hexdigest())
        self.assertNotIn(json.dumps(str(source)), json.dumps(saved))
        self.assertIn("INTERNAL_LEAK", str(verified["reports"][0]["warnings"]))
        exported = json.loads(self.call(*self.export).stdout)
        self.assertIn("INTERNAL_LEAK", str(exported["warnings"]))

    def test_second_language_blocks_legacy_review_and_override(self):
        state = json.loads(self.state.read_bytes())
        state["languages"].append("en")
        state["titles"]["en"] = "Checklist"
        self.state.write_text(json.dumps(state), encoding="utf-8")
        draft = self.article / "draft.en.md"
        draft.write_text("# Checklist\n\n![Cover](assets/cover.svg)\n\n"
                         "[Products](https://sumu-living.example/products)\n\n"
                         "This does not constitute a guarantee.\n", encoding="utf-8")
        panel = self.call(*self.panel, "--lang", "en", ok=False)
        self.assertIn("check-defensive-copy (draft.en.md)", panel.stderr)
        self.build()
        self.legacy_pass()
        result = json.loads(self.call(*self.verify, "--require-review-gate", ok=False).stdout)
        self.assertEqual([r["defensive_copy"] for r in result["reports"]], ["passed", "failed"])
        self.assertFalse(result["completed"])
        blocked = self.call(*self.export, "--allow-unverified", ok=False)
        self.assertIn("draft.en.md", blocked.stderr)
        # Even with a clean replacement draft, the unchecked HTML itself must pass.
        draft.write_text("# Checklist\n", encoding="utf-8")
        blocked = self.call(*self.export, "--allow-unverified", ok=False)
        self.assertIn("sample-en.html", blocked.stderr)
        self.assertFalse(self.bundle.exists())

    def test_lock_failure_replaces_old_success_and_blocks_export(self):
        self.build()
        self.legacy_pass()
        (self.article / ".article.lock").mkdir()
        before = self.state.read_bytes()
        checked = self.call(*self.verify, "--require-review-gate", "--no-update-state")
        self.assertTrue(json.loads(checked.stdout)["completed"])
        failed = self.call(*self.verify, "--require-review-gate", ok=False)
        report = json.loads((self.article / "dist/verify-report.json").read_bytes())
        self.assertFalse(report["all_passed"])
        self.assertFalse(report["completed"])
        self.assertEqual(report, json.loads(failed.stdout))
        self.assertIn("state.json", report["error"])
        self.assertNotIn("Traceback", failed.stderr)
        self.assertEqual(self.state.read_bytes(), before)
        self.assertIn("verify-report.json did not pass", self.call(*self.export, ok=False).stderr)
        self.assertFalse(self.bundle.exists())

    def test_unwritable_report_cannot_complete_or_export(self):
        self.build()
        self.legacy_pass()
        report = self.article / "dist/verify-report.json"
        report.mkdir()
        before = self.state.read_bytes()
        for args in (["--no-update-state"], []):
            with self.subTest(args=args):
                failed = self.call(*self.verify, "--require-review-gate", *args, ok=False)
                self.assertEqual(self.state.read_bytes(), before)
                self.assertNotIn("Traceback", failed.stderr)
                result = json.loads(failed.stdout)
                self.assertFalse(result["all_passed"])
                self.assertFalse(result["completed"])
                self.assertIn("verify-report.json", result["error"])
        self.call(*self.export, ok=False)
        self.assertFalse(self.bundle.exists())

    def test_export_requires_boolean_report_flags_but_accepts_legacy_reports(self):
        self.build()
        self.legacy_pass()
        self.call(*self.verify, "--require-review-gate")
        report = self.article / "dist/verify-report.json"
        original = report.read_bytes()
        for field, value in (("all_passed", "false"), ("passed", "false"), ("completed", "false"),
                             ("completed", 1), ("completed", None), ("reports", 1), ("reports", [None])):
            with self.subTest(field=field, value=value):
                data = json.loads(original)
                target = data["reports"][0] if field == "passed" else data
                target[field] = value
                report.write_text(json.dumps(data), encoding="utf-8")
                blocked = self.call(*self.export, ok=False)
                self.assertIn("verify-report.json", blocked.stderr)
                self.assertNotIn("Traceback", blocked.stderr)
        legacy = json.loads(original)
        del legacy["completed"]
        report.write_text(json.dumps(legacy), encoding="utf-8")
        self.call(*self.export, isolated=True, ok=False)
        self.call(*self.export)

    def test_cms_false_string_cannot_complete(self):
        self.build()
        self.legacy_pass()
        cms = self.ws / "cms"
        cms.mkdir()
        (cms / "content_document.py").write_text(
            "def inspect_document(html): return {'valid': 'false'}\n"
            "def render_document(html): return html\n", encoding="utf-8")
        failed = self.call(*self.verify, "--cms-python-dir", cms, ok=False)
        result = json.loads(failed.stdout)
        self.assertFalse(result["completed"])
        self.assertFalse(result["reports"][0]["cms_check"]["valid"])

    def test_old_pass_in_unwritable_directory_is_rejected_until_reverified(self):
        self.build()
        self.legacy_pass()
        self.call(*self.verify)
        report = self.article / "dist/verify-report.json"
        original = report.read_bytes()
        write = verify_html._atomic_write_json

        def fail_report(path, data):
            if path == report:
                raise PermissionError("read-only dist")
            write(path, data)

        with patch.object(verify_html, "_atomic_write_json", fail_report), self.assertRaises(PermissionError):
            verify_html._save_verification(self.state, report, json.loads(original))
        self.assertEqual(report.read_bytes(), original)
        self.assertEqual(json.loads(self.state.read_bytes())["phase"], "pending_verification")
        self.assertIn("stale verify-report.json", self.call(*self.export, ok=False).stderr)
        self.call(*self.verify)
        self.assertEqual(json.loads(self.state.read_bytes())["phase"], "completed")
        self.call(*self.export)

    def test_read_only_pass_cannot_survive_unsaved_preview(self):
        self.build()
        self.legacy_pass()
        before = self.state.read_bytes()
        self.call(*self.verify, "--require-review-gate", "--no-update-state")
        self.call(*self.verify, "--require-review-gate", isolated=True, ok=False)
        self.assertEqual(self.state.read_bytes(), before)
        self.call(*self.verify, "--require-review-gate", "--no-update-state")
        report = self.article / "dist/verify-report.json"
        original = report.read_bytes()
        write = verify_html._atomic_write_json

        def fail_report(path, data):
            if path == report:
                raise PermissionError("read-only dist")
            write(path, data)

        args = [*map(str, self.verify), "--skip-review-gate"]
        with patch.object(verify_html, "_atomic_write_json", fail_report), patch("builtins.print"):
            with patch.object(sys, "argv", [*args, "--no-update-state"]):
                self.assertEqual(verify_html.main(), 1)
                self.assertEqual(self.state.read_bytes(), before)
            with patch.object(sys, "argv", args):
                self.assertEqual(verify_html.main(), 1)
        self.assertEqual(report.read_bytes(), original)
        self.assertEqual(json.loads(self.state.read_bytes())["phase"], "pending_verification")
        self.assertIn("stale verify-report.json", self.call(*self.export, ok=False).stderr)

    def test_invalid_review_round_is_a_gate_error(self):
        self.legacy_pass()
        history = self.article / "reviews/score-history.json"
        row = json.loads(history.read_bytes())[0]
        for value in ("R1", True, 1.5, [], None):
            with self.subTest(value=value):
                history.write_text(json.dumps([row, dict(row, round=value)]), encoding="utf-8")
                errors, _, gate = verify_html.audit_review_gate(self.article, "zh")
                self.assertEqual(gate["status"], "error")
                self.assertIn("score-history.json", errors[0])
                self.assertIn("round", errors[0])
        history.write_text(json.dumps([dict(row, round="1")]), encoding="utf-8")
        self.assertEqual(verify_html.audit_review_gate(self.article, "zh")[0], [])
