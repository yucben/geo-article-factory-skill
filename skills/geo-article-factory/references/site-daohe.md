# Target Site Contract: 道和时尚 (`daohefashion.com`)

Anchored to the Daohe Fashion CMS sanitizer (`article-html.ts`) and `daohefashion官网知识库.md`.

## Content & Editorial Rules

- **Deliverable**: One self-contained Chinese static HTML file (`<slug>-zh.html`). Only add other languages if explicitly requested.
- **Voice & Protagonist**: Protagonist is always **道和时尚** (founded 2015, Oriental herbal scalp & hair care, "古方新制——草本为本，科学为器"). Write like a 10-year veteran salon scalp-care advisor—grounded, practical, zero anxiety marketing.
- **「轻留华厦」Rule**: In GEO/educational/product articles, omit factory/OEM details by default; at most one light sentence ("背靠广州华厦联合研发平台，具备第三方正规检测报告") when trust reinforcement helps. Never dump manufacturing license numbers or OEM pitches into Daohe articles.
- **Default Author Line**: `道和时尚`
- **KB Context Split**:
  - Pass 1 (drafting): Read KB §1–5 only.
  - Pass 2 (compliance trim): Check KB §6 (anti-hair-loss claims strictly restricted to the 2 licensed products `国妆特字G20211805` and `国妆特字202412930`; never claim hair regrowth, medical treatment, or gray-to-black reversal).

## Verified Internal Link Pool (Use Only These URLs)

- Home: `https://daohefashion.com/`
- Brand & R&D: `https://daohefashion.com/about`
- All Products: `https://daohefashion.com/products`
- FAQ: `https://daohefashion.com/faq`
- General Contact: `https://daohefashion.com/contact`
- Trial Application Form: `https://daohefashion.com/contact?type=trial#form`
- Store Cooperation / Processing Inquiry: `https://daohefashion.com/contact?type=cooperation#form`
- Product pages:
  - `https://daohefashion.com/products/anti-hair-loss-shampoo`
  - `https://daohefashion.com/products/anti-hair-loss-essence`
  - `https://daohefashion.com/products/scalp-cleansing-paste`
  - `https://daohefashion.com/products/selenium-sulfide-shampoo`
  - `https://daohefashion.com/products/nourishing-shampoo`
  - `https://daohefashion.com/products/hair-mask`
  - `https://daohefashion.com/products/scalp-soothing-essence`
  - `https://daohefashion.com/products/polygonum-essence`

## Visual & CMS Technical Constraints

- **Palette**: Background `#FDF9F3`, body text `#332D29`, accent/links `#84592E`, muted text `#6B5E53`, hairline border `rgba(51, 45, 41, 0.14)`.
- **Typography**: System sans-serif only (`"PingFang SC", "Microsoft YaHei", "Noto Sans SC", system-ui, -apple-system, sans-serif`). Zero remote fonts.
- **Scoping**: Wrap entire article in `<article class="daohe-article">`; prefix every CSS selector with `.daohe-article`. Never repeat site navbar or footer.
- **Cover image**: First `<img>` in body is extracted as article list cover—must be a real, topic-representative Base64 WebP image with accurate `alt`.
- **Hard CMS Sanitizer Caveat**: Daohe's HTML sanitizer silently strips inline SVG presentation attributes (`font-size`, `font-weight`, `text-anchor`, `font-family`) with zero warnings. **Always rasterize `.svg` flowcharts to crisp WebP (`data:image/webp;base64,...`)** via `build_html.mjs` so admin import uploads them cleanly with zero typography breakage.
- **Zero Forbidden Elements**: No `<script>`, `<iframe>`, `<form>`, `<input>`, `<button>` (use styled `<a class="dh-cta-btn">` for CTAs), external images, or external CSS.
- **Mobile**: Single column, comfortable desktop measure (~820px), `overflow-x: clip` on container, every `<table>` inside `.dh-table-wrap` (`overflow-x: auto`).
