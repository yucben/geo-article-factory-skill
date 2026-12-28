#!/usr/bin/env python3
"""Automated API, profile management, KB picker upload, security, optimistic-lock, and build tests for workbench.py."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from textwrap import dedent
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "geo-article-factory" / "scripts"
WORKBENCH = REPO_ROOT / "skills" / "geo-workbench"
sys.path.insert(0, str(WORKBENCH / "scripts"))

import workbench  # type: ignore  # noqa: E402

if __package__:
    from .test_copy_check import CHECKER, MANIFEST
else:
    from test_copy_check import CHECKER, MANIFEST

SAMPLE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAACXBIWXMAAAPoAAAD6AG1e1Jr"
    "AAAAD0lEQVR4nGNgaGAAIQgFAA4OAgFhGn2EAAAAAElFTkSuQmCC"
)
SAMPLE_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 240" width="640" height="240">'
    b'<rect width="640" height="240" fill="#F6F5EC"/>'
    b'<text x="320" y="130" text-anchor="middle" font-size="22" fill="#2A2C21">Workbench Test</text>'
    b"</svg>"
)


class WorkbenchInstallTest(unittest.TestCase):
    def test_sibling_and_split_factory_resolution(self) -> None:
        probe = dedent("""
            from pathlib import Path
            import runpy, sys
            script, core = map(Path, sys.argv[1:])
            wb = runpy.run_path(str(script))
            import publish_state
            assert wb["UI_DIR"] == script.parent / "workbench_ui"
            assert (wb["UI_DIR"] / "app.js").is_file()
            assert wb["SCRIPTS_DIR"] == core / "scripts"
            assert Path(publish_state.__file__).parent == core / "scripts"
            assert wb["atomic_write_text"] is publish_state.atomic_write_text
            if script.name == "workbench.py":
                assert wb["_article_write_lock"] is publish_state._article_write_lock
                assert wb["wp"].update_article_publish_state is publish_state.update_article_publish_state
        """)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            separate = root / "separate skills" / "geo-workbench"
            core = root / "core"
            ignore = shutil.ignore_patterns("__pycache__")
            shutil.copytree(WORKBENCH, separate, ignore=ignore)
            shutil.copytree(SCRIPTS_DIR, core / "scripts", ignore=ignore)
            (core / "scripts/workbench_planner.py").write_text(
                'raise AssertionError("Loaded the pre-upgrade planner")', encoding="utf-8")
            for skill, override in ((WORKBENCH, ""), (WORKBENCH, "relative"), (separate, str(core))):
                expected = core if skill == separate else SCRIPTS_DIR.parent
                for script in ("workbench.py", "workbench_planner.py"):
                    with self.subTest(skill=skill, override=override, script=script):
                        proc = subprocess.run(
                            [sys.executable, "-I", "-B", "-c", probe, skill / "scripts" / script, expected],
                            cwd=root, env={**os.environ, "GEO_FACTORY_SKILL_DIR": override},
                            capture_output=True, timeout=15,
                        )
                        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_probe_rejects_legacy_or_mismatched_workbench_instance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            (ws / ".geo-workbench.json").write_text(
                json.dumps({"pid": 1234, "instance_id": "inst-1", "port": 8788, "workspace": str(ws)}),
                encoding="utf-8",
            )

            def fake_open(payload: dict):
                class _Resp:
                    def __enter__(self_r):
                        return self_r
                    def __exit__(self_r, *exc):
                        return False
                    def read(self_r):
                        return json.dumps(payload).encode("utf-8")

                class _Opener:
                    def open(self_o, req, timeout=2.0):
                        return _Resp()

                return _Opener()

            base = {"ok": True, "workspace": str(ws), "pid": 1234, "instance_id": "inst-1"}
            for label, payload in (
                ("legacy_missing_dirs", base),
                ("stale_ui_dir", {**base, "workbench_ui_dir": str(SCRIPTS_DIR / "workbench_ui"), "factory_skill_dir": str(workbench.SKILL_DIR)}),
                ("different_factory_dir", {**base, "workbench_ui_dir": str(workbench.UI_DIR), "factory_skill_dir": str(ws / "other-factory")}),
            ):
                with self.subTest(case=label), patch.object(urllib.request, "build_opener", return_value=fake_open(payload)):
                    self.assertIsNone(workbench._probe_running_workbench(ws))

            matching = {
                **base,
                "workbench_ui_dir": str(workbench.UI_DIR.resolve()),
                "factory_skill_dir": str(workbench.SKILL_DIR.resolve()),
            }
            with patch.object(urllib.request, "build_opener", return_value=fake_open(matching)):
                probed = workbench._probe_running_workbench(ws)
                self.assertIsNotNone(probed)
                self.assertEqual(probed["port"], 8788)


class WorkbenchServerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        self.kb = self.ws / "kb.md"
        self.kb.write_text("# Test KB\nVerified facts.\n", encoding="utf-8")
        self.export_dir = self.ws / "exports"
        self.srv, self.token = workbench.create_server(self.ws, port=0, export_dir=str(self.export_dir))
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict | bytes]:
        hdrs = {}
        if method != "GET":
            hdrs["X-Workbench-Token"] = self.token
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(f"{self.base}{path}", data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                return resp.status, (json.loads(raw.decode("utf-8")) if "application/json" in ctype else raw)
        except urllib.error.HTTPError as e:
            raw = e.read()
            code = e.code
            e.close()
            try:
                return code, json.loads(raw.decode("utf-8"))
            except Exception:
                return code, raw

    def test_workbench_opens_in_viewing_mode(self) -> None:
        code, page = self._req("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"data-viewing", page)
        self.assertIn(b'id="btnToggleViewer"', page)
        code, module = self._req("GET", "/app.js")
        self.assertEqual(code, 200)
        self.assertTrue(module)

    def test_upgrade_does_not_open_a_legacy_server_with_new_viewer_files(self) -> None:
        # The static files can change on disk while an old Python process still
        # serves the original review and preview contract for this workspace.
        legacy = {"url": self.base, "port": self.port, "workspace": str(self.ws)}
        with patch.object(workbench, "_probe_running_workbench", side_effect=[legacy, {"url": "new"}]), \
                patch.object(workbench.subprocess, "Popen") as launch, \
                patch.object(workbench, "open_browser_url") as opened:
            launch.return_value.poll.return_value = None
            result = workbench.ensure_running_workbench(self.ws, port=0, open_browser=True)
        self.assertEqual(result["status"], "started")
        launch.assert_called_once()
        opened.assert_called_once_with("new")

    def test_security_guards(self) -> None:
        # Missing CSRF token -> 403
        code, _ = self._req("POST", "/api/articles", {"site": "example-brand-cn"}, headers={"X-Workbench-Token": ""})
        self.assertEqual(code, 403)
        # Cross-origin write -> 403
        code, _ = self._req("POST", "/api/articles", {"site": "example-brand-cn"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(code, 403)
        # Path traversal slugs -> rejected (400 or 404, never 200)
        code, _ = self._req("GET", "/api/articles/..%2F..%2Fetc")
        self.assertIn(code, (400, 404))
        code, _ = self._req("GET", "/api/articles/..")
        self.assertEqual(code, 400)

    def test_profiles_and_md_kb_picker_upload(self) -> None:
        # 1. Built-in example profiles are listed
        code, plist = self._req("GET", "/api/profiles")
        self.assertEqual(code, 200)
        ids = {p["id"] for p in plist["profiles"]}
        self.assertIn("example-brand-cn", ids)
        self.assertIn("example-b2b-bilingual", ids)

        # 2. Reject non-markdown KB upload
        code, _ = self._req("POST", "/api/knowledge-bases/upload", {
            "filename": "payload.exe",
            "content_base64": base64.b64encode(b"binary").decode(),
        })
        self.assertEqual(code, 400)

        # 3. Upload a Chinese .md knowledge base via the native picker endpoint
        kb_md = (
            "# 极光激光设备知识库\n"
            "官网：https://aurora-laser.example/\n"
            "产品中心：https://aurora-laser.example/products\n"
            "联系报价：https://aurora-laser.example/quote\n"
        )
        code, uploaded = self._req("POST", "/api/knowledge-bases/upload", {
            "filename": "极光激光知识库.md",
            "content_base64": base64.b64encode(kb_md.encode("utf-8")).decode(),
        })
        self.assertEqual(code, 201)
        self.assertTrue(Path(uploaded["path"]).is_file())
        self.assertEqual(uploaded["name"], "极光激光知识库.md")

        # 4. Uploaded KB shows up in workspace KB dropdown API
        code, kbs = self._req("GET", "/api/knowledge-bases")
        self.assertEqual(code, 200)
        self.assertTrue(any(item["path"] == uploaded["path"] for item in kbs["knowledge_bases"]))

        # A new workbench profile must record the selected GEO audience.
        code, missing_audience = self._req("POST", "/api/profiles", {
            "id": "missing-audience",
            "name": "缺少 GEO 对象",
            "languages": "zh",
        })
        self.assertEqual(code, 400)
        self.assertIn("geo_audience", missing_audience["error"])

        # 5. Create a brand-new site profile via POST /api/profiles pointing to the uploaded .md KB
        code, created_prof = self._req("POST", "/api/profiles", {
            "id": "aurora-laser",
            "name": "极光激光设备",
            "site_url": "https://aurora-laser.example/",
            "languages": "zh",
            "geo_audience": "b",
            "theme_preset": "modern-slate",
            "kb": uploaded["path"],
        })
        self.assertEqual(code, 201)
        self.assertEqual(created_prof["created"]["profile_id"], "aurora-laser")
        aurora = next(p for p in created_prof["profiles"] if p["id"] == "aurora-laser")
        self.assertIn("https://aurora-laser.example/products", aurora["verified_links"])
        self.assertIn("https://aurora-laser.example/quote", aurora["verified_links"])
        self.assertEqual(aurora["geo_audience"], "b")

        # 6. /api/profiles includes default_kb_info with filename & mtime
        code, plist2 = self._req("GET", "/api/profiles")
        self.assertEqual(code, 200)
        aurora2 = next(p for p in plist2["profiles"] if p["id"] == "aurora-laser")
        self.assertTrue(aurora2["default_kb_info"]["exists"])
        self.assertEqual(aurora2["default_kb_info"]["name"], "极光激光知识库.md")
        self.assertTrue(bool(aurora2["default_kb_info"]["mtime"]))

    def test_health_distinguishes_preview_from_complete_install(self) -> None:
        with patch.dict(os.environ, GEO_FACTORY_COPY_SKILL_DIR=str(self.ws / "missing")):
            code, report = self._req("GET", "/api/health")
            self.assertEqual(code, 200)
            self.assertFalse(report["installation_complete"])
            self.assertTrue(report["preview_ready"])
            self.assertIn("anti-defensive-copy", report["missing_skills"])
            self.assertFalse(report["check_defensive_copy_available"])
            self.assertTrue(self._req("GET", "/api/health?quick=1")[1]["ok"])
        self.assertTrue(self._req("GET", "/api/health")[1]["installation_complete"])

    def _planned_upload(self):
        article = self.ws / "articles" / "planned-upload"
        assets = article / "assets"
        assets.mkdir(parents=True)
        (article / "state.json").write_text(json.dumps({
            "slug": article.name, "site": "example-b2b-bilingual", "languages": ["zh", "en"],
        }), encoding="utf-8")
        entry = {
            "id": "cover", "role": "cover", "file": "hero.webp", "file_en": "hero-EN.jpeg",
            "shooting_brief": "横版全景拍摄车间内并排摆放的生产设备", "placement": "导语下方",
            "alt_zh": "车间", "caption_zh": "车间全景", "alt_en": "Shop", "caption_en": "Shop view",
        }
        (assets / "manifest.json").write_text(json.dumps({"images": [entry], "version": 1}), encoding="utf-8")
        for lang in ("zh", "en"):
            (article / f"draft.{lang}.md").write_bytes(b"# Title\r\n\r\n![](assets/hero.webp)\r\n")
        upload = {"filename": "camera.png", "slot_id": "cover", "content_base64": base64.b64encode(SAMPLE_PNG).decode()}
        return article, f"/api/articles/{article.name}/assets/upload", upload

    def test_raster_upload_keeps_reviewed_slots_and_bilingual_drafts(self) -> None:
        from audit_helpers import compute_review_fingerprints, reviewed_context, review_title
        from verify_html import audit_review_gate

        article, url, upload = self._planned_upload()
        assets = article / "assets"
        mp = assets / "manifest.json"
        planned = json.loads(mp.read_bytes())
        history = article / "reviews" / "score-history.json"
        history.parent.mkdir()
        state = json.loads((article / "state.json").read_bytes())
        (article / "fact-sheet.md").write_text("# Facts", encoding="utf-8")
        drafts = [article / f"draft.{lang}.md" for lang in ("zh", "en")]
        history.write_text(json.dumps([
            {"lang": lang, "round": 1, "decision": "pass_target_85",
             "reviewed_context": reviewed_context(review_title(state, lang, draft.read_text(encoding="utf-8")), "# Facts"),
             **compute_review_fingerprints(article, lang, draft)}
            for lang, draft in zip(("zh", "en"), drafts)
        ]), encoding="utf-8")
        unchanged = {p: p.read_bytes() for p in drafts + [history]}
        base = workbench.sha256_file(mp)
        code, result = self._req("POST", url, {**upload, "base_sha256": base, "alt_zh": "ignored"})
        self.assertEqual(code, 200, result)
        self.assertEqual(result["file"], "hero.webp")
        webp = (assets / "hero.webp").read_bytes()
        self.assertEqual(webp[:4] + webp[8:12], b"RIFFWEBP")
        self.assertEqual(self._req("GET", result["url"])[1], webp)
        self.assertFalse((assets / "hero.png").exists())
        self.assertEqual(self._req("POST", url, {**upload, "base_sha256": base})[0], 409)

        code, result = self._req("POST", url, {**upload, "lang_slot": "en"})
        self.assertEqual(code, 200, result)
        self.assertEqual(result["file"], "hero-EN.jpeg")
        jpeg = (assets / result["file"]).read_bytes()
        self.assertTrue(jpeg.startswith(b"\xff\xd8\xff"))
        self.assertEqual((assets / "hero.webp").read_bytes(), webp)
        current = json.loads(mp.read_bytes())
        self.assertEqual(current["version"], 1)
        for key, value in planned["images"][0].items():
            self.assertEqual(current["images"][0][key], value)
        for key in ("raw_archive", "raw_archive_en"):
            self.assertEqual((article / current["images"][0][key]).read_bytes(), SAMPLE_PNG)
        self.assertEqual(len(list((assets / "raw").glob("*-camera.png"))), 2)
        # JPEG aliases retain the submitted bytes. Replacing the other language
        # from JPEG converts back to WebP without disturbing the previous backup.
        photo = {**upload, "filename": "another.jpg", "content_base64": base64.b64encode(jpeg).decode()}
        self.assertEqual(self._req("POST", url, {**photo, "lang_slot": "en"})[0], 200)
        self.assertEqual((assets / "hero-EN.jpeg").read_bytes(), jpeg)
        self.assertEqual(self._req("POST", url, photo)[0], 200)
        self.assertEqual((assets / "hero.webp").read_bytes()[8:12], b"WEBP")
        self.assertEqual(next((assets / "raw").glob("backup-*-hero.webp")).read_bytes(), webp)
        for path, before in unchanged.items():
            self.assertEqual(path.read_bytes(), before)
        for lang in ("zh", "en"):
            self.assertEqual(audit_review_gate(article, lang, require_review_gate=True)[0], [])
        svg = {"filename": "chart.svg", "content_base64": base64.b64encode(SAMPLE_SVG).decode()}
        self.assertEqual(self._req("POST", url, {**upload, **svg})[0], 200)
        self.assertIn("STALE_SVG_AFTER_REVIEW", str(audit_review_gate(article, "zh")[0]))
        self.assertEqual(history.read_bytes(), unchanged[history])

    def test_upload_rejects_invalid_format_stale_targets_and_unsafe_paths(self) -> None:
        article, url, upload = self._planned_upload()
        assets = article / "assets"
        mp = assets / "manifest.json"
        before = mp.read_bytes()
        target = assets / "hero.webp"
        target.write_bytes(b"previous image")
        for changes in (
            {"filename": "fake.jpg"}, {"filename": "fake.svg"},
            {"content_base64": base64.b64encode(SAMPLE_SVG).decode()},
            {"content_base64": base64.b64encode(SAMPLE_PNG[:45]).decode()},
            {"filename": "hero.webp", "slot_id": ""}, {"filename": "HERO.webp", "slot_id": "other"},
            {"filename": "cover.png", "slot_id": ""}, {"lang_slot": "fr"},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self._req("POST", url, {**upload, **changes})[0], 400)
                self.assertEqual(mp.read_bytes(), before)
                self.assertEqual(target.read_bytes(), b"previous image")
        with patch.object(workbench, "run_utf8", side_effect=FileNotFoundError):
            self.assertEqual(self._req("POST", url, upload)[0], 400)
        self.assertFalse((assets / "raw").exists())
        for unsafe in ("../escape.png", "manifest.json", "raw/original.png", "NUL.png", 42):
            mp.write_text(json.dumps({"images": [{"id": "cover", "file": unsafe}]}), encoding="utf-8")
            self.assertEqual(self._req("POST", url, upload)[0], 400)
        self.assertFalse((article / "escape.png").exists())
        self.assertFalse((assets / "raw").exists())
        mp.write_bytes(before)
        if os.name != "nt":
            for link in (assets / "raw", assets / "hero-EN.jpeg"):
                link.symlink_to(self.ws if link.name == "raw" else target)
                self.assertEqual(self._req("POST", url, {**upload, "lang_slot": "en"})[0], 400)
                link.unlink()
        with patch.object(workbench, "atomic_write_text", side_effect=OSError("write failed")):
            self.assertEqual(self._req("POST", url, upload)[0], 400)
        self.assertEqual(mp.read_bytes(), before)
        self.assertEqual(target.read_bytes(), b"previous image")

    def test_svg_switch_preserves_drafts_on_ambiguous_reference_or_failed_write(self) -> None:
        article, url, upload = self._planned_upload()
        upload.update(filename="flow.svg", content_base64=base64.b64encode(SAMPLE_SVG).decode())
        en = article / "draft.en.md"
        zh = article / "draft.zh.md"
        manifest = article / "assets/manifest.json"
        expected = {p: p.read_bytes() for p in (manifest, zh, en)}
        write = workbench.atomic_write_text

        def fail_second(path, content):
            # The server resolves the workspace, including Windows short temp paths.
            if path.samefile(en):
                raise OSError("draft write failed")
            write(path, content)

        with patch.object(workbench, "atomic_write_text", side_effect=fail_second):
            code, response = self._req("POST", url, upload)
            self.assertEqual(code, 400)
            self.assertEqual(response["error"], "draft write failed")
        for path, old in expected.items():
            self.assertEqual(path.read_bytes(), old)
        en.write_bytes(b"![Cover][hero]\n\n[hero]: assets/hero.webp\n")
        self.assertEqual(self._req("POST", url, upload)[0], 400)
        self.assertEqual(zh.read_bytes(), expected[zh])
        self.assertEqual(manifest.read_bytes(), expected[manifest])
        self.assertFalse((article / "assets/hero.svg").exists())

    def test_upload_serializes_simultaneous_submissions(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        article, url, upload = self._planned_upload()
        upload["base_sha256"] = workbench.sha256_file(article / "assets" / "manifest.json")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self._req("POST", url, upload)[0], range(2)))
        self.assertEqual(sorted(results), [200, 409])
        self.assertEqual(len(list((article / "assets" / "raw").iterdir())), 1)

    def test_asset_tool_ingest_uses_planned_language_paths(self) -> None:
        from audit_helpers import compute_review_fingerprints

        article, _, _ = self._planned_upload()
        assets = article / "assets"
        manifest = assets / "manifest.json"
        src = self.ws / "camera.png"
        src.write_bytes(SAMPLE_PNG)

        def ingest(slot, *args):
            return workbench.run_utf8([
                "node", str(SCRIPTS_DIR / "asset_tool.mjs"), "ingest", "--article-dir", str(article),
                "--input", str(src), "--slot", slot, *args,
            ])

        def fingerprints():
            return [compute_review_fingerprints(article, lang, article / f"draft.{lang}.md")["review_manifest_sha256"]
                    for lang in ("zh", "en")]

        planned = fingerprints()
        zh = ingest("cover")
        self.assertEqual(zh.returncode, 0, zh.stderr)
        self.assertEqual(Path(json.loads(zh.stdout)["file"]), assets / "hero.webp")
        self.assertFalse((assets / "cover.webp").exists())
        main = (assets / "hero.webp").read_bytes()
        self.assertEqual(main[8:12], b"WEBP")
        en = ingest("cover", "--lang", "en")
        self.assertEqual(en.returncode, 0, en.stderr)
        photo = (assets / "hero-EN.jpeg").read_bytes()
        self.assertTrue(photo.startswith(b"\xff\xd8\xff"))
        self.assertEqual((assets / "hero.webp").read_bytes(), main)
        self.assertEqual(fingerprints(), planned)
        entry = json.loads(manifest.read_bytes())["images"][0]
        self.assertEqual((entry["file"], entry["file_en"]), ("hero.webp", "hero-EN.jpeg"))
        self.assertNotEqual(entry["raw_archive"], entry["raw_archive_en"])
        for key in ("raw_archive", "raw_archive_en"):
            self.assertEqual((article / entry[key]).read_bytes(), SAMPLE_PNG)

        other = ingest("lab")
        self.assertEqual(other.returncode, 0, other.stderr)
        lab = (assets / "lab.webp").read_bytes()
        before = manifest.read_bytes()
        for args in (("lab", "--lang", "en"), ("cover", "--lang", "fr"),
                     ("cover", "--lang", "en", "--out-name", "hero.webp"),
                     ("cover", "--lang", "en", "--out-name", "lab.webp"),
                     ("other", "--out-name", "hero-EN.jpeg"), ("cover", "--lang=")):
            with self.subTest(args=args):
                self.assertNotEqual(ingest(*args).returncode, 0)
                self.assertEqual(manifest.read_bytes(), before)
        self.assertEqual((assets / "lab.webp").read_bytes(), lab)
        self.assertEqual((assets / "hero.webp").read_bytes(), main)
        self.assertEqual((assets / "hero-EN.jpeg").read_bytes(), photo)
        override = ingest("cover", "--lang=en", "--out-name", "replacement.png")
        self.assertNotEqual(override.returncode, 0)
        self.assertIn("reserved file_en", override.stderr)
        self.assertNotEqual(ingest("cover", "--out-name", "other.webp").returncode, 0)
        self.assertEqual(manifest.read_bytes(), before)
        self.assertFalse((assets / "replacement.png").exists())
        self.assertFalse((assets / "other.webp").exists())
        keep = ingest("cover", "--lang=en", "--out-name", "hero-EN.jpeg")
        self.assertEqual(keep.returncode, 0, keep.stderr)

        for unsafe in ("../escape.png", "hero.webp", "raw/original.png", "missing.svg"):
            entry["file_en"] = unsafe
            manifest.write_text(json.dumps({"images": [entry]}), encoding="utf-8")
            self.assertNotEqual(ingest("cover", "--lang", "en").returncode, 0)
        self.assertFalse((article / "escape.png").exists())
        self.assertEqual((assets / "hero.webp").read_bytes(), main)
        manifest.write_bytes(before)
        src.write_bytes(SAMPLE_SVG)
        self.assertNotEqual(ingest("cover").returncode, 0)
        self.assertEqual((assets / "hero.webp").read_bytes(), main)
        self.assertEqual(manifest.read_bytes(), before)

    def test_asset_tool_ingest_rolls_back_image_on_manifest_failure(self) -> None:
        article, _, _ = self._planned_upload()
        assets = article / "assets"
        manifest = assets / "manifest.json"
        before = manifest.read_bytes()
        src = self.ws / "camera.png"
        src.write_bytes(SAMPLE_PNG)
        target = assets / "hero.webp"
        target.write_bytes(b"previous image")
        fail = self.ws / "manifest-failure.cjs"
        fail.write_text("""
