# Agent Navigation (`geo-article-factory-skill`)

## Key Entry Points
- Article production skill & CLI: `skills/geo-article-factory/` (`SKILL.md`, `scripts/doctor.py`, `scripts/init_batch.py`, `scripts/*.mjs`).
- Local workbench UI: `skills/geo-article-factory/scripts/workbench.py` and `skills/geo-article-factory/scripts/workbench_ui/{index.html,app.js,styles.css}`.
- Topic planner & CMS publisher skills: `skills/geo-topic-planner/` (`scripts/manage_topic_bank.py`, `scripts/planner_common.py`) and `skills/geo-cms-publisher/`.
- Cross-platform Python launcher & tests: `scripts/run_py.mjs` and `tests/`.

## Verification
- Repo self-check & full test suite (mirrors `.github/workflows/ci.yml`):
  `npm run doctor && npm test`
- Syntax check all Python & JS/MJS scripts (including all `workbench_ui/*.js`):
  `node --check skills/geo-article-factory/scripts/workbench_ui/app.js skills/geo-article-factory/scripts/workbench_ui/planner.js skills/geo-article-factory/scripts/workbench_ui/publish.js`
