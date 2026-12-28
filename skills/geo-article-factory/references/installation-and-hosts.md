# First-Time Installation, Host Adaptation & Local Hooks

Read this guide when installing `geo-article-factory` on a fresh machine, adapting it to any agent host (Claude Code, Codex, Cursor, Antigravity, WorkBuddy, Cindy, OpenClaw, Windsurf), or configuring machine-local CMS validator hooks.

> **Windows Note**: On native Windows where `python3` is unavailable or points to the Microsoft Store stub, substitute `python` or `py -3` for `python3` in all commands below.

## Prerequisites

- **Python 3.9+** (`https://www.python.org/downloads/`, or `winget install Python.Python.3.12` on Windows / `brew install python` on macOS)
- **Node.js 18+ LTS** (`https://nodejs.org/`, or `winget install OpenJS.NodeJS.LTS` / `brew install node`). Optional `--cms-ts-sanitizer` TypeScript hooks require **Node.js 22.6+** (`--experimental-strip-types`).
- **Required copy skill**. Install [anti-defensive-copy](https://github.com/yucben/anti-defensive-copy-skill) with its bundled Python checker. The factory tests a clean sample and a deliberately invalid one. The agent also reads the writing instructions in the skill's `SKILL.md`.

## Required and optional skills

The five required skills are `setup-geo-factory-skill`, `geo-topic-planner`, `geo-article-factory`, `geo-cms-publisher` and `anti-defensive-copy`. Add the optional [geo-workbench](../../geo-workbench/SKILL.md) companion for browser previews, photo uploads and replacements, and a verification and export view. The installation check covers the five required skills.

## 3 Ways to Install Across Agent Ecosystems

### Option 1: Universal CLI (`npx skills` — Claude Code, Cursor, Codex, OpenCode, Antigravity, etc.)
```bash
npx skills add yucben/geo-article-factory-skill
npx skills add yucben/anti-defensive-copy-skill
```
Choose the same host and installation scope for both commands. Select the four required GEO skills and the copy skill. Select `geo-workbench` for browser access.

### Option 2: Claude Code Plugin Marketplace
```text
/plugin marketplace add yucben/geo-article-factory-skill
/plugin install geo-article-factory@geo-article-factory-marketplace
```
Install the separate copy skill in the host using the second CLI command above or the manual method below.

### Option 3: Manual Copy (WorkBuddy, Cindy or a fresh machine)

Find the skills directory actually loaded by the current host. Use the two repositories or their ZIP archives. Copy the four required GEO directories under this repository's `skills/` and the other repository's `skills/anti-defensive-copy/` as real sibling folders. Keep the project's workspace separate. On a retry, compare existing files first, preserve local changes and private settings, and repair only missing or damaged components.

For split installations, set `GEO_FACTORY_SKILLS_DIR` to the absolute path of a second trusted skills directory in the host process. To point directly at a separate copy skill, use `GEO_FACTORY_COPY_SKILL_DIR` with the absolute path of the directory containing its `SKILL.md`. This setting takes priority. Pass the same settings to setup, review, the workbench and export. Never derive executable paths from article files or a project's private settings.

If `geo-workbench` or `geo-topic-planner` is installed separately, set `GEO_FACTORY_SKILL_DIR` in the host process to the trusted absolute path of `geo-article-factory`. Both use the sibling factory by default and ignore relative overrides. The workbench passes the resolved factory directory to the planner.

Use the runtime that owns the workspace for production writes. For example, run Linux Python inside WSL for a Linux workspace. Windows Python can read a WSL share for previews, but some shares cannot lock the article state during verification.

The factory uses the installed skill's `scripts/check_defensive_copy.py` with the current Python interpreter. This works without changing PATH. An installation with a valid skill but no bundled script may use a compatible command on PATH. An explicitly selected copy directory must include the script.

The workbench compares the current checker file with the digest saved at verification. If the checker changed, run verification again to refresh the article's status. Export always checks the current draft, including articles verified before this field existed.

## First session

For any installation path, start `setup-geo-factory-skill` in the user's workspace. If discovery requires a new session, reopen the project or read the installed skill's `SKILL.md` directly. It checks the installation, previews an example or works from existing materials, and resumes from saved files. Keep optional review, browser and CMS settings for the tasks that need them.

## Manual setup for standalone installs

1. **Check the runtime** from the trusted `geo-article-factory` directory. If the report shows missing Node packages, repeat with `--install-deps` to install them there. That step needs npm access even when the remote version check is off.
   ```bash
   python3 scripts/doctor.py --workspace . --offline
   ```
   Exit code 0 and `installation_complete=true` confirm all five skills and the tested dependencies. Otherwise read `missing_skills`, `copy_check.status` and `next_actions`. Repair the installation and run the check again. `preview_ready=true` allows a local preview while installation is incomplete. A preview never counts as reviewed work. Only use `--write-local` with a trusted project workspace to persist host defaults.
2. **For article review**, load the installed `anti-defensive-copy/SKILL.md` when drafting. Review, final verification and export run the checker on the current draft. Report warnings with their rule and line number. Missing tools, failed execution and copy errors block formal delivery. Older reviewed drafts are checked again during export. Use `completed=true` in the verification report for formal acceptance. Choose the review adapter supported by the current host.
   - **Tier A (`herdr-orch`)**: If `~/.agents/skills/herdr-orch/scripts/run_cross_vendor_review.py` exists, use `run_panel_review.py --mode herdr-orch` (`--fallback` is enabled by default).
   - **Tier B (`host_multi_model`)**: If the host can invoke subagents across >=2 different model vendors, generate `blind-prompt.md` with `--mode prompt-only`, dispatch 2 cross-vendor read-only reviewers, save responses as `.txt`, and run `--mode ingest --report <f1> <f2>`.
   - **Tier C (`local_cli_or_api`)**: If local CLIs (`codex`, `claude`, `agy`, `gemini`, `opencode`) or external API keys exist, run `--mode prompt-only`, invoke the external model read-only, and run `--mode ingest`.
   - **Tier D (`human_relay` / explicit `single_vendor_fallback`)**: Run `--mode prompt-only` and ask the user to paste `blind-prompt.md` into another vendor's chat and return the reply for `--mode ingest`. Only use an isolated same-vendor blind judge with explicit user approval, passing `--review-mode single_vendor_fallback`.
3. **Choose the first task.** For an existing article, follow the factory's Fast-Path. To set up a new site, follow Step 0 in the factory skill and verify that the copied knowledge base is readable. For browser access, follow the [optional workbench launch instructions](../../geo-workbench/SKILL.md).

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
1. 确认当前 Agent 实际使用的技能目录，先核对本地改动，保留项目资料和私人配置。安装全部五个必装技能。主仓库提供 skills/setup-geo-factory-skill、skills/geo-topic-planner、skills/geo-article-factory 和 skills/geo-cms-publisher。另从 https://github.com/yucben/anti-defensive-copy-skill 安装 skills/anti-defensive-copy，包含文案检查脚本。没有 Git 可下载两个仓库的 ZIP，手动安装时将五个完整目录作为实文件放在同一级。
2. 进入 setup-geo-factory-skill。检查并补齐依赖，在主技能目录运行 python3 scripts/doctor.py --workspace . --offline。缺 sharp 或 markdown-it 时加 --install-deps，修复后重新检查。仅当 installation_complete=true 时告诉我安装完成。仍有缺项时，告诉我缺什么、能先做什么。
3. 直接使用我提供过的资料。还没有项目时，先让我看一篇本地示例。每个阶段把仍缺的信息一次列全，等我回答后再继续。
```

## Copy-Paste Installation Prompt (English · Claude Code / Codex / Cursor / Any Agent)

```text
Please install GEO Article Factory from https://github.com/yucben/geo-article-factory-skill and guide me through my first session.

Follow skills/geo-article-factory/references/installation-and-hosts.md.
1. Find this agent's active skills directory. Check local edits and preserve project data and private settings. Install all five required skills. The main repository provides skills/setup-geo-factory-skill, skills/geo-topic-planner, skills/geo-article-factory and skills/geo-cms-publisher. Also install skills/anti-defensive-copy and its checker from https://github.com/yucben/anti-defensive-copy-skill. Without Git, use both ZIP archives. For manual installs, copy all five complete directories as real sibling folders.
2. Start setup-geo-factory-skill. From the core skill directory, run python3 scripts/doctor.py --workspace . --offline. Add --install-deps for missing sharp or markdown-it. Repair missing components, then check again. Report a complete installation only when installation_complete=true. Otherwise explain what is missing and what I can do now.
3. Use information I have already provided. If I have no project yet, show me a local sample first. List all missing inputs for each stage together in one numbered batch and wait for my reply.
```
