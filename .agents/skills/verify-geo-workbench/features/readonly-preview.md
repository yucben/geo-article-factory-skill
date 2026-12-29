# Read-only preview

## Sub-features

Check the default viewer, article selection, rendered Chinese preview and desktop → mobile → desktop sizing.

## How to get to it (user POV)

In 02 文章查看, choose 溪岸摄影室 in the top site picker. Click 窗边静物怎么布光？ in 文章列表. Open step 4 预览, choose 手机 375px, then 桌面宽屏. Leave 切换编辑 untouched.

## Driving it with workbench_verify.py

```bash
uv run --with playwright python3 "$VERIFY" drive --state "$STATE" --feature readonly-preview
```

Require `html[data-viewing]`, hidden `[data-edit-only]` controls and a read-only `#draftTextarea`. Click `[data-step="preview"]`, `[data-vp="mobile"]` and `[data-vp="desktop"]`. In `proof-readonly-preview.json` compare the active buttons, `#deviceFrame` widths, and the visible `h1.gf-title` in `#previewFrame` across the three PNGs. The middle width must be 375 px and the final width must equal the wider initial width. Article files stay unchanged.

## Gotchas

A current preview may open automatically. A stale build hides the frame behind `#previewEmpty`. Use a fresh launch or [rebuild](draft-and-compile.md). The viewport buttons are hidden on narrow browser windows. The helper uses a 1440 px browser and measures the outer device frame.
