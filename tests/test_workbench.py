#!/usr/bin/env python3
"""Automated API, profile management, KB picker upload, security, optimistic-lock, and build tests for workbench.py."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "geo-article-factory" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import workbench  # type: ignore  # noqa: E402

SAMPLE_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 240" width="640" height="240">'
    b'<rect width="640" height="240" fill="#F6F5EC"/>'
    b'<text x="320" y="130" text-anchor="middle" font-size="22" fill="#2A2C21">Workbench Test</text>'
    b"</svg>"
)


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

        # 5. Create a brand-new site profile via POST /api/profiles pointing to the uploaded .md KB
        code, created_prof = self._req("POST", "/api/profiles", {
            "id": "aurora-laser",
            "name": "极光激光设备",
            "site_url": "https://aurora-laser.example/",
            "languages": "zh",
            "theme_preset": "modern-slate",
            "kb": uploaded["path"],
        })
        self.assertEqual(code, 201)
        self.assertEqual(created_prof["created"]["profile_id"], "aurora-laser")
        aurora = next(p for p in created_prof["profiles"] if p["id"] == "aurora-laser")
        self.assertIn("https://aurora-laser.example/products", aurora["verified_links"])
        self.assertIn("https://aurora-laser.example/quote", aurora["verified_links"])

        # 6. /api/profiles includes default_kb_info with filename & mtime
        code, plist2 = self._req("GET", "/api/profiles")
        self.assertEqual(code, 200)
        aurora2 = next(p for p in plist2["profiles"] if p["id"] == "aurora-laser")
        self.assertTrue(aurora2["default_kb_info"]["exists"])
        self.assertEqual(aurora2["default_kb_info"]["name"], "极光激光知识库.md")
        self.assertTrue(bool(aurora2["default_kb_info"]["mtime"]))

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

        # 7. Manual blind review prompt + ingest
        code, rp = self._req("POST", "/api/articles/wb-e2e-sumu/review/prompt", {"lang": "zh", "round": 1})
        self.assertEqual(code, 200)
        self.assertIn("Locked Fact Sheet", rp["prompt"])

        code, ing = self._req("POST", "/api/articles/wb-e2e-sumu/review/ingest", {
            "lang": "zh",
            "round": 1,
            "review_mode": "multi_vendor",
            "responses": [
                {"model": "vendor-a", "text": '```json\n{"total_score": 88, "scores": {"factual_fidelity": 24, "geo_extractability": 26, "conversion_clarity": 21, "operator_clarity": 17}, "p0_blockers": [], "p1_improvements": []}\n```'},
                {"model": "vendor-b", "text": '```json\n{"total_score": 86, "scores": {"factual_fidelity": 23, "geo_extractability": 25, "conversion_clarity": 21, "operator_clarity": 17}, "p0_blockers": [], "p1_improvements": []}\n```'},
            ],
        })
        self.assertEqual(code, 200)
        self.assertEqual(ing["summary"]["decision"], "pass_target_85")

        # 8. Build dist + verify contract + download HTML
        code, built = self._req("POST", "/api/articles/wb-e2e-sumu/build", {"mode": "dist"})
        self.assertEqual(code, 200)
        self.assertTrue(built["verify"]["all_passed"])
        self.assertEqual(built["detail"]["state"]["phase"], "completed")

        code, html_bytes = self._req("GET", "/api/articles/wb-e2e-sumu/html?kind=dist&lang=zh&download=1")
        self.assertEqual(code, 200)
        self.assertIn(b"data:image/webp;base64,", html_bytes)
        self.assertIn(b"sumu-article", html_bytes)

        # 9. Export compiled formal HTML folder (HTML only, filtered by site)
        code, bad_site = self._req("POST", "/api/export-html-folder", {"site": "../escape"})
        self.assertEqual(code, 400)
        self.assertIn("Invalid site filter", bad_site["error"])

        code, exp = self._req("POST", "/api/export-html-folder", {"site": "example-brand-cn"})
        self.assertEqual(code, 200)
        self.assertTrue(exp["ok"])
        self.assertEqual(exp["count"], 1)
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
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as iso_tmp:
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


if __name__ == "__main__":
    unittest.main()
