---
name: geo-article-factory
description: >-
  Generic, plug-and-play two-phase GEO article production workflow, local
  workbench, and standalone Markdown + Images to Base64 static HTML converter
  for any brand or B2B/B2C website. Use when onboarding a new site profile,
  drafting from knowledge base markdown files, anti-defensive gating,
  pre-review linting, multi-vendor blind scoring, illustrating, or directly
  converting any Markdown file + local images into CMS-safe offline Base64 HTML.
compatibility: >-
  Requires Python 3.9+ and Node.js 18+ LTS (sharp + markdown-it installed via
  npm inside the skill directory; Node.js 22.6+ if using optional TypeScript
  CMS sanitizer hooks). Formal review and export require anti-defensive-copy
  and its working checker. Works on Linux, macOS, WSL, and Windows across any
  Agent Skills compatible host.
---

# GEO Article Factory (Generic Profile-Driven Engine)

Two-phase, resumable workflow that turns **any project's** knowledge-base `.md` files + title + GEO intent + plug-and-play **Site Profile** into CMS-verified, offline self-contained Base64 WebP static HTML articles.

Every article lives in `<workspace>/articles/<slug>/`. Every project/website lives in its own self-contained folder `<workspace>/profiles/<site-id>/` (containing `profile.json`, `editorial-guide.md`, `sitemap-links.json`, `knowledge-base/`, `assets/`, `batches/`, and `publish-guide.md`—real files, no symlinks). Machine-local CMS validator hooks live in `<workspace>/.geo-factory-local.json`. Never mutate source knowledge base files outside the workspace.

## Context Pointers (Read Only What Applies)

- **First use or unfinished setup**. Start `setup-geo-factory-skill` for a local sample and one question at a time. Follow the [installation guide](references/installation-and-hosts.md) to install the four GEO skills plus `anti-defensive-copy`. Only report a complete installation when `doctor.py --offline` reports `installation_complete=true`. Use `preview_ready` for previews.
- **Before drafting**. Read the installed `anti-defensive-copy/SKILL.md` and apply its writing and editing passes. The checker runs again before review, final acceptance and export. Report warnings. Resolve any missing checker or error before proceeding. Only `completed=true` in the verification report indicates formal acceptance.
- **Safe upgrades & update checks**: `doctor.py` and the local workbench silently check for newer releases once per 24 hours (offline-safe; disable via `GEO_FACTORY_NO_UPDATE_CHECK=1` or `--offline`). When upgrading standalone folders, check for customizations first. Update only installed skills and preserve workspace `profiles/`, `articles/`, `knowledge-bases/`, or `.geo-factory-local.json`.
- **Onboarding a new site** (self-contained project folders, themes, `terminology_rules`, `lang_url_rules`, `asset-library.json`): read [references/site-profiles.md](references/site-profiles.md).
- **Site editorial voice**: read `<workspace>/profiles/<site-id>/editorial-guide.md` (if present) before drafting.
- **Blind scoring & revision**: read [references/geo-rubric.md](references/geo-rubric.md) before running or revising blind reviews.
- **Visuals, captions & SVG flowcharts**: read [references/visuals-and-svg.md](references/visuals-and-svg.md) before outputting the image brief or authoring `.svg` diagrams.
- **Upstream topic planning (separate companion skill)**: when selecting monthly high-intent GEO short questions, maintaining the Core Question Bank / Monthly Sampling Sheet, or scoring candidate titles via market-routed AI judges (Doubao/GPT), use the sibling `geo-topic-planner` skill (`skills/geo-topic-planner/SKILL.md`) to generate `batch-plan.json` for `init_batch.py`.
- **CMS publishing (separate companion skill)**: when the user explicitly asks to upload/publish exported HTMLs to a CMS backend, hand off `<bundle-dir>/publish-manifest.json` to the sibling `geo-cms-publisher` skill (`skills/geo-cms-publisher/SKILL.md`).

*(Replace `<SKILL_DIR>` below with the directory containing this `SKILL.md`. On Windows where `python3` is unavailable, substitute `python` or `py -3`.)*

