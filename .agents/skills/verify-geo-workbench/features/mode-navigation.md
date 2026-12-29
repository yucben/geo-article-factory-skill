# Mode navigation

## Sub-features

Check top-level view switching, planner dimensions, the publishing ledger and restored article selection.

## How to get to it (user POV)

From 02 文章查看, select 溪岸摄影室 and its article. Choose 01 选题规划, then 03 发布复测, then 02 文章查看 in the top navigation. Stay in viewing mode.

## Driving it with workbench_verify.py

```bash
uv run --with playwright python3 "$VERIFY" drive --state "$STATE" --feature mode-navigation
```

Click `[data-mode="planner"]` and wait for `GET /api/planner/overview`. Require `#plannerView`, the `river-studio` site badge and `#plannerDimGrid [data-dim="all"]`. Click `[data-mode="publish"]` and wait for `GET /api/publish/overview`. Require `#publishView` and the `window-light` entry in `#publishArticlesBody`. Click `[data-mode="articles"]` and check `#articlesView`, `#workspaceView` and the active article.

Compare the four PNGs and `proof-mode-navigation.json`. Exactly one stage must be visible per switch. Article files stay unchanged and browser, request and HTTP errors fail the check.

## Gotchas

The overview requests include a site query. Select the seeded profile explicitly because the default all-sites filter can resolve to a built-in example. An empty question bank is expected. The dimension controls and publishing row must still render. This route only opens the ledger.
