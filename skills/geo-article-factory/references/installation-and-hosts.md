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
Select `setup-geo-factory-skill` and `geo-article-factory` for guided setup. Include the planner and publisher for the full workflow.

### Option 2: Claude Code Plugin Marketplace
```text
/plugin marketplace add yucben/geo-article-factory-skill
/plugin install geo-article-factory@geo-article-factory-marketplace
```

### Option 3: Manual Copy (WorkBuddy, Cindy or a fresh machine)

Copy `skills/setup-geo-factory-skill`, `skills/geo-topic-planner`, `skills/geo-article-factory` and `skills/geo-cms-publisher` as real sibling folders (no symlinks) into the host's skills directory. Preserve local customizations and keep workspace data separate.

## First session

For any installation path, start `setup-geo-factory-skill` in the user's workspace. If discovery requires a new session, reopen the project or read the installed skill's `SKILL.md` directly. It checks the installation, previews an example or works from existing materials, and resumes from saved files. Keep optional review, browser and CMS settings for the tasks that need them.

## Manual setup for standalone installs

1. **Check the runtime** from the trusted `geo-article-factory` directory. If the report shows missing Node packages, repeat with `--install-deps` to install them there. That step needs npm access even when the remote version check is off.
   ```bash
   python3 scripts/doctor.py --workspace . --offline
   ```
   To persist host defaults in a trusted project, run `doctor.py --workspace "<workspace>" --write-local` with the script's full path. Review the detected capabilities before relying on them.
2. **For article review**, use the adapter supported by the current host.
   - **Tier A (`herdr-orch`)**: If `~/.agents/skills/herdr-orch/scripts/run_cross_vendor_review.py` exists, use `run_panel_review.py --mode herdr-orch` (`--fallback` is enabled by default).
   - **Tier B (`host_multi_model`)**: If the host can invoke subagents across >=2 different model vendors, generate `blind-prompt.md` with `--mode prompt-only`, dispatch 2 cross-vendor read-only reviewers, save responses as `.txt`, and run `--mode ingest --report <f1> <f2>`.
   - **Tier C (`local_cli_or_api`)**: If local CLIs (`codex`, `claude`, `agy`, `gemini`, `opencode`) or external API keys exist, run `--mode prompt-only`, invoke the external model read-only, and run `--mode ingest`.
   - **Tier D (`human_relay` / explicit `single_vendor_fallback`)**: Run `--mode prompt-only` and ask the user to paste `blind-prompt.md` into another vendor's chat and return the reply for `--mode ingest`. Only use an isolated same-vendor blind judge with explicit user approval, passing `--review-mode single_vendor_fallback`.
3. **Choose the first task.** For an existing article, follow the factory's Fast-Path. To set up a new site, follow Step 0 in the factory skill and verify that the copied knowledge base is readable. Run `python3 scripts/workbench.py --workspace "<workspace>" --ensure-running --open` when the user wants to browse the project.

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
请帮我安装 GEO 文章工厂，带我一步步开始。仓库在 https://github.com/yucben/geo-article-factory-skill

按 skills/geo-article-factory/references/installation-and-hosts.md 操作。
1. 安装 skills/setup-geo-factory-skill、skills/geo-topic-planner、skills/geo-article-factory 和 skills/geo-cms-publisher。手动安装请复制完整目录，使用实文件，避免软链接。已有安装先检查本地改动，保留项目资料和私人配置。
2. 进入 setup-geo-factory-skill，先检查环境。需要补装 sharp 和 markdown-it 时，请在主技能目录运行 python3 scripts/doctor.py --workspace . --install-deps --offline。配套文案检查工具见 https://github.com/yucben/anti-defensive-copy-skill
3. 我已经给过的资料请直接用。如果还没有项目，先让我看一篇本地示例。每次只问我一个问题，等我回答再继续。
```

## Copy-Paste Installation Prompt (English · Claude Code / Codex / Cursor / Any Agent)

```text
Please install GEO Article Factory from https://github.com/yucben/geo-article-factory-skill and guide me through my first session.

Follow skills/geo-article-factory/references/installation-and-hosts.md.
1. Install skills/setup-geo-factory-skill, skills/geo-topic-planner, skills/geo-article-factory and skills/geo-cms-publisher. For manual installs, copy complete folders as real files (no symlinks). Check for local edits first and preserve project data and private settings.
2. Start setup-geo-factory-skill and inspect the environment. If sharp or markdown-it is missing, run python3 scripts/doctor.py --workspace . --install-deps --offline from the core skill directory. The optional copy checker is at https://github.com/yucben/anti-defensive-copy-skill.
3. Use the information I have already provided. If I have no project yet, show me a local sample first. Ask one question at a time and wait for my answer.
```
