#!/usr/bin/env python3
"""Cross-agent packaging, cross-OS UTF-8 resilience, clean-room install, and doc/CI hygiene tests."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_ROOT = REPO_ROOT / "skills"
GEO_SKILL = SKILLS_ROOT / "geo-article-factory"
SCRIPTS = GEO_SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))

from runtime_env import detached_popen_kwargs, parse_node_version  # noqa: E402
import doctor  # noqa: E402
import verify_html  # noqa: E402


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
            GEO_SKILL / "SKILL.md",
            GEO_SKILL / "references" / "installation-and-hosts.md",
            GEO_SKILL / "references" / "site-profiles.md",
            GEO_SKILL / "references" / "geo-rubric.md",
            GEO_SKILL / "references" / "visuals-and-svg.md",
            SKILLS_ROOT / "geo-cms-publisher" / "SKILL.md",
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

        # Install prompts must point to installation-and-hosts.md and forbid symlinks
        for pf in [
            REPO_ROOT / "prompts" / "install-and-adapt-prompt-zh.txt",
            REPO_ROOT / "prompts" / "install-and-adapt-prompt-en.txt",
        ]:
            ptxt = pf.read_text(encoding="utf-8")
            self.assertIn("references/installation-and-hosts.md", ptxt)
            self.assertIn("doctor.py", ptxt)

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


if __name__ == "__main__":
    unittest.main()
