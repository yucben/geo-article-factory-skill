---
name: geo-cms-publisher
description: >-
  Host-agnostic companion CMS publishing skill for geo-article-factory.
  Publishes verified Base64 HTML bundles from publish-manifest.json into any
  website CMS backend using the host's available browser automation driver
  (Playwright MCP, Chrome DevTools MCP, built-in agent browser, ego-browser,
  or guided manual fallback). Use ONLY when the user explicitly asks to upload
  or publish exported GEO HTML articles to a CMS.
compatibility: >-
  Works with any Agent Skills host that provides browser automation (Playwright
  MCP, Chrome DevTools MCP, Cursor/WorkBuddy/Antigravity browser, or
  ego-browser) or falls back cleanly to guided manual/CLI publishing.
---

# GEO CMS Publisher (Host-Agnostic Companion Skill)

Focused publishing skill that reads a verified export bundle (`publish-manifest.json` + `.html` files) and a project's private `<workspace>/profiles/<site-id>/publish-guide.md`, then uploads/publishes articles into the target CMS with exact slug/URL fidelity.

Kept separate from `geo-article-factory` so article authoring stays lean and CMS browser publishing runs cleanly inside an isolated subagent or dedicated turn.

## Hard Safety & Fidelity Rules

1. **Explicit Human Trigger Only**: Run ONLY when the user explicitly asks to publish or upload to the CMS. Before submitting, confirm the target site, article count (`slug` + `publish_date`), and mode (`publish` vs `draft`).
2. **Verbatim Manifest Lock**: Every field MUST come verbatim from `publish-manifest.json`:
   - `title` -> CMS Title
   - `slug` -> CMS Slug / URL suffix (**never** let the CMS auto-generate or rewrite the slug)
   - `meta_description` -> CMS Summary / Meta Description (whenever the CMS exposes a summary/meta field, populate it verbatim so the CMS does not auto-truncate header metadata into `<meta name="description">`)
   - `publish_date` -> CMS Publish Date
   - `lang` -> CMS Language / Locale selector (for bilingual CMSs)
   - `html_file` -> Full contents of that `.html` file in the same bundle folder
3. **Zero Stored Credentials**: Never write passwords, cookies, or API tokens into `publish-guide.md` or any file. Reuse the user's logged-in browser session; if the CMS asks for login, 2FA, or CAPTCHA, **STOP immediately** and ask the user to take over in the visible browser.
4. **Semantic Selector First (No Fragile Exact Text Matching)**: Prefer stable semantic attribute selectors documented in `publish-guide.md` (e.g., `button[name="action"][value="publish"]`, `data-*`, stable `id`/`type`) over exact button text matching. Create vs. Edit screens routinely use different labels for the same action (e.g., 「发布」 vs 「发布修改」 / 「更新」, or "Publish" vs "Save Changes").
5. **Two-Stage Preview & Confirmation Gate**: When a CMS uses a two-stage flow (Preview -> Publish) or a confirmation dialog (`<dialog>` / modal), distinguish preview POSTs (render-only, non-persistent) from final persistence submits: wait until the submit button clears `disabled` (`:not([disabled])`), then explicitly confirm any confirmation dialog. If the expected submit button is missing or stays `disabled`, mark the item `blocked` and fail loudly—**never** skip silently.
6. **Post-Submit Persistence Verification (No Silent False-Success)**: Never report `published` / `draft` / `ok: true` unless you observe an explicit CMS persistence signal—such as a save-success banner/toast, redirect to the saved article/list route, or reloading the edit/list view and confirming key fields (`slug`, title, linked products/tags) persisted.
7. **No Forced Immediate Public CDN Ping**: CMS persistence verification above checks the CMS admin backend itself; do NOT block on polling public CDN URLs right after saving. Remind the user they can run `audit_site_links.py` on demand once public deployment settles.

## Browser Driver Selection (Pick First Available on This Host)

Detect which browser tool your current agent host provides (do not assume any single proprietary tool):
1. **Logged-in browser automation driver** (preferred for CMS backends behind login):
   - **Playwright MCP / Chrome DevTools MCP** (Claude Code, Cursor, Codex, Windsurf, OpenCode)
   - **Host built-in browser / RPA extension** (WorkBuddy, Cindy, IDE browser agents)
   - **`ego-browser`** (if installed on the host; load the host's `ego-browser` skill instructions—and WSL helper if on WSL—on step 1)
2. **CLI / API adapter** (only if explicitly documented in `<workspace>/profiles/<site-id>/publish-guide.md` without hardcoded secrets)
3. **Guided manual fallback** (if no browser tool is available): output a clean per-article copy checklist (`title`, exact `slug`, `publish_date`, `lang`, and `.html` file path) so the user can paste verbatim without slug drift.

## Execution Procedure

### Step 1: Load Contracts & Pick Browser Driver
1. Read `<bundle-dir>/publish-manifest.json` and verify every `html_file` exists inside `<bundle-dir>`.
2. Read the site's `<workspace>/profiles/<site-id>/publish-guide.md` for the CMS admin URL, field selectors/order, and whether to save as `draft` or `publish`.
3. Select the best available browser driver from the list above (or switch to Guided Manual Fallback if none exists).

### Step 2: Publish Articles in Batched Browser Actions
For each item in `publish-manifest.json`:
1. Navigate to the CMS "New Article" (or matched existing slug "Edit") form in the active browser driver.
2. Fill **Title**, **Slug** (verify the exact input value equals `item.slug` before saving), **Meta Description / Summary** (if present, fill `item.meta_description` verbatim), **Publish Date**, **Language**, and upload/paste the full HTML from `<bundle-dir>/<item.html_file>`.
3. Verify the CMS preview/validation shows zero sanitizer warnings. If the CMS uses a two-stage Preview -> Publish flow, trigger preview first, wait for the publish control (`:not([disabled])`) via its semantic selector from `publish-guide.md` (accounting for Create vs. Edit button label differences), click **Save Draft** or **Publish**, and confirm any `<dialog>` / modal confirmation prompt.
4. **Verify persistence before marking success**: wait for the documented persistence signal (success banner, redirect, or reload check confirming `slug` and updated relations persisted). If the submit control was not matched, remained `disabled`, or no persistence signal appeared, mark the item `blocked` with the exact error instead of reporting success.

### Step 3: Return Compact Summary
Return a concise report to the user/parent conversation containing ONLY:
- Active browser driver (and session/tab identifier such as `spaceId` when applicable)
- Per-article table: `slug`, `lang`, `publish_date`, CMS status (`published` / `draft` / `blocked`), and `expected_url`
- Any auth/CAPTCHA/form blockers requiring human action
- Optional on-demand post-deploy audit command (run after server build completes; on Windows use `python` or `py -3` if `python3` is unavailable):
  ```bash
  python3 <GEO_FACTORY_SKILL_DIR>/scripts/audit_site_links.py \
    --workspace <workspace> --site <site-id> --manifest <bundle-dir>/publish-manifest.json
  ```
