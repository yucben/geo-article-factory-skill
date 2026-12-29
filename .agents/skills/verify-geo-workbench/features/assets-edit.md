# Assets edit

## Sub-features

Read a shooting note on an empty slot, unlock the metadata fields, change Chinese Alt and confirm persistence after a full reload.

## How to get to it (user POV)

Open the seeded article, then step 3 配图. Read 配图说明 on the first card. Expand 编辑 Alt 与图注 · 修改后需重跑盲评 on the second card. Click 切换编辑, change 中文 Alt and click 保存 Alt 与图注. Reload and reopen the same card in 配图.

## Driving it with workbench_verify.py

```bash
uv run --with playwright python3 "$VERIFY" drive --state "$STATE" --feature assets-edit
```

Click `[data-step="assets"]`. Require the `window` card's `.slot-empty-msg` and `.slot-brief-text` with the exact seeded `shooting_brief`. Open `.slot-card[data-slot-id="bounce"] .slot-meta-details summary`. The `.inp-alt-zh` field becomes editable after `#btnToggleViewer`. Save with `#btnSaveManifest` and observe `PUT /api/articles/window-light/manifest`.

Compare the before, editing and reloaded PNGs with `proof-assets-edit.json`. The reloaded input and `articles/window-light/assets/manifest.json` must both contain the new `alt_zh` for `bounce`.

## Gotchas

The card and nested upload controls share `data-slot-id`. Scope to `.slot-card`. Complete metadata starts collapsed. Viewer fields are read-only even when expanded. Wait for the success notification before reloading. A conflict or absent shooting note fails the check.
