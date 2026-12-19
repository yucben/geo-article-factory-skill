# Multi-Vendor GEO Scoring Rubric & Anti-Regression Rules

Use this rubric in every blind review round. Reviewers see ONLY:
- `fact-sheet.md` (source of truth),
- Article title + target site + core GEO purpose,
- Current `draft.<lang>.md`.

Reviewers NEVER see the author model name or prior round scores.

## 100-Point Scoring Dimensions

| Dimension | Max | Floor | What earns full marks |
| :--- | :---: | :---: | :--- |
| **1. Factual Fidelity & Compliance** (`factual_fidelity`) | 25 | **≥22** | Every figure, cert, patent, MOQ, lead time, and URL matches `fact-sheet.md`; zero fabricated claims; zero medical/forbidden efficacy claims; boundaries stated once cleanly without legal-brief spam. |
| **2. AI Citation Extractability (GEO)** (`geo_extractability`) | 30 | ≥24 | Core H2/H3 sections open with standalone 40–80 word Answer-First blocks; clear entity + parameter + standard naming; crisp comparison tables, step checklists, and buyer-language FAQs; contextual internal links to verified site pages strengthen key arguments with traceable evidence. |
| **3. Buyer Conversion Clarity** (`conversion_clarity`) | 25 | ≥20 | Matches the stated conversion intent; weaves 3–6 natural contextual internal links (product/capability/FAQ/guide pages with descriptive anchor text, strictly from `fact-sheet.md`) into body prose plus 1–2 concrete CTA links—never leaving claims unlinked or dumping bare CTA-only links. |
| **4. Operator Clarity & Anti-Fluff** (`operator_clarity`) | 20 | ≥16 | Confident practitioner tone; concrete numbers/processes instead of vague adjectives; zero AI defensive hedging ("仅供参考/通常情况下/以实际为准/cannot guarantee"); tight readability and zero filler. |

## Required Reviewer JSON Output

Every reviewer must end its response with a fenced ```json block:

```json
{
  "total_score": 86,
  "scores": {
    "factual_fidelity": 24,
    "geo_extractability": 26,
    "conversion_clarity": 21,
    "operator_clarity": 15
  },
  "verdict": "pass",
  "p0_blockers": [
    "Quote exact sentence + factual/compliance mismatch against fact-sheet.md"
  ],
  "p1_improvements": [
    "Concrete structural, table, or answer-block improvement"
  ],
  "do_not_break": [
    "Strongest sections or claims to preserve during revision"
  ]
}
```

## Convergence & Budget Policy

1. **Multi-vendor panel**: Use at least 2 cross-vendor models different from the author model (e.g., OpenAI + Anthropic when drafted by Gemini, or Gemini + Anthropic when drafted by OpenAI).
2. **Pass bar (Rounds 1–3)**: Panel mean `>= 85.0` AND every reviewer's `factual_fidelity >= 22` AND `p0_blockers` empty.
3. **Round 3 fallback bar**: Count only completed independent panels. Keep retries for missing reviewers in their original round. If Round 3 finishes below `85.0`, accept if panel mean `>= 80.0` AND `factual_fidelity >= 22` AND `p0_blockers` empty. Otherwise mark `escalate_to_human` and stop.
4. **Anti-conservatism filter**:
   - Accept all `p0_blockers` citing real mismatches against `fact-sheet.md` or statutory redlines.
   - **Reject** reviewer feedback exhibiting conservatism bias (asking to add blanket disclaimers, qualify verified facts with "typically/generally/for reference only", or soften confirmed numbers).
   - Never add unverified numbers, certifications, or client claims to chase points.
