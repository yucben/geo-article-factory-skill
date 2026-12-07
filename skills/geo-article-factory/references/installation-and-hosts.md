# First-Time Installation, Host Adaptation & Local Hooks

Read this guide only when installing `geo-article-factory` on a fresh machine, adapting it to a new agent host (WorkBuddy, Cindy, Antigravity, Claude Code, Codex, Cursor), or configuring machine-local CMS validator hooks.

## Prerequisites

- **Python 3.9+** and **Node.js 18+ LTS** (if a fresh machine has neither, install Python from `python.org` and Node.js LTS from `nodejs.org`, then run `npm install` once inside `<SKILL_DIR>` — or click **"一键自动安装"** inside the local workbench's Environment Health modal).
- **Anti-defensive copy CLI** (`check-defensive-copy`, strongly recommended): install from `https://github.com/yucben/anti-defensive-copy-skill`. If unavailable, apply Pass 1 / Pass 2 anti-defensive rules manually.

## One-Time Host Adaptation Checklist

Execute once per host workspace and save the detected setup to `<workspace>/.geo-factory-local.json`:

1. **Install runtime dependencies**:
   - Check `python3 --version` (≥3.9) and `node --version` (≥18). If either is missing, give the user the exact OS install command (e.g., `winget install OpenJS.NodeJS.LTS` on Windows or `brew install node` on macOS).
   - Copy `skills/geo-article-factory` and `skills/geo-cms-publisher` into the workspace's skills directory (e.g., `.agents/skills/`).
   - Run `npm install` **inside the installed `geo-article-factory` skill folder** (`skills/geo-article-factory/` ships its own `package.json` for `sharp` and `markdown-it`) so the skill works standalone in any workspace without extra environment variables.
2. **Install or verify `check-defensive-copy`**:
   - Check `check-defensive-copy --help`. If missing, install `https://github.com/yucben/anti-defensive-copy-skill`.
3. **Probe multi-vendor review capability & pick the best adapter** (never assume `herdr-orch` exists):
   - **Tier A (`herdr-orch`)**: If `~/.agents/skills/herdr-orch/scripts/run_cross_vendor_review.py` exists, use `run_panel_review.py --mode herdr-orch` (`--fallback` is enabled by default).
   - **Tier B (`host_multi_model`)**: If the host can invoke subagents across ≥2 different model vendors, generate `blind-prompt.md` with `--mode prompt-only`, dispatch 2 cross-vendor read-only reviewers, save responses as `.txt`, and run `--mode ingest --report <f1> <f2>`.
   - **Tier C (`local_cli_or_api`)**: If local CLIs (`codex`, `claude`, `agy`, etc.) or external API keys exist, run `--mode prompt-only`, invoke the external model read-only, and run `--mode ingest`.
   - **Tier D (`human_relay` / explicit `single_vendor_fallback`)**: Run `--mode prompt-only` and ask the user to paste `blind-prompt.md` into another vendor's chat and return the reply for `--mode ingest`. Only use an isolated same-vendor blind judge with explicit user approval, passing `--review-mode single_vendor_fallback`.
4. **Onboard the user's first project immediately (Guided 4-Question Setup)**:
   - Ask the user for: (1) site name, URL, and languages; (2) knowledge base `.md` file path; (3) real photo/asset folder path (optional); (4) local CMS validator path (optional).
   - Run `init_profile.py` to copy the KB and real photos into the self-contained project folder `<workspace>/profiles/<site-id>/` (`knowledge-base/` and `assets/`, zero symlinks).
5. **Verify installation**: Run `python3 -m unittest discover -s tests -v`, then report the active review tier (`A/B/C/D`), `check-defensive-copy` status, installed companion `geo-cms-publisher` skill, and auto-launch the workbench (`workbench.py --workspace . --ensure-running --open`).

## Machine-Local Hooks (`<workspace>/.geo-factory-local.json`)

Keep private machine paths (local CMS validators and default HTML export directories) in `<workspace>/.geo-factory-local.json` instead of passing long CLI flags every time. Both `verify_html.py` and `workbench.py` auto-load this file (explicit CLI flags still override it):

```json
{
  "review_tier": "A",
  "export_dir": "/path/to/default/html-exports",
  "sites": {
    "acme-b2b": {
      "cms_python_dir": "/path/to/local-python-cms",
      "export_dir": "/path/to/acme-exports"
    },
    "brand-blog": {
      "cms_ts_sanitizer": "/path/to/local-site/src/lib/article-html.ts"
    }
  }
}
```

## Copy-Paste Installation Prompt (For Users on WorkBuddy / Cindy / Other Agents)

```text
请帮我安装并本地适配这个通用 GEO 文章生产 Skill：https://github.com/yucben/geo-article-factory-skill
并一并安装配套的防 AI 防御性检查命令：https://github.com/yucben/anti-defensive-copy-skill

请按仓库内 skills/geo-article-factory/references/installation-and-hosts.md 自动完成：
1. 克隆仓库、安装 Python/Node 依赖（npm install）并以软链接（或复制）配置到当前工作区 Skills 目录；
2. 探测你当前环境（如 WorkBuddy / Cindy）实际可用的多厂商模型调用能力，选择最适合的方案写入本地 .geo-factory-local.json，不要假设不存在的第三方编排工具；
3. 跑通仓库自带测试（python3 -m unittest discover -s tests -v）后，告诉我已启用的盲评适配模式、如何为新项目建档（init_profile.py）以及如何启动本地小工作台。
```