---

## Fast-Path: Direct Markdown + Images → Static HTML (Skip Phase 1)

If the user **already has a finished `.md` file + local images** and only wants an offline Base64 WebP CMS-ready static HTML (no GEO drafting, no `state.json`, no project setup required), run this single command and stop:

```bash
python3 <SKILL_DIR>/scripts/convert_md_to_html.py \
  --md <path/to/article.md> [--images-dir <path/to/images>] \
  [--theme emerald-clean|warm-editorial|olive-gold|modern-slate|daohefashion|huaxia-cosmetic] \
  [--layout adaptive|single-column|sidebar-toc] \
  [--site <site-id> --workspace .] [--date <YYYY-MM-DD>] [--out <output.html>]
```

Standalone conversions default to a right-hand table of contents on wide screens. A saved site profile keeps its layout. To try full-width tables for one conversion, pass `--layout adaptive`. See [site profiles](references/site-profiles.md#article-layout) for the persistent setting and CMS sizing.

Reuses the exact same WebP/SVG compiler and contract verifier (`build_html.mjs` + `verify_html.py`). Built-in profiles `daohe` (`daohefashion.com`) and `huaxia` (`huaxia-cosmetic.com`) work out of the box via `--site daohe` / `--site huaxia`, or use `--theme daohefashion` / `--theme huaxia-cosmetic` for standalone visual styling with arbitrary links.

---

## Step 0: Onboard Any New Project (One-Time Per Website, ~3 Minutes)

If `<workspace>/profiles/<site-id>/profile.json` is missing, check for existing project files before retrying. Preserve previously imported material. Reuse details the user already supplied and ask for the next missing requirement one question at a time, unless they request a single checklist. Defer optional details until they matter.

1. **Site name, primary URL, languages** (`zh`, `en`, or `zh,en`), and GEO object (`c`, `b`, `b_primary_c_secondary`, or `c_primary_b_secondary`) plus article URL template (e.g., `https://example.com/guides/{slug}/`),
2. **Knowledge base `.md` file location**,
3. **Vetted real photo / asset library directory** (optional, copied into `profiles/<site-id>/assets/` with zero symlinks),
4. **Local CMS validator path** (optional, saved privately into `.geo-factory-local.json`).

Then run:

```bash
python3 <SKILL_DIR>/scripts/init_profile.py \
  --workspace . --id <site-id> --name "<Brand Name>" --site-url "<https://example.com/>" \
  --languages <zh|en|zh,en> --geo-audience <c|b|b_primary_c_secondary|c_primary_b_secondary> \
  --theme-preset <emerald-clean|warm-editorial|olive-gold|modern-slate|daohefashion|huaxia-cosmetic> \
  [--layout adaptive|single-column|sidebar-toc] \
  --kb <path/to/kb.md> [--assets-dir <path/to/real-photos>] \
  [--article-url-zh "<https://example.com/zh/guides/{slug}/>"] \
  [--article-url-en "<https://example.com/guides/{slug}/>"] \
  [--cms-python-dir <dir>] [--cms-ts-sanitizer <file.ts>]
```

This creates a self-contained project folder `profiles/<site-id>/` (`profile.json`, `editorial-guide.md`, `publish-guide.md`, `knowledge-base/`, `assets/asset-library.json`, `batches/`). Never symlink external folders.

---

## Phase 1: Auto-Workbench → Sync Sitemap → Draft & Plan Images → Pre-Lint → Blind Score → Preview

Required inputs: **Site Profile ID**, **Knowledge base `.md` file(s)**, **GEO object** (`C端`, `B端`, `主B辅C`, or `主C辅B`), **Article title(s)**, **Core GEO purpose**, and **confirmed Publish date (`YYYY-MM-DD`, ask if missing)**.

### Step 1.0: Auto-Open Workbench & Sync Live Sitemap (Before Every Run)
1. Automatically ensure the local workbench is running and open it in the browser (reuses an existing instance cleanly):
   ```bash
   python3 <SKILL_DIR>/scripts/workbench.py --workspace . --ensure-running --open
   ```
2. Refresh live site URLs into `profiles/<site-id>/sitemap-links.json` (kept separate from `profile.json`; auto-merged at runtime; also lists `published_slugs` to avoid duplicate topics):
   ```bash
   python3 <SKILL_DIR>/scripts/sync_sitemap.py --workspace . --site <site-id>
   ```

### Step 1.1: Initialize Workspace (Single or Batch) & Lock Verbatim `fact-sheet.md`
1. **Single article**:
   ```bash
   python3 <SKILL_DIR>/scripts/init_article.py \
     --workspace . --site <site-id> --slug <slug> --title "<title>" \
     --date <YYYY-MM-DD> --purpose "<geo-purpose>" [--kb "<kb-path>"] [--en-title "<en-title>"]
   ```
   **Multi-article weekly batch (zero-404 interlinking)**:
   ```bash
   python3 <SKILL_DIR>/scripts/init_batch.py \
     --workspace . --site <site-id> --spec <batch.json> [--link-mode auto|same_day_mesh|staggered_dag]
   ```
   For a weekly five-article cluster, the batch spec can declare `cluster_type: "weekly-5"`,
   exactly one `cluster_role: "pillar"`, and four `cluster_role: "child"` items. The
   planner's `--weekly-cluster --cadence same-day` export creates this contract
   automatically. The default `hub_and_spoke` link strategy requires the pillar to
   link to every child and each child to link back to the pillar. Child-to-child
   links are optional contextual links. `dense_mesh` can be selected when every
   same-day sibling link is intentional.
   When a weekly spec omits `batch_id`, the factory derives `weekly-YYYY-MM-DD`
   from the shared publish date. It validates all five slugs, required metadata,
   KB paths, and existing article workspaces before creating any article
   directory.
   - `same_day_mesh` allows same-day links. For sequential publication, link to earlier entries in the input list. With `--strict-siblings`, earlier links are required and forward links are blocked. Resolve cycles before export.
   - `staggered_dag` (auto-selected when dates span multiple days): only links to live site pages and earlier-dated articles—blocks accidental links to future unpublished posts. Sibling links are optional contextual recommendations; weave site product/capability/FAQ/older-guide URLs freely.
2. **Verbatim Fact-Sheet Protocol**: Read the **positive fact sections** of the KB and populate `articles/<slug>/fact-sheet.md` by **quoting figures, certifications, capacity vs. output wording, regulatory scopes, and URLs verbatim** from the source KB. Preserve every scope qualifier (e.g., "factory-side technical files", "annual capacity", "key stages", "most destination markets")—never compress or paraphrase away boundaries.
3. List any required missing facts under `## Missing Facts`. If critical claims lack source evidence, stop and ask the user before drafting.

### Step 1.2: Draft Markdown (Pass 1), Compliance Trim (Pass 2) & Author Diagrams
1. **Pass 1 (isolated from negative prohibition lists)**: Write `articles/<slug>/draft.<primary_lang>.md` from `fact-sheet.md` and `editorial-guide.md` in confident practitioner voice (70% Answer-First verifiable evidence + 30% concrete CTA).
   - Open every core H2/H3 with a standalone 40–80 word extractable answer block.
   - **Optional High-Converting Editorial Blocks** (great for `sidebar-toc` / B2B buying guides):
     - `> [!SUMMARY]` right after H1: 2–3 sentence executive summary rendered as a soft elevated card above the fold.
     - `> [!HERO-CTA]` right after summary: 1–2 verified links rendered as primary solid + secondary outlined pill buttons.
     - Recommended B2B decision-guide spine: Core Definition → Step-by-Step Verification (`Step 1..N`) → Comparison Table → Buyer Question-to-Verify 2-Column Table → Pre-Quote Preparation Checklist → FAQ.
   - **Rich Contextual Internal Linking**: Weave **3–6 contextual internal links** across core H2/H3 arguments using descriptive anchor text. Every URL MUST come verbatim from `profile.verified_links` / `fact-sheet.md` (plus any planned batch sibling URLs) and respect the language's URL prefix (`lang_url_rules`).
   - **Plan images before the first review.** Write `assets/manifest.json` and `assets/image-brief.md` using the [visual guide](references/visuals-and-svg.md). Give each slot a stable ID and filename. Put each image on its own line between blank lines, e.g. `![](assets/cover.webp)`. Put the cover first when required. Supply grounded Alt and captions for each language in the manifest. Inline Markdown values take precedence.
   - Finish and inspect referenced SVGs before scoring. Reserve ordinary photo paths now. Photos can arrive later. Use a placeholder in the preview and mark sourcing as pending in the brief. Never invent details about a photo you have not seen.
   - End with a `> [!CTA]` block containing 1–2 concrete next-step conversion links from the active profile's verified link pool.
2. **Pass 2 (compliance trim)**: Audit against the profile's `compliance_redlines` and the KB's compliance section. Replace overreach with real standards/tests/workflows—state boundaries cleanly once without hedging adverbs or blanket disclaimers.

### Step 1.3: Deterministic Pre-Review Lint Gate (Mandatory Before Blind Scoring)
For new articles (`visual_plan_version` in `state.json`), resolve `VISUAL_PLAN` errors before scoring. For existing articles, inspect the warnings and preserve their review history. A site with `cms_constraints.require_cover_image=false` can still publish text-only articles.

Every review entry point (prompt generation, automated review, and manual report ingestion) runs the same checks before proceeding. Inspect warnings, including site-specific SVG wording suggestions. To check a draft separately, run the zero-LLM lint gate across `draft.<lang>.md`, referenced `.svg` `<text>` nodes, and `assets/manifest.json` captions:

```bash
python3 <SKILL_DIR>/scripts/pre_review_lint.py \
  --article-dir articles/<slug> --lang <lang> [--cluster-links <cluster-links.json>]
```

Fix every error (terminology rule violations in prose/SVG/captions, unverified URLs, bilingual cross-language routing leaks, missing sibling links, and `check-defensive-copy` errors) until exit code `0` **before** calling cross-vendor reviewers.

If the profile requires verified links, include a clickable link to a verified site or cluster page in the body or CTA. A URL inside a code sample does not count.

### Step 1.4: Multi-Vendor Blind Scoring Loop (Target ≥85, Max 3 Rounds, Fallback ≥80)

When resuming work, use `verify_html.py --article-dir articles/<slug> --review-status` to check each language. Re-review a changed title in that language and a changed shared fact sheet in every language. Changing only the release date requires a rebuild and verification. Older reviews can still be checked against a matching original or archived prompt. If the review evidence is missing, preserve the old reports and request a fresh review before delivery.

1. Run blind review (prompt automatically injects active profile redlines, locked terminology, verified links, referenced figure captions, and extracted `.svg` text while hiding author model and prior scores):
   - **Universal mode (Tier B/C/D)**: Record the writing model in `state.json` as `author_model` for workbench reviews or supply it at ingestion. Without this information, only reviewer-to-reviewer independence can be checked.
     ```bash
     python3 <SKILL_DIR>/scripts/run_panel_review.py \
       --article-dir articles/<slug> --lang <lang> --round <1|2|3> --mode prompt-only
     # After collecting reviewer replies:
     python3 <SKILL_DIR>/scripts/run_panel_review.py \
       --article-dir articles/<slug> --lang <lang> --round <1|2|3> --mode ingest \
       --author-model <author-model-slug> --report <reviewer1.txt> <reviewer2.txt> [--review-mode multi_vendor|single_vendor_fallback]
     ```
   - **Automated `herdr-orch` mode (Tier A, `--fallback` enabled by default)**:
     ```bash
     python3 <SKILL_DIR>/scripts/run_panel_review.py \
       --article-dir articles/<slug> --lang <lang> --round <1|2|3> --mode herdr-orch \
       --author-model <author-model-slug>
     ```
2. Inspect `reviews/<lang>-round-<N>/summary.json`, filter out reviewer conservatism bias, apply valid P0/P1 fixes with zero fact drift against `fact-sheet.md`, and re-run `pre_review_lint.py` before the next round.
3. **Convergence & Anti-Stale Rule**:
   - **Rounds 1–3 ≥85.0** passes; Round 3 `<85.0` accepts if **≥80.0** (both require `factual_fidelity >= 22/25` and `p0_blockers == []`).
   - If only 1 reviewer succeeds in `multi_vendor` mode, `summary.json` records `single_cross_vendor_degraded` and fails closed with `decision: "needs_second_vendor"` (pass `--allow-single-reviewer-pass` only with explicit operator sign-off). When a reviewer hits a vendor quota/rate limit, `run_panel_review.py` trips a workspace vendor cooldown breaker so concurrent/subsequent calls stop hammering the exhausted vendor.
   - If the decision is `needs_second_vendor`, retry the same automated command when an independent reviewer is available. The runner checks the original report, prompt, language, author and scoring policy before retaining the successful review. A changed review input requires a fresh panel. For manual ingestion, keep the original valid report and submit it alongside the missing independent report for that same prompt. Always inspect `decision` in the result. Exit code zero alone only indicates successful processing.
   - Count completed independent panels for the fallback threshold. A missing reviewer or a transport failure consumes no editorial round. Prefer retrying with the same round number. Stop at `escalate_to_human`. Older fallback decisions without distinct panel evidence need fresh reviews. An explicitly authorized first-party URL exception can be passed through with `--allow-unverified-first-party` on sites permitting it.
   - **Never report PASS after editing `draft.<lang>.md` or `.svg` without re-running blind review**: `run_panel_review.py` locks `draft_sha256` and `svg_hashes`, and locks the effective captions and alt text for the reviewed language. Legacy reviews still use the full asset manifest. A photo replacement at the same path requires a fresh build and verification. A changed draft, referenced SVG or review-visible caption also requires a fresh blind review.

### Step 1.5: Secondary Language Localization (For Bilingual Profiles)
Reuse the planned slots and localize each Alt and caption. Reserve `file_en` only for a separate English image. If `profile.languages` contains a second language (e.g., `["zh", "en"]`), localize `draft.en.md` from the finalized primary draft + shared `fact-sheet.md` for target-market search intent, then run `pre_review_lint.py` + multi-vendor blind review on `draft.en.md`.

Keep each draft's first heading consistent with its approved title. If `--en-title` was omitted, start `draft.en.md` with `# English title`. The review, preview, compiled article and publish manifest use that heading when `titles.en` is empty.

### Step 1.6: Fill Photo Slots & Preview (Phase Break)

**Preview at any stage** once a draft exists. Missing photos appear as placeholders. Local preview neither runs nor requires blind reviews.

```bash
node <SKILL_DIR>/scripts/build_html.mjs --article-dir articles/<slug> --mode preview
```

If using the workbench, open it in viewing mode by default. Make edits and rebuild previews for the user. Tell them which site, article and language to inspect. Point out the sync prompt when an open view needs refreshing. Use the CLI below to fill slots unless the user has switched to editing.

1. Set the phase to `awaiting_human_assets` when waiting for photos. Share `preview/index.html` and `assets/image-brief.md`. Label each image as pending, real (include its source), AI-generated or AI SVG. Pause for the user's assets or approval.
2. Fill existing slots in the workbench, or use the command below. Add `--lang en` only for a reserved `file_en`. Check the photo against the approved description, source rights, crop and legibility. If the picture contradicts the text, choose another image or correct the text and review the affected language.
   ```bash
   node <SKILL_DIR>/scripts/asset_tool.mjs ingest --article-dir articles/<slug> --input <photo> --slot <slot-id> --source <real_photo|ai_generated>
   python3 <SKILL_DIR>/scripts/verify_html.py --article-dir articles/<slug> --review-status
   ```
3. Check each language separately. `passed` preserves the review even if a planned photo has just arrived. `missing_assets` lists files still needed. For `stale`, inspect the errors and re-review only the affected language. For incomplete panels, resume Step 1.4. Check any in-progress review before starting another. Preserve old records and fingerprints.
4. Rebuild the preview after replacing images. A local status check reads existing records only. Every changed image still requires a fresh Phase 2 build and verification before export.

---

## Phase 2: Deterministic Base64 HTML Build → Hard Contract Verification → Export Bundle

### Step 2.1: Compile Self-Contained Base64 Static HTML
```bash
node <SKILL_DIR>/scripts/build_html.mjs --article-dir articles/<slug> --mode dist
```
Records the bytes of each referenced image during encoding. Rebuild legacy photo-based exports once to capture those fingerprints. Compresses photos (≤1800px WebP, never upscaling), rasterizes `.svg` at 192 DPI to WebP, embeds complete Base64 data URIs, injects profile-scoped CSS variables, and enforces the profile's HTML byte budget.

### Step 2.2: Objective Verification Gate (Auto-Loads Local CMS Hooks & Advances Phase)
```bash
python3 <SKILL_DIR>/scripts/verify_html.py --article-dir articles/<slug> --require-review-gate
```
Verifies blind review pass + SHA-256 anti-stale lock, scoped container class, single H1, confirmed publish date `<time>`, Base64 WebP cover & non-empty `alt`, zero forbidden tags/remote resources, resolved `#anchor` links, allowlisted URLs (merged from `profile.json`, `sitemap-links.json`, and batch `cluster-links.json`), bilingual `lang_url_rules`, byte cap, and any local CMS validator in `.geo-factory-local.json`. Automatically advances `state.json` `phase` to `completed`.

### Step 2.3: Export Bundle for CMS Publishing (Optional Hand-Off to `geo-cms-publisher`)
```bash
python3 <SKILL_DIR>/scripts/export_publish_bundle.py --workspace . --site <site-id> [--slugs <s1> <s2>]
```
Before the first CMS release, configure `article_url_template` for each language in `profiles/<site>/profile.json` using the site's actual route and `{slug}`. For a new profile, use `init_profile.py --article-url-zh ... --article-url-en ...` or send `article_url_zh` and `article_url_en` to the workbench profile API. Workbench sites created without templates need these values before publication. Existing per-article `expected_urls` take precedence.

Use a new `--out-dir` when the selection changes. If an existing folder contains an unrelated bundle or other HTML, keep it intact and export to a fresh folder.

Each explicitly selected slug must have every declared language. The manifest retains one `articles` row per HTML file with its SHA-256 digest and adds `publish_groups` in publication order. Actual same-language links determine dependencies. Include unpublished siblings in the selection, or confirm the exact live URLs in the workbench. Resolve date conflicts and circular links before export. Rebuild and re-review any affected content.

Only after explicit user authorization, give the companion `geo-cms-publisher` the manifest, workspace and site guide. It checks the export before upload and runs `scripts/sync_publish.py` after each confirmed group to update the local workbench. This tool only reads local files and records confirmed releases. See the [publisher procedure](../geo-cms-publisher/SKILL.md) for the receipt format.

### On-Demand Post-Deploy Live Audit (Run After Server Deploy Settles)
```bash
python3 <SKILL_DIR>/scripts/audit_site_links.py --workspace . --site <site-id> [--manifest <publish-manifest.json>] [--full-site]
```
Checks first-party HTTP 200 pages/links/images, `#anchors`, and bilingual routing (ERROR on failure) plus third-party outbound links (WARNING only).

---

## Companion Local Workbench UI

```bash
python3 <SKILL_DIR>/scripts/workbench.py --workspace . --ensure-running --open
# Or foreground mode:
npm run workbench
```

Auto-loads per-site CMS hooks and export directories from `<workspace>/.geo-factory-local.json`, displays the active site's bound KB filename and last-modified time, auto-syncs the sidebar every 4 seconds, and exports `.html` + `publish-manifest.json` folders in one click.
