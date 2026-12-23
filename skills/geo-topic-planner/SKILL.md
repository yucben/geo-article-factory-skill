---
name: geo-topic-planner
description: >-
  Upstream GEO topic planning, commercial-intent funnel, persistent core question
  bank, monthly citation sampling sheet, and market-routed AI judge panel skill
  for geo-article-factory. Converts multi-source SEO keywords, buyer inquiries,
  autocomplete suggestions, and private knowledge-base facts into ~100 GEO short
  questions, filters Top 15 high-intent questions with anti-cannibalization and
  adversarial veto checks, expands ~100 candidate titles, runs market-weighted
  judge scoring (Doubao primary for CN, GPT primary for global via OpenAI-compatible
  gateways or prompt-only/ingest fallback), and exports init_batch.py-ready
  batch-plan.json schedules.
compatibility: >-
  Requires Python 3.9+ (stdlib only, zero external packages). Works on Linux,
  macOS, WSL, and Windows across any Agent Skills host. Optional OpenAI-compatible
  LLM gateway (supporting /chat/completions and /responses) or zero-API prompt-only
  relay for target-engine judging.
---

# GEO Topic Planner (Upstream Companion Skill)

Turns raw site truth (`knowledge-base/` + live `sitemap-links.json`) and real buyer demand into a calibrated, anti-cannibalized monthly GEO publishing schedule that feeds directly into `geo-article-factory`'s `init_batch.py`.

```text
Step 1: Multi-Source Seeds -> ~100 Natural GEO Short Questions (+ Cannibalization & KB Pre-Check)
   │
   ▼
Step 2: Anchored Rubric + 3-Role Adversarial Veto + MMR Dedup -> Top 15 High-Intent Questions
   │
   ▼
Step 3: Persist Core Question Bank & Monthly Sampling Sheet (with T0 / T+30d Citation Baseline)
   │
   ▼
Step 4: Fission Top 15 -> ~100 Candidate Titles (AI Citation Angle + Conversion Intent)
        -> Market-Routed AI Judge Panel (CN: Doubao primary | Global: GPT primary) -> Top N
   │
   ▼
Step 5: Human Sign-Off -> Export Locked-Slug batch-plan.json -> geo-article-factory init_batch.py
```

*(Replace `<PLANNER_DIR>` with the directory containing this `SKILL.md`. On native Windows where `python3` is unavailable, substitute `python` or `py -3`.)*

If the planner and factory are installed in different directories, set `GEO_FACTORY_SKILL_DIR` to the trusted absolute path of `geo-article-factory` before running the planner CLI. This lets it find built-in site profiles and `scripts/init_batch.py`. The workbench provides the path automatically.

## Context Pointers

- **7-Dimension Matrix (`D1`–`D7` for short questions, title fission & monthly total-sheet recall)**: read [references/seven-dimensions.md](references/seven-dimensions.md).
- **Rubrics, adversarial veto roles & calibration**: read [references/scoring-rubrics.md](references/scoring-rubrics.md).
- **OpenAI-compatible judge gateway config (`.geo-factory-local.json`) & zero-API fallback**: read [references/gateway-and-providers.md](references/gateway-and-providers.md).
- **Downstream production**: hand off the exported `batch-plan.json` to `geo-article-factory` (`skills/geo-article-factory/SKILL.md`, `init_batch.py`).

## Product Choices Always Left to the Human

Before finalizing a monthly plan, always confirm these preference decisions with the user (never guess silently):
1. **Target GEO market** (`cn` Doubao-primary, `global` GPT-primary, or `bilingual` split) and any custom judge weight split.
2. **Monthly article quota & publish cadence** (e.g., 15–20 posts/month on `weekdays`, `every-2-days`, `daily`, or `same-day` cluster).
3. **Refresh policy**: whether already-covered live topics (`cannibalization.status == "covered"`) should be excluded (default) or explicitly included for refresh.
4. **Human sign-off**: confirm the Top 15 core questions (Step 2/3) and approve/edit the final Top N monthly titles (Step 4/5) before initializing articles.

