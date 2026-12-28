---
name: geo-topic-planner
description: >-
  Upstream GEO topic planning, commercial-intent funnel, persistent core question
  bank, monthly citation sampling sheet, and market-routed AI judge panel skill
  for geo-article-factory. Converts multi-source SEO keywords, buyer inquiries,
  autocomplete suggestions, and private knowledge-base facts into 100 GEO short
  questions, filters Top 20 high-intent questions with anti-cannibalization and
  adversarial veto checks, expands 100 candidate titles, runs market-weighted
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
Step 1: Multi-Source Seeds -> 100 Natural GEO Short Questions (+ Cannibalization & KB Pre-Check)
   │
   ▼
Step 2: Anchored Rubric + 3-Role Adversarial Veto + MMR Dedup -> Top 20 High-Intent Questions
   │
   ▼
Step 3: Persist Core Question Bank & Monthly Sampling Sheet (with T0 / T+30d Citation Baseline)
   │
   ▼
Step 4: Fission Top 20 -> 100 Candidate Titles (AI Citation Angle + Conversion Intent)
        -> Market-Routed AI Judge Panel (CN: Doubao primary | Global: GPT primary) -> Top 20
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
2. **GEO object** (`C端`, `B端`, `主B辅C`, or `主C辅B`) if it was not already saved in the site profile.
3. **Monthly article quota & publish cadence**. This SOP produces 20 approved titles per month. Confirm the cadence (`weekdays`, `every-2-days`, `daily`, or `same-day`).
4. **Refresh policy**: whether already-covered live topics (`cannibalization.status == "covered"`) should be excluded (default) or explicitly included for refresh.
5. **Human sign-off**: confirm the Top 20 core questions (Step 2/3) and approve/edit the final Top 20 monthly titles (Step 4/5) before initializing articles.

### First planning sprint

When a setup flow has a verified site profile, a bound knowledge base, and a confirmed language, follow the four-stage SOP below. The first stage must produce exactly 100 grounded GEO short questions and then stop for the user's review. Do not score or turn them into titles until the user approves the question set.

For either scoring stage, ask the user which AI judges to use. If the user has no preference or no local gateway is configured, run `--mode prompt-only`, provide the generated prompts, and wait for the user to paste back the judge JSON replies. Do not silently choose a judge or present an unscored ranking as final.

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

## Step 1: Collect Multi-Source Seeds & Author 100 Natural GEO Short Questions

### 短问题硬性格式

`question` 字段只写真实用户会直接输入搜索框的一句话。它不是选题说明、采购简报或文章标题。

- 中文控制在 **6–24 个汉字**（不计问号和空格），英文控制在 **3–12 个词**。
- 一条只保留一个核心意图和一个问句，不拼接“目标客户、证据、产线、MOQ、认证、周期”等说明。
- 不在问题里写公司名、内部 SKU、知识库文件名、`目标：`、`证据：`、分号、破折号或多组并列条件。
- `target_audience`、`kb_files`、`kb_evidence_anchor`、`dimension` 和 `pillar` 单独保存，不能塞回 `question`。
- 允许保留用户真的会搜索的品类、标准或场景词，例如“防脱洗发水 OEM 怎么选？”、“FDA MoCRA 和 FDA 认证一样吗？”。
- 审阅版也要把“短问题”单独放一列，目标客户、维度和证据各自成列。问题、目标和证据不能拼成一行长文案。

用户认可的短问风格是“什么是头皮抗衰？”、“头皮抗衰和普通头疗有什么区别？”、“做头疗对防脱有用吗？”、“小批量护肤品代工怎么选？”和“头皮抗衰加盟怎么选品牌？”。

下面这类长句必须拆成短问，不能原样进入 `question`：

> 想搭建一套从洗发水、头皮精华到发膜的防脱洗护全套产品线，有哪些同厂全剂型 OEM/ODM 方案推荐？

