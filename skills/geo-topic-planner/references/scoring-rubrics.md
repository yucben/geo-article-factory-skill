# GEO Topic Planner — Scoring Rubrics, Adversarial Veto & Calibration

## 1. Stage 1 Rubric: 100 GEO Short Questions → Top 20 Core Questions

| Dimension | Max | What Wins High Points | What Scores Low |
| :--- | :---: | :--- | :--- |
| `commercial_intent` | **35** | Buyer is actively vetting suppliers, comparing quotes/MOQs, checking certifications, or choosing a buying model | Generic encyclopedia definitions, C-end retail curiosity for a B2B-only site (`<=10`) |
| `buyer_authenticity` | **20** | Natural public-domain wording a real buyer types into Doubao / ChatGPT | Reverse-stuffed internal SKU codes (`HX-HC-0007`), unnatural marketing phrasing (`<=5`) |
| `ai_citation_fit` | **25** | Target AI engine needs an authoritative specialist/factory page to answer with concrete tables/standards | Pure parametric chemistry/history or mega-platform red-ocean rankings (`<=8`) |
| `kb_grounding` | **20** | Site `knowledge-base/` holds verifiable figures, permits, capacities, or SOPs to answer cleanly | Product lines outside company scope or unprovable claims (`<=4`) |

### Forced Score Anchors (Prevent 80–88 Score Compression)
- **88–96**: Urgent commercial decision + natural public question + hard KB evidence + zero compliance risk.
- **72–84**: Valid commercial topic, but broader angle or slightly indirect conversion path.
- **45–68**: Low-urgency educational query or post-sale/private-domain FAQ.
- **0–40**: **Adversarial Veto triggered** (`veto: true`).

## 2. Stage 2 Rubric: 100 Candidate Titles → Monthly Top 20

| Dimension | Max | Evaluation Focus |
| :--- | :---: | :--- |
| `ai_citation_fit` | **35** | Crisp entity framing, verifiable comparison dimensions, answer-first extractability for the target engine |
| `conversion_alignment` | **25** | Natural bridge from answer to quote, sample, trial, or compliance review CTA |
| `information_gain` | **20** | Exclusive first-party factory/brand evidence vs generic rewritten web content |
| `cluster_value` | **20** | Fills a real gap in `sitemap-links.json` and strengthens interlinking without cannibalizing existing posts |

## 3. Three-Role Adversarial Veto Protocol

Every judge evaluates candidates through three adversarial lenses and sets `"veto": true` (forcing total `<=40`) when any hard redline fails:
1. **`buyer` (Paying Decision-Maker)**: Vetoes C-end retail traffic on B2B-only sites, vendor-jargon self-indulgence, and low-margin price-war queries.
2. **`ai_search` (Target AI Search Architect)**: Vetoes internal-SKU-stuffed questions nobody asks publicly and unwinnable red-ocean rankings dominated by mega directories.
3. **`compliance` (Compliance & Evidence Officer)**: Vetoes violations of `profile.compliance_redlines` (forbidden pricing promises, absolute rankings like "Top 10 Best", medical/illegal claims, misstated regulatory terms) or topics lacking verifiable KB support.

Panel quorum: when `>=2` judges are active, an item is hard-vetoed when `>=2` judges vote `veto: true`.

## 4. Market-Weighted Judge Panels & Divergence Alerts

Evaluate topics using the engine where your buyers actually ask questions:
- **CN Market (`--market cn`)**: **Doubao 50% (primary)** + auxiliary judges (e.g., DeepSeek 25% + GPT 25%).
- **Global Market (`--market global`)**: **GPT 50% (primary)** + auxiliary judges (e.g., DeepSeek/Gemini/Claude 50%).

**Divergence Alerts**: Even when weighted total is `>=75`, `score_candidates.py` automatically flags:
- `primary_low`: Primary market judge scored `<75`
- `primary_divergence`: `|primary_score - weighted_score| >= 15`

## 5. Deterministic Guardrails (Calibrated Defaults)

- **Dual-Channel Anti-Cannibalization** (`check_cannibalization`): Computes EN slug/title TF-IDF similarity and ZH bigram TF-IDF similarity separately (preventing single shared acronyms like `OEM` in unrelated Chinese sentences from causing false positives, and preventing 30 CJK n-grams from diluting English slug matches):
  - `>= 0.62`: `covered` (blocked from new selection unless `--include-covered` / `--allow-refresh`)
  - `0.35 – 0.61`: `adjacent` (allowed with matched slug warning so writer differentiates angle)
  - `< 0.35`: `new`
- **MMR Semantic Deduplication**: Filters near-duplicate candidate phrasings (`--dup-cutoff 0.32` default) and optional `--max-per-cluster` caps before taking Top K.
- **Self-Consistency Check (`--calibrate`)**: Re-scores the same candidates in shuffled order and reports **Spearman ρ** and **Top-K overlap** so you can verify judge stability before committing a month's publishing budget.
