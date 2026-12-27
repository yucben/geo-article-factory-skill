# Visual Brief & Static SVG Flowchart Rules

## Division of Labor

- **AI creates**: Structured process flowcharts, decision trees, architecture/compliance diagrams, and timeline comparison visuals as editable `.svg` files in `articles/<slug>/assets/`. When the user asks AI to generate or upgrade a hero/editorial bitmap visual, target a single cohesive 16:9 **candid smartphone on-site documentary photo** aesthetic (natural overhead/daylight lighting, subtle real-world workbench texture and slight everyday wear, authentic subjects—avoid overly polished studio lighting, glossy 3D CGI renders, plastic skin/surfaces, split-screen collages, and overlaid banner text).
- **Human supplies / refines**: Real photography (workspaces, product hero shots, facilities, process close-ups, verified screenshots).
- **Source disclosure (Mandatory)**: In every Phase 1 preview handoff, explicitly label each visual slot as **Real Photo** (with source path), **AI-Generated Photo**, or **AI SVG** so the human reviewer knows which images need authenticity inspection.

## Caption & Alt Grounding Rule (Prevents Blind-Review P0s)

1. Captions and `alt` text may describe **only visually observable objects in the image** plus facts explicitly locked in `fact-sheet.md`.
2. Never introduce unarchived specs, floor materials, QC test actions, chemical processes, or specific photo provenance in captions/alt (e.g., write *"Lab technician inspecting skincare samples at an R&D workbench"* rather than inventing *"emulsion viscosity testing and batch retention sign-off"* unless that exact procedure is locked in `fact-sheet.md`).
3. Keep diagram labels in `.svg` files strictly aligned with `profile.terminology_locks` and `profile.terminology_rules`—run `pre_review_lint.py` to verify all `<text>` nodes before blind scoring.

## Cover Image & Slot Rules

1. Follow the site cover requirement. For illustrated articles, aim for **at least 1 real image**; recommended 3–5 visuals per long-form GEO guide (1 cover photo + 1–2 AI flowcharts + 1–2 real scene/product photos).
2. **First `<img>` in the article is the list cover** (`role: "cover"` in `manifest.json`). Choose a landscape (16:9 or 3:2) high-clarity photo that represents the core article topic.
3. Never invent fake certificate scans or unauthorized client logos. If a photo is pending human sourcing, list it clearly in `assets/image-brief.md` and `assets/manifest.json` so Phase 1 preview shows an explicit placeholder card.

## Plan before scoring

Create the manifest and image brief while drafting. For each photo, record the intended subject, what to verify on delivery and the source or pending status in the brief. Keep filenames stable, even if the camera original has a different name or format. Set a unique ID such as `cover` or `scene-1`. Use simple filenames such as `cover-hero.webp` directly under `assets/`.

For **every photo slot** in `assets/manifest.json`, write a `shooting_brief` of **15–30 Chinese characters**. Name the exact subject, framing and scene so the operator can choose the right photo for the first upload and later replacements. Put the article location in `placement`. The optional workbench shows both fields above the image.

Each draft can reference the same main filename on its own line between blank lines, for example `![](assets/cover-hero.webp)`. The compiler picks `file_en` for English if present. Keep Alt and captions in the manifest so workbench edits take effect. Inline values override those fields. Use `asset_tool.mjs rasterize-svg --input <diagram.svg>` to inspect each diagram before review.

## `assets/manifest.json` Schema

```json
{
  "images": [
    {
      "id": "cover",
      "file": "cover-hero.webp",
      "source": "human",
      "role": "cover",
      "placement": "导语下方",
      "alt_zh": "技术员在实验台前查看样品瓶",
      "alt_en": "Technician examining a sample bottle at a lab bench",
      "caption_zh": "图 1：实验台上的样品瓶",
      "caption_en": "Figure 1: Sample bottles on the lab bench",
      "shooting_brief": "横版近景拍摄技术员在实验台前查看样品瓶"
    },
    {
      "id": "fig-workflow",
      "file": "fig-workflow-zh.svg",
      "file_en": "fig-workflow-en.svg",
      "source": "ai_svg",
      "role": "diagram",
      "placement": "Section 2: Core Workflow Overview",
      "alt_zh": "五阶段交付流程图",
      "alt_en": "Five-stage end-to-end delivery workflow",
      "caption_zh": "图 2：五阶段交付流程与关键门禁",
      "caption_en": "Figure 2: Five-stage delivery timeline and release gates"
    }
  ]
}
```

## AI SVG Flowchart Standards (Guaranteed Crisp Rasterization)

Because `build_html.mjs` rasterizes `.svg` to WebP via `sharp`/librsvg for universal CMS compatibility, follow these rules:

1. **Canvas**: Explicit `xmlns="http://www.w3.org/2000/svg"`, explicit `viewBox="0 0 1120 <height>"` plus matching `width` and `height` attributes (recommended width `1120`, height `520–680`).
2. **Fonts (Zero remote fonts, cross-platform safe)**:
   - Chinese SVG: `font-family="WenQuanYi Zen Hei, PingFang SC, Microsoft YaHei, Noto Sans SC, sans-serif"`
   - English SVG: `font-family="DejaVu Sans, Segoe UI, Arial, sans-serif"`
   - Minimum body text `font-size="13"`, card titles `16–18`, diagram header `22–26`.
   - Leave ≥18% horizontal padding inside every text box so CJK/Latin width differences never clip borders.
3. **Profile-Matched Palette**: Read `bg`, `surface`, `tint`, `ink`, `muted`, and `accent` from the active `profile.json` so diagrams match the target website seamlessly.
4. **No unsupported SVG features**: Never use `<foreignObject>`, `<script>`, `<image href="http...">`, `@import`, or CSS `animation`. Use pure `<rect>`, `<path>`, `<line>`, `<circle>`, `<polygon>`, `<text>`, `<tspan>`.
5. **Bilingual SVGs**: For bilingual profiles (`["zh", "en"]`), generate separate `-zh.svg` and `-en.svg` diagrams.
6. **Self-check**: After creating any `.svg`, rasterize it once and visually inspect the rendered PNG/WebP to verify zero text overlap or clipping before pausing Phase 1.
