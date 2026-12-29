---
name: verify-geo-workbench
description: Verify the geo-workbench local web UI after changes to article viewing, asset editing, bilingual preview builds or navigation. Use for a browser regression check with screenshots and on-disk proof in an isolated workspace.
compatibility: Python 3.9+ on Linux or macOS, Node.js 18+ with sharp and markdown-it, and Playwright with Chromium for drive.
---

# Verify GEO Workbench

## Launch

Run from the checkout root. Use a fresh run for each independent verification. The builder needs `sharp` and `markdown-it`. In a linked worktree you can reuse the main checkout's installed packages by pointing `GEO_FACTORY_NODE_PKG` at the `package.json` beside its `node_modules` (either `"$(cd "$(git rev-parse --git-common-dir)/.." && pwd)/skills/geo-article-factory/package.json"` or `"$(cd "$(git rev-parse --git-common-dir)/.." && pwd)/package.json"`). For a new installation run `npm --prefix skills/geo-article-factory install --no-audit --no-fund`.

```bash
VERIFY=.agents/skills/verify-geo-workbench/scripts/workbench_verify.py
RUN=$(mktemp -d /tmp/geo-workbench-run-XXXXXXXX)
STATE="$RUN/state.json"
PROOF="/tmp/geo-workbench-proof-${RUN##*-}"
"$VERIFY" launch --state "$STATE" --evidence-dir "$PROOF"
```

Launch creates a scratch workspace and runs `init_profile.py` and `init_article.py` from `skills/geo-article-factory/scripts/` with a local knowledge base. The `river-studio` profile uses `--languages zh,en --geo-audience c`. The `window-light` article has two Markdown drafts and `assets/manifest.json` with a `shooting_brief` and bilingual Alt and captions. The real `build_html.mjs --mode preview` renders both drafts with empty photo slots.

The helper starts `python3 skills/geo-workbench/scripts/workbench.py --workspace "$ws" --port 0 --export-dir "$ws/exports"` with a unique `--instance-id`. It reads the assigned port from `.geo-workbench.json`, checks `/api/health?quick=1` and `/`, then requires two slots and both preview languages ready at `/api/articles/window-light`. Use the URL in the returned JSON. The helper bypasses loopback proxies and disables the server's update check.

Use a new file for `--state` and separate new or empty directories for `--workspace` and `--evidence-dir`. Keep state outside both directories. Omitting the flags creates unique paths under `/tmp` and prints them. Keep the state path until cleanup. Launch stops its child on failure and leaves `server.log` in the proof directory.

## Doctor

Run `"$VERIFY" doctor --state "$STATE"` before investigating a failure. This read-only check requires a live PID, `GET /api/health?quick=1` with `ok: true` and matching `pid`, `instance_id`, `workspace` and `workbench_ui_dir`, plus HTTP 200 on `GET /`. The checkout root and `skills/geo-workbench/scripts/workbench_ui` must match this helper. Stop on a nonzero exit.

## Drive

Choose a journey from the [feature map](features/README.md) or run all four.

```bash
uv run --with playwright python3 .agents/skills/verify-geo-workbench/scripts/workbench_verify.py drive --state "$STATE" --feature all
```

Drive runs Doctor first. Each feature opens a fresh Chromium context, selects `[data-site-val="river-studio"]` through `#sitePickerBtn` and clicks `#articleList [data-slug="window-light"]`. It uses visible controls, observes the browser's own responses and reads the DOM. Do not set application state, send synthetic saves or substitute test endpoints. Any `console.error`, uncaught `pageerror`, failed request or HTTP error fails the journey.

Set `PLAYWRIGHT_CHROMIUM_PATH` to select an executable. Otherwise the helper tries Playwright's default, then the latest cached Linux Chromium or headless shell, then system `chromium` or `google-chrome` if the default is missing. If none is installed, run `uv run --with playwright python3 -m playwright install chromium`.

## Evidence

Open `$PROOF/proof-*.json` and the corresponding PNGs. Each feature records ordered selectors, actions, observed responses, before/after DOM and file fingerprints, screenshots and errors. Compare saved Alt with the reloaded UI and manifest, and the new draft line with both the generated Chinese HTML and its rendered frame. Inspect the mobile and desktop captures. `proof-all.json` summarizes the four results. Repeating a feature in the same run replaces its report and screenshots.

## Cleanup

Run `"$VERIFY" cleanup --state "$STATE"` even after a failed drive. It checks the instance identity over quick health or, when unreachable on Linux, the exact recorded workbench command in `/proc`. It signals only the recorded PID, waits up to five seconds after SIGTERM and rechecks ownership before SIGKILL. Never use `pkill`. An identity mismatch stops cleanup.

Cleanup deletes the state file and only a workspace created and marked by launch. An existing empty directory supplied by the caller retains its seeded files. Cleanup verifies the proof directory and lists surviving files. Check the returned `surviving_files` and reopen the JSON and PNGs in `$PROOF`.

## Helpers

For a complete independent run with Playwright already installed in Python, use the executable directly. The exit trap runs cleanup on success or failure.

```bash
(
  set -e
  RUN=$(mktemp -d /tmp/geo-workbench-run-XXXXXXXX)
  STATE="$RUN/state.json"
  PROOF="/tmp/geo-workbench-proof-${RUN##*-}"
  .agents/skills/verify-geo-workbench/scripts/workbench_verify.py launch --state "$STATE" --evidence-dir "$PROOF"
  finish_workbench_verification() {
    .agents/skills/verify-geo-workbench/scripts/workbench_verify.py cleanup --state "$STATE"
    rmdir "$RUN"
    test -s "$PROOF/proof-all.json"
    test -s "$PROOF/readonly-preview-mobile.png"
  }
  trap finish_workbench_verification EXIT
  .agents/skills/verify-geo-workbench/scripts/workbench_verify.py doctor --state "$STATE"
  .agents/skills/verify-geo-workbench/scripts/workbench_verify.py drive --state "$STATE" --feature all
)
```
