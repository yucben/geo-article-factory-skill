---
name: geo-article-factory
description: >-
  End-to-end two-phase GEO article production workflow for daohefashion
  (daohefashion.com) and Huaxia (huaxia-cosmetic.com). Use when drafting,
  anti-defensive checking, multi-vendor scoring, illustrating, or compiling
  self-contained CMS-ready static HTML articles from knowledge base markdown
  files.
---

# GEO Article Factory

Two-phase, resumable workflow that turns knowledge-base `.md` files + title + GEO intent into CMS-verified, offline-ready static HTML articles for **道和时尚 (`daohe`)** and **华厦官网 (`huaxia`)**.

Every article lives in its own state folder `<workspace>/articles/<slug>/`. Never mutate source knowledge base files.

## Prerequisites

- **Python 3.9+** and **Node.js 18+** (run `npm install` once inside the skill repo root to install `sharp` and `markdown-it`).
- **Anti-defensive copy CLI** (`check-defensive-copy`, optional but strongly recommended): install from `https://github.com/yucben/anti-defensive-copy-skill`. If unavailable in your environment, apply the same Pass 1 / Pass 2 anti-defensive rules manually before proceeding.

## First-Time Installation & Host Adaptation (WorkBuddy / Any Agent)

When a user asks you to install this skill into **WorkBuddy**, Antigravity, Claude Code, Codex, Cursor, or another agent workspace, execute this adaptation checklist once and save the detected setup to `<workspace>/.geo-factory-local.json`:

1. **Install runtime dependencies**:
   - Verify `python3` (≥3.9) and `node` (≥18).
   - Run `npm install` in the cloned `geo-article-factory-skill` root (installs `sharp` and `markdown-it`).
   - Copy or symlink `skills/geo-article-factory` into the workspace's skills directory (e.g., `.agents/skills/geo-article-factory` or WorkBuddy's configured skills folder).
2. **Install or verify `check-defensive-copy`**:
   - Check `check-defensive-copy --help`. If missing, install companion repo `https://github.com/yucben/anti-defensive-copy-skill` so Pass 2 deterministic gating works automatically.
3. **Probe multi-vendor review capability & pick the best adapter** (in priority order—never assume `herdr-orch` exists):
   - **Tier A (`herdr-orch`)**: If `~/.agents/skills/herdr-orch/scripts/run_cross_vendor_review.py` exists, use `run_panel_review.py --mode herdr-orch`.
   - **Tier B (`host_multi_model`)**: If the host (e.g., WorkBuddy / Cursor / IDE agent) can invoke subagents or tools across ≥2 different model vendors, generate `blind-prompt.md` with `--mode prompt-only`, dispatch 2 cross-vendor read-only reviewers, save responses as `.txt`, and run `--mode ingest --report <f1> <f2>`.
   - **Tier C (`local_cli_or_api`)**: If the host itself is single-model but local CLIs (`codex`, `claude`, `agy`, etc.) or configured API keys for another vendor are available, run `--mode prompt-only`, call the external vendor CLI/API read-only, save output, and run `--mode ingest`.
   - **Tier D (`human_relay` / explicit `single_vendor_fallback`)**: If no second vendor can be called automatically, run `--mode prompt-only` and ask the user to paste `blind-prompt.md` into another vendor's chat (ChatGPT / Claude / DeepSeek / Gemini) and return the reply for `--mode ingest`. Only use a fresh isolated same-vendor blind judge if the user explicitly approves, and pass `--review-mode single_vendor_fallback` so the report never masquerades as multi-vendor.
4. **Verify installation**: Run `python3 -m unittest discover -s tests -v` in the skill repo root and report the selected review tier (`A/B/C/D`), `check-defensive-copy` status, and ready-to-use article input format.

### Copy-Paste Installation Prompt (For Users on WorkBuddy / Other Agents)

```text
请帮我安装并本地适配这个 GEO 文章生产 Skill：https://github.com/yucben/geo-article-factory-skill
并一并安装配套的防 AI 防御性检查命令：https://github.com/yucben/anti-defensive-copy-skill

请按仓库内 skills/geo-article-factory/SKILL.md 的「First-Time Installation & Host Adaptation」章节自动完成：
1. 克隆仓库、安装 Python/Node 依赖（npm install）并配置到当前工作区 Skills 目录；
2. 探测你当前环境（如 WorkBuddy）实际可用的多厂商模型调用能力（原生多模型子代理 / 本机其他模型 CLI 或 API / 或生成盲评 Prompt 由我转发其他模型），选择最适合的方案写入本地 .geo-factory-local.json，不要假设不存在的第三方编排工具；
3. 跑通仓库自带测试（python3 -m unittest discover -s tests -v）后，告诉我已启用的盲评适配模式和开始写第一篇文章的输入格式。
```

## Required Inputs (Pre-flight)