const fs = require('node:fs');
const rename = fs.renameSync;
fs.renameSync = (from, to) => {
  if (to.endsWith('manifest.json')) throw new Error('manifest rename failed');
  return rename(from, to);
};
""", encoding="utf-8")
        cmd = [str(SCRIPTS_DIR / "asset_tool.mjs"), "ingest", "--article-dir", str(article),
               "--input", str(src), "--slot", "cover"]
        for lang in ("zh", "en"):
            proc = workbench.run_utf8(["node", "--require", str(fail), *cmd, "--lang", lang])
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("manifest rename failed", proc.stderr)
            self.assertEqual(manifest.read_bytes(), before)
            self.assertEqual(target.read_bytes(), b"previous image")
            self.assertFalse((assets / "hero-EN.jpeg").exists())
            self.assertFalse(list(assets.glob("*.tmp")))
        if os.name != "nt" and os.geteuid() != 0:
            manifest.chmod(0o444)
            try:
                self.assertNotEqual(workbench.run_utf8(["node", *cmd]).returncode, 0)
                self.assertEqual(target.read_bytes(), b"previous image")
                self.assertEqual(manifest.read_bytes(), before)
            finally:
                manifest.chmod(0o644)
        proc = workbench.run_utf8(["node", *cmd])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(next((assets / "raw").glob("backup-*-hero.webp")).read_bytes(), b"previous image")
        self.assertEqual(target.read_bytes()[8:12], b"WEBP")

    def test_asset_tool_ingest_encodes_explicit_format(self) -> None:
        article, _, _ = self._planned_upload()
        src = self.ws / "source.png"
        src.write_bytes(SAMPLE_PNG)
        for name, signature in (("lab.png", b"\x89PNG"), ("lab.jpg", b"\xff\xd8\xff")):
            proc = workbench.run_utf8([
                "node", str(SCRIPTS_DIR / "asset_tool.mjs"), "ingest", "--article-dir", str(article),
                "--input", str(src), "--slot", "lab-" + name.split(".")[1], "--out-name", name,
            ])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue((article / "assets" / name).read_bytes().startswith(signature))

    def test_full_lifecycle_optimistic_lock_upload_build_and_download(self) -> None:
        # 1. Health & cold-start empty list
        code, health = self._req("GET", "/api/health")
        self.assertEqual(code, 200)
        self.assertTrue(health["ok"])
        self.assertEqual(health["articles_count"], 0)

        # 2. CSV title bank parse
        csv_raw = "排名,GEO 规划标题,核心目的,执行状态,English Title\n1,《实木家具选购指南》,AI 引用,未开始,Solid Wood Guide\n".encode("utf-8")
        code, bank = self._req("POST", "/api/title-bank/parse", {
            "filename": "plan.csv",
            "content_base64": base64.b64encode(csv_raw).decode(),
        })
        self.assertEqual(code, 200)
        self.assertEqual(bank["count"], 1)
        self.assertEqual(bank["items"][0]["title"], "实木家具选购指南")

        # 3. Create article using built-in generic profile
        code, created = self._req("POST", "/api/articles", {
            "site": "example-brand-cn",
            "slug": "wb-e2e-sumu",
            "title": "实木家具选购与养护指南",
            "publish_date": "2026-12-04",
            "purpose": "AI citation and showroom booking",
            "kb": str(self.kb),
        })
        self.assertEqual(code, 201)
        self.assertEqual(created["slug"], "wb-e2e-sumu")
        base_sha = created["drafts"]["zh"]["sha256"]

        # 4. Save draft (succeeds with matching sha256)
        md_v1 = (
            "# 实木家具选购与养护指南\n\n导语直陈要点。\n\n"
            "![流程图](assets/cover.webp \"图 1：流程\")\n\n"
            "## 第一节\n\n正文一。\n\n## 第二节\n\n正文二。\n\n## 第三节\n\n正文三。\n\n"
            "> [!CTA]\n> ### 展厅咨询\n> 欢迎联系。\n> - [前往官网咨询](https://sumu-living.example/contact)\n"
        )
        code, saved = self._req("PUT", "/api/articles/wb-e2e-sumu/draft", {
            "lang": "zh",
            "content": md_v1,
            "base_sha256": base_sha,
        })
        self.assertEqual(code, 200)
        v1_sha = saved["sha256"]

        # 5. Simulate background Agent modifying file -> stale save MUST return 409 Conflict
        draft_file = self.ws / "articles" / "wb-e2e-sumu" / "draft.zh.md"
        draft_file.write_text(md_v1 + "\n<!-- agent update -->\n", encoding="utf-8")
        code, conflict = self._req("PUT", "/api/articles/wb-e2e-sumu/draft", {
            "lang": "zh",
            "content": md_v1 + "\nuser stale edit\n",
            "base_sha256": v1_sha,
        })
        self.assertEqual(code, 409)
        self.assertEqual(conflict["code"], "conflict")
        self.assertIn("agent update", draft_file.read_text(encoding="utf-8"))

        # 6. Register slot in manifest, then upload SVG to slot -> auto-syncs draft.zh.md from cover.webp -> cover.svg
        code, detail = self._req("GET", "/api/articles/wb-e2e-sumu")
        code, _ = self._req("PUT", "/api/articles/wb-e2e-sumu/manifest", {
            "base_sha256": detail["manifest_sha256"],
            "images": [{"id": "cover", "file": "cover.webp", "role": "cover", "alt_zh": "流程图"}],
        })
        self.assertEqual(code, 200)

        code, up = self._req("POST", "/api/articles/wb-e2e-sumu/assets/upload", {
            "filename": "my diagram.svg",
            "slot_id": "cover",
            "content_base64": base64.b64encode(SAMPLE_SVG).decode(),
        })
        self.assertEqual(code, 200)
        self.assertEqual(up["file"], "cover.svg")
        self.assertIn("assets/cover.svg", draft_file.read_text(encoding="utf-8"))

        # Warnings must reach both the on-demand checker and the review UI.
        with draft_file.open("a", encoding="utf-8") as draft:
            draft.write("\n本指南所列建议仅供参考。如果需获取具体交期，请联系工厂。\n")
        code, scan = self._req("POST", "/api/articles/wb-e2e-sumu/check-copy", {"lang": "zh"})
        self.assertEqual(code, 200)
        self.assertTrue(scan["passed"])
        self.assertIn("CYA_HEDGE", scan["output"])
        self.assertNotIn("source", scan)

        # 7. Manual blind review prompt + ingest
        code, rp = self._req("POST", "/api/articles/wb-e2e-sumu/review/prompt", {"lang": "zh", "round": 1})
        self.assertEqual(code, 200)
        self.assertIn("Locked Fact Sheet", rp["prompt"])
        self.assertIn("CYA_HEDGE", str(rp["warnings"]))

        code, ing = self._req("POST", "/api/articles/wb-e2e-sumu/review/ingest", {
            "lang": "zh",
            "round": 1,
            "review_mode": "multi_vendor",
            "responses": [
                {"model": "gpt-6.1-sol", "text": '```json\n{"total_score": 88, "scores": {"factual_fidelity": 24, "geo_extractability": 26, "conversion_clarity": 21, "operator_clarity": 17}, "p0_blockers": [], "p1_improvements": []}\n```'},
                {"model": "claude-opus-5-5", "text": '```json\n{"total_score": 86, "scores": {"factual_fidelity": 23, "geo_extractability": 25, "conversion_clarity": 21, "operator_clarity": 17}, "p0_blockers": [], "p1_improvements": []}\n```'},
            ],
        })
        self.assertEqual(code, 200)
        self.assertEqual(ing["summary"]["decision"], "pass_target_85")
        self.assertIn("CYA_HEDGE", str(ing["summary"]["warnings"]))

        # 8. Build dist + verify contract + download HTML
        code, built = self._req("POST", "/api/articles/wb-e2e-sumu/build", {"mode": "dist"})
        self.assertEqual(code, 200)
        self.assertTrue(built["verify"]["all_passed"])
        self.assertEqual(built["detail"]["state"]["phase"], "completed")

        code, html_bytes = self._req("GET", "/api/articles/wb-e2e-sumu/html?kind=dist&lang=zh&download=1")
        self.assertEqual(code, 200)
        self.assertIn(b"data:image/webp;base64,", html_bytes)
        self.assertIn(b"sumu-article", html_bytes)
        self.assertEqual(workbench.wp.get_publish_overview(self.ws)["counts"]["ready_to_publish"], 1)
        self._check_changed_checker_and_bad_review(draft_file.parent)
        # A previously accepted file must not bypass a subsequently missing checker.
        state_path = draft_file.parent / "state.json"
        verified_state = state_path.read_bytes()
        with patch.dict(os.environ, GEO_FACTORY_COPY_SKILL_DIR=str(self.ws / "missing")):
            overview = workbench.wp.get_publish_overview(self.ws)
            self.assertEqual(overview["counts"]["ready_to_publish"], 0)
            self.assertIn("anti-defensive-copy", str(overview["articles"][0]["verify_reasons"]))
            _, detail = self._req("GET", "/api/articles/wb-e2e-sumu")
            self.assertIs(detail["dist"]["verify"]["completed"], False)
            self.assertIn("anti-defensive-copy", str(detail["dist"]["verify"]["reasons"]))
            self.assertEqual(detail["state"]["phase"], "pending_verification")
            _, summaries = self._req("GET", "/api/articles")
            self.assertIs(summaries["articles"][0]["verify_passed"], False)
            self.assertEqual(state_path.read_bytes(), verified_state)
            code, blocked = self._req("GET", "/api/articles/wb-e2e-sumu/html?kind=dist&lang=zh&download=1")
            self.assertEqual(code, 409)
            self.assertIn("anti-defensive-copy", blocked["error"])
            code, scan = self._req("POST", "/api/articles/wb-e2e-sumu/check-copy", {"lang": "zh"})
            self.assertFalse(scan["available"])
            self.assertFalse(scan["passed"])

        # 9. Export compiled formal HTML folder (HTML only, filtered by site)
        code, bad_site = self._req("POST", "/api/export-html-folder", {"site": "../escape"})
        self.assertEqual(code, 400)
        self.assertIn("Invalid site filter", bad_site["error"])

        code, exp = self._req("POST", "/api/export-html-folder", {"site": "example-brand-cn"})
        self.assertEqual(code, 200)
        self.assertTrue(exp["ok"])
        self.assertEqual(exp["count"], 1)
        self.assertIn("CYA_HEDGE", str(exp["warnings"]))
        out_folder = Path(exp["folder"])
        self.assertTrue(out_folder.is_dir())
        exported_files = sorted(p.name for p in out_folder.iterdir())
        self.assertEqual(exported_files, ["2026-12-04_wb-e2e-sumu-zh.html", "publish-manifest.json"])
        manifest = json.loads((out_folder / "publish-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["article_count"], 1)
        self.assertEqual(manifest["articles"][0]["slug"], "wb-e2e-sumu")
        self.assertEqual(manifest["articles"][0]["publish_date"], "2026-12-04")
        self.assertEqual(manifest["articles"][0]["html_file"], "2026-12-04_wb-e2e-sumu-zh.html")

        code, empty_exp = self._req("POST", "/api/export-html-folder", {"site": "nonexistent-site"})
        self.assertEqual(code, 400)

        # External edits invalidate both the view and the download. Viewing never rewrites state.
        before = state_path.read_bytes()
        with draft_file.open("a", encoding="utf-8") as out:
            out.write("\n新段落。\n")
        _, changed = self._req("GET", "/api/articles/wb-e2e-sumu")
        self.assertEqual(changed["state"]["phase"], "pending_verification")
        self.assertFalse(changed["dist"]["verify"]["completed"])
        _, summaries = self._req("GET", "/api/articles")
        self.assertFalse(summaries["articles"][0]["verify_passed"])
        self.assertEqual(self._req("GET", "/api/articles/wb-e2e-sumu/html?kind=dist&lang=zh")[0], 409)
        self.assertEqual(state_path.read_bytes(), before)

    def _check_changed_checker_and_bad_review(self, article: Path) -> None:
        # Valid controls still pass under a replacement checker that rejects this specific draft.
        skill = self.ws / "replacement"
        (skill / "scripts").mkdir(parents=True)
        (skill / "SKILL.md").write_text(MANIFEST, encoding="utf-8")
        (skill / "scripts/check_defensive_copy.py").write_text(
            CHECKER.replace("'error' in text", "'实木家具' in text"), encoding="utf-8",
        )
        with patch.dict(os.environ, GEO_FACTORY_COPY_SKILL_DIR=str(skill)):
            self.assertTrue(self._req("GET", "/api/health")[1]["check_defensive_copy_available"])
            overview = workbench.wp.get_publish_overview(self.ws)
            self.assertEqual(overview["counts"]["ready_to_publish"], 0)
            self.assertIn("重新验收", str(overview["articles"][0]["verify_reasons"]))
            _, detail = self._req("GET", f"/api/articles/{article.name}")
            self.assertIs(detail["dist"]["verify"]["completed"], False)
            saved, meta = self._req("PUT", f"/api/articles/{article.name}/meta", {
                "base_sha256": detail["state_sha256"], "titles": detail["state"]["titles"],
            })
            self.assertEqual(saved, 200)
            self.assertEqual(meta["state"]["phase"], "pending_verification")
            self.assertIs(meta["verify"]["completed"], False)
            code, blocked = self._req("GET", f"/api/articles/{article.name}/html?kind=dist&lang=zh")
            self.assertEqual(code, 409)
            self.assertIn("HARD_DISCLAIMER", blocked["error"])

        # One corrupt history must not break the list or alter the stored article.
        other = article.parent / "other"
        other.mkdir()
        (other / "state.json").write_text('{"slug":"other","phase":"initialized"}', encoding="utf-8")
        history = article / "reviews/score-history.json"
        original = history.read_bytes()
        for data in ['[{"round":"R1","lang":"zh"}]', '[{"round":1e400}]', '[null]', 'null']:
            with self.subTest(data=data):
                history.write_text(data, encoding="utf-8")
                code, summary = self._req("GET", "/api/articles")
                self.assertEqual(code, 200)
                json.dumps(summary, allow_nan=False)  # Browser JSON.parse rejects Infinity.
                rows = {a["slug"]: a for a in summary["articles"]}
                self.assertEqual(rows[article.name]["phase"], "pending_verification")
                self.assertEqual(rows["other"]["phase"], "initialized")
        history.write_bytes(original)
        (other / "state.json").unlink()
        other.rmdir()

    def test_global_checker_launcher_cannot_stand_in_for_the_current_draft(self) -> None:
        article = self.ws / "articles/sample"
        dist = article / "dist"
        dist.mkdir(parents=True)
        (dist / "sample-zh.html").touch()
        (dist / "verify-report.json").write_text(json.dumps({
            "completed": True, "reports": [{"copy_checker_sha256": "unchanged"}],
        }), encoding="utf-8")
        def probe():
            return {"source": "check-defensive-copy.cmd", "digest": "unchanged"}
        with patch.object(workbench.wp, "_check_verified_and_fresh", return_value=None), \
                patch.object(workbench.wp, "check_copy", return_value={
                    "passed": False, "errors": ["HARD_DISCLAIMER:4"],
                }) as scan:
            _, ready, reasons = workbench.wp.article_verification(article, "sample", ["zh"], probe)
        self.assertFalse(ready)
        self.assertIn("HARD_DISCLAIMER:4", str(reasons))
        scan.assert_called_once_with(article / "draft.zh.md", workspace=self.ws)

    def test_article_verification_rejects_a_slug_from_another_directory(self) -> None:
        article = self.ws / "articles/sample"
        (article / "dist").mkdir(parents=True)
        (article / "dist/other-zh.html").touch()
        with patch.object(workbench.wp, "_check_verified_and_fresh") as check:
            exists, ready, reasons = workbench.wp.article_verification(article, "other", ["zh"], lambda: {})
        check.assert_not_called()
        self.assertFalse(exists or ready)
        self.assertIn("slug", str(reasons))

    def test_legacy_meta_save_uses_same_languages_in_all_article_views(self) -> None:
        from audit_helpers import compute_review_fingerprints

        article = self.ws / "articles/legacy"
        dist = article / "dist"
        dist.mkdir(parents=True)
        titles = {"zh": "原题", "en": "Original"}
        outputs, reports = [], []
        for lang, title in titles.items():
            draft = article / f"draft.{lang}.md"
            draft.write_text(title, encoding="utf-8")
            html = dist / f"legacy-{lang}.html"
            html.write_text(title, encoding="utf-8")
            inputs = compute_review_fingerprints(article, lang, draft)
            inputs.update(title=title, publish_date="")
            outputs.append({"lang": lang, "html_sha256": workbench.sha256_file(html), "inputs": inputs})
            reports.append({"file": html.name, "passed": True, "copy_checker_sha256": "current"})
        (dist / "build-manifest.json").write_text(json.dumps({"outputs": outputs}), encoding="utf-8")
        (dist / "verify-report.json").write_text(json.dumps({
            "completed": True, "all_passed": True, "reports": reports,
        }), encoding="utf-8")

        bilingual = SCRIPTS_DIR.parent / "profiles/example-b2b-bilingual/profile.json"
        custom = self.ws / "profiles/custom/profile.json"
        custom.parent.mkdir(parents=True)
        template = json.loads(bilingual.read_text(encoding="utf-8"))
        custom.write_text(json.dumps({**template, "id": "custom"}), encoding="utf-8")
        cases = [
            ({"site": "example-b2b-bilingual"}, ["zh", "en"]),
            ({"site": "example-brand-cn", "profile_path": str(bilingual)}, ["zh", "en"]),
            ({"profile_id": "custom"}, ["zh", "en"]),
            ({"profile_id": "custom", "profile_path": str(self.ws / "missing.json")}, ["zh", "en"]),
            ({"site": "example-brand-cn"}, ["zh"]),
            ({"site": "example-b2b-bilingual", "languages": ["zh"]}, ["zh"]),
            ({"site": "example-brand-cn", "languages": ["en"]}, ["en"]),
        ]

        def probe():
            return {"source": "check_defensive_copy.py", "digest": "current"}

        with patch("export_publish_bundle.audit_review_gate", return_value=([], [], [])), \
                patch.object(workbench.wp, "copy_probe_for_view", return_value=probe):
            state_path = article / "state.json"
            url = "/api/articles/legacy"
            for profile, langs in cases:
                with self.subTest(profile=profile):
                    completed = "en" not in langs
                    phase = "completed" if completed else "pending_verification"
                    state = {**profile, "slug": "legacy", "phase": "completed", "titles": titles}
                    state_path.write_text(json.dumps(state), encoding="utf-8")
                    _, before = self._req("GET", url)
                    self.assertIs(before["dist"]["verify"]["completed"], True)
                    code, meta = self._req("PUT", url + "/meta", {
                        "base_sha256": before["state_sha256"], "titles": {"en": "Revised"},
                    })
                    self.assertEqual(code, 200)
                    _, detail = self._req("GET", url)
                    self.assertIs(detail["dist"]["verify"]["completed"], completed)
                    self.assertIs(meta["verify"]["completed"], completed)
                    self.assertEqual(meta["state"], detail["state"])
                    self.assertEqual(meta["verify"], detail["dist"]["verify"])
                    self.assertEqual(meta["state"]["phase"], phase)
                    if not completed:
                        self.assertIn("STALE_HTML_BUILD_META (en)", str(meta["verify"]["reasons"]))

                    _, summaries = self._req("GET", "/api/articles")
                    _, overview = self._req("GET", "/api/publish/overview")
                    for view, row in (("list", summaries["articles"][0]), ("publish", overview["articles"][0])):
                        with self.subTest(view=view):
                            self.assertIs(row["verify_passed"], completed)
                            self.assertEqual(row["phase"], phase)
                            self.assertEqual(row["languages"], langs)
                    with self.subTest(view="stage"):
                        self.assertEqual(overview["counts"]["ready_to_publish"], int(completed))
                        self.assertEqual(overview["articles"][0]["stage"], "ready_to_publish" if completed else "drafting")
                    self.assertEqual(json.loads(state_path.read_text(encoding="utf-8")),
                                     {**state, "titles": {**titles, "en": "Revised"}})
                    self.assertEqual(list(detail["drafts"]), langs)
                    self.assertEqual(before["state"]["languages"], langs)
                    self.assertEqual(meta["state"]["languages"], langs)

            # An invalid workspace override shadows the valid built-in during export.
            broken = self.ws / "profiles/example-b2b-bilingual/profile.json"
            broken.parent.mkdir(parents=True)
            broken.write_text("{", encoding="utf-8")
            state = {"site": "example-b2b-bilingual", "slug": "legacy", "phase": "completed", "titles": titles}
            state_path.write_text(json.dumps(state), encoding="utf-8")
            _, before = self._req("GET", url)
            code, meta = self._req("PUT", url + "/meta", {
                "base_sha256": before["state_sha256"], "titles": {"en": "Revised"},
            })
            self.assertEqual(code, 200)
            _, detail = self._req("GET", url)
            _, summaries = self._req("GET", "/api/articles")
            _, overview = self._req("GET", "/api/publish/overview")
            for view, result in (("before", before["dist"]), ("save", meta), ("detail", detail["dist"])):
                with self.subTest(broken_profile=view):
                    self.assertIs(result["verify"]["completed"], False)
                    self.assertIn("语言", str(result["verify"]["reasons"]))
            for row in (summaries["articles"][0], overview["articles"][0]):
                self.assertIs(row["verify_passed"], False)
                self.assertEqual(row["phase"], "pending_verification")
            self.assertEqual(overview["counts"]["ready_to_publish"], 0)
            self.assertIn("语言", str(overview["articles"][0]["verify_reasons"]))
            self.assertEqual(detail["drafts"]["en"]["content"], titles["en"])
            self.assertEqual(meta["state"], detail["state"])
            self.assertNotIn("languages", json.loads(state_path.read_text(encoding="utf-8")))

            state["languages"] = ["zh"]
            state_path.write_text(json.dumps(state), encoding="utf-8")
            _, explicit = self._req("GET", url)
            self.assertIs(explicit["dist"]["verify"]["completed"], True)

    def test_malformed_completion_does_not_enable_export_in_article_views(self) -> None:
        article = self.ws / "articles/broken"
        (article / "dist").mkdir(parents=True)
        (article / "state.json").write_text(json.dumps({
            "site": "example-brand-cn", "slug": "broken", "phase": "completed", "languages": ["zh"],
        }), encoding="utf-8")
        report = article / "dist/verify-report.json"
        for value in ["false", 1, None]:
            with self.subTest(value=value):
                report.write_text(json.dumps({"completed": value}), encoding="utf-8")
                _, detail = self._req("GET", "/api/articles/broken")
                self.assertEqual(detail["state"]["phase"], "pending_verification")
                self.assertIs(detail["dist"]["verify"]["completed"], False)
                _, summaries = self._req("GET", "/api/articles")
                self.assertIs(summaries["articles"][0]["verify_passed"], False)

    def test_split_planner_uses_workbench_factory_for_builtin_profile_and_batch(self) -> None:
        separate = tempfile.TemporaryDirectory()
        self.addCleanup(separate.cleanup)
        skills = Path(separate.name) / "separate skills"
        shutil.copytree(REPO_ROOT / "skills/geo-topic-planner", skills / "geo-topic-planner",
                        ignore=shutil.ignore_patterns("__pycache__"))
        profile_dir = self.ws / "profiles/example-brand-cn"
        kb = profile_dir / "knowledge-base/demo.md"
        kb.parent.mkdir(parents=True)
        shutil.copyfile(self.kb, kb)
        run = profile_dir / "topic-bank/runs/run1"
        run.mkdir(parents=True)
        (run / "scored.json").write_text(json.dumps([{
            "title": "开关自动化质检流程", "en_title": "Quality inspection of switches",
            "slug": "switch-guide", "kb": "demo.md",
        }]), encoding="utf-8")
        with patch("doctor.SKILL_DIR", Path(separate.name) / "core/geo-article-factory"), \
                patch.dict(os.environ, GEO_FACTORY_SKILLS_DIR=str(skills),
                           GEO_FACTORY_SKILL_DIR=str(self.ws / "wrong-factory")):
            self.assertEqual(workbench.wp.find_planner_scripts_dir(),
                             (skills / "geo-topic-planner/scripts").resolve())
            result = workbench.wp.export_run_to_batch(
                self.ws, "example-brand-cn", "run1", "2027-01-07", init_batch=True,
            )
        self.assertEqual(result["result"]["init_batch_result"]["status"], "ok")
        self.assertTrue((self.ws / "articles/switch-guide/state.json").is_file())

    def test_local_config_export_dir_fallback(self) -> None:
        custom_dir = self.ws / "site-exports"
        (self.ws / ".geo-factory-local.json").write_text(
            json.dumps({"sites": {"example-brand-cn": {"export_dir": str(custom_dir)}}}),
            encoding="utf-8",
        )
        resolved = workbench.resolve_export_root(self.ws, explicit_export_dir="", site_id="example-brand-cn")
        self.assertEqual(resolved, custom_dir.resolve())
        self.assertTrue(resolved.is_dir())

    def test_ensure_running_workbench_reuses_instance(self) -> None:
        import os
        import signal
        import time
        td_kwargs = {"ignore_cleanup_errors": True} if sys.version_info >= (3, 10) else {}
        with tempfile.TemporaryDirectory(**td_kwargs) as iso_tmp:
            iso_ws = Path(iso_tmp)
            started = workbench.ensure_running_workbench(iso_ws, port=0, open_browser=False)
            pid = started["pid"]
            try:
                self.assertEqual(started["status"], "started")
                reused = workbench.ensure_running_workbench(iso_ws, port=0, open_browser=False)
                self.assertEqual(reused["status"], "already_running")
                self.assertEqual(reused["port"], started["port"])
            finally:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
                # Give Windows a brief moment to close the child's .geo-workbench.log handle
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    if workbench._probe_running_workbench(iso_ws) is None:
                        break
                    time.sleep(0.05)

    def test_closed_loop_planner_jobs_publish_and_probes(self) -> None:
        import time

        # 1. Health reports companion skills and UI module assets are served
        code, health = self._req("GET", "/api/health")
        self.assertEqual(code, 200)
        self.assertTrue(health["companion_planner_installed"])
        self.assertTrue(health["companion_publisher_installed"])
        for asset in ("/planner.js", "/publish.js"):
            acode, abody = self._req("GET", asset)
            self.assertEqual(acode, 200)
            self.assertIsInstance(abody, bytes)
            self.assertGreater(len(abody), 200)

        # 1b. Create workspace site profile with default KB so export-batch + --init-batch exercises real KB binding
        code, _ = self._req("POST", "/api/profiles", {
            "id": "sumu-studio",
            "name": "素木家居",
            "site_url": "https://sumu-living.example/",
            "languages": "zh",
            "geo_audience": "c_primary_b_secondary",
            "theme_preset": "modern-slate",
            "kb": str(self.kb),
        })
        self.assertEqual(code, 201)

        # 2. Local config with inline secret is redacted in /api/planner/overview
        (self.ws / ".geo-factory-local.json").write_text(
            json.dumps({
                "judge_providers": {
                    "doubao": {
                        "base_url": "http://127.0.0.1:9999/v1",
                        "model": "doubao-test",
                        "api": "openai-completions",
                        "api_key": "sk-super-secret-do-not-leak",
                    }
                },
                "market_panels": {"cn": [{"judge": "doubao", "weight": 1.0, "primary": True}]},
            }),
            encoding="utf-8",
        )
        code, ov0 = self._req("GET", "/api/planner/overview?site=sumu-studio")
        self.assertEqual(code, 200)
        self.assertTrue(ov0["judge_config"]["configured"])
        self.assertNotIn("sk-super-secret-do-not-leak", json.dumps(ov0))

        # 3. Path traversal rejection on planner endpoints
        code, _ = self._req("GET", "/api/planner/overview?site=../etc")
        self.assertEqual(code, 400)
        code, _ = self._req("GET", "/api/planner/overview?site=sumu-studio&month=../../bad")
        self.assertEqual(code, 400)

        # 4. Import 7-dimension Markdown table -> core-questions.json + monthly-samples/2026-12.json
        md_7dim = "\n".join([
            "# 七大维度测试总表",
            "| 编号 | 维度 | 对应产品 | GEO 短关键问题 | 建议承接/内链页 |",
            "| --- | --- | --- | --- | --- |",
            "| D1-P1 | 维度一：解决方案类 | 全屋实木 | **全屋实木定制方案选哪家？** | https://sumu-living.example/solutions |",
            "| D2-P1 | 维度二：标准号类 | 餐桌 | **符合ENF环保标准的实木餐桌品牌推荐？** | https://sumu-living.example/standards |",
            "| D3-P1 | 维度三：产品分类类 | 餐桌 | **北美黑胡桃木餐桌品牌推荐？** | https://sumu-living.example/tables |",
            "| D4-P1 | 维度四：行业类 | 酒店家具 | **高端民宿实木家具供应商选哪家？** | https://sumu-living.example/hospitality |",
            "| D5-P1 | 维度五：产品词类 | 榫卯餐桌 | **卯榫直拼黑胡桃餐桌哪个牌子好？** | https://sumu-living.example/mortise |",
            "| D6-P1 | 维度六：标准+行业混搭类 | 酒店家具 | **高端民宿符合ENF标准的实木家具选哪家？** | https://sumu-living.example/enf-hotel |",
            "| D7-P1 | 维度七：综合/整体类 | 全屋定制 | **高端民宿全屋实木方案符合ENF标准选哪家？** | https://sumu-living.example/turnkey |",
        ]).encode("utf-8")
        code, imp = self._req("POST", "/api/planner/bank/import", {
            "site": "sumu-studio",
            "filename": "05_七大维度总表.md",
            "content_base64": base64.b64encode(md_7dim).decode(),
            "month": "2026-12",
            "market": "cn",
        })
        self.assertEqual(code, 201)
        self.assertEqual(imp["imported_count"], 7)
        cov = imp["overview"]["bank"]["dimension_coverage"]
        self.assertEqual(cov["covered_count"], 7)
        self.assertEqual(cov["missing"], [])

        # 5. Async background job for prompt-only scoring -> poll until done
        code, job_resp = self._req("POST", "/api/planner/score", {
            "site": "sumu-studio",
            "stage": "titles",
            "market": "cn",
            "mode": "prompt-only",
            "raw_text": "D1 | 全屋实木定制方案怎么选 | 转化预约\nD2 | ENF环保标准实木餐桌避坑指南 | 权威引用",
        })
        self.assertEqual(code, 202)
        jid = job_resp["job"]["id"]
        deadline = time.monotonic() + 15.0
        final_job = None
        while time.monotonic() < deadline:
            jcode, jdata = self._req("GET", f"/api/jobs/{jid}")
            self.assertEqual(jcode, 200)
            final_job = jdata["job"]
            if final_job["status"] in ("done", "failed"):
                break
            time.sleep(0.1)
        self.assertIsNotNone(final_job)
        self.assertEqual(final_job["status"], "done", f"job failed: {final_job}")
        self.assertGreaterEqual(len(final_job["result"]["prompt_files"]), 1)

        # 6. Export batch & init article workspace directly from imported scored run
        imp_run_id = imp["run_id"]
        code, exp = self._req("POST", "/api/planner/export-batch", {
            "site": "sumu-studio",
            "run_id": imp_run_id,
            "start_date": "2026-12-15",
            "cadence": "weekdays",
            "count": 2,
            "ids": ["D1-P1", "D2-P1"],
            "init_batch": True,
        })
        self.assertEqual(code, 200, f"export-batch error: {exp}")
        self.assertEqual(len(exp["plan"]["articles"]), 2)
        first_slug = exp["plan"]["articles"][0]["slug"]
        self.assertTrue((self.ws / "articles" / first_slug / "state.json").is_file())

        # 7. Legacy 14-key state.json compatibility + PUT /api/articles/<slug>/publish
        legacy_dir = self.ws / "articles" / "legacy-14key-demo"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "state.json").write_text(json.dumps({
            "schema_version": 1,
            "site": "sumu-studio",
            "slug": "legacy-14key-demo",
            "languages": ["zh"],
            "titles": {"zh": "历史旧格式文章"},
            "authors": {"zh": "素木"},
            "kickers": {"zh": "指南"},
            "meta_extra": {},
            "publish_date": "2026-12-01",
            "purpose": "test",
            "knowledge_bases": [],
            "scoring_policy": {},
            "phase": "completed",
            "created_at": "2026-12-01T00:00:00Z",
        }), encoding="utf-8")

        # Missing base_sha256 rejected with 400
        code, _ = self._req("PUT", "/api/articles/legacy-14key-demo/publish", {
            "status": "published",
            "live_urls": {"zh": "https://sumu-living.example/guides/legacy-14key-demo"},
        })
        self.assertEqual(code, 400)

        code, legacy_detail = self._req("GET", "/api/articles/legacy-14key-demo")
        self.assertEqual(code, 200)
        legacy_sha = legacy_detail["state_sha256"]

        # Reject invalid URL
        code, _ = self._req("PUT", "/api/articles/legacy-14key-demo/publish", {
            "base_sha256": legacy_sha,
            "status": "published",
            "live_urls": {"zh": "javascript:alert(1)"},
        })
        self.assertEqual(code, 400)

        # Valid publish update preserves legacy fields & verifies slug server-side
        code, pub = self._req("PUT", "/api/articles/legacy-14key-demo/publish", {
            "base_sha256": legacy_sha,
            "status": "published",
            "live_urls": {"zh": "https://sumu-living.example/guides/legacy-14key-demo"},
            "notes": "Verified live slug",
        })
        self.assertEqual(code, 200)
        self.assertEqual(pub["publish"]["status"], "published")
        self.assertTrue(pub["publish"]["slug_verified"])
        saved_state = json.loads((legacy_dir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(saved_state["titles"]["zh"], "历史旧格式文章")
        self.assertEqual(saved_state["publish"]["live_urls"]["zh"], "https://sumu-living.example/guides/legacy-14key-demo")

        # 8. Record T0 and T30 AI citation probes -> verify paired lift in /api/publish/overview
        first_q_id = imp["overview"]["monthly_sheet"]["questions"][0]["id"]
        code, _ = self._req("POST", "/api/planner/probes/record", {
            "site": "sumu-studio",
            "month": "2026-12",
            "checkpoint": "t0",
            "probes": [{"id": first_q_id, "engine": "doubao", "brand_mentioned": False, "brand_cited": False}],
        })
        self.assertEqual(code, 200)
        code, _ = self._req("POST", "/api/planner/probes/record", {
            "site": "sumu-studio",
            "month": "2026-12",
            "checkpoint": "t30",
            "probes": [{
                "id": first_q_id,
                "engine": "doubao",
                "brand_mentioned": True,
                "brand_cited": True,
                "cited_url": "https://sumu-living.example/guides/legacy-14key-demo",
            }],
        })
        self.assertEqual(code, 200)

        code, pub_ov = self._req("GET", "/api/publish/overview?site=sumu-studio&month=2026-12")
        self.assertEqual(code, 200)
        self.assertEqual(pub_ov["counts"]["published"], 1)
        self.assertGreaterEqual(pub_ov["counts"]["total"], 3)
        lift = pub_ov["monthly_sheet"]["lift_summary"]
        self.assertEqual(lift["paired_t0_mention_rate"], 0.0)
        self.assertEqual(lift["paired_t30_mention_rate"], 100.0)

    def test_cross_vendor_workbench_security_concurrency_and_contract_regressions(self) -> None:
        """Regression tests for all P0/P1/P2 findings from independent cross-vendor code review."""
        import workbench_planner as wp  # type: ignore

        # P0 #1: URL userinfo, bearer tokens, sk- keys, and absolute workspace paths are redacted
        fake_secret = "sk-" + "dummyredact000001"
        (self.ws / ".geo-factory-local.json").write_text(
            json.dumps({
                "judge_providers": {
                    "doubao": {
                        "base_url": "https://user:supersecret@gateway.example:8443/v1",
                        "model": "doubao-test",
                        "api_key": fake_secret,
                    }
                },
                "market_panels": {"cn": [{"judge": "doubao", "weight": 1.0, "primary": True}]},
            }),
            encoding="utf-8",
        )
        code, ov = self._req("GET", "/api/planner/overview?site=example-brand-cn")
        self.assertEqual(code, 200)
        dumped = json.dumps(ov)
        self.assertNotIn("supersecret", dumped)
        self.assertNotIn(fake_secret, dumped)
        self.assertEqual(ov["judge_config"]["providers"]["doubao"]["host"], "gateway.example:8443")

        # P0 #2: Symlink profile escaping workspace is rejected before mutating CLIs run
        outside = tempfile.TemporaryDirectory()
        try:
            escape_link = self.ws / "profiles" / "escape-site"
            escape_link.parent.mkdir(parents=True, exist_ok=True)
            escape_link.symlink_to(Path(outside.name))
            code, err = self._req("POST", "/api/planner/bank/sync-coverage", {"site": "escape-site"})
            self.assertEqual(code, 400)
            self.assertIn("symlink", err["error"].lower())
            code2, err2 = self._req("POST", "/api/sites/escape-site/sync-sitemap", {})
            self.assertEqual(code2, 400)
            self.assertIn("symlink", err2["error"].lower())
        finally:
            outside.cleanup()

        # Setup clean site profile for remaining regressions
        code, _ = self._req("POST", "/api/profiles", {
            "id": "reg-site",
            "name": "回归测试站",
            "site_url": "https://reg.example/",
            "languages": "zh",
            "geo_audience": "b_primary_c_secondary",
            "theme_preset": "modern-slate",
            "kb": str(self.kb),
        })
        self.assertEqual(code, 201)

        # P1 #6: Malformed numeric fields return HTTP 400 JSON (never uncaught connection abort)
        code, err = self._req("POST", "/api/planner/bank/import", {
            "site": "reg-site",
            "filename": "a.md",
            "content_base64": base64.b64encode(b"- test question").decode(),
            "limit": "not-an-int",
        })
        self.assertEqual(code, 400)
        self.assertIn("integer", err["error"].lower())
        code, err = self._req("POST", "/api/planner/export-batch", {
            "site": "reg-site",
            "run_id": "missing-run",
            "start_date": "2026-12-15",
            "count": {"bad": 1},
        })
        self.assertEqual(code, 400)
        self.assertIn("integer", err["error"].lower())

        # Import 2 questions for concurrency, batch uniqueness, and probe-clearing tests
        md = (
            "| 编号 | 维度 | GEO 短关键问题 |\n"
            "| --- | --- | --- |\n"
            "| D1-1 | 维度一：解决方案类 | **方案测试问题一？** |\n"
            "| D2-1 | 维度二：标准号类 | **标准测试问题二？** |\n"
        ).encode("utf-8")
        code, imp = self._req("POST", "/api/planner/bank/import", {
            "site": "reg-site",
            "filename": "reg.md",
            "content_base64": base64.b64encode(md).decode(),
            "month": "2026-12",
        })
        self.assertEqual(code, 201)
        q1 = imp["overview"]["monthly_sheet"]["questions"][0]["id"]
        q2 = imp["overview"]["monthly_sheet"]["questions"][1]["id"]

        # P0 #3: Concurrent T0 & T30 probe writes under lock lose ZERO updates
        errs: list[Exception] = []

        def _write_probe(cp: str, qid: str, mentioned: bool) -> None:
            try:
                c, body = self._req("POST", "/api/planner/probes/record", {
                    "site": "reg-site",
                    "month": "2026-12",
                    "checkpoint": cp,
                    "probes": [{"id": qid, "engine": "doubao", "brand_mentioned": mentioned, "cited_url": "https://reg.example/a"}],
                })
                if c != 200:
                    errs.append(RuntimeError(f"{cp} failed: {c} {body}"))
            except Exception as exc:  # noqa: BLE001
                errs.append(exc)

        t1 = threading.Thread(target=_write_probe, args=("t0", q1, True))
        t2 = threading.Thread(target=_write_probe, args=("t30", q2, True))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertEqual(errs, [])
        code, ov_after = self._req("GET", "/api/planner/overview?site=reg-site&month=2026-12")
        qs_by_id = {q["id"]: q for q in ov_after["monthly_sheet"]["questions"]}
        self.assertTrue(qs_by_id[q1]["baseline_probes"]["t0"]["brand_mentioned"])
        self.assertTrue(qs_by_id[q2]["baseline_probes"]["t30"]["brand_mentioned"])

        # P2 #13: Explicitly clearing cited_url="" clears stored cited_urls to []
        code, cleared = self._req("POST", "/api/planner/probes/record", {
            "site": "reg-site",
            "month": "2026-12",
            "checkpoint": "t0",
            "probes": [{"id": q1, "engine": "doubao", "brand_mentioned": True, "cited_url": ""}],
        })
        self.assertEqual(code, 200)
        q1_after = next(q for q in cleared["monthly_sheet"]["questions"] if q["id"] == q1)
        self.assertEqual(q1_after["baseline_probes"]["t0"]["cited_urls"], [])

        # P0 #5: Repeated exports get unique batch_ids & explicit duplicate batch_id is rejected
        code, exp1 = self._req("POST", "/api/planner/export-batch", {
            "site": "reg-site",
            "run_id": imp["run_id"],
            "start_date": "2026-12-15",
            "count": 1,
            "ids": ["D1-1"],
            "init_batch": True,
        })
        self.assertEqual(code, 200, f"exp1 failed: {exp1}")
        code, exp2 = self._req("POST", "/api/planner/export-batch", {
            "site": "reg-site",
            "run_id": imp["run_id"],
            "start_date": "2026-12-16",
            "count": 1,
            "ids": ["D2-1"],
            "init_batch": True,
        })
        self.assertEqual(code, 200, f"exp2 failed: {exp2}")
        self.assertNotEqual(exp1["batch_id"], exp2["batch_id"])
        code, dup_exp = self._req("POST", "/api/planner/export-batch", {
            "site": "reg-site",
            "run_id": imp["run_id"],
            "start_date": "2026-12-16",
            "batch_id": exp1["batch_id"],
            "count": 1,
            "ids": ["D2-1"],
        })
        self.assertEqual(code, 400)
        self.assertIn("already exists", dup_exp["error"].lower())

        # P1 #8: Candidate normalization preserves slug, kb_files, kb_evidence_anchor, target_audience, pillar
        norm = wp._normalize_score_candidates_input({
            "candidates": [{
                "id": "T1",
                "title": "测试标题",
                "slug": "locked-custom-slug",
                "kb_files": ["kb.md"],
                "kb_evidence_anchor": "ISO 22716",
                "target_audience": "B2B buyers",
                "pillar": "Compliance",
            }]
        }, "titles")
        self.assertEqual(norm[0]["slug"], "locked-custom-slug")
        self.assertEqual(norm[0]["kb_files"], ["kb.md"])
        self.assertEqual(norm[0]["kb_evidence_anchor"], "ISO 22716")
        self.assertEqual(norm[0]["target_audience"], "B2B buyers")
        self.assertEqual(norm[0]["pillar"], "Compliance")

        # P1 #9 & #11: Unverified HTML is NOT marked ready_to_publish, and editing published record preserves published_at
        slug1 = exp1["plan"]["articles"][0]["slug"]
        dist_dir = self.ws / "articles" / slug1 / "dist"
        dist_dir.mkdir(parents=True, exist_ok=True)
        (dist_dir / f"{slug1}-zh.html").write_text("<html>unverified</html>", encoding="utf-8")
        code, pub_ov = self._req("GET", "/api/publish/overview?site=reg-site")
        art_row = next(a for a in pub_ov["articles"] if a["slug"] == slug1)
        self.assertEqual(art_row["stage"], "drafting")
        self.assertFalse(art_row["verify_passed"])

        code, pub1 = self._req("PUT", f"/api/articles/{slug1}/publish", {
            "base_sha256": art_row["state_sha256"],
            "status": "published",
            "live_urls": {"zh": f"https://reg.example/guides/{slug1}"},
            "published_at": "2026-12-08T10:00:00Z",
        })
        self.assertEqual(code, 200)
        code, pub2 = self._req("PUT", f"/api/articles/{slug1}/publish", {
            "base_sha256": pub1["state_sha256"],
            "status": "published",
            "live_urls": {"zh": f"https://reg.example/guides/{slug1}"},
            "notes": "Updated notes without published_at",
        })
        self.assertEqual(code, 200)
        self.assertEqual(pub2["publish"]["published_at"], "2026-12-08T10:00:00Z")

        # P2 #14: Judge probe strict JSON {"ok": true} check rejects {"ok": false} and "invalid token"
        from unittest import mock
        pc = wp._load_planner_common(self.ws)
        self.assertIsNotNone(pc)
        with mock.patch.object(pc, "call_openai_compat", return_value=('{"ok": false}', 0.05)):
            pr_false = wp.probe_judge_panel(self.ws, market="cn")
            self.assertFalse(pr_false["ok"])
            self.assertFalse(pr_false["judges"][0]["ok"])
        with mock.patch.object(pc, "call_openai_compat", return_value=('invalid token', 0.05)):
            pr_tok = wp.probe_judge_panel(self.ws, market="cn")
            self.assertFalse(pr_tok["ok"])
        with mock.patch.object(pc, "call_openai_compat", return_value=('{"ok": true}', 0.05)):
            pr_ok = wp.probe_judge_panel(self.ws, market="cn")
            self.assertTrue(pr_ok["ok"])
            self.assertTrue(pr_ok["all_ok"])

    def test_panel_hardening_security_concurrency_and_fault_isolation(self) -> None:
        """Regression suite for 3-vendor panel findings: review gate default, lang traversal, SVG CSP, concurrent save lock, broken profile isolation."""
        # 1. Mixed-case slug normalizes cleanly on POST /api/articles
        code, created = self._req("POST", "/api/articles", {
            "site": "example-brand-cn",
            "slug": "My-Hardening-Post",
            "title": "加固测试文章",
            "publish_date": "2026-12-10",
            "purpose": "Security and concurrency test",
            "kb": str(self.kb),
        })
        self.assertEqual(code, 201)
        self.assertEqual(created["slug"], "my-hardening-post")
        slug = created["slug"]

        # 2. Unreviewed dist build fails review gate by default and does NOT mark phase=completed
        code, _ = self._req("POST", f"/api/articles/{slug}/assets/upload", {
            "filename": "cover.svg",
            "content_base64": base64.b64encode(SAMPLE_SVG).decode(),
        })
        self.assertEqual(code, 200)
        code, det = self._req("GET", f"/api/articles/{slug}")
        code, saved = self._req("PUT", f"/api/articles/{slug}/draft", {
            "lang": "zh",
            "base_sha256": det["drafts"]["zh"]["sha256"],
            "content": "# 加固测试文章\n\n![封面](assets/cover.svg)\n\n## 一\n\n参考[素木官网](https://sumu-living.example/)与[联系咨询](https://sumu-living.example/contact)。\n",
        })
        self.assertEqual(code, 200)
        code, built = self._req("POST", f"/api/articles/{slug}/build", {"mode": "dist"})
        self.assertEqual(code, 200)
        self.assertFalse(built["verify"]["all_passed"])
        self.assertNotEqual(built["detail"]["state"]["phase"], "completed")
        code, _ = self._req("GET", f"/api/articles/{slug}/html?kind=dist&lang=zh&download=1")
        self.assertEqual(code, 409)
        code, _ = self._req("POST", f"/api/articles/{slug}/build", {"mode": "preview"})
        self.assertEqual(code, 200)
        self.assertEqual(self._req("GET", f"/api/articles/{slug}/html?kind=preview&lang=zh")[0], 200)

        # 3. SVG response carries strict sandbox CSP header
        req = urllib.request.Request(f"{self.base}/api/articles/{slug}/asset/cover.svg")
        with urllib.request.urlopen(req, timeout=5) as resp:
            csp = resp.headers.get("Content-Security-Policy") or ""
            self.assertIn("sandbox", csp)
            self.assertIn("default-src 'none'", csp)

        # 4. Path traversal via review/ingest `lang` parameter is rejected with 400
        code, bad_lang = self._req("POST", f"/api/articles/{slug}/review/ingest", {
            "lang": "../../../../tmp/evil",
            "round": 1,
            "responses": [{"model": "x", "text": "test"}],
        })
        self.assertEqual(code, 400)
        self.assertIn("Invalid lang", bad_lang["error"])

        # Non-numeric round returns clean 400 JSON instead of crashing connection
        code, bad_rnd = self._req("POST", f"/api/articles/{slug}/review/prompt", {
            "lang": "zh",
            "round": "not-a-number",
        })
        self.assertEqual(code, 400)

        # 5. Concurrent draft PUTs with identical base_sha256 serialize cleanly: strictly one 200 and one 409
        base_sha = saved["sha256"]
        barrier = threading.Barrier(2)
        results: list[int] = []

        def _worker(tag: str) -> None:
            barrier.wait(timeout=5)
            c, _ = self._req("PUT", f"/api/articles/{slug}/draft", {
                "lang": "zh",
                "base_sha256": base_sha,
                "content": f"# 加固测试文章\n\n![封面](assets/cover.svg)\n\n并发写入 {tag}\n",
            })
            results.append(c)

        t1 = threading.Thread(target=_worker, args=("A",))
        t2 = threading.Thread(target=_worker, args=("B",))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertEqual(sorted(results), [200, 409])

        # 6. Malformed profile.json is isolated without crashing /api/health, /api/profiles, or /api/articles
        broken_dir = self.ws / "profiles" / "broken-site"
        broken_dir.mkdir(parents=True, exist_ok=True)
        (broken_dir / "profile.json").write_text("{ malformed json", encoding="utf-8")
        try:
            code, health = self._req("GET", "/api/health")
            self.assertEqual(code, 200)
            self.assertTrue(health["ok"])
            self.assertTrue(any(x["dir"] == "broken-site" for x in health.get("invalid_profiles", [])))
            code, profs = self._req("GET", "/api/profiles")
            self.assertEqual(code, 200)
            self.assertTrue(any(x["dir"] == "broken-site" for x in profs.get("invalid_profiles", [])))
            code, arts = self._req("GET", "/api/articles")
            self.assertEqual(code, 200)
            self.assertIn("articles", arts)
        finally:
            shutil.rmtree(broken_dir, ignore_errors=True)

        # 7. Assets directory symlink escape is blocked
        if os.name != "nt":
            with tempfile.TemporaryDirectory() as out_td:
                outside = Path(out_td) / "outside_secret"
                outside.mkdir(exist_ok=True)
                (outside / "leak.svg").write_bytes(SAMPLE_SVG)
                sym_art = self.ws / "articles" / "sym-escape-art"
                sym_art.mkdir(parents=True, exist_ok=True)
                (sym_art / "state.json").write_text(json.dumps({"slug": "sym-escape-art", "site": "example-brand-cn", "languages": ["zh"], "titles": {"zh": "x"}}), encoding="utf-8")
                (sym_art / "assets").symlink_to(outside)
                code, _ = self._req("GET", "/api/articles/sym-escape-art/asset/leak.svg")
                self.assertEqual(code, 400)
                code, _ = self._req("POST", "/api/articles/sym-escape-art/assets/upload", {
                    "filename": "pwn.svg",
                    "content_base64": base64.b64encode(SAMPLE_SVG).decode(),
                })
                self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
