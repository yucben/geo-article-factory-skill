---
name: geo-cms-publisher
description: >-
  Companion ego-browser CMS publishing subagent skill for geo-article-factory.
  Use ONLY when the user explicitly asks to upload or publish exported GEO HTML
  articles from a publish-manifest.json into a website CMS backend.
---

# GEO CMS Publisher (Companion Subagent Skill)

Focused publishing skill that reads a verified export bundle (`publish-manifest.json` + `.html` files) and a project's private `<workspace>/profiles/<site-id>/publish-guide.md`, then uploads/publishes articles into the target CMS via `ego-browser` with exact slug/URL fidelity.

Kept separate from `geo-article-factory` so article authoring stays lean and publishing runs inside an isolated subagent context.

## Hard Safety & Fidelity Rules

1. **Explicit Human Trigger Only**: Run ONLY when the user explicitly asks to publish or upload to the CMS. Before submitting, confirm the target site, article count (`slug` + `publish_date`), and mode (`publish` vs `draft`).
2. **Verbatim Manifest Lock**: Every field MUST come verbatim from `publish-manifest.json`:
   - `title` -> CMS Title
   - `slug` -> CMS Slug / URL suffix (**never** let the CMS auto-generate or rewrite the slug)
   - `publish_date` -> CMS Publish Date
   - `lang` -> CMS Language / Locale selector (for bilingual CMSs)
   - `html_file` -> Full contents of that `.html` file in the same bundle folder
3. **Zero Stored Credentials**: Never write passwords, cookies, or API tokens into `publish-guide.md` or any file. Reuse the user's logged-in browser session; if the CMS asks for login, 2FA, or CAPTCHA, **STOP immediately** and ask the user to take over in the visible browser.
4. **No Forced Immediate Live Ping**: CMS builds and CDN caches often lag after saving. Do NOT block on immediate live HTTP polling; instead remind the user they can run `audit_site_links.py` on demand once deployment settles.

## Execution Procedure

### Step 1: Load Contracts & Browser Driver
1. Read `<bundle-dir>/publish-manifest.json` and verify every `html_file` exists inside `<bundle-dir>`.
2. Read the site's `<workspace>/profiles/<site-id>/publish-guide.md` for the CMS admin URL, field selectors/order, and whether to save as `draft` or `publish`.
3. Load your host's `ego-browser` skill instructions (and WSL helper guide if on WSL) on step 1. If `ego-browser` is unavailable on the current host, follow the fallback browser/CLI method documented in `publish-guide.md`.

### Step 2: Publish Articles in Batched Browser Actions
For each item in `publish-manifest.json`:
1. Navigate to the CMS "New Article" (or matched existing slug edit) form in `ego-browser`.
2. Fill **Title**, **Slug** (verify the exact input value equals `item.slug` before saving), **Publish Date**, **Language**, and upload/paste the full HTML from `<bundle-dir>/<item.html_file>`.
3. Verify the CMS preview/validation shows zero sanitizer warnings, then click **Save Draft** or **Publish** per the user's instruction.
4. Record the CMS confirmation state and assigned slug/URL.

### Step 3: Return Compact Summary
Return a concise report to the user/parent conversation containing ONLY:
- Browser `spaceId` (when using `ego-browser`)
- Per-article table: `slug`, `lang`, `publish_date`, CMS status (`published` / `draft` / `blocked`), and `expected_url`
- Any auth/CAPTCHA/form blockers requiring human action
- Optional on-demand post-deploy audit command (run after server build completes):
  ```bash
  python3 <GEO_FACTORY_SKILL_DIR>/scripts/audit_site_links.py \
    --workspace <workspace> --site <site-id> --manifest <bundle-dir>/publish-manifest.json
  ```
