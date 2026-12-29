# Workbench feature map

Start with [Launch and Doctor](../SKILL.md#launch) from the repo root. Keep `STATE`, `PROOF` and `VERIFY` in the same shell. The fixture is the 溪岸摄影室 site (`river-studio`) and 窗边静物怎么布光？ (`window-light`) with Chinese and English drafts, two empty photo slots and prebuilt local previews. No account or CMS connection is needed.

| Journey | `--feature` | Observable result |
| --- | --- | --- |
| [Read-only preview](readonly-preview.md) | `readonly-preview` | The rendered article fits the 375 px frame and returns to desktop while edit controls stay hidden. |
| [Assets edit](assets-edit.md) | `assets-edit` | The shot note stays visible and a changed Alt survives reload in the UI and on disk. |
| [Draft and compile](draft-and-compile.md) | `draft-and-compile` | A newly saved Chinese draft line appears in the compiled file and frame after switching languages. |
| [Mode navigation](mode-navigation.md) | `mode-navigation` | Planner and publishing show the seeded site and article, then Articles restores the selection. |

## Driving conventions

Run `uv run --with playwright python3 "$VERIFY" drive --state "$STATE" --feature all` for the table order. Each journey starts in a fresh viewer context on the same scratch files. Run one drive at a time per state. Saving the manifest makes the old preview stale. Rebuild through Draft and compile before repeating Read-only preview, or launch a clean run.

Use the site picker, article list, step tabs and visible buttons. Observe the UI's GET, PUT and POST responses. Do not change app state from JavaScript or call write endpoints directly. A missing precondition is a failed check.

## Proof rules

Read each `proof-*.json` with its named screenshots. Require `ok: true`, no browser errors, the action sequence and the expected DOM and file changes. Viewer and navigation checks compare the drafts, manifest and preview files before and after. Inspect `server.log` for startup problems. Always run [Cleanup](../SKILL.md#cleanup) and match its file list to the retained proof.
