# Target Site Contract: 华厦官网 (`huaxia-cosmetic.com`)

Anchored to the Huaxia CMS fail-closed compiler (`content_document.py`) and `huaxia-知识库.md`.

## Content & Editorial Rules

- **Deliverable**: Two self-contained static HTML files—Chinese (`<slug>-zh.html`) and English (`<slug>-en.html`).
- **Voice & Protagonist**: Protagonist is always **广州华厦生物制药有限公司（Huaxia Cosmetic）** as a B2B cosmetic OEM/ODM manufacturer (factory operating since 2012, Guangzhou Huaxia entity established 2017, 70M annual units, MOQ 1,000/3,000/5,000 pcs/SKU, DEKRA ISO 22716/GMPC, US FDA MoCRA facility registration). Own brands (`道和时尚`, etc.) appear strictly as R&D and commercialization proof.
- **Default Author Line**:
  - Chinese: `广州华厦生物制药有限公司（Huaxia Cosmetic）`
  - English: `Guangzhou Huaxia Biopharmaceutical Co., Ltd. (Huaxia Cosmetic)`
- **KB Context Split**:
  - Pass 1 (drafting): Read KB §1–9 only.
  - Pass 2 (compliance trim): Check KB §10 (no public unit price table, no guaranteed free samples or guaranteed approval, FDA MoCRA phrased strictly as "facility registration", EU anti-dandruff strictly ZPT-free, no unverified client/university names).
- **Bilingual Sequence**: Finalize & pass all gates on `draft.zh.md` first → localize `draft.en.md` from `draft.zh.md` + `fact-sheet.md` for international B2B search intent → run `check-defensive-copy` + multi-vendor review on `draft.en.md`.

## Verified Internal Link Pool (Use Only These URLs)

- Home / Main Inquiry Entry: `https://huaxia-cosmetic.com/`
- Manufacturing Capabilities: `https://huaxia-cosmetic.com/capabilities/`
- Cooperation Terms & MOQ: `https://huaxia-cosmetic.com/terms/`
- Sourcing FAQ: `https://huaxia-cosmetic.com/faq/`
- OEM/ODM Cooperation Guide: `https://huaxia-cosmetic.com/zh/guides/private-label-oem-odm-cooperation-guide/`
- Brand Proof Reference: `https://daohefashion.com/`

## Visual & CMS Technical Constraints (Fail-Closed Compiler)

- **Palette**: Background `#F6F5EC`, body text `#2A2C21`, primary CTA accent gold `#C5A500` (use dark text `#1C1E15` on gold button for crisp WCAG contrast), muted text `#555847`, hairline border `rgba(42, 44, 33, 0.16)`.
- **Typography** (zero remote font fetches):
  - English: `"Source Sans 3", "Segoe UI", Arial, sans-serif`
  - Chinese: `"Source Sans 3", "PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif`
- **Scoping**: Wrap entire article in `<article class="hx-article">`; prefix every CSS selector with `.hx-article`. Never repeat site navbar or footer.
- **Hard CMS Compiler Rules**:
  1. **NO `<svg>` tags** (`active_embed` error) and **NO `data:image/svg+xml`** (`unsafe_url` error). Only `data:image/(png|jpeg|gif|webp);base64,...` is allowed. `build_html.mjs` automatically rasterizes `.svg` flowcharts to crisp 192-DPI WebP.
  2. **2 MiB hard HTML size limit** (`len(html.encode('utf-8')) <= 2 * 1024 * 1024`). `build_html.mjs` enforces a 1.90 MB safety budget with stepped WebP compression.
  3. **NO `<source>` tag, NO `srcset` attribute, NO `<script>`, NO `<iframe>`, NO `<form>`, NO `http-equiv` meta**.
  4. **NO CSS `attr()`, `image-set()`, `expression()`, `-moz-binding`, or CSS backslash escapes** in `<style>`.
- **Mobile**: Single column, comfortable desktop measure (~880px), `overflow-x: clip`, every `<table>` inside `.hx-table-wrap` (`overflow-x: auto`).
