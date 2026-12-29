# Draft and compile

## Sub-features

Switch between real English and Chinese Markdown drafts, save an edit and build bilingual local HTML.

## How to get to it (user POV)

Open the seeded article, click 切换编辑 and choose step 1 正文. Switch to 英文 (EN) and back to 中文 (ZH). Append a line in 文章正文 and use 保存草稿. Open step 4 预览 and click 编译预览.

## Driving it with workbench_verify.py

```bash
uv run --with playwright python3 "$VERIFY" drive --state "$STATE" --feature draft-and-compile
```

On `[data-step="draft"]` use `#draftLangToggle [data-lang="en"]` and its `zh` counterpart. Confirm `#draftTextarea` matches each file. Save the unique Chinese line with `#btnTopPrimary` and verify `PUT /api/articles/window-light/draft` and `draft.zh.md`. On `[data-step="preview"]` click `#btnBuildPreview` and wait for `POST /api/articles/window-light/build` to return `ok: true` and `mode: preview`.

In `proof-draft-and-compile.json` and the PNGs check the language change, both generated files in `articles/window-light/preview/` and the new line in `preview-zh.html` and the rendered `#previewFrame`. The English file is `preview-en.html`.

## Gotchas

The build response carries the completed result. There is no separate job to poll. The top action on Preview starts a distribution build. Stay with 编译预览 for the empty photo slots. A missing Node dependency, stale HTML or blank frame fails this journey.
