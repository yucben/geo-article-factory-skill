# GEO Article Factory Skill

**A generic, plug-and-play two-phase Agent Skill that turns any knowledge-base Markdown file into a self-contained Base64 WebP static GEO HTML article—driven by reusable Site Profiles with zero hardcoded business logic.**

[中文说明](README.md) · [SKILL.md](skills/geo-article-factory/SKILL.md) · [Site Profiles Guide](skills/geo-article-factory/references/site-profiles.md) · [GEO Rubric](skills/geo-article-factory/references/geo-rubric.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## Plug-and-Play Site Profile Architecture

Zero company-specific or industry-specific code lives in this repository. Onboard any website, SaaS product, manufacturer, or consumer brand in 3 minutes by adding `profiles/<site-id>/profile.json` (+ optional `editorial-guide.md`) inside your workspace:

- **Clean Open-Source / Private Separation**: The public repo ships two generic starter profiles (`example-b2b-bilingual` and `example-brand-cn`). Your real business profiles live in `<workspace>/profiles/<site-id>/` and automatically override or extend built-in profiles at runtime.
- **3-Minute Onboarding (`init_profile.py` or Workbench `+ Site`)**: Point to a domain and a `.md` knowledge base; the generator automatically extracts primary-domain verified URLs into the link allowlist and writes a ready-to-run profile with your chosen theme preset (`warm-editorial`, `olive-gold`, `modern-slate`).
- **Single-File Base64 WebP Static HTML**: Every build compiles into a self-contained `.html` file with WebP-compressed photography, 192-DPI rasterized SVG diagrams, scoped `--gf-*` CSS custom properties, and automatic size-budget protection—ready to paste or import into any CMS.

---

## What It Automates

![GEO Article Factory Two-Phase Human-in-the-Loop Workflow](docs/assets/workflow-architecture-en.svg)

### Phase 1: Fact Lock → Anti-Defensive Gate → Multi-Vendor Blind Scoring → Preview & Visual Brief
1. **Locked Fact Sheet (`fact-sheet.md`)**: Extracts only verified figures, certifications, specs, timelines, and allowlisted site URLs before drafting.
2. **Two-Pass Drafting + Anti-Defensive Check**: Writes Answer-First practitioner copy isolated from negative prohibition lists, then runs `check-defensive-copy` (paired with [anti-defensive-copy-skill](https://github.com/yucben/anti-defensive-copy-skill)) to `0 ERROR`.
3. **Multi-Vendor Blind Review Loop**:
   - Injects the active profile's compliance redlines and terminology locks into a neutral `blind-prompt.md` (author model and prior scores stripped) for independent scoring by ≥2 different vendor models (`factual_fidelity` 25 / `geo_extractability` 30 / `conversion_clarity` 25 / `operator_clarity` 20).
   - Iterates up to 3 rounds targeting **≥85.0** (falls back to **≥80.0** after round 3, always requiring `factual_fidelity >= 22/25` and zero `p0_blockers`), followed by a second anti-defensive check.
   - For bilingual profiles (`languages: ["zh", "en"]`), localizes `draft.en.md` from the finalized Chinese draft + shared `fact-sheet.md` and verifies it independently.
4. **Human Asset Breakpoint**: Outputs `assets/image-brief.md`, editable static `.svg` flowcharts, and a local `preview/index.html` with explicit placeholders for human-supplied photography.

### Phase 2: Deterministic WebP/SVG Compilation → Contract Verification
5. **Deterministic HTML Builder (`build_html.mjs`)**: Compresses photos (longest edge ≤1800px, never upscaling) to WebP, rasterizes `.svg` flowcharts at 192 DPI to WebP (preventing CMS `<svg>` rejections and silent SVG attribute stripping), embeds full Base64 data URIs, scopes CSS under the profile's `container_class`, wraps tables for horizontal scroll, and enforces configurable size budgets (default 1.90 MB safe / 2 MiB hard cap).
6. **Objective Contract Verifier (`verify_html.py`)**: Validates H1, publish date `<time>`, Base64 WebP images with `alt`, resolved `#anchor` links, profile allowlisted URLs, zero `<script>`/`<iframe>`/`<svg>`/external fetches, and size caps offline—with optional hooks (`--cms-python-dir` / `--cms-ts-sanitizer`) for local CMS sanitizers.

---

## Quick Setup & Automatic Host Adaptation (WorkBuddy / Any Agent)

Paste the prompt below directly to your agent (WorkBuddy, Cursor, Claude Code, Codex, or Antigravity). It will read **First-Time Installation & Host Adaptation** inside [SKILL.md](skills/geo-article-factory/SKILL.md), install dependencies, probe available cross-vendor review paths (Tier A `herdr-orch` → Tier B host multi-model subagents → Tier C local external CLI/API → Tier D human relay / explicit `single_vendor_fallback`), save `.geo-factory-local.json`, and run the test suite:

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

Onboard a new site in one command:

```bash
python3 skills/geo-article-factory/scripts/init_profile.py \
  --workspace . \
  --id my-brand \
  --name "My Brand" \
  --site-url https://example.com \
  --languages zh,en \
  --theme-preset modern-slate \
  --kb path/to/my-brand-kb.md
```

## Companion Local Workbench UI

Launch the zero-extra-dependency local editorial workbench (Python 3 stdlib backend + build-free modern UI, strictly bound to `127.0.0.1` with Host/Origin/CSRF guards and SHA-256 optimistic locking):

```bash
python3 skills/geo-article-factory/scripts/workbench.py --workspace . --open
# or
npm run workbench
```

Includes dynamic Site Profile creation (`+ Site`), native `.md` knowledge base file picker (uploads into `<workspace>/knowledge-bases/` and auto-selects), `.xlsx`/`.csv` title-bank import, side-by-side `fact-sheet.md` editing, `check-defensive-copy` triggers, 4-dimension review progress bars + manual blind-review relay drawer, drag-and-drop asset slots (with backups in `assets/raw/`), desktop & 375px mobile sandboxed `<iframe>` preview, and one-click HTML copy/download.

## License

[MIT License](LICENSE)