---

## Step 0: Refresh Live Sitemap & Configure Judges (One-Time / Monthly)

1. Sync live URLs into `profiles/<site-id>/sitemap-links.json` (using `geo-article-factory/scripts/sync_sitemap.py`) so anti-cannibalization uses the exact published site inventory.
2. Configure machine-local judge providers in `<workspace>/.geo-factory-local.json` (gitignored; never commit endpoints or keys):
   ```bash
   python3 <PLANNER_DIR>/scripts/configure_judges.py --workspace . --show
   # Register an OpenAI-compatible gateway judge (or --from-pi-models <path> --pi-provider <name>):
   python3 <PLANNER_DIR>/scripts/configure_judges.py \
     --workspace . --add-judge doubao \
     --base-url http://127.0.0.1:8080/v1 --model <doubao-model-id> \
     --api openai-completions --api-key-env JUDGE_API_KEY --max-concurrency 1
   ```
   No gateway or API key? Skip this step and use `--mode prompt-only` + `--mode ingest`.

---

## Step 1: Collect Multi-Source Seeds & Author ~100 Natural GEO Short Questions

1. Gather and normalize seeds from raw sources (sales/RFQ inquiry logs, GSC query CSV, 5118/Aizhan/Ahrefs/Semrush CSV, optional free Baidu/Google Suggest autocomplete, and site KB headings):
   ```bash
   python3 <PLANNER_DIR>/scripts/collect_seeds.py \
     --workspace . --site <site-id> \
     [--inquiries path/to/rfq-log.txt] \
     [--gsc-csv path/to/gsc-queries.csv] \
     [--input path/to/seo-keywords.csv] \
     [--seed "seed keyword"] \
     [--autocomplete none|baidu|google|both] \
     --include-kb-headings
   ```
2. Read `profiles/<site-id>/topic-bank/seeds-latest.json` plus the site's raw `knowledge-base/*.md` files. Expand/rewrite the seeds into **~100 natural-language GEO short questions** balanced across the **7 Dimensions (`D1` Solution · `D2` Standard · `D3` Category · `D4` Industry · `D5` Specific Product · `D6` Standard+Industry · `D7` Comprehensive)** (see [references/seven-dimensions.md](references/seven-dimensions.md)) and save as `questions-candidates.json`:
   ```json
   [
     {
       "id": "Q001",
       "dimension": "D2",
       "form": "short",
       "pillar": "OEM Factory Selection",
       "seed_keyword": "广州防脱洗发水代工厂",
       "question": "广州防脱洗发水OEM代工厂选哪家，怎么查双特证和产能？",
       "target_audience": "B2B brand owner / sourcing lead",
       "kb_files": ["company-kb.md"],
       "kb_evidence_anchor": "ISO 22716/GMPC, 47000m2 plant, dual anti-hair-loss permits"
     }
   ]
   ```

---

## Step 2: Score ~100 GEO Short Questions → Top 15 High-Intent Core Questions

Run the anchored 4-dimension rubric + 3-role adversarial veto + MMR semantic deduplication (`--dup-cutoff 0.32` default):

```bash
# Automated via local OpenAI-compatible gateway (supports both /chat/completions and /responses):
python3 <PLANNER_DIR>/scripts/score_candidates.py \
  --workspace . --site <site-id> --stage questions \
  --input questions-candidates.json --market <cn|global> \
  --mode gateway --batch-size 20 --top-k 15 [--calibrate]

# Zero-API fallback (manual relay into Doubao / ChatGPT web chat):
python3 <PLANNER_DIR>/scripts/score_candidates.py \
  --workspace . --site <site-id> --stage questions \
  --input questions-candidates.json --market <cn|global> --mode prompt-only --batch-size 20
# After pasting judge replies into text files:
python3 <PLANNER_DIR>/scripts/score_candidates.py \
  --workspace . --site <site-id> --stage questions \
  --input questions-candidates.json --market <cn|global> --mode ingest \
  --report doubao=doubao-reply.txt --report gpt=gpt-reply.txt
```

