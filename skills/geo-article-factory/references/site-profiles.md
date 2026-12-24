# Plug-and-Play Site Profiles (`profiles/<site-id>/`)

`geo-article-factory` separates the **generic production engine** from **project-specific brand, theme, compliance, and link rules**. Adding any new website or industry requires zero code edits—only a Site Profile directory.

## Discovery & Workspace Override Order

1. `<workspace>/profiles/<site-id>/profile.json` — **Highest priority** (keeps your private client/company profiles in your own workspace, outside the open-source repo).
2. `<skill-dir>/profiles/<site-id>/profile.json` — Built-in generic starter examples (`example-b2b-bilingual`, `example-brand-cn`).

## 3-Minute New Project Onboarding

Bootstrap a new project profile directly from a knowledge base `.md` (and optional `sitemap.xml`):

```bash
python3 <SKILL_DIR>/scripts/init_profile.py \
  --workspace . \
  --id acme-cloud \
  --name "Acme Cloud" \
  --site-url "https://acme-cloud.example/" \
  --languages zh,en \
  --geo-audience b \
  --theme-preset emerald-clean \
  --layout sidebar-toc \
  --kb path/to/acme-kb.md \
  --redline "Never promise 100% uptime or undisclosed pricing." \
  --term "SOC 2 Type II audited"
```

This creates a self-contained project folder `profiles/acme-cloud/` (zero symlinks):
- `profiles/acme-cloud/profile.json` — languages, `geo_audience` (`c`, `b`, `b_primary_c_secondary`, or `c_primary_b_secondary`), default authors, tokenized CSS palette/fonts, curated `verified_links`, `compliance_redlines`, `terminology_locks`, `terminology_rules`, `lang_url_rules`, `article_url_template`, scoring thresholds, and CMS byte/image constraints.
- `profiles/acme-cloud/editorial-guide.md` — protagonist voice, Pass 1 vs Pass 2 KB slicing instructions, and domain terminology rules.
- `profiles/acme-cloud/publish-guide.md` — private CMS backend guide for `geo-cms-publisher` (admin URL & field mapping, zero credentials).
- `profiles/acme-cloud/knowledge-base/` — copied `.md` knowledge base files belonging to this project.
- `profiles/acme-cloud/assets/` — copied vetted real photos + `asset-library.json` (tags + `blocked_files` blacklist preventing AI-rendered fake photos from being selected).
- `profiles/acme-cloud/sitemap-links.json` — auto-synced live sitemap URLs created by `sync_sitemap.py` (merged automatically at runtime without overwriting `profile.json`).
- `profiles/acme-cloud/batches/` — batch `cluster-links.json` contracts and on-demand `audit_site_links.py` reports.

## Theme Tokens (`profile.json → theme`)

All generated self-contained HTML uses scoped CSS variables under `.<container_class>`:
- `container_class` (e.g., `acme-article`), `layout`, `max_width_px`
- Built-in theme presets: `emerald-clean` (white + crisp emerald `#2E9E5B` + sticky right TOC), `warm-editorial`, `olive-gold`, `modern-slate`
- `bg`, `surface`, `tint`, `ink`, `muted`, `border`, `accent`
- `cta_bg`, `cta_ink`, `cta_btn_bg`, `cta_btn_ink`
- `fonts_by_lang` (`zh`, `en` system/site-local sans-serif stacks—zero remote fonts)

### Article layout

New profiles and standalone conversions default to `"layout": "sidebar-toc", "max_width_px": 1120`. Changing the color preset in the workbench preserves the selected layout. Existing site profiles keep their settings. The profile controls the width available to the entire article. Paragraphs use up to 46rem in English and 43rem in Chinese.

| Layout | Wide container |
| --- | --- |
| `adaptive` | The title and summary span the page. The contents sit beside the opening text until the first top-level table or diagram. Tables and diagrams can use the full width from there. |
| `sidebar-toc` | The contents stay beside the article, including its tables. |
| `single-column` | The contents precede the body. Wide images and tables share the article width. |

The compiler builds the contents from three or more H2 headings. Below 54rem of available inner width, all layouts stack in reading order. This also works inside a narrow CMS iframe on a large monitor. An embedded article can only use the space its host provides. Check both the host wrapper and the HTML preview when sizing a page.

Use `--layout adaptive` with `init_profile.py` or select the adaptive option when creating a site in the workbench. The standalone converter also accepts `--layout` for a single conversion. Switching to a different two-column layout in that command gives a narrow legacy profile at least 1120px of potential width without editing the profile file.

Use regular Markdown for tables and a descriptive heading above each one. Keep units, qualifications and source links in the visible text. The HTML retains headings, anchors, column headers, figures and captions even when a reader strips CSS. Check the CMS-rendered version for a single title and working anchors. Let the host supply page metadata such as canonical URLs and Article JSON-LD.

## CMS Safety Defaults (`profile.json → cms_constraints`)

- `max_html_bytes`: `2097152` (2 MiB hard verification cap)
- `safe_budget_bytes`: `1900000` (automatic stepped WebP compression budget)
- `forbid_inline_svg`: `true` + `rasterize_svg_to_webp`: `true` (ensures 100% compatibility across strict CMS sanitizers that reject `<svg>` or strip SVG text attributes)
- `max_image_edge`: `1800` (never upscales small images)
- `require_cover_image`: `true` (first `<img>` serves as article overview cover)

## Deterministic Pre-Review Lint Rules (Optional)

Add these optional fields in `profile.json` to catch recurring terminology drift and bilingual routing leaks via `pre_review_lint.py` before spending cross-vendor review rounds:

```json
{
  "terminology_rules": [
    {
      "pattern": "annual output\\s+of\\s+70M",
      "expect": "annual production capacity of 70M",
      "langs": ["en"],
      "note": "Distinguish capacity from actual annual output"
    }
  ],
  "lang_url_rules": {
    "zh": { "require_path_prefix": "/zh/", "exempt_hosts": ["partner.example"] },
    "en": { "forbid_path_prefix": "/zh/", "exempt_hosts": ["partner.example"] }
  },
  "article_url_template": {
    "zh": "https://acme.example/zh/guides/{slug}/",
    "en": "https://acme.example/guides/{slug}/"
  }
}
```

## Machine-Local CMS Validators (`.geo-factory-local.json`)

Keep local CMS paths outside `profile.json` and outside the open-source repo by storing them in `<workspace>/.geo-factory-local.json` (see [installation-and-hosts.md](installation-and-hosts.md)). Both `verify_html.py` and `workbench.py` auto-resolve per-site `cms_python_dir`, `cms_ts_sanitizer`, and `export_dir` from this file.
