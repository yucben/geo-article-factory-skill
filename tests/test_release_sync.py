"""End-to-end checks from bilingual review to a locally recorded CMS confirmation."""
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
sys.path.insert(0, str(SCRIPTS.parents[1] / "geo-workbench/scripts"))
from workbench_planner import get_publish_overview
from publish_state import update_article_publish_state


class ReleaseSyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        self.slug = "sample-release"
        self.article = self.ws / "articles" / self.slug
        kb = self.ws / "kb.md"
        kb.write_text("# Factory guide", encoding="utf-8")
        self.call("init_article.py", "--workspace", self.ws, "--site", "huaxia",
                  "--slug", self.slug, "--title", "检查表", "--en-title", "Checklist",
                  "--purpose", "Test", "--date", "2026-12-15", "--kb", kb)
        self.svg = self.article / "assets/cover.svg"
        self.svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="600" height="300">'
                            '<text x="10" y="50">Checklist</text></svg>', encoding="utf-8")
        image = {"id": "cover", "role": "cover", "file": "cover.svg",
                 "caption_zh": "发布前检查表", "caption_en": "Pre-publication checklist"}
        (self.article / "assets/manifest.json").write_text(json.dumps({"images": [image]}), encoding="utf-8")
        for lang, title in [("zh", "检查表"), ("en", "Checklist")]:
            prefix = "zh/" if lang == "zh" else ""
            (self.article / f"draft.{lang}.md").write_text(
                f"# {title}\n\n![{title}](assets/cover.svg)\n\n## A\n\nText.\n\n## B\n\nText.\n\n## C\n\n"
                f"[Guide](https://huaxia-cosmetic.com/{prefix}guides/private-label-oem-odm-cooperation-guide/)",
                encoding="utf-8")
        self.panel = ["run_panel_review.py", "--article-dir", self.article, "--round", "1"]

    def call(self, script, *args, ok=True):
        proc = subprocess.run(["node" if script.endswith(".mjs") else sys.executable,
                               SCRIPTS / script, *args], capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode == 0, ok, proc.stderr + proc.stdout[:1000])
        return proc

    def test_lint_precedes_review_modes(self):
        self.svg.write_text(self.svg.read_text(encoding="utf-8").replace("Checklist", "小批量"), encoding="utf-8")
        for mode in ("prompt-only", "herdr-orch", "ingest"):
            result = self.call(*self.panel, "--mode", mode, "--herdr-script", self.ws / "missing", ok=False)
            self.assertIn("PRE_REVIEW_LINT", result.stderr)
            self.assertIn("svg:", result.stderr)
        self.assertFalse((self.article / "reviews/zh-round-1/blind-prompt.md").exists())
        self.svg.write_text(self.svg.read_text(encoding="utf-8").replace("小批量", "100% 监测"), encoding="utf-8")
        result = self.call(*self.panel, "--mode", "prompt-only")
        self.assertIn("关键工序", result.stderr)

    def test_manual_retry_rejects_changed_draft_and_author_seat(self):
        draft = self.article / "draft.zh.md"
        first = self.ws / "claude.txt"
        second = self.ws / "gpt-6.txt"

        def save(path, score):
            report = {"total_score": score, "scores": {"factual_fidelity": 24}, "p0_blockers": []}
            path.write_text("```json\n" + json.dumps(report) + "\n```", encoding="utf-8")

        save(first, 95.125)
        save(second, 93)
        self.call(*self.panel, "--mode", "prompt-only")
        ingest = [*self.panel, "--mode", "ingest"]
        single = self.call(*ingest, "--report", first)
        self.assertEqual(json.loads(single.stdout)["decision"], "needs_second_vendor")
        # Simulate a pre-upgrade partial review, before history contained report digests.
        history = self.article / "reviews/score-history.json"
        summary = self.article / "reviews/zh-round-1/summary.json"
        row = json.loads(history.read_bytes())[0]
        row.pop("report_digests")
        history.write_text(json.dumps([row]), encoding="utf-8")
        saved = json.loads(summary.read_bytes())
        saved.pop("input_fingerprints")
        summary.write_text(json.dumps(saved), encoding="utf-8")
        draft.write_text(draft.read_text(encoding="utf-8") + "\nRevision.\n", encoding="utf-8")
        self.call(*self.panel, "--mode", "prompt-only")
        stale = self.call(*ingest, "--report", first, second)
        self.assertEqual(json.loads(stale.stdout)["decision"], "needs_second_vendor")
        # The retired first seat remains unavailable after the round summary is overwritten.
        again = self.call(*ingest, "--report", first, second)
        self.assertEqual(json.loads(again.stdout)["decision"], "needs_second_vendor")
        save(first, 91)
        fresh = self.call(*ingest, "--report", first, second)
        self.assertEqual(json.loads(fresh.stdout)["decision"], "pass_target_85")
        save(first, 92)
        save(second, 96)
        same_author = self.call(*ingest, "--author-model", "gpt-6", "--report", first, second)
        self.assertEqual(json.loads(same_author.stdout)["decision"], "needs_second_vendor")

    def test_record_confirmed_group(self):
        with (self.article / "draft.zh.md").open("a", encoding="utf-8") as draft:
            draft.write("\n本指南所列建议仅供参考。如果需获取具体交期，请联系工厂。\n")
        reports = []
        for model, score in [("gpt-6", 90), ("claude-opus", 91)]:
            path = self.ws / f"{model}.txt"
            result = {"total_score": score, "scores": {"factual_fidelity": 24},
                      "p0_blockers": [], "p1_improvements": []}
            path.write_text("```json\n" + json.dumps(result) + "\n```", encoding="utf-8")
            reports.append(path)
        for lang in ("zh", "en"):
            self.call(*self.panel, "--lang", lang, "--mode", "prompt-only")
            if lang == "en":
                repeated = self.call(*self.panel, "--lang", lang, "--mode", "ingest", "--report", *reports, ok=False)
                self.assertEqual(json.loads(repeated.stdout)["valid_reviewer_count"], 0)
                for report in reports:
                    report.write_text(report.read_text(encoding="utf-8").replace('"p1_improvements": []',
                                                                             '"p1_improvements": ["English wording"]'),
                                      encoding="utf-8")
            self.call(*self.panel, "--lang", lang, "--mode", "ingest", "--report", *reports)
        self.call("build_html.mjs", "--article-dir", self.article, "--mode", "dist")
        self.call("verify_html.py", "--article-dir", self.article, "--require-review-gate")
        out = self.ws / "bundle"
        self.call("export_publish_bundle.py", "--workspace", self.ws, "--out-dir", out)
        manifest = out / "publish-manifest.json"
        rows = json.loads(manifest.read_bytes())["articles"]
        cli = ["sync_publish.py", "--workspace", self.ws, "--manifest", manifest]
        preflight = json.loads(self.call(*cli).stdout)
        self.assertIn("CYA_HEDGE", str(preflight["warnings"]))
        with patch.dict(os.environ, GEO_FACTORY_COPY_SKILL_DIR=str(self.ws / "missing")):
            self.assertIn("anti-defensive-copy", self.call(*cli, ok=False).stderr)
        self.assertEqual(preflight["manifest_sha256"], sha256(manifest.read_bytes()).hexdigest())
        state = self.article / "state.json"
        history = self.article / "reviews/score-history.json"
        original = history.read_bytes()
        rows_history = json.loads(original)
        historical = [dict(rows_history[0], round=i, decision="needs_second_vendor", valid_reviewer_count=1,
                           panel_complete=False) for i in (1, 2)]
        historical.append(dict(rows_history[0], round=3, decision="pass_fallback_80", mean_score=82))
        history.write_text(json.dumps(historical + rows_history[1:]), encoding="utf-8")
        self.assertIn("INCOMPLETE_REVIEW_PANELS", self.call(*cli, ok=False).stderr)
        history.write_bytes(original)
        before = state.read_bytes()
        changed = json.loads(before)
        changed["scoring_policy"]["target_score"] = 95
        state.write_text(json.dumps(changed), encoding="utf-8")
        self.assertIn("STALE_SCORING_POLICY", self.call(*cli, ok=False).stderr)
        state.write_bytes(before)
        urls = {item["lang"]: item["expected_url"] for item in rows}
        equivalents = {"en": urls["en"], "zh": urls["en"].replace(".com/", ".COM:443/")}
        state.write_text(json.dumps({**json.loads(before), "expected_urls": equivalents}), encoding="utf-8")
        with self.assertRaises(ValueError):
            update_article_publish_state(self.article, dict(status="published", live_urls=equivalents))
        state.write_bytes(before)
        receipt = dict(slug=self.slug, site_id="huaxia", manifest_sha256=preflight["manifest_sha256"],
                       confirmed_titles={r["lang"]: r["title"] for r in rows},
                       body_matches={"zh": True, "en": True},
                       live_urls=urls, confirmed_release_id="release-1", status="published",
                       published_at="2026-12-19T14:15:16+08:00")
        path = self.ws / "receipt.json"
        cli += ["--receipt", path]
        def submit(*, apply=True, ok=True, **changes):
            path.write_text(json.dumps({**receipt, **changes}), encoding="utf-8")
            result = self.call(*cli, *(["--apply"] if apply else []), ok=ok)
            if ok:
                return json.loads(result.stdout)["action"]
        wrong = dict(urls, en="https://example.invalid/wrong/")
        with self.assertRaises(ValueError):
            update_article_publish_state(self.article, dict(status="published", live_urls=wrong))
        with self.assertRaises(ValueError):
            update_article_publish_state(self.article, dict(status="published", live_urls={"en": urls["zh"], "zh": urls["en"]}))
        for mismatch in [dict(confirmed_titles={}), dict(confirmed_html_sha256={"en": "old"}),
                         dict(body_matches={"zh": True, "en": False}), dict(live_urls=wrong), dict(live_urls={"zh": urls["zh"]}),
                         dict(status="draft"), dict(confirmed_release_id=""), dict(site_id="other"),
                         dict(slug="../bad"), dict(manifest_sha256="0"*64), dict(published_at="2026-12-15")]:
            submit(ok=False, **mismatch)
        self.assertEqual(submit(apply=False), "preview")
        self.assertEqual(state.read_bytes(), before)
        self.assertEqual(submit(), "recorded")
        saved = state.read_bytes()
        self.assertEqual(get_publish_overview(self.ws, "huaxia")["counts"]["published"], 1)
        self.assertEqual(json.loads(saved)["publish"]["published_at"], receipt["published_at"])
        self.assertEqual(submit(), "unchanged")
        submit(confirmed_release_id="other", ok=False)
        submit(published_at="2026-12-19T14:18:10+08:00", ok=False)
        (out / rows[0]["html_file"]).write_text("changed", encoding="utf-8")
        submit(ok=False)
        self.assertEqual(state.read_bytes(), saved)
