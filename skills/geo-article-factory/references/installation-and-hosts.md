# First-Time Installation, Host Adaptation & Local Hooks

Read this guide when installing `geo-article-factory` on a fresh machine, adapting it to any agent host (Claude Code, Codex, Cursor, Antigravity, WorkBuddy, Cindy, OpenClaw, Windsurf), or configuring machine-local CMS validator hooks.

> **Windows Note**: On native Windows where `python3` is unavailable or points to the Microsoft Store stub, substitute `python` or `py -3` for `python3` in all commands below.

## Prerequisites

- **Python 3.9+** (`https://www.python.org/downloads/`, or `winget install Python.Python.3.12` on Windows / `brew install python` on macOS)
- **Node.js 18+ LTS** (`https://nodejs.org/`, or `winget install OpenJS.NodeJS.LTS` / `brew install node`). Optional `--cms-ts-sanitizer` TypeScript hooks require **Node.js 22.6+** (`--experimental-strip-types`).
- **Anti-defensive copy CLI** (`check-defensive-copy`, strongly recommended): install from `https://github.com/yucben/anti-defensive-copy-skill`. If unavailable, apply Pass 1 / Pass 2 anti-defensive rules manually.

## 3 Ways to Install Across Agent Ecosystems

### Option 1: One-Line Universal CLI (`npx skills` — Claude Code, Cursor, Codex, OpenCode, Antigravity, etc.)
```bash
npx skills add yucben/geo-article-factory-skill
```
Then install the skill's Node runtime packages (`sharp` and `markdown-it`) inside the installed `geo-article-factory` skill folder via `doctor.py`:
```bash
python3 <SKILL_DIR>/scripts/doctor.py --workspace . --install-deps --write-local
```

### Option 2: Claude Code Plugin Marketplace
```text
/plugin marketplace add yucben/geo-article-factory-skill
/plugin install geo-article-factory@geo-article-factory-marketplace
```
Then run `doctor.py --workspace . --install-deps --write-local` once to install `sharp` + `markdown-it` inside the plugin's skill folder.

### Option 3: Manual Copy / Copy-Paste Prompt (WorkBuddy, Cindy, Fresh Machine, Zero-Terminal Users)
Copy `skills/geo-topic-planner`, `skills/geo-article-factory`, and `skills/geo-cms-publisher` as real folders (no symlinks) into your host's skills directory (e.g., `.agents/skills/`, `.claude/skills/`, `.cursor/skills/`, or `.codex/skills/`), then run:
```bash
python3 <SKILL_DIR>/scripts/doctor.py --workspace . --install-deps --write-local
```

## One-Time Host Adaptation Checklist

1. **Run `doctor.py` first (do not guess host capabilities)**:
   ```bash
   python3 <SKILL_DIR>/scripts/doctor.py --workspace . --install-deps --write-local
   ```
   `doctor.py` inspects Python/Node versions, installs `sharp` + `markdown-it` inside `<SKILL_DIR>`, detects `check-defensive-copy`, recommends the best multi-vendor review tier (`A` / `C` / `B_or_D`), detects browser drivers (`ego-browser` / `playwright` / `agent-browser` / host MCP), and writes defaults into `<workspace>/.geo-factory-local.json`.
2. **Pick the best multi-vendor review adapter** (never assume `herdr-orch` exists):
   - **Tier A (`herdr-orch`)**: If `~/.agents/skills/herdr-orch/scripts/run_cross_vendor_review.py` exists, use `run_panel_review.py --mode herdr-orch` (`--fallback` is enabled by default).
   - **Tier B (`host_multi_model`)**: If the host can invoke subagents across >=2 different model vendors, generate `blind-prompt.md` with `--mode prompt-only`, dispatch 2 cross-vendor read-only reviewers, save responses as `.txt`, and run `--mode ingest --report <f1> <f2>`.
   - **Tier C (`local_cli_or_api`)**: If local CLIs (`codex`, `claude`, `agy`, `gemini`, `opencode`) or external API keys exist, run `--mode prompt-only`, invoke the external model read-only, and run `--mode ingest`.
   - **Tier D (`human_relay` / explicit `single_vendor_fallback`)**: Run `--mode prompt-only` and ask the user to paste `blind-prompt.md` into another vendor's chat and return the reply for `--mode ingest`. Only use an isolated same-vendor blind judge with explicit user approval, passing `--review-mode single_vendor_fallback`.
