# Agent Navigation (`geo-article-factory-skill`)

## Key Entry Points
- Article production skill & CLI: `skills/geo-article-factory/` (`SKILL.md`, `scripts/doctor.py`, `scripts/init_batch.py`, `scripts/*.mjs`).
- Optional local workbench companion [geo-workbench](skills/geo-workbench/SKILL.md) uses `skills/geo-workbench/scripts/workbench.py`, `workbench_planner.py` and `workbench_ui/`. Keep shared publication state in `skills/geo-article-factory/scripts/publish_state.py`.
- Topic planner & CMS publisher skills: `skills/geo-topic-planner/` (`scripts/manage_topic_bank.py`, `scripts/planner_common.py`) and `skills/geo-cms-publisher/`.
- Cross-platform Python launcher & tests: `scripts/run_py.mjs` and `tests/`.

## Verification
- Repo self-check & full test suite (mirrors `.github/workflows/ci.yml`):
  `npm run doctor && npm test`
- Check all Python and JS/MJS scripts with the commands in `.github/workflows/ci.yml`. For the workbench UI alone, run
  `for f in skills/geo-workbench/scripts/workbench_ui/*.js; do node --check "$f" || exit 1; done`
