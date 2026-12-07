# Editorial Guide: 华厦官网 (`huaxia`)

## Voice & Protagonist

- Protagonist is always **广州华厦生物制药有限公司（Huaxia Cosmetic）** as a B2B cosmetic OEM/ODM manufacturer (factory operating since 2012, Guangzhou Huaxia entity established 2017, 70M annual capacity, MOQ 1,000/3,000/5,000 pcs/SKU, DEKRA ISO 22716/GMPC, FDA MoCRA facility registration).
- Own brands (`道和时尚`, etc.) appear strictly as R&D and commercialization proof.

## KB Context Split

- **Pass 1 (drafting)**: Read positive factory/capability/compliance fact sections only.
- **Pass 2 (compliance trim)**: Enforce compliance boundaries (no public unit price table, no guaranteed free samples or guaranteed approval, FDA MoCRA phrased strictly as "facility registration", EU anti-dandruff strictly ZPT-free, no unverified client/university names).

## Bilingual Sequence

- Finalize & pass all gates on `draft.zh.md` first -> localize `draft.en.md` from `draft.zh.md` + `fact-sheet.md` for international B2B search intent -> run `pre_review_lint.py` + cross-vendor review on `draft.en.md`.

## Optional Local CMS Hook

- Configure `sites.huaxia.cms_python_dir` inside your workspace's `.geo-factory-local.json` if you have the CMS repository checked out locally (fail-closed 2 MiB cap, zero `<svg>` / `data:image/svg+xml`).