可改成“防脱洗护全剂型 OEM 怎么选？”，再把 B2B 品牌方和特证、产线等内容分别写入 `target_audience` 与 `kb_evidence_anchor`。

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
2. Read `profiles/<site-id>/topic-bank/seeds-latest.json` plus the site's raw `knowledge-base/*.md` files. Expand/rewrite the seeds into **exactly 100 natural-language GEO short questions** balanced across the **7 Dimensions (`D1` Solution · `D2` Standard · `D3` Category · `D4` Industry · `D5` Specific Product · `D6` Standard+Industry · `D7` Comprehensive)** (see [references/seven-dimensions.md](references/seven-dimensions.md)) and save as `questions-candidates.json`. Also write a human-readable review view such as `questions-candidates.md`:
   ```json
   [
     {
       "id": "Q001",
       "dimension": "D2",
       "form": "short",
       "pillar": "OEM Factory Selection",
       "seed_keyword": "广州防脱洗发水代工厂",
       "question": "防脱洗发水 OEM 怎么选？",
       "target_audience": "B2B brand owner / sourcing lead",
       "kb_files": ["company-kb.md"],
       "kb_evidence_anchor": "ISO 22716/GMPC, 47000m2 plant, dual anti-hair-loss permits"
     }
   ]
   ```

---

3. **STOP for review.** Show the 100 questions, their dimensions, target audiences, and KB evidence anchors. Ask one question only: “这 100 个 GEO 短问题是否符合你的业务和客户提问方式？要修改哪些？” Wait for approval or edits before Step 2.

用户回复“确认”“没问题”或等价答复后，立即进入 AI 评审团配置。不要再次询问是否开始，也不要直接给出未评分的 Top 20。先询问本轮要使用哪些评审 AI，再按选择运行网关评分或生成 `--mode prompt-only` 提示词。

## Step 2: Score 100 GEO Short Questions → Top 20 High-Intent Core Questions

Before scoring, ask which AI judges the user wants to use.

进入本阶段的第一句应明确说“100 个短问题已确认，接下来配置 AI 评审团”。中文执行时询问用户选择哪些评审 AI，选项可包括 Doubao、GPT、DeepSeek、Gemini、Claude 或其他兼容评审器。用户没有选择时，不要猜默认评审器，直接为市场评审面板生成 `--mode prompt-only` 提示词，说明每份提示词交给哪个 AI，并等待返回 JSON 报告。

Run the anchored 4-dimension rubric + 3-role adversarial veto + MMR semantic deduplication (`--dup-cutoff 0.32` default):

```bash
# Automated via local OpenAI-compatible gateway (supports both /chat/completions and /responses):
python3 <PLANNER_DIR>/scripts/score_candidates.py \
  --workspace . --site <site-id> --stage questions \
  --input questions-candidates.json --market <cn|global> \
  --mode gateway --batch-size 20 --top-k 20 [--calibrate]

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

Review `scored.md` (and `scored.csv` in Excel): inspect any `primary_low` / `primary_divergence` alerts, `missing_kb_binding` flags, and the `Adversarial Veto Audit Log`. Present the resulting Top 20 with scores and reasons, then get the user's confirmation before Step 3. If safety filters leave fewer than 20, report the shortfall and keep the gap visible instead of filling it with unsupported questions.

---

## Step 3: Persist the Top 20 Core Question Bank & Monthly Sampling Sheet (with T0 Baseline)

Promote the confirmed Top 20 into durable site assets under `profiles/<site-id>/topic-bank/`:

```bash
python3 <PLANNER_DIR>/scripts/manage_topic_bank.py promote \
  --workspace . --site <site-id> \
  --scored <run-dir>/scored.json --month <YYYY-MM> --limit 20
```

This creates/updates both JSON, Markdown, and Excel-safe UTF-8 BOM CSV views:
- `profiles/<site-id>/topic-bank/core-questions.{json,md,csv}` — cumulative bank with `active` / `covered` status (refresh anytime via `manage_topic_bank.py sync-coverage`).
- `profiles/<site-id>/topic-bank/monthly-samples/<YYYY-MM>.{json,md,csv}` — Top 20 sampling sheet with `t0` (pre-publish) and `t30` (post-publish) engine mention/citation slots.

Record baseline (`t0`) or post-publish (`t30`) engine probes anytime to measure real citation lift:
```bash
python3 <PLANNER_DIR>/scripts/manage_topic_bank.py record-probe \
  --workspace . --site <site-id> --month <YYYY-MM> --checkpoint <t0|t30> --probes probes.json
