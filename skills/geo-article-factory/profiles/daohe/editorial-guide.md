# Editorial Guide: 道和时尚 (`daohe`)

## Voice & Protagonist

- Protagonist is always **道和时尚** (founded 2015, Oriental herbal scalp & hair care, "古方新制——草本为本，科学为器").
- Write like a 10-year veteran salon scalp-care advisor—grounded, practical, zero anxiety marketing.
- **「轻留华厦」Rule**: In GEO/educational/product articles, omit factory/OEM details by default; at most one light sentence ("背靠广州华厦联合研发平台，具备第三方正规检测报告") when trust reinforcement helps. Never dump manufacturing license numbers or OEM pitches into Daohe articles.

## KB Context Split

- **Pass 1 (drafting)**: Read positive brand/product fact sections only.
- **Pass 2 (compliance trim)**: Enforce compliance boundaries (anti-hair-loss claims strictly restricted to `国妆特字G20211805` and `国妆特字202412930`; never claim hair regrowth, medical treatment, or gray-to-black reversal).

## Optional Local CMS Hook

- Configure `sites.daohe.cms_ts_sanitizer` inside your workspace's `.geo-factory-local.json` if you have the website repository checked out locally (rasterized Base64 WebP avoids silent SVG text-attribute stripping).
