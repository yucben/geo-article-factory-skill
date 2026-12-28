# GEO Article Factory Skill

**A generic, plug-and-play two-phase GEO article production workflow, standalone Markdown + Images to Base64 HTML converter, optional local workbench, and host-agnostic CMS publisher skill—cross-platform (Linux / macOS / WSL / Windows) and compatible with Claude Code, Codex, Cursor, Antigravity, WorkBuddy, OpenClaw, and any Agent Skills host.**

[中文说明](README.md) · [Topic Planner SKILL.md](skills/geo-topic-planner/SKILL.md) · [Core Factory SKILL.md](skills/geo-article-factory/SKILL.md) · [CMS Publisher SKILL.md](skills/geo-cms-publisher/SKILL.md) · [Install & Host Adaptation](skills/geo-article-factory/references/installation-and-hosts.md) · [Site Profiles Guide](skills/geo-article-factory/references/site-profiles.md) · [GEO Rubric](skills/geo-article-factory/references/geo-rubric.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## First session

Use the [installation prompt](prompts/install-and-adapt-prompt-en.txt) on a new machine. Once installed, send this message to your agent.

> Use `$setup-geo-factory-skill` to guide me through GEO Article Factory one step at a time.

[Guided setup](skills/setup-geo-factory-skill/SKILL.md) checks your environment. Start with a local sample, or give the agent your website, product sheet or existing article. To pick up where you left off, return to the same workspace and say “Continue my setup.”

## Core Capabilities

Guided setup connects three production skills for planning, writing and publishing.

1. **`skills/geo-topic-planner`** (Upstream GEO Topic Funnel & Market-Routed Judge Panel):
   - **Multi-Source Seed Intake (`collect_seeds.py`)**: Merges private `knowledge-base/` headings, buyer inquiry logs, GSC/SEO CSV exports, and optional free Baidu/Google autocomplete with dual-channel EN/ZH anti-cannibalization checks.
   - **Calibrated Scoring + Adversarial Veto (`score_candidates.py`)**: Scores exactly 100 GEO short questions, keeps a Top 20 core bank, then scores exactly 100 candidate titles and keeps a monthly Top 20 with anchored rubrics, 3-role adversarial veto, MMR semantic deduplication, and market-routed primary judges (Doubao for CN, GPT for Global) over any OpenAI-compatible gateway (`/chat/completions` & `/responses`) or zero-API `prompt-only`/`ingest` relay.
   - **Durable Assets & Direct Handoff (`manage_topic_bank.py` / `export_batch_plan.py`)**: Persists `core-questions` and `monthly-samples/YYYY-MM` (with `T0`/`T+30d` citation baseline slots) in JSON/MD/CSV and exports locked-slug `batch-plan.json` directly into `init_batch.py`.
2. **`skills/geo-article-factory`**:
   - **Self-Contained Project Folders (Zero Symlinks)**: Each website lives under `<workspace>/profiles/<site-id>/` with `profile.json`, `editorial-guide.md`, `publish-guide.md`, `sitemap-links.json`, `knowledge-base/`, `assets/asset-library.json`, and `batches/`. Private machine paths live in `<workspace>/.geo-factory-local.json`.
   - **Fast-Path Direct Converter (`convert_md_to_html.py`)**: Already have a finished `.md` file + local images? Compile directly to a verified Base64 WebP static HTML file with zero `state.json` or project setup.
   - **Two-Phase GEO Engine + Zero-404 Batch Interlinking**: Sitemap sync (`sync_sitemap.py`), cluster planning (`init_batch.py` with `same_day_mesh` vs `staggered_dag`), deterministic pre-review lint (`pre_review_lint.py`), multi-vendor blind scoring with SHA-256 anti-stale locks (`run_panel_review.py`), deterministic asset CLI (`asset_tool.mjs`), Base64 WebP HTML build (`build_html.mjs`), contract gate (`verify_html.py`), publish bundler (`export_publish_bundle.py`), and on-demand live audit (`audit_site_links.py`).
   - **Environment check (`doctor.py`)** detects the host OS or WSL, checks Python, Node.js, `sharp` and `markdown-it`, and tests the required `anti-defensive-copy` checker on two samples. It also lists review options and browser drivers. Use `--install-deps` to install missing Node packages.
3. **`skills/geo-cms-publisher`**:
   - Reads verified `<bundle-dir>/publish-manifest.json` + `.html` files and uploads/publishes verbatim `title`, `slug`, `publish_date`, and `lang` into any CMS backend.
   - Host-agnostic browser driver selection: Playwright MCP, Chrome DevTools MCP, host built-in browser, `ego-browser`, or guided manual fallback. Never hardcodes credentials and never blocks on immediate live HTTP polling.

---

## Workflow Overview

![GEO Article Factory Two-Phase Human-in-the-Loop Workflow](docs/assets/workflow-architecture-en.svg)

### Fast-Path: Existing Markdown + Local Images → Static Base64 HTML

```bash
# Standalone theme presets: emerald-clean | warm-editorial | olive-gold | modern-slate | daohefashion | huaxia-cosmetic
python3 skills/geo-article-factory/scripts/convert_md_to_html.py \
  --md path/to/article.md \
  --images-dir path/to/images \
  --theme daohefashion \
  --out dist/article.html

# Or apply built-in site profiles (daohe / huaxia) with colors, container class, and verified link allowlists:
python3 skills/geo-article-factory/scripts/convert_md_to_html.py \
  --md path/to/article.md \
  --site huaxia \
  --out dist/article.html
```

*(On native Windows where `python3` is unavailable, substitute `python` or `py -3`.)*

### Two-Phase Production Flow
- **Phase 1**: Refresh `sitemap-links.json` (`sync_sitemap.py`) → initialize single/batch workspace (`init_article.py` / `init_batch.py`) & verbatim `fact-sheet.md` → draft with image slots, localized Alt and captions, and finished SVGs → deterministic lint (`pre_review_lint.py`) → multi-vendor blind review loop (`≥85.0` target, `≥80.0` round-3 fallback, SHA-256 anti-stale lock) → visual ingest (`asset_tool.mjs`) & local `preview/index.html` breakpoint.
- **Photo handoff**. Preview the draft at any point. Fill reserved slots in the workbench or with `asset_tool.mjs ingest`. Check each language with `verify_html.py --article-dir articles/<slug> --review-status`. Photos at the same path preserve current reviews. Rebuild and verify after replacing photos. Re-review languages affected by changes to text, Alt, captions, image paths or SVGs.
- **Phase 2**: Deterministic Base64 WebP HTML build (`build_html.mjs`, 192-DPI SVG rasterization, scoped `--gf-*` CSS, automatic byte-budget guard) → hard contract verification (`verify_html.py --require-review-gate`) → clean bundle export (`export_publish_bundle.py`) → optional CMS publishing via `geo-cms-publisher` and on-demand `audit_site_links.py`.

---

## Quick Installation (3 Official Paths)

Prerequisites: **Python 3.9+** and **Node.js 18+ LTS** (Node.js 22.6+ if using optional `--cms-ts-sanitizer` TypeScript hooks).

### Option 1: Universal CLI (`npx skills` — Claude Code, Cursor, Codex, Antigravity, OpenCode, etc.)

```bash
npx skills add yucben/geo-article-factory-skill
npx skills add yucben/anti-defensive-copy-skill
```

### Option 2: Claude Code Plugin Marketplace

```text
/plugin marketplace add yucben/geo-article-factory-skill
/plugin install geo-article-factory@geo-article-factory-marketplace
```

Select the four required GEO skills and install [anti-defensive-copy](https://github.com/yucben/anti-defensive-copy-skill) separately, including for marketplace installs. Start [guided setup](skills/setup-geo-factory-skill/SKILL.md) to verify all five skills and test the checker. Add [geo-workbench](skills/geo-workbench/SKILL.md) for browser access.

### Option 3: Copy-Paste Prompt (WorkBuddy / Cindy / Fresh Machine)

See [prompts/install-and-adapt-prompt-en.txt](prompts/install-and-adapt-prompt-en.txt) (or [prompts/install-and-adapt-prompt-zh.txt](prompts/install-and-adapt-prompt-zh.txt)):

```text
Please install GEO Article Factory from https://github.com/yucben/geo-article-factory-skill and guide me through my first session.

Follow skills/geo-article-factory/references/installation-and-hosts.md.
1. Find this agent's active skills directory. Check local edits and preserve project data and private settings. Install all five required skills. The main repository provides skills/setup-geo-factory-skill, skills/geo-topic-planner, skills/geo-article-factory and skills/geo-cms-publisher. Also install skills/anti-defensive-copy and its checker from https://github.com/yucben/anti-defensive-copy-skill. Without Git, use both ZIP archives. For manual installs, copy all five complete directories as real sibling folders.
2. Start setup-geo-factory-skill. From the core skill directory, run python3 scripts/doctor.py --workspace . --offline. Add --install-deps for missing sharp or markdown-it. Repair missing components, then check again. Report a complete installation only when installation_complete=true. Otherwise explain what is missing and what I can do now.
3. Use information I have already provided. If I have no project yet, show me a local sample first. List all missing inputs for each stage together in one numbered batch and wait for my reply.
```

---

## Safe Upgrades & Update Notifications

- **Silent 24h update check**: `doctor.py` and the local workbench (`/api/health`, non-blocking background refresh) check `skills/geo-article-factory/version.json` on GitHub once every 24 hours (2s timeout, silent offline failure). When a newer version is available, the workbench topbar shows a subtle `↑ vX.Y.Z` badge with one-click copyable upgrade commands. Disable anytime via `GEO_FACTORY_NO_UPDATE_CHECK=1` (or `doctor.py --offline`; automatically disabled in CI).
- **CLI users**: run both CLI commands above for the same host and scope, then check `python3 <SKILL_DIR>/scripts/doctor.py --workspace . --offline`.
- **Standalone / WorkBuddy users**: check for local edits, preserve customizations, update or add all five skills from both repositories and **keep** your workspace's `profiles/`, `articles/`, `knowledge-bases/`, and `.geo-factory-local.json` intact.

---

## Onboard a Project

```bash
python3 skills/geo-article-factory/scripts/init_profile.py \
  --workspace . \
  --id my-brand \
  --name "My Brand" \
  --site-url https://example.com \
  --languages zh,en \
  --geo-audience b \
  --theme-preset modern-slate \
  --kb path/to/my-brand-kb.md
```

## Optional local workbench

[geo-workbench](skills/geo-workbench/SKILL.md) provides bilingual previews, photo uploads and replacements, verification results and export. In `assets/manifest.json`, give each photo a `shooting_brief` of 15–30 Chinese characters describing the subject, framing and scene. The card shows the brief and placement before and after upload.

Install the companion next to `geo-article-factory`. For a split installation, set `GEO_FACTORY_SKILL_DIR` to the absolute path of the trusted factory directory.

```bash
python3 skills/geo-workbench/scripts/workbench.py --workspace . --ensure-running --open
# Or from a cloned repo root:
npm run workbench
```

The workbench starts in viewing mode. The agent edits and rebuilds the article while you inspect the draft, facts, reviews, images, preview and publishing status. Select a site or article and use the sync prompt after an external update. Switch to editing explicitly to use the existing authoring and export controls. The mode affects this page only. Local API permissions are unchanged.

For bilingual articles, supply `--en-title` or start `draft.en.md` with `# English title`. Re-review a changed title in its language and a changed shared fact sheet in all languages. A date-only change requires a rebuild and verification. If an older review lacks evidence of the title or facts reviewed, keep the original report and obtain a fresh review before delivery. Use separate output folders when the selection changes.

## Run Tests

Run `npm install` in `skills/geo-article-factory`. The full suite runs the real copy checker. For a separate checkout, set `GEO_FACTORY_COPY_SKILL_DIR` to the absolute path of its `skills/anti-defensive-copy` directory.

```bash
npm run doctor -- --offline
npm test
```

## License

[MIT License](LICENSE)
