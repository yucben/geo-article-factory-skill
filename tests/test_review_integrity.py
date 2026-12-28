"""Offline CLI checks for review inputs, compiled figures, and strict link requirements."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/geo-article-factory/scripts"
LINK = "[Quality](https://apex-precision.example/quality/)"
TITLE = "How to check the batch code"
FACTS = "Read the code on the inspection sheet.\n"


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def call(script, *args, ok=True):
    command = ["node" if script.endswith(".mjs") else sys.executable, SCRIPTS / script, *args]
    result = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=60)
    if (result.returncode == 0) != ok:
        raise AssertionError(f"{script} exited {result.returncode}\n{result.stderr}\n{result.stdout[:1600]}")
    return result


def prompt(article, lang, rnd, *, ok=True):
    return call("run_panel_review.py", "--article-dir", article, "--lang", lang, "--round", str(rnd),
                "--mode", "prompt-only", ok=ok)


def ingest(article, lang, rnd, *, ok=True, legacy=False):
    # Distinct local fixtures exercise the real report parser without dispatching a reviewer.
    reports = []
    for index, model in enumerate(("gpt-mock", "claude-mock")):
        path = article / f"{model}-{lang}-{rnd}.txt"
        data = dict(total_score=87 + index + rnd, scores={"factual_fidelity": 24},
                    p0_blockers=[], p1_improvements=[f"Fixture {lang} {rnd}"])
        path.write_text("```json\n" + json.dumps(data) + "\n```\n", encoding="utf-8")
        reports.append(path)
    flags = ["--allow-missing-fingerprints"] if legacy else []
    result = call("run_panel_review.py", "--article-dir", article, "--lang", lang, "--round", str(rnd),
                  "--mode", "ingest", *flags, "--report", *reports, ok=ok)
    if ok and json.loads(result.stdout)["decision"] != "pass_target_85":
        raise AssertionError(result.stdout)
    return result


class ReviewIntegrityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.original = cls.root / "articles/sample"
        kb = cls.root / "source.md"
        kb.write_text(FACTS, encoding="utf-8")
        call("init_article.py", "--workspace", cls.root, "--site", "example-b2b-bilingual",
             "--slug", "sample", "--title", "如何核对批次号", "--en-title", TITLE,
             "--date", "2026-12-15", "--purpose", "Check the batch", "--kb", kb)
        article = cls.original
        shutil.copyfile(kb, article / "fact-sheet.md")
        images = [
            dict(id="cover", role="cover", file="cover.svg", alt_zh="封面", alt_en="Cover",
                 caption_zh="批次号", caption_en="Batch code"),
            dict(id="flow", role="diagram", file="flow.svg", file_en="flow-en.svg",
                 alt_zh="步骤", alt_en="Steps", caption_zh="核对步骤", caption_en="Inspection steps"),
        ]
        write_json(article / "assets/manifest.json", {"images": images})
        for name in ("cover.svg", "flow.svg", "flow-en.svg"):
            (article / "assets" / name).write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="80">'
                '<text x="8" y="24">Batch ID</text></svg>', encoding="utf-8")
        for lang, title in (("zh", "如何核对批次号"), ("en", TITLE)):
            (article / f"draft.{lang}.md").write_text(
                f"# {title}\n\n![](assets/cover.svg)\n\n{FACTS}\n![](assets/flow.svg)\n\n{LINK}\n",
                encoding="utf-8")
            prompt(article, lang, 1)
            ingest(article, lang, 1)
        call("build_html.mjs", "--article-dir", article, "--mode", "dist")
        call("verify_html.py", "--article-dir", article, "--require-review-gate")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ws = Path(temp.name).resolve()
        self.article = self.ws / "articles/sample"
        shutil.copytree(self.original, self.article)
        self.state_path = self.article / "state.json"
        self.state = json.loads(self.state_path.read_bytes())
        self.en = self.article / "draft.en.md"
        self.facts = self.article / "fact-sheet.md"
        self.history = self.article / "reviews/score-history.json"

    def statuses(self, zh="passed", en="passed"):
        result = call("verify_html.py", "--article-dir", self.article, "--review-status",
                      ok=zh == en == "passed")
        reviews = json.loads(result.stdout)["reviews"]
        self.assertEqual([reviews[k]["status"] for k in ("zh", "en")], [zh, en], reviews)
        return reviews

    def compile_and_check(self, *, ok=True):
        call("build_html.mjs", "--article-dir", self.article, "--mode", "dist")
        result = call("verify_html.py", "--article-dir", self.article, "--require-review-gate", ok=ok)
        self.assertEqual(json.loads(result.stdout)["completed"], ok)
        call("export_publish_bundle.py", "--workspace", self.ws, "--slugs", "sample",
             "--out-dir", self.ws / "delivery", ok=ok)
        self.assertEqual((self.ws / "delivery/publish-manifest.json").is_file(), ok)

    def test_title_only_edit_cannot_be_accepted_by_rebuilding(self):
        self.state["titles"]["en"] = "Every batch ships with zero defects"
        write_json(self.state_path, self.state)
        self.assertIn("STALE_TITLE_AFTER_REVIEW", str(self.statuses(en="stale")["en"]))
        self.compile_and_check(ok=False)
        prompt(self.article, "en", 2)
        ingest(self.article, "en", 2)
        self.compile_and_check()

    def test_shared_fact_edit_or_removal_invalidates_both_languages(self):
        self.facts.write_text("The code is only on the box.", encoding="utf-8")
        self.assertIn("STALE_FACT_SHEET_AFTER_REVIEW", str(self.statuses("stale", "stale")))
        call("export_publish_bundle.py", "--workspace", self.ws, "--out-dir", self.ws / "delivery", ok=False)
        self.facts.unlink()
        self.statuses("stale", "stale")
        self.assertIn("fact-sheet.md", prompt(self.article, "en", 2, ok=False).stderr)

    def test_prompt_and_gate_use_the_english_draft_title_when_not_explicit(self):
        self.state["titles"]["en"] = ""
        write_json(self.state_path, self.state)
        self.statuses()
        result = prompt(self.article, "en", 2)
        prompt_path = Path(json.loads(result.stdout)["prompt_file"])
        self.assertIn("- Article Title: " + TITLE, prompt_path.read_text(encoding="utf-8"))
        self.en.write_text(self.en.read_text(encoding="utf-8").split("\n", 1)[1], encoding="utf-8")
        self.assertIn("--en-title", prompt(self.article, "en", 2, ok=False).stderr)

    def test_manual_ingest_allows_rescheduling_but_rejects_changed_facts_or_title(self):
        prompt(self.article, "en", 2)
        self.facts.write_text("Revised facts", encoding="utf-8")
        self.assertIn("INGEST_INPUT_DRIFT", ingest(self.article, "en", 2, ok=False).stderr)
        self.facts.write_text(FACTS, encoding="utf-8")
        self.state["titles"]["en"] = "Changed title"
        write_json(self.state_path, self.state)
        self.assertIn("INGEST_INPUT_DRIFT", ingest(self.article, "en", 2, ok=False).stderr)
        self.state["titles"]["en"] = TITLE
        self.state["publish_date"] = "2026-12-21"
        self.state["scoring_policy"]["target_score"] = 85
        write_json(self.state_path, self.state)
        ingest(self.article, "en", 2)
        self.statuses()

    def test_json_roundtrip_and_date_preserve_review_but_real_policy_changes_do_not(self):
        subprocess.run(["node", "-e", "const f=require('fs'), p=process.argv[1], s=JSON.parse(f.readFileSync(p));"
                        "s.publish_date='2026-12-20'; f.writeFileSync(p,JSON.stringify(s))", self.state_path],
                       check=True)
        self.statuses()
        self.compile_and_check()
        for field, value in (("target_score", 86), ("max_rounds", 4), ("factual_fidelity_floor", 22.001)):
            with self.subTest(field=field):
                policy = dict(self.state["scoring_policy"], **{field: value})
                write_json(self.state_path, dict(self.state, scoring_policy=policy))
                self.assertIn("STALE_SCORING_POLICY", str(self.statuses("stale", "stale")))

    def test_pre_upgrade_prompt_and_integer_policy_remain_verifiable_without_rewriting(self):
        records = json.loads(self.history.read_bytes())
        mixed = dict(self.state["scoring_policy"], target_score=85, factual_fidelity_floor=22)
        digest = hashlib.sha256(json.dumps(mixed, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        for row in records:
            path = self.article / f"reviews/{row['lang']}-round-1/summary.json"
            summary = json.loads(path.read_bytes())
            for data in (row, summary):
                data.pop("reviewed_context", None)
                data["scoring_policy_sha256"] = digest
            write_json(path, summary)
            row["summary_sha256"] = hashlib.sha256(path.read_text(encoding="utf-8").encode()).hexdigest()
        write_json(self.history, records)
        before = self.history.read_bytes()
        self.state["publish_date"] = "2026-12-27"
        write_json(self.state_path, self.state)
        self.statuses()
        self.state["titles"]["en"] = "Changed after review"
        write_json(self.state_path, self.state)
        self.statuses(en="stale")
        self.facts.write_text("Revised facts", encoding="utf-8")
        self.statuses("stale", "stale")
        self.assertEqual(self.history.read_bytes(), before)

    def test_legacy_prompt_must_match_the_original_digest(self):
        records = json.loads(self.history.read_bytes())
        row = next(item for item in records if item["lang"] == "en")
        row.pop("reviewed_context")
        write_json(self.history, records)
        folder = self.article / "reviews/en-round-1"
        (folder / "summary.json").unlink()
        path = folder / "blind-prompt.md"
        original = path.read_bytes()
        path.write_bytes(original + b"changed")
        self.assertIn("STALE_REVIEW_CONTEXT", str(self.statuses(en="stale")["en"]))
        archive = folder / "attempts/attempt-0001"
        archive.mkdir(parents=True)
        (archive / path.name).write_bytes(original)
        self.statuses()
        # The draft itself remains independently checked against the accepted round.
        self.en.write_bytes(self.en.read_bytes() + b"\nEdited")
        self.assertIn("STALE_DRAFT_AFTER_REVIEW", str(self.statuses(en="stale")["en"]))

    def test_unbound_pre_upgrade_pass_cannot_authorize_delivery(self):
        records = json.loads(self.history.read_bytes())
        for row in records:
            for key in ("reviewed_context", "prompt_sha256"):
                row.pop(key)
            (self.article / f"reviews/{row['lang']}-round-1/summary.json").unlink()
        write_json(self.history, records)
        self.assertIn("STALE_REVIEW_CONTEXT", str(self.statuses("stale", "stale")))
        self.state["titles"]["en"] = "Edited after review"
        write_json(self.state_path, self.state)
        self.facts.write_text("Edited after review", encoding="utf-8")
        self.compile_and_check(ok=False)
        for lang in ("zh", "en"):
            prompt(self.article, lang, 2)
            ingest(self.article, lang, 2)
        self.compile_and_check()

    def test_only_the_accepted_summary_can_supply_missing_history_context(self):
        records = json.loads(self.history.read_bytes())
        row = next(item for item in records if item["lang"] == "en")
        for key in ("reviewed_context", "prompt_sha256"):
            row.pop(key)
        write_json(self.history, records)
        self.statuses()
        # A later attempt in the same folder must not supply evidence for an older pass.
        summary = self.article / "reviews/en-round-1/summary.json"
        replacement = json.loads(summary.read_bytes())
        replacement["reviewed_context"]["title"] = "Another attempt"
        self.state["titles"]["en"] = "Another attempt"
        write_json(summary, replacement)
        write_json(self.state_path, self.state)
        self.assertIn("STALE_REVIEW_CONTEXT", str(self.statuses(en="stale")["en"]))

    def test_legacy_import_cannot_bind_old_reports_to_a_new_title(self):
        self.state["titles"]["en"] = "New unreviewed title"
        write_json(self.state_path, self.state)
        result = ingest(self.article, "en", 2, legacy=True)
        self.assertIn("STALE_REVIEW_CONTEXT", str(json.loads(result.stdout)["warnings"]))
        self.assertIn("STALE_REVIEW_CONTEXT", str(self.statuses(en="stale")["en"]))

    def test_late_photo_and_same_slot_replacement_keep_the_review_only(self):
        images = self.article / "assets/manifest.json"
        manifest = json.loads(images.read_bytes())
        manifest["images"].append(dict(id="detail", file="detail.webp", alt_en="Detail", caption_en="Batch ID"))
        write_json(images, manifest)
        with self.en.open("a", encoding="utf-8") as draft:
            draft.write("\n![](assets/detail.webp)\n")
        prompt(self.article, "en", 2)

        def fill_photo(text):
            source = self.ws / "source.svg"
            raster = self.ws / "source.png"
            source.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="160" height="80">'
                              f'<text x="8" y="24">{text}</text></svg>', encoding="utf-8")
            call("asset_tool.mjs", "rasterize-svg", "--input", source, "--output", raster)
            call("asset_tool.mjs", "ingest", "--article-dir", self.article, "--input", raster,
                 "--slot", "detail", "--source", "ai_generated")

        fill_photo("ID 1")
        ingest(self.article, "en", 2)
        self.compile_and_check()
        before = self.history.read_bytes()
        fill_photo("ID 2")
        self.statuses()
        result = call("export_publish_bundle.py", "--workspace", self.ws, "--out-dir", self.ws / "updated", ok=False)
        self.assertIn("STALE_HTML_BUILD_RASTER", result.stderr)
        call("build_html.mjs", "--article-dir", self.article, "--mode", "dist")
        call("verify_html.py", "--article-dir", self.article, "--require-review-gate")
        call("export_publish_bundle.py", "--workspace", self.ws, "--out-dir", self.ws / "updated")
        self.assertEqual(before, self.history.read_bytes())

    def test_english_can_drop_a_diagram_without_deleting_the_shared_slot(self):
        self.en.write_text(self.en.read_text(encoding="utf-8").replace("![](assets/flow.svg)", ""),
                           encoding="utf-8")
        prompt(self.article, "en", 2)
        ingest(self.article, "en", 2)
        self.statuses()
        self.compile_and_check()
        svg = self.article / "assets/flow.svg"
        svg.write_text(svg.read_text(encoding="utf-8").replace("Batch", "Updated"), encoding="utf-8")
        self.statuses(zh="stale")
        result = call("verify_html.py", "--article-dir", self.article, "--require-review-gate", ok=False)
        reports = json.loads(result.stdout)["reports"]
        self.assertIn("STALE_HTML_BUILD_SVG", str(reports[0]["errors"]))
        self.assertEqual(reports[1]["errors"], [])

    def test_strict_profiles_require_clickable_verified_links_before_review(self):
        original = self.en.read_text(encoding="utf-8")
        for text in ("", "https://apex-precision.example/quality/", "[Local](#section)", "`" + LINK + "`"):
            with self.subTest(text=text):
                self.en.write_text(original.replace(LINK, text), encoding="utf-8")
                result = call("pre_review_lint.py", "--article-dir", self.article, "--lang", "en",
                              "--skip-defensive-copy", ok=False)
                self.assertIn("MISSING_VERIFIED_LINK", result.stdout)
        self.assertIn("MISSING_VERIFIED_LINK", prompt(self.article, "en", 2, ok=False).stderr)
        self.assertFalse((self.article / "reviews/en-round-2").exists())
        self.en.write_text(original.replace(LINK, "[Quality][q]\n\n[q]: /quality/"), encoding="utf-8")
        prompt(self.article, "en", 2)
        profile = json.loads(Path(self.state["profile_path"]).read_bytes())
        override = self.ws / "profile.json"
        write_json(override, dict(profile, allow_any_links=True))
        write_json(self.state_path, dict(self.state, profile_path=str(override)))
        self.en.write_text(original.replace(LINK, ""), encoding="utf-8")
        prompt(self.article, "en", 2)

    def test_unauthenticated_summary_policy_hash_does_not_fail_accepted_review(self):
        rows = json.loads(self.history.read_text(encoding="utf-8"))
        for row in rows:
            if row["lang"] == "zh":
                row.pop("scoring_policy_sha256", None)
        write_json(self.history, rows)
        summary_path = self.article / "reviews/zh-round-1/summary.json"
        tampered = json.loads(summary_path.read_text(encoding="utf-8"))
        tampered["scoring_policy_sha256"] = "0" * 64
        write_json(summary_path, tampered)
        self.statuses(zh="passed", en="passed")