3. **Onboard the user's first project immediately (Guided 4-Question Setup)**:
   - Ask the user for: (1) site name, URL, and languages; (2) knowledge base `.md` file path; (3) real photo/asset folder path (optional); (4) local CMS validator path (optional).
   - Run `init_profile.py` to copy the KB and real photos into the self-contained project folder `<workspace>/profiles/<site-id>/` (`knowledge-base/` and `assets/`, zero symlinks).
4. **Verify installation**: If installing from a cloned repo, run `npm test` (or `python3 -m unittest discover -s tests -v`), report the active review tier (`A/B/C/D`), `check-defensive-copy` status, installed `geo-cms-publisher` skill, and auto-launch the workbench (`python3 <SKILL_DIR>/scripts/workbench.py --workspace . --ensure-running --open`).

## Machine-Local Hooks (`<workspace>/.geo-factory-local.json`)

Keep private machine paths (local CMS validators and default HTML export directories) in `<workspace>/.geo-factory-local.json` instead of passing long CLI flags every time. Both `verify_html.py` and `workbench.py` auto-load this file (explicit CLI flags still override it):

```json
{
  "review_tier": "B_or_D",
  "export_dir": "/path/to/default/html-exports",
  "sites": {
    "acme-b2b": {
      "cms_python_dir": "/path/to/local-python-cms",
      "export_dir": "/path/to/acme-exports"
    },
    "brand-blog": {
      "cms_ts_sanitizer": "/path/to/local-site/src/lib/article-html.ts"
    }
  }
}
```

## Copy-Paste Installation Prompt (Chinese · WorkBuddy / Cindy / Any Agent)

```text
请帮我安装并本地适配这个通用 GEO 文章生产 Skill：https://github.com/yucben/geo-article-factory-skill
并一并安装配套的防 AI 防御性检查命令：https://github.com/yucben/anti-defensive-copy-skill

请按仓库内 skills/geo-article-factory/references/installation-and-hosts.md 自动完成：
1. 将 skills/geo-topic-planner、skills/geo-article-factory 和 skills/geo-cms-publisher 以独立实文件目录（不要建软链接）安装到当前工作区或宿主 Skills 目录（如支持 npx skills 也可直接安装）；
2. 运行 doctor.py（python3 <SKILL_DIR>/scripts/doctor.py --workspace . --install-deps --write-local，Windows 若无 python3 用 python 或 py -3）自动检查 Python/Node、安装 sharp 与 markdown-it，并探测你当前环境实际可用的多厂商盲评与浏览器发稿能力，写入本地 .geo-factory-local.json，不要假设不存在的第三方编排工具；
3. 验证通过后，告诉我已启用的盲评适配模式、如何直接把已有 MD+图片转成 HTML（convert_md_to_html.py）、如何为新项目建档（init_profile.py）以及如何打开本地工作台。
```

## Copy-Paste Installation Prompt (English · Claude Code / Codex / Cursor / Any Agent)

```text
Please install and adapt this generic GEO Article Factory skill repo for my current environment:
https://github.com/yucben/geo-article-factory-skill
(Optional recommended companion CLI: https://github.com/yucben/anti-defensive-copy-skill)

Follow skills/geo-article-factory/references/installation-and-hosts.md:
1. Install skills/geo-topic-planner, skills/geo-article-factory, and skills/geo-cms-publisher into this host's skills directory as self-contained folders (no symlinks), or via `npx skills add yucben/geo-article-factory-skill`.
2. Run `python3 <SKILL_DIR>/scripts/doctor.py --workspace . --install-deps --write-local` (use `python` or `py -3` on Windows if needed) to verify Python/Node, install sharp + markdown-it inside the skill folder, detect multi-vendor review & browser publishing capabilities, and initialize `.geo-factory-local.json`.
3. Report the detected review tier, whether `check-defensive-copy` is installed, how to convert Markdown + images directly to HTML (`convert_md_to_html.py`), how to onboard my first site profile (`init_profile.py`), and launch the local workbench.
```
