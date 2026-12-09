# Agent Navigation (`geo-article-factory-skill`)

## Key Entry Points
- Article production skill & CLI: `skills/geo-article-factory/` (`SKILL.md`, `scripts/doctor.py`, `scripts/init_batch.py`, `scripts/*.mjs`).
- Local workbench UI: `skills/geo-article-factory/scripts/workbench.py` and `skills/geo-article-factory/scripts/workbench_ui/{index.html,app.js,styles.css}`.
- Topic planner & CMS publisher skills: `skills/geo-topic-planner/` (`scripts/manage_topic_bank.py`, `scripts/planner_common.py`) and `skills/geo-cms-publisher/`.
- Cross-platform Python launcher & tests: `scripts/run_py.mjs` and `tests/`.

## Verification
- Local quick CI (mirrors `.github/workflows/ci.yml`):
  `python3 /home/windiro/projects/home/scripts/local_ci.py geo-article-factory-skill --tier quick`
- Direct repo scripts: `npm run doctor && npm test`
