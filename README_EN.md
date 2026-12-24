# GEO Article Factory Skill

**A generic, plug-and-play two-phase GEO article production workflow, standalone Markdown + Images to Base64 HTML converter, local workbench, and host-agnostic CMS publisher skill—cross-platform (Linux / macOS / WSL / Windows) and compatible with Claude Code, Codex, Cursor, Antigravity, WorkBuddy, OpenClaw, and any Agent Skills host.**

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
   - **One-Command Environment Probe (`doctor.py`)**: Detects OS/WSL, Python/Node versions, `sharp` + `markdown-it` readiness, `check-defensive-copy`, multi-vendor review tier, and available browser drivers—plus `--install-deps --write-local` for zero-guesswork setup.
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
- **Phase 1**: Auto-open workbench (`workbench.py --ensure-running --open`) → refresh `sitemap-links.json` (`sync_sitemap.py`) → initialize single/batch workspace (`init_article.py` / `init_batch.py`) & verbatim `fact-sheet.md` → two-pass draft → deterministic lint (`pre_review_lint.py`) → multi-vendor blind review loop (`≥85.0` target, `≥80.0` round-3 fallback, SHA-256 anti-stale lock) → visual ingest (`asset_tool.mjs`) & local `preview/index.html` breakpoint.
- **Phase 2**: Deterministic Base64 WebP HTML build (`build_html.mjs`, 192-DPI SVG rasterization, scoped `--gf-*` CSS, automatic byte-budget guard) → hard contract verification (`verify_html.py --require-review-gate`) → clean bundle export (`export_publish_bundle.py`) → optional CMS publishing via `geo-cms-publisher` and on-demand `audit_site_links.py`.

---

## Quick Installation (3 Official Paths)

Prerequisites: **Python 3.9+** and **Node.js 18+ LTS** (Node.js 22.6+ if using optional `--cms-ts-sanitizer` TypeScript hooks).

### Option 1: Universal CLI (`npx skills` — Claude Code, Cursor, Codex, Antigravity, OpenCode, etc.)

```bash
npx skills add yucben/geo-article-factory-skill
```

### Option 2: Claude Code Plugin Marketplace

```text
/plugin marketplace add yucben/geo-article-factory-skill
/plugin install geo-article-factory@geo-article-factory-marketplace
```

For either method, include `setup-geo-factory-skill` and `geo-article-factory`. Start [guided setup](skills/setup-geo-factory-skill/SKILL.md) to check the runtime.

### Option 3: Copy-Paste Prompt (WorkBuddy / Cindy / Fresh Machine)

See [prompts/install-and-adapt-prompt-en.txt](prompts/install-and-adapt-prompt-en.txt) (or [prompts/install-and-adapt-prompt-zh.txt](prompts/install-and-adapt-prompt-zh.txt)):

```text
Please install GEO Article Factory from https://github.com/yucben/geo-article-factory-skill and guide me through my first session.

Follow skills/geo-article-factory/references/installation-and-hosts.md.
1. Install skills/setup-geo-factory-skill, skills/geo-topic-planner, skills/geo-article-factory and skills/geo-cms-publisher. For manual installs, copy complete folders as real files (no symlinks). Check for local edits first and preserve project data and private settings.
2. Start setup-geo-factory-skill and inspect the environment. If sharp or markdown-it is missing, run python3 scripts/doctor.py --workspace . --install-deps --offline from the core skill directory. The optional copy checker is at https://github.com/yucben/anti-defensive-copy-skill.
3. Use the information I have already provided. If I have no project yet, show me a local sample first. Ask one question at a time and wait for my answer.
```

---

## Safe Upgrades & Update Notifications

- **Silent 24h update check**: `doctor.py` and the local workbench (`/api/health`, non-blocking background refresh) check `skills/geo-article-factory/version.json` on GitHub once every 24 hours (2s timeout, silent offline failure). When a newer version is available, the workbench topbar shows a subtle `↑ vX.Y.Z` badge with one-click copyable upgrade commands. Disable anytime via `GEO_FACTORY_NO_UPDATE_CHECK=1` (or `doctor.py --offline`; automatically disabled in CI).
- **CLI users**: re-run `npx skills add yucben/geo-article-factory-skill`, then run `python3 <SKILL_DIR>/scripts/doctor.py --workspace . --install-deps`.
- **Standalone / WorkBuddy users**: check for local edits, preserve customizations, update only installed skill folders (`skills/setup-geo-factory-skill`, `skills/geo-article-factory`, `skills/geo-topic-planner`, `skills/geo-cms-publisher`) and **keep** your workspace's `profiles/`, `articles/`, `knowledge-bases/`, and `.geo-factory-local.json` intact.

---

## Onboard a Project & Launch Workbench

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

python3 skills/geo-article-factory/scripts/workbench.py --workspace . --ensure-running --open
# Or from a cloned repo root:
npm run workbench
```

## Run Tests

```bash
npm test
```

## License

[MIT License](LICENSE)
