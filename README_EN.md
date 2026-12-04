# GEO Article Factory Skill

**A two-phase, resumable Agent Skill that turns knowledge-base Markdown files into CMS-verified, offline-ready static GEO HTML articles for `daohefashion.com` and `huaxia-cosmetic.com`.**

[中文说明](README.md) · [SKILL.md](skills/geo-article-factory/SKILL.md) · [GEO Rubric](skills/geo-article-factory/references/geo-rubric.md) · [Daohe Contract](skills/geo-article-factory/references/site-daohe.md) · [Huaxia Contract](skills/geo-article-factory/references/site-huaxia.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## What It Automates

![GEO Article Factory Two-Phase Human-in-the-Loop Workflow](docs/assets/workflow-architecture-en.svg)

### Phase 1: Fact Lock → Anti-Defensive Gate → Multi-Vendor Blind Scoring → Preview & Visual Brief
1. **Locked Fact Sheet (`fact-sheet.md`)**: Extracts only verified figures, certifications, MOQs, lead times, and allowlisted site URLs before drafting.
2. **Two-Pass Drafting + Anti-Defensive Check**: Writes Answer-First practitioner copy isolated from negative prohibition lists, then runs `check-defensive-copy` (paired with [anti-defensive-copy-skill](https://github.com/yucben/anti-defensive-copy-skill)) to `0 ERROR`.
3. **Multi-Vendor Blind Review Loop**:
   - Generates a neutral `blind-prompt.md` (author model and prior scores stripped) for independent scoring by ≥2 different vendor models on a 100-point rubric (`factual_fidelity` 25 / `geo_extractability` 30 / `conversion_clarity` 25 / `operator_clarity` 20).
   - Iterates up to 3 rounds targeting **≥85.0** (falls back to **≥80.0** after round 3, always requiring `factual_fidelity >= 22/25` and zero `p0_blockers`), followed by a second anti-defensive check.
   - For **Huaxia (`huaxia`)**, localizes `draft.en.md` from the finalized Chinese draft + shared `fact-sheet.md` and verifies it independently.
4. **Human Asset Breakpoint**: Outputs `assets/image-brief.md`, editable static `.svg` flowcharts, and a local `preview/index.html` with explicit placeholders for human-supplied photography.

### Phase 2: Deterministic WebP/SVG Compilation → CMS Contract Verification
5. **Deterministic HTML Builder (`build_html.mjs`)**: Compresses photos (longest edge ≤1800px, never upscaling) to WebP, rasterizes `.svg` flowcharts at 192 DPI to WebP (preventing Huaxia CMS `<svg>` rejections and Daohe SVG text-attribute stripping), embeds full Base64 data URIs, scopes CSS (`.daohe-article` / `.hx-article`), wraps tables for horizontal scroll, and enforces a 1.90 MB budget guard under Huaxia's 2 MiB hard limit.
6. **Objective Contract Verifier (`verify_html.py`)**: Validates H1, publish date `<time>`, Base64 WebP images with `alt`, resolved `#anchor` links, verified site link pools, zero `<script>`/`<iframe>`/`<svg>`/external fetches, and 2 MiB size caps offline.

## Quick Setup & Automatic Host Adaptation (WorkBuddy / Any Agent)

Because different users run **WorkBuddy**, Cursor, Claude Code, Codex, or Antigravity with different multi-model capabilities, paste the prompt below directly to your agent. It will read the **First-Time Installation & Host Adaptation** section inside [SKILL.md](skills/geo-article-factory/SKILL.md), install dependencies, probe available cross-vendor review options (Tier A `herdr-orch` → Tier B host multi-model subagents → Tier C local external CLI/API → Tier D human relay / explicit `single_vendor_fallback`), save `.geo-factory-local.json`, and run the test suite:

```text
Install and adapt this GEO article production skill for my workspace: https://github.com/yucben/geo-article-factory-skill
Also install the companion anti-defensive-copy CLI: https://github.com/yucben/anti-defensive-copy-skill

Follow the "First-Time Installation & Host Adaptation" section in skills/geo-article-factory/SKILL.md:
1. Clone the repo, run `npm install`, and register `skills/geo-article-factory` in this workspace's skills directory.
2. Probe which multi-vendor review path works in my current host (host multi-model subagents, local external model CLIs/APIs, or prompt-only human relay), save the chosen tier to `.geo-factory-local.json`, and never assume unavailable orchestrators.
3. Run `python3 -m unittest discover -s tests -v` and report the active review tier and article input format.
```

Manual setup (**Python 3.9+** and **Node.js 18+**):

```bash
git clone https://github.com/yucben/geo-article-factory-skill.git
cd geo-article-factory-skill
npm install
python3 -m unittest discover -s tests -v
```

Copy or symlink `skills/geo-article-factory` into your workspace's `.agents/skills/geo-article-factory` (or your WorkBuddy Skills directory).

## Companion Local Workbench UI

Launch the zero-extra-dependency local editorial workbench (Python 3 stdlib backend + build-free modern UI, strictly bound to `127.0.0.1` with Host/Origin/CSRF guards and SHA-256 optimistic locking):

```bash
python3 skills/geo-article-factory/scripts/workbench.py --workspace . --open
# or
npm run workbench
```

Includes `.xlsx`/`.csv` title-bank import, side-by-side `fact-sheet.md` editing, `check-defensive-copy` triggers, 4-dimension review progress bars + manual blind-review relay drawer, drag-and-drop asset slots (with non-destructive backups in `assets/raw/`), desktop & 375px mobile sandboxed `<iframe>` preview, and one-click HTML source copy / download.

## License

[MIT License](LICENSE)
