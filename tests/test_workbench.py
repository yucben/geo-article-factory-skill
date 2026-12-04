#!/usr/bin/env python3
"""Automated API, security, optimistic-lock, title-bank, upload, and build tests for workbench.py."""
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
        self.srv, self.token = workbench.create_server(self.ws, port=0)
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
        code, _ = self._req("POST", "/api/articles", {"site": "daohe"}, headers={"X-Workbench-Token": ""})
        self.assertEqual(code, 403)
        # Cross-origin write -> 403
        code, _ = self._req("POST", "/api/articles", {"site": "daohe"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(code, 403)
        # Path traversal slugs -> rejected (400 or 404, never 200)
        code, _ = self._req("GET", "/api/articles/..%2F..%2Fetc")
        self.assertIn(code, (400, 404))
        code, _ = self._req("GET", "/api/articles/..")
        self.assertEqual(code, 400)

    def test_full_lifecycle_optimistic_lock_upload_build_and_download(self) -> None:
        # 1. Health & cold-start empty list
        code, health = self._req("GET", "/api/health")
        self.assertEqual(code, 200)
        self.assertTrue(health["ok"])
        self.assertEqual(health["articles_count"], 0)

        # 2. CSV title bank parse
        csv_raw = "排名,GEO 规划标题,核心目的,执行状态,English Title\n1,《测试草本洗护》,AI 引用,未开始,Herbal Care Test\n".encode("utf-8")
        code, bank = self._req("POST", "/api/title-bank/parse", {
            "filename": "plan.csv",
            "content_base64": base64.b64encode(csv_raw).decode(),
        })
        self.assertEqual(code, 200)
        self.assertEqual(bank["count"], 1)
        self.assertEqual(bank["items"][0]["title"], "测试草本洗护")

        # 3. Create article
        code, created = self._req("POST", "/api/articles", {
            "site": "daohe",
            "slug": "wb-e2e-daohe",
            "title": "测试草本洗护指南",
            "publish_date": "2026-12-04",
            "purpose": "AI citation and trial inquiry",
            "kb": str(self.kb),
        })
        self.assertEqual(code, 201)
        self.assertEqual(created["slug"], "wb-e2e-daohe")
        base_sha = created["drafts"]["zh"]["sha256"]

        # 4. Save draft (succeeds with matching sha256)
        md_v1 = (
            "# 测试草本洗护指南\n\n导语直陈要点。\n\n"
            "![流程图](assets/cover.webp \"图 1：流程\")\n\n"
            "## 第一节\n\n正文一。\n\n## 第二节\n\n正文二。\n\n## 第三节\n\n正文三。\n\n"
            "> [!CTA]\n> ### 合作咨询\n> 欢迎联系。\n> - [前往官网咨询](https://daohefashion.com/contact)\n"
        )
        code, saved = self._req("PUT", "/api/articles/wb-e2e-daohe/draft", {
            "lang": "zh",
            "content": md_v1,
            "base_sha256": base_sha,
        })
        self.assertEqual(code, 200)
        v1_sha = saved["sha256"]

        # 5. Simulate background Agent modifying file -> stale save MUST return 409 Conflict
        draft_file = self.ws / "articles" / "wb-e2e-daohe" / "draft.zh.md"
        draft_file.write_text(md_v1 + "\n<!-- agent update -->\n", encoding="utf-8")
        code, conflict = self._req("PUT", "/api/articles/wb-e2e-daohe/draft", {
            "lang": "zh",
            "content": md_v1 + "\nuser stale edit\n",
            "base_sha256": v1_sha,
        })
        self.assertEqual(code, 409)
        self.assertEqual(conflict["code"], "conflict")
        # Original Agent edit must remain intact!
        self.assertIn("agent update", draft_file.read_text(encoding="utf-8"))

        # 6. Register slot in manifest, then upload SVG to slot -> auto-syncs draft.zh.md from cover.webp -> cover.svg
        code, detail = self._req("GET", "/api/articles/wb-e2e-daohe")
        code, _ = self._req("PUT", "/api/articles/wb-e2e-daohe/manifest", {
            "base_sha256": detail["manifest_sha256"],
            "images": [{"id": "cover", "file": "cover.webp", "role": "cover", "alt_zh": "流程图"}],
        })
        self.assertEqual(code, 200)

        code, up = self._req("POST", "/api/articles/wb-e2e-daohe/assets/upload", {
            "filename": "my diagram.svg",
            "slot_id": "cover",
            "content_base64": base64.b64encode(SAMPLE_SVG).decode(),
        })
        self.assertEqual(code, 200)
        self.assertEqual(up["file"], "cover.svg")
        self.assertIn("assets/cover.svg", draft_file.read_text(encoding="utf-8"))

        # 7. Manual blind review prompt + ingest
        code, rp = self._req("POST", "/api/articles/wb-e2e-daohe/review/prompt", {"lang": "zh", "round": 1})
        self.assertEqual(code, 200)
        self.assertIn("Locked Fact Sheet", rp["prompt"])

        code, ing = self._req("POST", "/api/articles/wb-e2e-daohe/review/ingest", {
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

        # 8. Build dist + verify CMS contract + download HTML
        code, built = self._req("POST", "/api/articles/wb-e2e-daohe/build", {"mode": "dist"})
        self.assertEqual(code, 200)
        self.assertTrue(built["verify"]["all_passed"])
        self.assertEqual(built["detail"]["state"]["phase"], "completed")

        code, html_bytes = self._req("GET", "/api/articles/wb-e2e-daohe/html?kind=dist&lang=zh&download=1")
        self.assertEqual(code, 200)
        self.assertIn(b"data:image/webp;base64,", html_bytes)


if __name__ == "__main__":
    unittest.main()