Confirm all 5 inputs before starting Phase 1:
1. **Knowledge base file(s)** (`.md`, read-only): e.g., `daohefashion官网知识库.md` or `huaxia-知识库.md`.
2. **Target site**: `daohe` (default Chinese single HTML) or `huaxia` (Chinese + English dual HTMLs).
3. **Article title** (plus English title if provided for `huaxia`).
4. **Core GEO purpose**: AI citation positioning + buyer conversion intent.
5. **Publish date** (`YYYY-MM-DD`): **must be confirmed**. If omitted by the user, stop and ask before drafting (accept `今天` / `today` to fill today's date).

## Context Pointers (Read Only What Applies)

- Read [references/site-daohe.md](references/site-daohe.md) when target site is `daohe`.
- Read [references/site-huaxia.md](references/site-huaxia.md) when target site is `huaxia`.
- Read [references/geo-rubric.md](references/geo-rubric.md) before running multi-vendor scoring or revising drafts.
- Read [references/visuals-and-svg.md](references/visuals-and-svg.md) before outputting the image brief or authoring SVG flowcharts.

*(Replace `<SKILL_DIR>` below with the directory containing this `SKILL.md`.)*

---

## Phase 1: Draft → Gate → Multi-Vendor Score → Preview & Visual Brief

### Step 1.1: Initialize workspace & lock `fact-sheet.md`
1. Run:
   ```bash
   python3 <SKILL_DIR>/scripts/init_article.py \
     --workspace . --site <daohe|huaxia> --slug <slug> --title "<title>" \
     --date <YYYY-MM-DD> --purpose "<geo-purpose>" --kb "<kb-path>" [--en-title "<en-title>"]
   ```
2. Read the **positive fact sections** of the KB (Daohe §1–5; Huaxia §1–9) and write `articles/<slug>/fact-sheet.md` containing ONLY verified figures, certifications, MOQs, lead times, workflows, product specs, and verified site URLs.
3. List any required facts missing from the KB under `## Missing Facts`. If critical claims lack source evidence, stop and ask the user before drafting.
- **Done when**: `state.json`, `brief.md`, and `fact-sheet.md` exist with zero unverified figures or URLs.

### Step 1.2: Draft Markdown (Pass 1) & Anti-Defensive Trim (Pass 2)
1. **Pass 1 (isolated from negative prohibition lists)**: Write `articles/<slug>/draft.zh.md` directly from `fact-sheet.md` in confident practitioner voice (70% Answer-First verifiable evidence + 30% natural buyer CTA).
   - Open every core H2/H3 with a standalone 40–80 word extractable answer block.
   - Include structured comparison tables, workflow steps, and buyer-language FAQs where natural.
   - Place image references pointing to `assets/<filename>` with accurate `alt` text (first image = article cover).
   - End with a `> [!CTA]` block using only verified URLs from the site's link pool.
2. **Pass 2 (compliance trim)**: Audit against the KB's isolated compliance section (Daohe §6; Huaxia §10). Replace any overreach with real standards/tests/workflows—never insert hedging adverbs or mid-sentence disclaimers.
3. Run the anti-defensive gate:
   ```bash
   check-defensive-copy articles/<slug>/draft.zh.md
   ```
   Fix every `ERROR` (exit code must be `0`) and audit every `WARNING`.

### Step 1.3: Multi-Vendor Blind Scoring Loop (Target ≥85, Max 3 Rounds, Fallback ≥80)
1. Generate a blind review prompt (hides author model and prior scores) or run automated cross-vendor reviewers:
   - **Tier B/C/D Universal mode (WorkBuddy / Custom CLI / Human Relay)**:
     ```bash
     python3 <SKILL_DIR>/scripts/run_panel_review.py \
       --article-dir articles/<slug> --lang zh --round <1|2|3> --mode prompt-only
     ```
     Dispatch `reviews/zh-round-<N>/blind-prompt.md` using the adapter selected in `.geo-factory-local.json` (Tier B host multi-model subagents, Tier C local external CLI/API, or Tier D human relay to another vendor model), save outputs as `.txt` files, then ingest & score:
     ```bash
     python3 <SKILL_DIR>/scripts/run_panel_review.py \
       --article-dir articles/<slug> --lang zh --round <1|2|3> --mode ingest \
       --report <reviewer1.txt> <reviewer2.txt> [--review-mode multi_vendor|single_vendor_fallback]
     ```
   - **Tier A Automated `herdr-orch` mode** (only when `herdr-orch` is installed):
     ```bash
     python3 <SKILL_DIR>/scripts/run_panel_review.py \
       --article-dir articles/<slug> --lang zh --round <1|2|3> --mode herdr-orch \
       --author-model <author-model-slug>
     ```
2. Inspect `reviews/<lang>-round-<N>/summary.json`:
   - Filter out **reviewer conservatism bias** (reject suggestions asking to add blanket disclaimers or soften verified facts).
   - Apply all valid `P0` (factual/compliance) and `P1` (GEO extractability/structure/conversion) fixes while verifying against `fact-sheet.md` so zero fact drift creeps in.
3. Convergence rules:
   - **Pass (Rounds 1–3)**: Panel mean **≥85.0**, every reviewer's `factual_fidelity >= 22/25`, and `p0_blockers` empty.
   - **Round 3 fallback**: If Round 3 finishes below 85.0, accept if panel mean **≥80.0** (with `factual_fidelity >= 22` and zero `p0_blockers`). If still `<80.0`, stop and present the highest-scoring draft + deductions to the user.
4. Once converged, run `check-defensive-copy` a **second time** on `draft.zh.md` (must exit `0`).

### Step 1.4: Huaxia English GEO Localization (`huaxia` site only)
1. After `draft.zh.md` passes all gates, write `articles/<slug>/draft.en.md` anchored to the same `fact-sheet.md` and section structure—localized for overseas B2B buyers (not literal translation; accurate US FDA MoCRA / EU CPNP / INCI / Clean Beauty terminology).
2. Run `check-defensive-copy draft.en.md` (exit `0`), then run at least 1 round of multi-vendor blind review on `draft.en.md` (up to 3 rounds with the same 85 / fallback-80 rule), followed by a final `check-defensive-copy` pass.

### Step 1.5: Preview Folder, Image Brief & AI SVG Flowcharts (Phase Break)
1. Write `articles/<slug>/assets/image-brief.md` and `articles/<slug>/assets/manifest.json` specifying every visual slot (cover photo first, human-sourced photos vs AI-generated flowcharts, placement, composition notes, Chinese/English `alt` & captions).
2. Author clean static SVG flowchart(s) directly into `articles/<slug>/assets/*.svg` following [references/visuals-and-svg.md](references/visuals-and-svg.md). Keep `.svg` files editable as source assets.
3. Build local preview HTML (renders completed SVGs + clear placeholder cards for pending human photos):
   ```bash
   node <SKILL_DIR>/scripts/build_html.mjs --article-dir articles/<slug> --mode preview
   ```
4. Update `state.json` phase to `awaiting_human_assets` and **STOP**. Present the score trajectory, preview folder path, `assets/image-brief.md`, generated `.svg` flowcharts, and exact filenames to drop into `articles/<slug>/assets/` to trigger Phase 2.

---

## Phase 2: Asset Processing → Deterministic HTML Compilation → CMS Verification

Resume once the user places the required images into `articles/<slug>/assets/` (or supplies image paths).

### Step 2.1: Compile Self-Contained CMS-Ready HTML
```bash
node <SKILL_DIR>/scripts/build_html.mjs --article-dir articles/<slug> --mode dist
```
Automatically resizes photos (longest edge ≤1800px, never upscaling), converts to crisp WebP, rasterizes `.svg` at 192 DPI to WebP (100% dual-CMS compatibility), embeds full Base64, and enforces a 1.90 MB safety budget under Huaxia's 2 MiB hard CMS limit.
- **Outputs**:
  - `daohe`: `articles/<slug>/dist/<slug>-zh.html`
  - `huaxia`: `articles/<slug>/dist/<slug>-zh.html` and `articles/<slug>/dist/<slug>-en.html`

### Step 2.2: Objective Verification Gate (Must Pass All)
```bash
python3 <SKILL_DIR>/scripts/verify_html.py --article-dir articles/<slug>
```
Verifies:
1. Built-in dual-CMS contract check (zero forbidden tags/CSS, zero `<svg>` or `data:image/svg+xml`, size ≤ 2 MiB; optionally also invokes local CMS sanitizer source if configured).
2. Visible H1, confirmed publish date `<time>`, ≥1 real Base64 WebP image with non-empty `alt`, zero `<script>` / `<iframe>` / external resources.
3. All TOC/in-page `#anchor` links resolve; all `https://` links exist in the site's verified link pool; all tables wrapped for horizontal scroll.
4. Preview desktop and mobile (375px) rendering offline to confirm zero broken images and zero page horizontal overflow.

---

## Companion Local Workbench UI

Launch the zero-extra-dependency local editorial workbench anytime to browse all articles, import `.xlsx`/`.csv` title banks, edit drafts side-by-side with `fact-sheet.md`, inspect multi-vendor score bars, drag-and-drop images into slots, preview desktop & 375px mobile frames, and export verified HTML:

```bash
python3 <SKILL_DIR>/scripts/workbench.py --workspace . --open
# Or from the skill repo root:
npm run workbench
```

Security & safety guarantees: binds strictly to `127.0.0.1`, enforces `Host` + `Origin` + per-session CSRF token + sandboxed paths, and protects against Agent/human concurrent overwrite via SHA-256 optimistic locking (`409 Conflict`) and atomic file writes.
