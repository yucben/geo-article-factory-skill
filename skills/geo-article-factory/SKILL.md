---
name: geo-article-factory
description: >-
  Generic, plug-and-play two-phase GEO article production workflow and local
  workbench for any brand or B2B/B2C website. Use when onboarding a new site
  profile, drafting from knowledge base markdown files, anti-defensive gating,
  multi-vendor blind scoring, illustrating, or compiling self-contained Base64
  static HTML articles.
---

# GEO Article Factory (Generic Profile-Driven Engine)

Two-phase, resumable workflow that turns **any project's** knowledge-base `.md` files + title + GEO intent + plug-and-play **Site Profile** into CMS-verified, offline self-contained Base64 WebP static HTML articles.

Every article lives in `<workspace>/articles/<slug>/`. Every project/website configuration lives in `<workspace>/profiles/<site-id>/` (overriding built-in starter examples). Never mutate source knowledge base files.

## Prerequisites

- **Python 3.9+** and **Node.js 18+ LTS** (if a fresh machine has neither, install Python from `python.org` and Node.js LTS from `nodejs.org`, then run `npm install` once inside `<SKILL_DIR>` — or click **"一键自动安装"** inside the local workbench's Environment Health modal).
- **Anti-defensive copy CLI** (`check-defensive-copy`, strongly recommended): install from `https://github.com/yucben/anti-defensive-copy-skill`. If unavailable, apply the Pass 1 / Pass 2 anti-defensive rules manually.

## First-Time Installation & Host Adaptation (WorkBuddy / Cindy / Any Agent)

When a user asks you to install this skill into **WorkBuddy**, **Cindy**, Antigravity, Claude Code, Codex, Cursor, or another agent workspace, execute this adaptation checklist once and save the detected setup to `<workspace>/.geo-factory-local.json`:

1. **Install runtime dependencies**:
   - Check `python3 --version` (≥3.9) and `node --version` (≥18). If either is missing on a fresh computer, give the user the exact OS install command (e.g., `winget install OpenJS.NodeJS.LTS` on Windows or `brew install node` on macOS) before continuing.
   - Copy or symlink `skills/geo-article-factory` into the workspace's skills directory (e.g., `.agents/skills/geo-article-factory` or the host's configured skills folder).
   - Run `npm install` **inside the installed `geo-article-factory` skill folder** (`skills/geo-article-factory/` ships its own `package.json` for `sharp` and `markdown-it`) so the skill works standalone in any workspace without extra environment variables.
2. **Install or verify `check-defensive-copy`**:
   - Check `check-defensive-copy --help`. If missing, install `https://github.com/yucben/anti-defensive-copy-skill`.
3. **Probe multi-vendor review capability & pick the best adapter** (never assume `herdr-orch` exists):
   - **Tier A (`herdr-orch`)**: If `~/.agents/skills/herdr-orch/scripts/run_cross_vendor_review.py` exists, use `run_panel_review.py --mode herdr-orch`.
   - **Tier B (`host_multi_model`)**: If the host can invoke subagents across ≥2 different model vendors, generate `blind-prompt.md` with `--mode prompt-only`, dispatch 2 cross-vendor read-only reviewers, save responses as `.txt`, and run `--mode ingest --report <f1> <f2>`.
   - **Tier C (`local_cli_or_api`)**: If local CLIs (`codex`, `claude`, `agy`, etc.) or external API keys exist, run `--mode prompt-only`, invoke the external model read-only, and run `--mode ingest`.
   - **Tier D (`human_relay` / explicit `single_vendor_fallback`)**: Run `--mode prompt-only` and ask the user to paste `blind-prompt.md` into another vendor's chat and return the reply for `--mode ingest`. Only use an isolated same-vendor blind judge with explicit user approval, passing `--review-mode single_vendor_fallback`.
4. **Verify installation**: Run `python3 -m unittest discover -s tests -v`, then report the active review tier (`A/B/C/D`), `check-defensive-copy` status, and how to launch the workbench (`npm run workbench`).

### Copy-Paste Installation Prompt (For Users on WorkBuddy / Cindy / Other Agents)

```text
请帮我安装并本地适配这个通用 GEO 文章生产 Skill：https://github.com/yucben/geo-article-factory-skill
并一并安装配套的防 AI 防御性检查命令：https://github.com/yucben/anti-defensive-copy-skill

请按仓库内 skills/geo-article-factory/SKILL.md 的「First-Time Installation & Host Adaptation」章节自动完成：
1. 克隆仓库、安装 Python/Node 依赖（npm install）并配置到当前工作区 Skills 目录；
2. 探测你当前环境（如 WorkBuddy / Cindy）实际可用的多厂商模型调用能力，选择最适合的方案写入本地 .geo-factory-local.json，不要假设不存在的第三方编排工具；
3. 跑通仓库自带测试（python3 -m unittest discover -s tests -v）后，告诉我已启用的盲评适配模式、如何为新项目建档（init_profile.py）以及如何启动本地小工作台。
```

