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
  --theme-preset emerald-clean \
  --layout sidebar-toc \
  --kb path/to/acme-kb.md \
  --redline "Never promise 100% uptime or undisclosed pricing." \
  --term "SOC 2 Type II audited"
```

This creates a self-contained project folder `profiles/acme-cloud/` (zero symlinks):
- `profiles/acme-cloud/profile.json` — languages, default authors, tokenized CSS palette/fonts, curated `verified_links`, `compliance_redlines`, `terminology_locks`, `terminology_rules`, `lang_url_rules`, `article_url_template`, scoring thresholds, and CMS byte/image constraints.
- `profiles/acme-cloud/editorial-guide.md` — protagonist voice, Pass 1 vs Pass 2 KB slicing instructions, and domain terminology rules.
- `profiles/acme-cloud/publish-guide.md` — private CMS backend guide for `geo-cms-publisher` (admin URL & field mapping, zero credentials).
- `profiles/acme-cloud/knowledge-base/` — copied `.md` knowledge base files belonging to this project.
- `profiles/acme-cloud/assets/` — copied vetted real photos + `asset-library.json` (tags + `blocked_files` blacklist preventing AI-rendered fake photos from being selected).
- `profiles/acme-cloud/sitemap-links.json` — auto-synced live sitemap URLs created by `sync_sitemap.py` (merged automatically at runtime without overwriting `profile.json`).
- `profiles/acme-cloud/batches/` — batch `cluster-links.json` contracts and on-demand `audit_site_links.py` reports.

## Theme Tokens (`profile.json → theme`)

All generated self-contained HTML uses scoped CSS variables under `.<container_class>`:
- `container_class` (e.g., `acme-article`), `layout` (`sidebar-toc` sticky desktop right TOC + mobile auto-stack, or `single-column`), `max_width_px`
- Built-in theme presets: `emerald-clean` (white + crisp emerald `#2E9E5B` + sticky right TOC), `warm-editorial`, `olive-gold`, `modern-slate`
- `bg`, `surface`, `tint`, `ink`, `muted`, `border`, `accent`
- `cta_bg`, `cta_ink`, `cta_btn_bg`, `cta_btn_ink`
- `fonts_by_lang` (`zh`, `en` system/site-local sans-serif stacks—zero remote fonts)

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