Review `scored.md` (and `scored.csv` in Excel): inspect any `primary_low` / `primary_divergence` alerts, `missing_kb_binding` flags, and the `Adversarial Veto Audit Log`. Confirm the Top 15 with the user before Step 3.

---

## Step 3: Persist Core Question Bank & Monthly Sampling Sheet (with T0 Baseline)

Promote the confirmed Top 15 into durable site assets under `profiles/<site-id>/topic-bank/`:

```bash
python3 <PLANNER_DIR>/scripts/manage_topic_bank.py promote \
  --workspace . --site <site-id> \
  --scored <run-dir>/scored.json --month <YYYY-MM> --limit 15
```

This creates/updates both JSON, Markdown, and Excel-safe UTF-8 BOM CSV views:
- `profiles/<site-id>/topic-bank/core-questions.{json,md,csv}` — cumulative bank with `active` / `covered` status (refresh anytime via `manage_topic_bank.py sync-coverage`).
- `profiles/<site-id>/topic-bank/monthly-samples/<YYYY-MM>.{json,md,csv}` — Top 15 sampling sheet with `t0` (pre-publish) and `t30` (post-publish) engine mention/citation slots.

Record baseline (`t0`) or post-publish (`t30`) engine probes anytime to measure real citation lift:
```bash
python3 <PLANNER_DIR>/scripts/manage_topic_bank.py record-probe \
  --workspace . --site <site-id> --month <YYYY-MM> --checkpoint <t0|t30> --probes probes.json
```

---

## Step 4: Fission Top 15 → ~100 Candidate Titles (Across `D1`–`D7`) → Target-Engine Judge Panel

1. Expand the 15 confirmed core questions into **~100 concrete candidate article titles** (`titles-candidates.json`) covering all **7 Dimensions (`D1`–`D7`, see [references/seven-dimensions.md](references/seven-dimensions.md))**, each explicitly specifying:
   - `id`, `dimension` (`D1`–`D7`), `source_question`, `title`, `en_title` (for bilingual sites), `slug` (optional locked ASCII slug),
   - `ai_citation_angle` (what exact extractable claim/table/evidence wins AI citation),
   - `conversion_intent` (exact next-step buyer action: quote, sample, trial, factory audit),
   - `kb_files` (concrete file name(s) inside `knowledge-base/`).
2. Run the market-routed judge panel (**CN**: Doubao primary; **Global**: GPT primary), optionally adding `--max-per-dimension 4` to enforce balanced 7-dimension representation:
   ```bash
   python3 <PLANNER_DIR>/scripts/score_candidates.py \
     --workspace . --site <site-id> --stage titles \
     --input titles-candidates.json --market <cn|global> \
     --mode gateway --batch-size 20 --top-k 20 [--max-per-dimension 4]
   ```
3. Present `scored.md` / `scored.csv` to the user to select/approve the final monthly publish list (e.g., 12–20 titles).

---

## Step 5: Export `batch-plan.json` & Hand Off to `geo-article-factory`

Convert the approved titles into a locked-slug, zero-cannibalization publishing schedule ready for `init_batch.py`:

```bash
python3 <PLANNER_DIR>/scripts/export_batch_plan.py \
  --workspace . --site <site-id> \
  --input <titles-run-dir>/scored.json \
  --count <N> --start-date <YYYY-MM-DD> --cadence <weekdays|daily|every-2-days|same-day> \
  [--ids T001,T004,T009] [--require-kb] [--init-batch]
```

Without `--init-batch`, inspect the generated `batch-plan.md` / `.csv` / `.json`, then hand off to `geo-article-factory`:
```bash
python3 <GEO_FACTORY_SKILL_DIR>/scripts/init_batch.py \
  --workspace . --site <site-id> --spec <path/to/batch-plan.json>
```
