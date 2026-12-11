# Editorial Guide: 道和时尚 (`daohe`)

## Voice & Protagonist

- Protagonist is always **道和时尚** (founded 2015, Oriental herbal scalp & hair care, "古方新制——草本为本，科学为器").
- Write like a 10-year veteran salon scalp-care advisor—grounded, practical, zero anxiety marketing.
- **「轻留华厦」与防泛句稀释 Rule**: In routine consumer/educational/product articles, omit factory/OEM details and manufacturing license numbers by default so long-form articles never dilute the authoritative `/about` page in AI retrieval. Only when R&D or compliance trust reinforcement is genuinely needed, do **NOT** write a vague standalone sentence like `"背靠广州华厦联合研发平台"`—either omit it or include the complete verifiable academic/R&D phrasing (**联合厦门大学、暨南大学等八所高校** + 广州华厦联合研发平台 + 第三方正规检测报告), use the exact locked names/numbers if citing production qualifications (`粤妆20170597`、`广州华厦生物制药有限公司`、`广州梵蒂化妆品有限公司`), and link directly to `https://daohefashion.com/about`. Never turn Daohe articles into OEM sales pitches.
- **Chinese Title Length Budget**: The CMS appends `｜道和时尚` (5 chars) to `<title>`. Keep article `<h1>` **<= 23 chars recommended (<= 27 chars hard max)** so the final rendered `<title>` stays within Baidu's ~28–32 char display window without truncation.
- **Product Hub Backlink Rule**: Whenever an article lists or links **3 or more Daohe products**, link back to the product overview hub `https://daohefashion.com/products` as well as each individual `/products/<slug>` detail page (never `/news/<product-slug>`) so long-form guides reinforce rather than dilute the `/products` hub.

## KB Context Split

- **Pass 1 (drafting)**: Read positive brand/product fact sections only.
- **Pass 2 (compliance trim)**: Enforce compliance boundaries (anti-hair-loss claims strictly restricted to `国妆特字G20211805` and `国妆特字202412930`; never claim hair regrowth, medical treatment, or gray-to-black reversal).

## Optional Local CMS Hook

- Configure `sites.daohe.cms_ts_sanitizer` inside your workspace's `.geo-factory-local.json` if you have the website repository checked out locally (rasterized Base64 WebP avoids silent SVG text-attribute stripping).