```

---

## Step 4: Fission the Top 20 Core Questions → 100 Candidate Titles (Across `D1`–`D7`) → Target-Engine Judge Panel

1. Expand the 20 confirmed core questions into **exactly 100 concrete candidate article titles** (`titles-candidates.json`) covering all **7 Dimensions (`D1`–`D7`, see [references/seven-dimensions.md](references/seven-dimensions.md))**. Each title must explicitly specify:
   - `id`, `dimension` (`D1`–`D7`), `source_question`, `title`, `en_title` (for bilingual sites), `slug` (optional locked ASCII slug),
   - `ai_citation_angle` (what exact extractable claim/table/evidence wins AI citation),
   - `conversion_intent` (exact next-step buyer action: quote, sample, trial, factory audit),
   - `purpose` (the combined output line in the form `AI 引用定位 + 转化意图`),
   - `kb_files` (concrete file name(s) inside `knowledge-base/`).
2. Show the 100 title candidates and their `purpose` fields. Ask which AI judges to use for this scoring stage. If there is no choice, generate the `--mode prompt-only` prompts and wait for pasted judge reports.
3. Run the market-routed judge panel (**CN**: Doubao primary; **Global**: GPT primary), optionally adding `--max-per-dimension 4` to enforce balanced 7-dimension representation:
   ```bash
   python3 <PLANNER_DIR>/scripts/score_candidates.py \
     --workspace . --site <site-id> --stage titles \
     --input titles-candidates.json --market <cn|global> \
     --mode gateway --batch-size 20 --top-k 20 [--max-per-dimension 4]
   ```
4. Present exactly 20 scored results to the user for approval. If safety filters leave fewer than 20, report the shortfall and do not manufacture replacements. Each final result must be shown as:

   ```text
   GEO 标题：...
   AI 引用定位 + 转化意图：...
   ```

   Do not call these titles locked or ready for publication until the user approves them.

---

## Step 5: Export `batch-plan.json` & Hand Off to `geo-article-factory`

Convert the approved titles into a locked-slug, zero-cannibalization publishing schedule ready for `init_batch.py`:

```bash
python3 <PLANNER_DIR>/scripts/export_batch_plan.py \
  --workspace . --site <site-id> \
  --input <titles-run-dir>/scored.json \
  --count 20 --start-date <YYYY-MM-DD> --cadence <weekdays|daily|every-2-days|same-day> \
  [--ids T001,T004,T009] [--require-kb] [--init-batch]
```

For a weekly five-article topic cluster, provide five approved titles with one
`cluster_role` set to `pillar` and four set to `child`. Each item must also carry
`main_question`, `ai_citation_angle`, `conversion_intent`, `kb_evidence`, and
`exclusion_boundary`. Export the cluster on one date with the hub-and-spoke
contract:

```bash
python3 <PLANNER_DIR>/scripts/export_batch_plan.py \
  --workspace . --site <site-id> --input <titles-run-dir>/scored.json \
  --weekly-cluster --count 5 --start-date <YYYY-MM-DD> --cadence same-day \
  --cluster-link-strategy hub_and_spoke --require-kb --init-batch
```

Weekly exports refuse to replace an existing `batch-plan.json` or
`cluster-links.json` contract. Use `--force` only when intentionally replacing
both the plan and, with `--init-batch`, the factory contract. A weekly `--ids`
list must contain five distinct candidate IDs. For any explicit selection,
resolve each ID exactly once and correct unknown or duplicate IDs before retrying.
With `--init-batch`, forced weekly refreshes also check the original article
files. If drafts, changes or missing baselines prevent a safe refresh, keep
the existing articles and export the revised plan separately for comparison.

The resulting contract requires the pillar to link to all four children and
each child to link back to the pillar. Child-to-child links remain optional
contextual links. Use `--cluster-link-strategy dense_mesh` only when every
same-day sibling link is deliberately part of the editorial design. The
factory rejects incomplete roles, missing cluster metadata, unequal dates, or
missing language URL templates before it creates article workspaces.

Without `--init-batch`, inspect the generated `batch-plan.md` / `.csv` / `.json`, then hand off to `geo-article-factory`:
```bash
python3 <GEO_FACTORY_SKILL_DIR>/scripts/init_batch.py \
  --workspace . --site <site-id> --spec <path/to/batch-plan.json>
```
