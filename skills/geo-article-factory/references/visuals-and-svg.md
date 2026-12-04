# Visual Brief & Static SVG Flowchart Rules

## Division of Labor

- **AI creates**: Structured process flowcharts, decision trees, architecture/compliance diagrams, and TCO/timeline comparison visuals as editable `.svg` files in `articles/<slug>/assets/`. When the user asks AI to generate or upgrade a hero/editorial bitmap visual, use a single cohesive 16:9 **authentic DSLR on-site documentary camera aesthetic** (35mm f/4 ISO 400, neutral 5200K lighting, real modular cleanroom materials, candid mid-task specialists—avoid glossy 3D CGI renders, split-screen collages, and overlaid banner text).
- **Human supplies / refines**: Real photography (factory workshops, emulsification tanks, lab R&D, product hero shots, texture/packaging close-ups, certificates/inspection scenes).

## Cover Image & Slot Rules

1. Every article requires **at least 1 real image**; recommended 3–5 visuals per long-form GEO guide (1 cover photo + 1–2 AI flowcharts + 1–2 real scene/product photos).
2. **First `<img>` in the article is the list cover** (`role: "cover"` in `manifest.json`). Choose a landscape (16:9 or 3:2) high-clarity photo that represents the core article topic.
3. Never invent fake certificate scans or unauthorized client product labels. If a photo is pending human sourcing, list it clearly in `assets/image-brief.md` and `assets/manifest.json` so Phase 1 preview shows an explicit placeholder card.

## `assets/manifest.json` Schema

```json
{
  "images": [
    {
      "id": "cover",
      "file": "cover-oem-line.webp",
      "source": "human",
      "role": "cover",
      "placement": "Directly below intro paragraph",
      "alt_zh": "广州华厦化妆品现代化洁净车间与灌装产线",
      "alt_en": "Modern ISO Class 8 cleanroom and automated filling line inside Guangzhou Huaxia",
      "caption_zh": "图 1：现代化 10 万级洁净车间与自动化灌装产线",
      "caption_en": "Figure 1: ISO Class 8 (100,000-grade) cleanroom and automated filling line",
      "shooting_brief": "横版 16:9，真实相机实拍感，画面明亮无水印，避免露出未授权客户品牌标签"
    },
    {
      "id": "fig-workflow",
      "file": "fig-workflow-zh.svg",
      "file_en": "fig-workflow-en.svg",
      "source": "ai_svg",
      "role": "diagram",
      "placement": "Section 2: Full OEM/ODM Delivery Workflow",
      "alt_zh": "化妆品 OEM/ODM 五阶段交付流程图",
      "alt_en": "Five-stage full-service cosmetics OEM/ODM workflow from brief to export",
      "caption_zh": "图 2：化妆品 OEM/ODM 五阶段交付流程与关键门禁",
      "caption_en": "Figure 2: Five-stage full-service cosmetics OEM/ODM delivery timeline and release gates"
    }
  ]
}
```

## AI SVG Flowchart Standards (Guaranteed Crisp Rasterization)

Because `build_html.mjs` rasterizes `.svg` to WebP via `sharp`/librsvg for 100% dual-CMS compatibility, follow these exact rules when authoring `.svg` files:

1. **Canvas**: Explicit `xmlns="http://www.w3.org/2000/svg"`, explicit `viewBox="0 0 1120 <height>"` plus matching `width` and `height` attributes (recommended width `1120`, height `520–680`).
2. **Fonts (Zero remote fonts, cross-platform safe)**:
   - Chinese SVG: `font-family="WenQuanYi Zen Hei, PingFang SC, Microsoft YaHei, Noto Sans SC, sans-serif"`
   - English SVG: `font-family="DejaVu Sans, Segoe UI, Arial, sans-serif"`
   - Minimum body text `font-size="13"`, card titles `16–18`, diagram header `22–26`.
   - Leave ≥18% horizontal padding inside every text box so CJK/Latin width differences never clip or touch borders.
3. **Site-Matched Palette**:
   - **Daohe**: Canvas `#FDF9F3`, cards `#FFFFFF`, primary border/accent `#84592E`, dark text `#332D29`, muted `#6B5E53`, soft highlight `#F5EBDD`.
   - **Huaxia**: Canvas `#F6F5EC`, cards `#FFFFFF`, primary accent `#C5A500`, deep contrast card `#2A2C21`, dark text `#2A2C21`, muted `#555847`, soft tint `#EFECE0`.
4. **No unsupported SVG features**: Never use `<foreignObject>`, `<script>`, `<image href="http...">`, `@import`, or CSS `animation`. Use pure `<rect>`, `<path>`, `<line>`, `<circle>`, `<polygon>`, `<text>`, `<tspan>`.
5. **Bilingual SVGs for Huaxia**: Generate separate `-zh.svg` and `-en.svg` diagrams so each language HTML displays native-language diagrams cleanly.
6. **Self-check**: After creating any `.svg`, rasterize it once and visually inspect the rendered PNG/WebP to verify zero text overlap or clipping before pausing Phase 1.
