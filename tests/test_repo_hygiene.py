#!/usr/bin/env python3
"""Cross-agent packaging, cross-OS UTF-8 resilience, clean-room install, and doc/CI hygiene tests."""
from __future__ import annotations

import ast
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_ROOT = REPO_ROOT / "skills"
GEO_SKILL = SKILLS_ROOT / "geo-article-factory"
SETUP_SKILL = SKILLS_ROOT / "setup-geo-factory-skill"
SCRIPTS = GEO_SKILL / "scripts"
WORKBENCH_SCRIPTS = SKILLS_ROOT / "geo-workbench" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import runtime_env  # noqa: E402
from runtime_env import detached_popen_kwargs, parse_node_version  # noqa: E402
import doctor  # noqa: E402
import verify_html  # noqa: E402
import version_check  # noqa: E402


class RepoHygieneAndCompatTests(unittest.TestCase):
    def test_agentskills_frontmatter_contract(self) -> None:
        skill_files = sorted(SKILLS_ROOT.glob("*/SKILL.md"))
        self.assertGreaterEqual(len(skill_files), 3)
        for sf in skill_files:
            txt = sf.read_text(encoding="utf-8")
            m = re.match(r"^---\n(.*?)\n---\n", txt, re.S)
            self.assertIsNotNone(m, f"Missing YAML frontmatter in {sf}")
            fm = m.group(1)

            name_m = re.search(r"^name:\s*(.+)$", fm, re.M)
            self.assertIsNotNone(name_m, f"Missing name in {sf}")
            name = name_m.group(1).strip()
            self.assertEqual(name, sf.parent.name, f"name must match folder name in {sf}")
            self.assertRegex(name, r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")

            desc_m = re.search(r"^description:\s*(.+?)(?=\n[a-zA-Z0-9_-]+:|\Z)", fm, re.M | re.S)
            self.assertIsNotNone(desc_m, f"Missing description in {sf}")
            desc_val = re.sub(r"\s+", " ", desc_m.group(1).lstrip(">|- ")).strip()
            self.assertGreater(len(desc_val), 20)
            self.assertLessEqual(len(desc_val), 1024)

            compat_m = re.search(r"^compatibility:\s*(.+?)(?=\n[a-zA-Z0-9_-]+:|\Z)", fm, re.M | re.S)
            self.assertIsNotNone(compat_m, f"Missing compatibility field in {sf}")
            compat_val = re.sub(r"\s+", " ", compat_m.group(1).lstrip(">|- ")).strip()
            self.assertGreater(len(compat_val), 10)
            self.assertLessEqual(len(compat_val), 500)

        # geo-cms-publisher must remain host-agnostic in its discovery description
        pub_txt = (SKILLS_ROOT / "geo-cms-publisher" / "SKILL.md").read_text(encoding="utf-8")
        pub_fm = re.match(r"^---\n(.*?)\n---\n", pub_txt, re.S).group(1)
        self.assertIn("Host-agnostic", pub_fm)

    def test_claude_plugin_manifests_valid(self) -> None:
        plugin_path = REPO_ROOT / ".claude-plugin" / "plugin.json"
        market_path = REPO_ROOT / ".claude-plugin" / "marketplace.json"
        self.assertTrue(plugin_path.is_file())
        self.assertTrue(market_path.is_file())

        plugin = json.loads(plugin_path.read_text(encoding="utf-8"))
        self.assertEqual(plugin.get("name"), "geo-article-factory")
        skills_rel = plugin.get("skills", "")
        self.assertTrue((REPO_ROOT / skills_rel).is_dir())

        market = json.loads(market_path.read_text(encoding="utf-8"))
        self.assertTrue(market.get("plugins"))
        self.assertEqual(market["plugins"][0].get("name"), "geo-article-factory")

        # .geo-factory-local.json (which may hold private hooks/judge endpoints) must be gitignored
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".geo-factory-local.json", gitignore)

    def test_docs_links_and_prompts_not_stale(self) -> None:
        docs = [
            REPO_ROOT / "README.md",
            REPO_ROOT / "README_EN.md",
            REPO_ROOT / "prompts" / "install-and-adapt-prompt-zh.txt",
            REPO_ROOT / "prompts" / "install-and-adapt-prompt-en.txt",
            SETUP_SKILL / "SKILL.md",
            GEO_SKILL / "SKILL.md",
            GEO_SKILL / "references" / "installation-and-hosts.md",
            GEO_SKILL / "references" / "site-profiles.md",
            GEO_SKILL / "references" / "geo-rubric.md",
            GEO_SKILL / "references" / "visuals-and-svg.md",
            SKILLS_ROOT / "geo-cms-publisher" / "SKILL.md",
            SKILLS_ROOT / "geo-workbench" / "SKILL.md",
            SKILLS_ROOT / "geo-topic-planner" / "SKILL.md",
            SKILLS_ROOT / "geo-topic-planner" / "references" / "seven-dimensions.md",
            SKILLS_ROOT / "geo-topic-planner" / "references" / "scoring-rubrics.md",
            SKILLS_ROOT / "geo-topic-planner" / "references" / "gateway-and-providers.md",
        ]
        skill_md = (GEO_SKILL / "SKILL.md").read_text(encoding="utf-8")
        for f in docs:
            self.assertTrue(f.is_file(), f"Missing doc {f}")
            txt = f.read_text(encoding="utf-8")
            # No stale pointer to removed SKILL.md section
            if "First-Time Installation & Host Adaptation" in txt:
                self.assertIn("First-Time Installation & Host Adaptation", skill_md, f"Stale section pointer in {f}")
            # Verify all relative markdown links resolve to real files
            for m in re.finditer(r"\[[^\]]+\]\(([^)]+)\)", txt):
                target = m.group(1).strip()
                if target.startswith(("http://", "https://", "#", "mailto:")):
                    continue
                resolved = (f.parent / target.split("#")[0]).resolve()
                self.assertTrue(resolved.exists(), f"Broken link {target!r} in {f}")

    def test_install_and_upgrade_instructions_require_all_five_skills(self):
        hosts = (GEO_SKILL / "references/installation-and-hosts.md").read_text(encoding="utf-8")
        for lang, readme in (("zh", "README.md"), ("en", "README_EN.md")):
            prompt = (REPO_ROOT / f"prompts/install-and-adapt-prompt-{lang}.txt").read_text(encoding="utf-8")
            self.assertIn(prompt, (REPO_ROOT / readme).read_text(encoding="utf-8"))
            self.assertIn(prompt, hosts)
            for required in ("references/installation-and-hosts.md", "doctor.py", "installation_complete=true",
                             "skills/setup-geo-factory-skill", "skills/geo-topic-planner", "skills/geo-article-factory",
                             "skills/geo-cms-publisher", "skills/anti-defensive-copy", "yucben/anti-defensive-copy-skill"):
                self.assertIn(required, prompt)
            self.assertNotRegex(prompt.lower(), r"可选|optional")
        upgrade = version_check._build_update_commands(version_check.DEFAULT_REPO, "2.4.0", "2.3.0")
        for command in upgrade.values():
            self.assertIn("yucben/anti-defensive-copy-skill", command)
        self.assertIn("installation_complete=true", upgrade["agent_prompt"])
        for old in ("2.3.0", "2.4.0", ""):
            self.assertEqual(version_check._build_update_commands(version_check.DEFAULT_REPO, old, "2.4.0"), {})

    def test_guided_setup_samples_work_without_site_or_user_files(self) -> None:
        for lang in ("zh", "en"):
            with self.subTest(lang=lang), tempfile.TemporaryDirectory() as td:
                workspace = Path(td)
                sample = SETUP_SKILL / "assets" / f"example.{lang}.md"
                preview = workspace / f"geo-example.{lang}.html"
                title = sample.read_text(encoding="utf-8").splitlines()[0].removeprefix("# ")
                proc = subprocess.run(
                    [sys.executable, str(SCRIPTS / "convert_md_to_html.py"),
                     "--workspace", str(workspace), "--md", str(sample), "--lang", lang,
                     "--kicker", "GEO Factory · Demo", "--out", str(preview)],
                    cwd=GEO_SKILL, capture_output=True, text=True, encoding="utf-8", timeout=60,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                result = json.loads(proc.stdout)
                self.assertTrue(result["passed"])
                self.assertEqual(result["lang"], lang)
                self.assertGreater(result["table_count"], 0)
                self.assertEqual(result["external_link_count"], 0)
                self.assertIn(title, preview.read_text(encoding="utf-8"))
                self.assertEqual(list(workspace.iterdir()), [preview])

    def test_guided_setup_starts_the_four_stage_topic_sop_after_profile(self) -> None:
        setup_text = SETUP_SKILL.joinpath("SKILL.md").read_text(encoding="utf-8")
        self.assertIn("## 首轮 GEO 选题规划", setup_text)
        self.assertIn("整理 100 个 GEO 关键短问题，然后停下来", setup_text)
        self.assertIn("恰好 100 个短问题", setup_text)
        self.assertIn("GEO 对象", setup_text)
        self.assertIn("C端`、`B端`、`主B辅C`、`主C辅B", setup_text)
        self.assertIn("按阶段收集信息", setup_text)
        self.assertIn("示例预览完成后继续进入“接入自己的业务”", setup_text)
        self.assertIn("不要停在“要不要用自己的资料试一篇”这类选择题", setup_text)
        self.assertNotIn("环境可用时先给一篇本地示例，再问“要用你自己的资料试一篇吗？”", setup_text)
        self.assertIn("评分得到 Top 20 后沉淀核心短问题词库", setup_text)
        self.assertIn("100 个 GEO 标题和 `AI 引用定位 + 转化意图`", setup_text)
        self.assertIn("最终给用户 20 条结果", setup_text)

        workbench_html = (WORKBENCH_SCRIPTS / "workbench_ui" / "index.html").read_text(encoding="utf-8")
        workbench_js = (WORKBENCH_SCRIPTS / "workbench_ui" / "app.js").read_text(encoding="utf-8")
        planner_js = (WORKBENCH_SCRIPTS / "workbench_ui" / "planner.js").read_text(encoding="utf-8")
        planner_py = (WORKBENCH_SCRIPTS / "workbench_planner.py").read_text(encoding="utf-8")
        self.assertIn('id="profGeoAudience" required', workbench_html)
        for audience in ("c", "b", "b_primary_c_secondary", "c_primary_b_secondary"):
            self.assertIn(f'value="{audience}"', workbench_html)
        self.assertIn("geo_audience: $('#profGeoAudience').value", workbench_js)
        self.assertIn('id="plannerTopK" value="20"', workbench_html)
        self.assertIn("value || 20", planner_js)
        self.assertIn("GEO 标题：", planner_js)
        self.assertIn("AI 引用定位 + 转化意图", planner_js)
        self.assertIn("limit: int = 20", planner_py)
        self.assertIn("parse_bounded_int(payload.get(\"top_k\"), 20", planner_py)

        planner_text = (SKILLS_ROOT / "geo-topic-planner" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("### First planning sprint", planner_text)
        self.assertIn("exactly 100 grounded GEO short questions", planner_text)
        self.assertIn("中文控制在 **6–24 个汉字**", planner_text)
        self.assertIn("`question` 字段只写真实用户会直接输入搜索框的一句话", planner_text)
        self.assertIn("`target_audience`、`kb_files`、`kb_evidence_anchor`", planner_text)
        self.assertIn("问题、目标和证据不能拼成一行长文案", planner_text)
        self.assertIn("头皮抗衰和普通头疗有什么区别", planner_text)
        self.assertIn("立即进入 AI 评审团配置", planner_text)
        self.assertIn("100 个短问题已确认，接下来配置 AI 评审团", planner_text)
        self.assertIn("Do not score or turn them into titles", planner_text)
        self.assertIn("ask which AI judges", planner_text)
        self.assertIn("Top 20", planner_text)

    def test_ci_matrix_and_package_scripts_cross_os(self) -> None:
        ci_txt = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for runner in ("ubuntu-latest", "macos-latest", "windows-latest"):
            self.assertIn(runner, ci_txt)
        # Dynamic py_compile glob covers all scripts automatically
        self.assertIn("glob('*.py')", ci_txt)
        self.assertIn("scripts/*.mjs", ci_txt)

        pkg = json.loads((REPO_ROOT / "package.json").read_text(encoding="utf-8"))
        for name, cmd in (pkg.get("scripts") or {}).items():
            self.assertNotIn("python3", cmd, f"package.json script {name!r} should use cross-OS run_py.mjs, not hardcoded python3")

    def test_doctor_and_cleanroom_standalone_skill_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            standalone = root / "isolated_skills" / "geo-article-factory"
            shutil.copytree(
                GEO_SKILL,
                standalone,
                ignore=shutil.ignore_patterns("node_modules", "__pycache__"),
            )
            ws = root / "workspace"
            ws.mkdir()

            clean_env = dict(os.environ)
            clean_env.pop("GEO_FACTORY_NODE_PKG", None)
            clean_env.pop("NODE_PATH", None)

            # 1. doctor.py reports missing sharp/markdown-it cleanly with exact skill_dir install command
            proc = subprocess.run(
                [sys.executable, str(standalone / "scripts" / "doctor.py"), "--workspace", str(ws), "--write-local"],
                cwd=str(ws),
                env=clean_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            data = json.loads(proc.stdout)
            self.assertEqual(Path(data["skill_dir"]).resolve(), standalone.resolve())
            self.assertFalse(data["node"]["sharp_ok"])
            self.assertIn(str(standalone.resolve()), data["node"]["install_cmd"])
            self.assertTrue((ws / ".geo-factory-local.json").is_file())

            # 2. doctor.py refuses to overwrite a malformed .geo-factory-local.json
            bad_cfg = ws / ".geo-factory-local.json"
            bad_cfg.write_text("{ malformed json", encoding="utf-8")
            bad_proc = subprocess.run(
                [sys.executable, str(standalone / "scripts" / "doctor.py"), "--workspace", str(ws), "--write-local"],
                cwd=str(ws),
                env=clean_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertNotEqual(bad_proc.returncode, 0)
            bad_data = json.loads(bad_proc.stdout)
            self.assertIn("Refusing to overwrite malformed", bad_data.get("local_config_error", ""))
            self.assertEqual(bad_cfg.read_text(encoding="utf-8"), "{ malformed json")

            # 3. build_html.mjs missing-dep error must point to the standalone skill dir, never "skill repo root"
            node_bin = shutil.which("node")
            if node_bin:
                b_proc = subprocess.run(
                    [node_bin, str(standalone / "scripts" / "build_html.mjs"), "--article-dir", str(ws)],
                    cwd=str(ws),
                    env=clean_env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                self.assertNotEqual(b_proc.returncode, 0)
                m_prefix = re.search(r'npm --prefix "([^"]+)"', b_proc.stderr)
                self.assertIsNotNone(m_prefix, f"Expected npm --prefix hint in stderr: {b_proc.stderr}")
                self.assertEqual(Path(m_prefix.group(1)).resolve(), standalone.resolve())
                self.assertNotIn("skill repo root", b_proc.stderr)

    def test_cp1252_console_utf8_resilience(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "中文工作区"
            ws.mkdir()
            kb = ws / "知识库.md"
            kb.write_text("# 品牌知识库\n\n官网：https://example.com/guide/\n", encoding="utf-8")

            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "cp1252"
            env["PYTHONUTF8"] = "0"

            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "init_profile.py"),
                    "--workspace", str(ws),
                    "--id", "cn-brand",
                    "--name", "中文品牌•旗舰",
                    "--site-url", "https://example.com/",
                    "--languages", "zh",
                    "--geo-audience", "b",
                    "--kb", str(kb),
                ],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"init_profile crashed under cp1252: {proc.stderr}")
            out = json.loads(proc.stdout)
            self.assertEqual(out["profile_id"], "cn-brand")

    def test_python_39_to_311_fstring_compatibility(self) -> None:
        """Guard against PEP 701 backslashes inside f-string expressions (SyntaxError on Python < 3.12)."""
        py_files = sorted(SKILLS_ROOT.glob("*/scripts/*.py")) + sorted((REPO_ROOT / "tests").glob("*.py"))
        for pf in py_files:
            src = pf.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(pf))
            # On Python < 3.12, ast.parse itself already rejects backslashes in f-string expressions.
            # On Python >= 3.12 (PEP 701), check each FormattedValue expression span explicitly.
            if sys.version_info < (3, 12):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.JoinedStr):
                    for val in node.values:
                        if isinstance(val, ast.FormattedValue):
                            seg = ast.get_source_segment(src, val.value) or ""
                            self.assertNotIn(
                                "\\",
                                seg,
                                f"Backslash inside f-string expression breaks Python 3.9-3.11: {pf.name}:{val.lineno}: {seg}",
                            )

    def test_ts_cms_hook_node_version_guard_and_detached_kwargs(self) -> None:
        kwargs = detached_popen_kwargs()
        if os.name == "nt":
            self.assertIn("creationflags", kwargs)
            self.assertNotIn("start_new_session", kwargs)
        else:
            self.assertTrue(kwargs.get("start_new_session"))

        # Simulate Node 20.11.0 (< 22.6) when invoking TS sanitizer hook
        orig_parse = verify_html.parse_node_version
        orig_which = verify_html.shutil.which
        try:
            verify_html.shutil.which = lambda _: "/usr/bin/node"  # type: ignore[assignment]
            verify_html.parse_node_version = lambda _=None: ((20, 11, 0), "20.11.0")  # type: ignore[assignment]
            res = verify_html.run_ts_cms_hook(Path("/tmp/a.html"), Path("/tmp/s.ts"))
            self.assertFalse(res["valid"])
            self.assertIn("22.6+", res["error"])
        finally:
            verify_html.parse_node_version = orig_parse
            verify_html.shutil.which = orig_which

        # If host Node >= 22.6, verify real TS sanitizer executes cleanly with --input-type=module & file:// URI
        node_ver, _ = parse_node_version()
        if node_ver and node_ver >= (22, 6, 0):
            with tempfile.TemporaryDirectory() as td:
                html_f = Path(td) / "article.html"
                ts_f = Path(td) / "sanitizer.ts"
                html_f.write_text('<img src="data:image/webp;base64,UklGRh4AAABXRUJQVlA4TBEAAAAvAAAAAAfQ//73v/+BiOh/AAA=" alt="x">', encoding="utf-8")
                ts_f.write_text(
                    "export function sanitizeArticleHtml(input: string): { warnings: string[]; mediaKeys: string[] } {\n"
                    "  const matches = input.match(/\\/media\\/sim-upload-\\d+\\.webp/g) ?? [];\n"
                    "  return { warnings: [], mediaKeys: matches };\n"
                    "}\n",
                    encoding="utf-8",
                )
                ts_res = verify_html.run_ts_cms_hook(html_f, ts_f)
                self.assertTrue(ts_res.get("valid"), f"TS hook failed: {ts_res}")
                self.assertEqual(ts_res.get("mediaKeysCount"), 1)

        # Verify doctor.install_node_deps handles TimeoutExpired cleanly instead of crashing
        orig_run = doctor.run_utf8
        orig_npm_which = doctor.shutil.which
        try:
            doctor.shutil.which = lambda _: "/usr/bin/npm"  # type: ignore[assignment]
            def _raise_timeout(*_a, **_kw):
                raise subprocess.TimeoutExpired(cmd=["npm"], timeout=240)
            doctor.run_utf8 = _raise_timeout  # type: ignore[assignment]
            inst = doctor.install_node_deps()
            self.assertFalse(inst["ok"])
            self.assertIn("timed out", inst["error"])
        finally:
            doctor.run_utf8 = orig_run
            doctor.shutil.which = orig_npm_which

    def test_windows_child_processes_hide_console_windows(self) -> None:
        with patch.object(runtime_env.os, "name", "posix"):
            self.assertEqual(runtime_env.windows_no_window_kwargs(), {})
        with patch.object(runtime_env.os, "name", "nt"), patch.object(
            runtime_env.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True
        ):
            self.assertEqual(runtime_env.windows_no_window_kwargs(), {"creationflags": 0x08000000})

        run_py = (REPO_ROOT / "scripts" / "run_py.mjs").read_text(encoding="utf-8")
        self.assertGreaterEqual(run_py.count("windowsHide: process.platform === 'win32'"), 2)

    def test_factory_does_not_import_workbench(self) -> None:
        for path in SCRIPTS.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.Import, ast.ImportFrom)):
                    continue
                names = [alias.name for alias in node.names]
                if isinstance(node, ast.ImportFrom) and node.module:
                    names.append(node.module)
                for name in names:
                    self.assertTrue({"workbench", "workbench_planner"}.isdisjoint(name.split(".")),
                                    f"{path}:{node.lineno} imports {name}")

    def test_production_subprocess_calls_have_console_guards(self) -> None:
        guarded_files = [
            GEO_SKILL / "scripts" / "runtime_env.py",
            GEO_SKILL / "scripts" / "audit_helpers.py",
            GEO_SKILL / "scripts" / "copy_check.py",
            WORKBENCH_SCRIPTS / "workbench.py",
            WORKBENCH_SCRIPTS / "workbench_planner.py",
            SKILLS_ROOT / "geo-topic-planner" / "scripts" / "planner_common.py",
        ]
        calls = []
        for path in guarded_files:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                owner = node.func.value
                if not isinstance(owner, ast.Name) or owner.id != "subprocess":
                    continue
                if node.func.attr not in {"run", "Popen"}:
                    continue
                segment = ast.get_source_segment(source, node) or ""
                calls.append((path, node.lineno, segment))
        self.assertGreaterEqual(len(calls), 8)
        for path, lineno, segment in calls:
            self.assertRegex(
                segment,
                r"windows_no_window_kwargs|_windows_no_window_kwargs|detached_popen_kwargs",
                f"Missing Windows console guard at {path}:{lineno}",
            )

    def test_no_machine_local_paths_in_tracked_files(self) -> None:
        """Fail if any tracked file leaks developer-specific home paths."""
        git_bin = shutil.which("git")
        if not git_bin:
            return
        proc = subprocess.run(
            [git_bin, "-C", str(REPO_ROOT), "ls-files"],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        if proc.returncode != 0:
            return
        local_path_re = re.compile(r"(?:/home/[a-zA-Z0-9._-]+/|/Users/[a-zA-Z0-9._-]+/|C:\\Users\\[a-zA-Z0-9._-]+\\)")
        allowed_placeholders = {"/home/user/", "/Users/user/", "/Users/you/", "C:\\Users\\you\\", "C:\\Users\\user\\"}
        leaks = []
        for rel in proc.stdout.splitlines():
            if not rel or rel == "tests/test_repo_hygiene.py":
                continue
            fp = REPO_ROOT / rel
            if not fp.is_file() or fp.suffix.lower() in (".png", ".jpg", ".webp", ".gif", ".ico"):
                continue
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            for m in local_path_re.finditer(txt):
                if m.group(0) not in allowed_placeholders:
                    leaks.append(f"{rel}: {m.group(0)}")
        self.assertEqual(leaks, [], f"Machine-local paths found in tracked files: {leaks}")

    def test_version_manifests_in_sync_and_update_checker(self) -> None:
        root_pkg = json.loads((REPO_ROOT / "package.json").read_text(encoding="utf-8"))
        skill_pkg = json.loads((GEO_SKILL / "package.json").read_text(encoding="utf-8"))
        plugin_cfg = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        version_cfg = json.loads((GEO_SKILL / "version.json").read_text(encoding="utf-8"))

        versions = {
            "package.json": root_pkg.get("version"),
            "skills/geo-article-factory/package.json": skill_pkg.get("version"),
            ".claude-plugin/plugin.json": plugin_cfg.get("version"),
            "skills/geo-article-factory/version.json": version_cfg.get("version"),
        }
        self.assertEqual(len(set(versions.values())), 1, f"Version manifests drifted: {versions}")
        self.assertIsNotNone(version_check.parse_semver(str(version_cfg.get("version"))))

        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".geo-update-check.json", gitignore)

        # SemVer ordering & strict SemVer 2.0.0 rejection
        self.assertTrue(version_check.is_newer_version("2.10.0", "2.3.0"))
        self.assertFalse(version_check.is_newer_version("2.3.0", "2.3.0"))
        self.assertFalse(version_check.is_newer_version("2.2.9", "2.3.0"))
        self.assertTrue(version_check.is_newer_version("2.3.0", "2.3.0-rc.1"))
        self.assertFalse(version_check.is_newer_version("2.3.0-rc.1", "2.3.0"))
        for invalid_ver in ("3.0.0-..", "2.3.0-01", "02.3.0", "2.3", "9" * 80):
            self.assertIsNone(version_check.parse_semver(invalid_ver), f"Must reject invalid SemVer: {invalid_ver}")
            self.assertFalse(version_check.is_newer_version(invalid_ver, "2.3.0"))

        # URL policy & malformed URL safety
        self.assertFalse(version_check._is_allowed_fetch_url("https://169.254.169.254/latest/meta-data"))
        self.assertFalse(version_check._is_allowed_fetch_url("https://127.0.0.1/version.json"))
        self.assertFalse(version_check._is_allowed_fetch_url("https://localhost/version.json"))
        self.assertFalse(version_check._is_allowed_fetch_url("https://["))
        self.assertEqual(version_check._safe_https_url("https://["), version_check.DEFAULT_RELEASE_URL)

        hits = {"count": 0}
        payload_box: dict = {
            "status": 200,
            "location": "",
            "body": json.dumps({
                "version": "9.9.0",
                "released_at": "2026-12-31",
                "repo": "yucben/geo-article-factory-skill",
                "release_url": "https://[",
                "highlights": ["<b>New</b> update gate", "  Second highlight  "],
            }).encode("utf-8"),
        }

        class _MockHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                hits["count"] += 1
                self.send_response(payload_box["status"])
                if payload_box.get("location"):
                    self.send_header("Location", payload_box["location"])
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload_box["body"])

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

        srv = HTTPServer(("127.0.0.1", 0), _MockHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            mock_url = f"http://127.0.0.1:{srv.server_address[1]}/version.json"
            with tempfile.TemporaryDirectory() as td:
                ws = Path(td)
                # 1. Fresh sync check detects newer version & sanitizes malformed release_url ("https://[")
                res1 = version_check.check_for_update(ws, remote_url=mock_url, timeout_sec=2.0)
                self.assertTrue(res1["has_update"])
                self.assertEqual(res1["status"], "ok")
                self.assertEqual(res1["latest"], "9.9.0")
                self.assertFalse(res1["from_cache"])
                self.assertEqual(res1["release_url"], version_check.DEFAULT_RELEASE_URL)
                self.assertEqual(hits["count"], 1)

                # 2. Second call uses 24h cache without hitting network
                res2 = version_check.check_for_update(ws, remote_url=mock_url, timeout_sec=2.0)
                self.assertTrue(res2["has_update"])
                self.assertTrue(res2["from_cache"])
                self.assertEqual(res2["status"], "ok")
                self.assertEqual(hits["count"], 1)

                # 3. Future-dated cache timestamp (clock rollback) is NOT treated as fresh
                ws_future = ws / "future"
                ws_future.mkdir()
                (ws_future / ".geo-update-check.json").write_text(json.dumps({
                    "latest": "2.3.0",
                    "remote_url": mock_url,
                    "release_url": "https://[",
                    "checked_at_ts": time.time() + 30 * 86400,
                    "status": "ok",
                }), encoding="utf-8")
                before_future_hits = hits["count"]
                res_future = version_check.check_for_update(ws_future, remote_url=mock_url, timeout_sec=2.0)
                self.assertEqual(hits["count"], before_future_hits + 1)
                self.assertTrue(res_future["has_update"])
                self.assertFalse(res_future["from_cache"])

                # 4. Opt-out env var disables network even with force=True
                orig_opt_out = os.environ.get("GEO_FACTORY_NO_UPDATE_CHECK")
                try:
                    os.environ["GEO_FACTORY_NO_UPDATE_CHECK"] = "1"
                    before_opt_hits = hits["count"]
                    res_opt = version_check.check_for_update(ws, remote_url=mock_url, force=True)
                    self.assertTrue(res_opt["disabled"])
                    self.assertEqual(hits["count"], before_opt_hits)
                finally:
                    if orig_opt_out is None:
                        os.environ.pop("GEO_FACTORY_NO_UPDATE_CHECK", None)
                    else:
                        os.environ["GEO_FACTORY_NO_UPDATE_CHECK"] = orig_opt_out

                # 5. Background mode returns immediately and refreshes cache asynchronously
                ws_bg = ws / "bg"
                ws_bg.mkdir()
                res_bg = version_check.check_for_update(ws_bg, remote_url=mock_url, background=True)
                self.assertTrue(res_bg["checking"])
                self.assertEqual(res_bg["status"], "checking")
                deadline = time.time() + 3.0
                while time.time() < deadline and not (ws_bg / ".geo-update-check.json").is_file():
                    time.sleep(0.05)
                res_bg_after = version_check.check_for_update(ws_bg, remote_url=mock_url, background=True)
                self.assertTrue(res_bg_after["has_update"])
                self.assertTrue(res_bg_after["from_cache"])
                self.assertFalse(res_bg_after["checking"])

                # 6. Redirect to metadata / link-local IP is blocked by _SafeRedirectHandler
                ws_redir = ws / "redir"
                ws_redir.mkdir()
                payload_box["status"] = 302
                payload_box["location"] = "http://169.254.169.254/latest/meta-data"
                payload_box["body"] = b""
                res_redir = version_check.check_for_update(ws_redir, remote_url=mock_url, timeout_sec=1.0)
                self.assertFalse(res_redir["has_update"])
                self.assertEqual(res_redir["status"], "offline")

                # 7. Bad JSON fails silently with status="offline" (never claims "ok")
                ws_bad = ws / "bad"
                ws_bad.mkdir()
                payload_box["status"] = 200
                payload_box["location"] = ""
                payload_box["body"] = b"{not-json"
                res_bad = version_check.check_for_update(ws_bad, remote_url=mock_url, timeout_sec=1.0)
                self.assertFalse(res_bad["has_update"])
                self.assertEqual(res_bad["status"], "offline")

                # 8. doctor.py surfaces cached update in next_actions and supports --offline
                env = dict(os.environ)
                env["GEO_FACTORY_VERSION_URL"] = mock_url
                env.pop("GEO_FACTORY_NO_UPDATE_CHECK", None)
                proc = subprocess.run(
                    [sys.executable, str(SCRIPTS / "doctor.py"), "--workspace", str(ws), "--offline"],
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                doc_report = json.loads(proc.stdout)
                self.assertEqual(doc_report["version"], version_cfg["version"])
                self.assertTrue(doc_report["update"]["has_update"])
                self.assertTrue(any("Skill update available" in a for a in doc_report["next_actions"]))
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