## Context Pointers (Read Only What Applies)

- Read [references/site-profiles.md](references/site-profiles.md) when onboarding a new website/project or customizing colors, fonts, links, or redlines.
- Read `<workspace>/profiles/<site-id>/editorial-guide.md` (if present) before drafting for that site.
- Read [references/geo-rubric.md](references/geo-rubric.md) before running multi-vendor scoring or revising drafts.
- Read [references/visuals-and-svg.md](references/visuals-and-svg.md) before outputting the image brief or authoring SVG flowcharts.

*(Replace `<SKILL_DIR>` below with the directory containing this `SKILL.md`.)*

---

## Step 0: Onboard Any New Project (One-Time Per Website, ~3 Minutes)

If `<workspace>/profiles/<site-id>/profile.json` does not exist yet, create it from a knowledge base `.md` (and optional `sitemap.xml`):

```bash
python3 <SKILL_DIR>/scripts/init_profile.py \
  --workspace . --id <site-id> --name "<Brand Name>" --site-url "<https://example.com/>" \
  --languages <zh|en|zh,en> --theme-preset <warm-editorial|olive-gold|modern-slate> \
  --kb <path/to/kb.md> [--sitemap <sitemap.xml>]
```

Review the generated `profiles/<site-id>/profile.json` and `editorial-guide.md` with the user (colors, verified internal links, compliance redlines, locked terminology). You can also create profiles directly in the local workbench UI.

---

## Phase 1: Draft → Gate → Multi-Vendor Score → Preview & Visual Brief

Required inputs: **Site Profile ID**, **Knowledge base `.md` file(s)**, **Article title** (plus English title for bilingual profiles), **Core GEO purpose**, and **confirmed Publish date (`YYYY-MM-DD`, ask if missing)**.

### Step 1.1: Initialize workspace & lock `fact-sheet.md`
1. Run:
   ```bash
   python3 <SKILL_DIR>/scripts/init_article.py \
     --workspace . --site <site-id> --slug <slug> --title "<title>" \
     --date <YYYY-MM-DD> --purpose "<geo-purpose>" --kb "<kb-path>" [--en-title "<en-title>"]
   ```
2. Read the **positive fact sections** of the KB and write `articles/<slug>/fact-sheet.md` containing ONLY verified figures, certifications, workflows, specs, and verified site URLs.
3. List any required missing facts under `## Missing Facts`. If critical claims lack source evidence, stop and ask the user before drafting.

### Step 1.2: Draft Markdown (Pass 1) & Anti-Defensive Trim (Pass 2)
1. **Pass 1 (isolated from negative prohibition lists)**: Write `articles/<slug>/draft.<primary_lang>.md` from `fact-sheet.md` and `editorial-guide.md` in confident practitioner voice (70% Answer-First verifiable evidence + 30% concrete CTA).
   - Open every core H2/H3 with a standalone 40–80 word extractable answer block.
   - **Optional High-Converting Editorial Blocks** (great for `sidebar-toc` / B2B buying guides):
     - `> [!SUMMARY]` right after H1: 2–3 sentence executive summary rendered as a soft elevated card above the fold.
     - `> [!HERO-CTA]` right after summary: 1–2 verified links (`- [Primary CTA](https://...)` / `- [Secondary CTA](https://...)`) rendered as primary solid + secondary outlined pill buttons.
     - Recommended B2B decision-guide spine: Core Definition → Step-by-Step Verification (`Step 1..N`) → Comparison Table → Buyer Question-to-Verify 2-Column Table → Pre-Quote Preparation Checklist → FAQ.
   - Include structured comparison tables, process steps, and buyer-language FAQs where natural.
   - **Rich Contextual Internal Linking (内链论据强化)**: Weave **3–6 contextual internal links** across core H2/H3 arguments—linking specific product specs, manufacturing/capability pages, FAQ/terms pages, and in-depth guides as verifiable supporting evidence (use descriptive anchor text like `[洁净车间与研发能力](https://...)`, never generic "点击这里" / "click here"). Every URL MUST come verbatim from `profile.verified_links` / `fact-sheet.md` (zero invented paths).
   - Place image references pointing to `assets/<filename>` with accurate `alt` text (first image = overview cover).
   - End with a `> [!CTA]` block containing 1–2 concrete next-step conversion links from the active profile's verified link pool.
