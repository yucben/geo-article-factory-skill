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

Before uploading, run the local preflight from the matching article workspace. It rechecks each current draft with the required `anti-defensive-copy` skill. Surface warnings and stop on any failed check, including a missing or broken checker. Regenerate legacy bundles using the current exporter. Keep the manifest digest returned by this command for the whole run.

```bash
python3 <GEO_FACTORY_SKILL_DIR>/scripts/sync_publish.py --workspace <workspace> --manifest <bundle-dir>/publish-manifest.json
```

### Step 2: Publish and record one confirmed group at a time

1. Stop on any preflight failure. Follow `publish_groups` in order. Verify the CMS list for existing slugs and titles, including items the workbench already considers published. Skip an identical confirmed version. Resolve discrepancies with the user before replacing anything. Recheck that linked prior groups are live before submitting dependent content.
2. For each site and slug, load every declared language from `articles`. Apply the exact title, slug, description, publish date and HTML for each locale. For a bilingual CMS with atomic publishing, prepare both locales in one entity. For separate language forms, confirm every locale before marking the whole group published. Honor the site guide, including top-level slug locking when the URL is read-only.
3. Preview all locales and require zero validation errors and warnings. Use the documented save action for the authorized mode. If a submission has an unknown outcome, use the CMS request ID or saved record for read-only reconciliation and stop further writes until resolved.
4. Read back the confirmed version, slug, category, date, locale titles, descriptions, media and URLs. A preview, queue entry or partial group cannot establish publication. Keep drafts, incomplete groups and failures out of the published count.
5. After each successful publication, automatically save a credential-free JSON receipt for that group beside the manifest. Populate it with the original manifest digest and the **observed** CMS release identifier, timezone-aware publication time and confirmed per-language live URLs. Use the actual release time even for a backdated article. If a field is unavailable, report the local sync gap and preserve the CMS result. Never resubmit a publication to repair a local sync failure.

```json
{
  "manifest_sha256": "<digest from the original preflight>",
  "site_id": "<site>",
  "slug": "<slug>",
  "status": "published",
  "confirmed_release_id": "<saved CMS release ID>",
  "published_at": "2026-12-18T09:00:00+08:00",
  "confirmed_titles": {"zh": "<read-back Chinese title>", "en": "<read-back English title>"},
  "body_matches": {"zh": true, "en": true},
  "live_urls": {"zh": "<confirmed Chinese URL>", "en": "<confirmed English URL>"}
}
```

Record exactly the languages in the group. Read titles from the saved version. If the CMS returns the original upload bytes, include `confirmed_html_sha256` with a digest per language computed from those returned bytes. For CMSs that transform markup or extract images, compare the saved paragraphs, headings, media and links for each language to the corresponding source, and set `body_matches` only for confirmed matches. The local importer relies on this publisher-side comparison. Stop on a mismatch or unavailable readback.

Run the following command immediately after confirmation. Omit `--apply` for a local preview. An identical receipt is safe to replay. If a conflict is reported, stop and reconcile before proceeding. This command makes no CMS requests.

```bash
python3 <GEO_FACTORY_SKILL_DIR>/scripts/sync_publish.py --workspace <workspace> --manifest <bundle-dir>/publish-manifest.json --receipt <bundle-dir>/<slug>.receipt.json --apply
```

### Step 3: Return Compact Summary
Return a concise report to the user/parent conversation containing ONLY:
- Active browser driver (and session/tab identifier such as `spaceId` when applicable)
- Per-article table: `slug`, `lang`, `publish_date`, CMS status (`published` / `draft` / `blocked`), and `expected_url`
- Local workbench sync status for each group and any auth/CAPTCHA/form blockers requiring human action
- Optional on-demand post-deploy audit command (run after server build completes; on Windows use `python` or `py -3` if `python3` is unavailable):
  ```bash
  python3 <GEO_FACTORY_SKILL_DIR>/scripts/audit_site_links.py \
    --workspace <workspace> --site <site-id> --manifest <bundle-dir>/publish-manifest.json
  ```