2. **Pass 2 (compliance trim)**: Audit against the profile's `compliance_redlines` and the KB's compliance section. Replace overreach with real standards/tests/workflows—never insert hedging adverbs or mid-sentence disclaimers.
3. Run `check-defensive-copy articles/<slug>/draft.<primary_lang>.md` until exit code `0`.

### Step 1.3: Multi-Vendor Blind Scoring Loop (Target ≥85, Max 3 Rounds, Fallback ≥80)
1. Run blind review (prompt automatically injects the active profile's redlines & locked terminology, while hiding author model and prior scores):
   - **Universal mode (Tier B/C/D)**:
     ```bash
     python3 <SKILL_DIR>/scripts/run_panel_review.py \
       --article-dir articles/<slug> --lang <lang> --round <1|2|3> --mode prompt-only
     # After collecting reviewer replies:
     python3 <SKILL_DIR>/scripts/run_panel_review.py \
       --article-dir articles/<slug> --lang <lang> --round <1|2|3> --mode ingest \
       --report <reviewer1.txt> <reviewer2.txt> [--review-mode multi_vendor|single_vendor_fallback]
     ```
   - **Automated `herdr-orch` mode (Tier A)**:
     ```bash
     python3 <SKILL_DIR>/scripts/run_panel_review.py \
       --article-dir articles/<slug> --lang <lang> --round <1|2|3> --mode herdr-orch \
       --author-model <author-model-slug>
     ```
2. Inspect `reviews/<lang>-round-<N>/summary.json`, filter out reviewer conservatism bias, apply valid P0/P1 fixes with zero fact drift against `fact-sheet.md`.
3. Convergence: **Rounds 1–3 ≥85.0** passes; if Round 3 finishes below 85.0, accept if **≥80.0** (both require `factual_fidelity >= 22/25` and zero `p0_blockers`). Otherwise escalate to user.
4. Re-run `check-defensive-copy` after convergence (`0 ERROR`).

### Step 1.4: Secondary Language Localization (For Bilingual Profiles)
If `profile.languages` contains a second language (e.g., `["zh", "en"]`), localize `draft.en.md` from the finalized primary draft + shared `fact-sheet.md` for target-market search intent, then run `check-defensive-copy` + multi-vendor blind review on `draft.en.md`.

### Step 1.5: Preview Folder, Image Brief & AI SVG Flowcharts (Phase Break)
1. Write `articles/<slug>/assets/image-brief.md` and `articles/<slug>/assets/manifest.json`.
2. Author clean static `.svg` flowchart(s) into `articles/<slug>/assets/` matched to the active profile's palette.
3. Build local preview HTML:
   ```bash
   node <SKILL_DIR>/scripts/build_html.mjs --article-dir articles/<slug> --mode preview
   ```
4. Set `state.json` phase to `awaiting_human_assets` and **STOP** for human-sourced photos (can be dragged straight into the local workbench UI).

---

## Phase 2: Deterministic Base64 HTML Build → Contract Verification

### Step 2.1: Compile Self-Contained Base64 Static HTML
```bash
node <SKILL_DIR>/scripts/build_html.mjs --article-dir articles/<slug> --mode dist
```
Compresses photos (≤1800px WebP, never upscaling), rasterizes `.svg` at 192 DPI to WebP, embeds complete Base64 data URIs, injects profile-scoped CSS variables, and enforces the profile's HTML byte budget.

### Step 2.2: Objective Verification Gate
```bash
python3 <SKILL_DIR>/scripts/verify_html.py --article-dir articles/<slug>
```
Verifies scoped container class, single H1, confirmed publish date `<time>`, Base64 WebP cover & non-empty `alt`, zero `<script>`/`<iframe>`/`<svg>`/remote resources, resolved `#anchor` links, profile allowlisted URLs, table scroll wrappers, and byte cap.

---

## Companion Local Workbench UI

```bash
python3 <SKILL_DIR>/scripts/workbench.py --workspace . --open
# Or from the skill repo root:
npm run workbench
```

Supports dynamic Site Profiles (create/switch projects in UI), native `.md` knowledge base file picker (auto-imports into `knowledge-bases/`), `.xlsx`/`.csv` title-bank import, side-by-side `fact-sheet.md` editing with SHA-256 optimistic lock (`409 Conflict`), 4-dimension score bars + manual relay drawer, drag-and-drop asset slots, desktop & 375px mobile sandboxed `<iframe>` preview, and one-click HTML copy/download.
