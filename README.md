# GEO Article Factory · 通用多站点 GEO 文章自动生产 Skill

**从任意项目知识库 Markdown（或已有成品 `.md` + 本地配图）到单文件 Base64 自包含静态 HTML —— 跨 Windows / macOS / Linux，适配 Claude Code / Codex / Cursor / Antigravity / WorkBuddy / OpenClaw 的即插即用 Agent Skill**

[English README](README_EN.md) · [上游选题 Skill](skills/geo-topic-planner/SKILL.md) · [生产主规范](skills/geo-article-factory/SKILL.md) · [CMS 发稿 Skill](skills/geo-cms-publisher/SKILL.md) · [安装与多宿主适配](skills/geo-article-factory/references/installation-and-hosts.md) · [站点配置规范](skills/geo-article-factory/references/site-profiles.md) · [中文安装提示词](prompts/install-and-adapt-prompt-zh.txt) · [中文写作提示词](prompts/quick-prompt-zh.txt) · [评分量表](skills/geo-article-factory/references/geo-rubric.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## 第一次用，从这里开始

安装后，向 Agent 发送下面这句话。第一次安装也可以直接复制[中文安装提示词](prompts/install-and-adapt-prompt-zh.txt)。

> 请用 `$setup-geo-factory-skill` 带我一步步开始使用 GEO 文章工厂。

[新手引导](skills/setup-geo-factory-skill/SKILL.md)会检查环境。还没准备资料时，先打开一篇带目录和表格的本地样稿。已有官网、产品手册或文稿时，直接告诉 Agent。下次在同一个项目中说“继续上次的设置”，就能从已保存的资料接着做。

## 核心特性

新手引导衔接选题、写作和发稿三个生产技能。需要浏览器预览和配图管理时，可加装 [geo-workbench](skills/geo-workbench/SKILL.md)。

1. **`skills/geo-topic-planner`**（上游 GEO 选题规划、核心词库与市场路由评审团）：
   - **多源种子归集（`collect_seeds.py`）**：合并站点 `knowledge-base/`、业务询盘原话、GSC/5118/Ahrefs CSV 与免费百度/Google 下拉联想，自动前置双通道中英文防撞题检测与知识库证据核验。
   - **四步漏斗 + 三角色对抗否决（`score_candidates.py`）**：对 ~100 个自然语言 GEO 短问和 ~100 个候选标题执行分批锚点 100 分评审 + 三角色一票否决（买单决策者 / AI 搜索架构师 / 合规证据官）+ MMR 语义去重；按市场路由目标引擎主裁判（国内主评豆包、海外主评 GPT），原生支持本地 OpenAI 兼容反代网关（同时兼容 `/chat/completions` 与 `/responses`）与零 API `prompt-only`/`ingest` 兜底。
   - **长期资产沉淀 + 一键进产线（`manage_topic_bank.py` / `export_batch_plan.py`）**：沉淀 `core-questions.{json,md,csv}` 与带 `T0 / T+30d` 引用率复测位的 `monthly-samples/YYYY-MM.{json,md,csv}`，并一键导出锁 slug、零撞题的 `batch-plan.json` 直接喂给 `init_batch.py`。
2. **`skills/geo-article-factory`**（核心生产 + 独立转换）：
   - **独立项目文件夹架构（零软链）**：每个网站在 `<workspace>/profiles/<site-id>/` 下自成一体，包含 `profile.json`、`editorial-guide.md`、`publish-guide.md`、`sitemap-links.json`、`knowledge-base/`、`assets/asset-library.json` 与 `batches/`；机器私有的 CMS 校验路径放在 `<workspace>/.geo-factory-local.json`。
   - **Fast-Path 直转模式（零初始化）**：已有写好的 `.md` + 本地图片，直接运行 `convert_md_to_html.py` 一键生成 Base64 WebP 静态 HTML 并过契约验收，无需建 `state.json` 或站点配置。
   - **两阶段 GEO 生产 + 零 404 批量互链**：支持 `sync_sitemap.py` 自动同步线上内链、`init_batch.py` 自动区分同日互链（`same_day_mesh`）与错日防 404（`staggered_dag`）、`pre_review_lint.py` 盲评前确定性预检、跨厂商盲评 + SHA-256 防改稿过时门禁，以及 `asset_tool.mjs` 统一图片与 SVG 处理。
   - **跨平台单命令自检（`doctor.py`）**：自动识别 Windows / macOS / Linux / WSL、Python / Node 版本、`sharp` / `markdown-it` 安装状态、可用盲评层级与浏览器驱动，并实测必装的文案检查器。需要时用 `--install-deps` 补齐 Node 依赖。
3. **`skills/geo-cms-publisher`**（宿主无关的伴生 CMS 发稿 Skill）：
   - 读取 `export_publish_bundle.py` 或工作台导出的 `publish-manifest.json` + `.html`，按 `slug`/`publish_date`/`title`/`lang` 原样锁定防漂移；
   - 自动适配当前宿主可用的任意浏览器驱动（Playwright MCP / Chrome DevTools MCP / 宿主内置浏览器 / `ego-browser` / 人工粘贴引导），不绑定特定私有浏览器工具，且不强制上线后立即轮询。

---

## 核心工作流（两阶段可暂停续跑）

![GEO 文章两阶段人机协同生产全流程](docs/assets/workflow-architecture-zh.svg)

### Fast-Path：已有 Markdown + 本地图片 → 直接产出 Base64 HTML（跳过 Phase 1）

```bash
# 通用主题（emerald-clean / warm-editorial / olive-gold / modern-slate / daohefashion / huaxia-cosmetic）
python3 skills/geo-article-factory/scripts/convert_md_to_html.py \
  --md path/to/article.md \
  --images-dir path/to/images \
  --theme daohefashion \
  --out dist/article.html

# 或直接套用内置站点 Profile（含配色、容器类与白名单内链核验：daohe / huaxia）
python3 skills/geo-article-factory/scripts/convert_md_to_html.py \
  --md path/to/article.md \
  --site huaxia \
  --out dist/article.html
```

*(Windows 若无 `python3`，将命令中的 `python3` 替换为 `python` 或 `py -3`。)*

### Phase 1：Sitemap 同步 → 事实锁定 → 起草与配图规划 → 确定性预检 → 跨厂商盲评 → 预览断点

1. **同步线上内链**。先用 `sync_sitemap.py` 将线上有效 URL 独立写入 `profiles/<site-id>/sitemap-links.json`（运行时自动与 `profile.json` 合并）。
2. **单篇或批量初始化 (`init_article.py` / `init_batch.py`) + 原文引用事实表 (`fact-sheet.md`)**：多篇批次自动按日期选择 `same_day_mesh`（同日全互链）或 `staggered_dag`（严禁链向未来未上线文章）。
3. **起草、配图规划与预检**。先把配图位置写进正文，在 `assets/manifest.json` 填好各语言的 Alt 和图注，完成 SVG。新稿的 `pre_review_lint.py` 会在盲评前检查配图计划、术语、链接和文案。照片可后补，旧稿保留原评审记录。
4. **多厂商盲评循环（≥85 分 / 第 3 轮 ≥80 分兜底）**：`run_panel_review.py` 自动注入站点红线、术语锁、已核验内链、图注与 SVG 文字，并锁定 `draft_sha256` 与 `svg_hashes`，杜绝评审通过后暗改草稿。
5. **看预览与补图**。有草稿就能生成本地预览。按原图位补照片，工作台和 `asset_tool.mjs ingest` 会沿用预留路径。用 `verify_html.py --article-dir articles/<slug> --review-status` 分语言核对盲评。补图后重新编译验收。正文、有效图注、Alt、图位路径或 SVG 改动时，重评受影响的语言。

### Phase 2：Base64 WebP 编译 → 强门禁契约验收 → 打包导出发稿

6. **确定性编译 (`build_html.mjs`)**：实拍图等比压至 WebP（长边 ≤1800px，不放大小图）、`.svg` 以 192 DPI 栅格化为 WebP、Base64 全量内嵌、作用域 CSS 变量（`--gf-*`）+ 体积预算自动守卫。
7. **客观契约验收 (`verify_html.py --require-review-gate`)**：离线核验盲评通过记录与 SHA-256 防过时锁、H1、`<time>`、首图与 `alt`、锚点、白名单内链、禁用标签与体积上限，自动加载 `.geo-factory-local.json` 中的本地 CMS 校验钩子，验收通过后自动推进 `state.json` 至 `completed`。
8. **打包导出 & 按需验活 (`export_publish_bundle.py` / `audit_site_links.py`)**：导出纯净 `.html` + `publish-manifest.json` 交给 `geo-cms-publisher` 发稿；上线部署生效后可按需运行 `audit_site_links.py` 巡检全站 404。

---

## 快速安装（3 种官方入口 · 全主流 Agent 适配）

前置依赖：**Python 3.9+** 与 **Node.js 18+ LTS**（若启用可选 `--cms-ts-sanitizer` TypeScript 校验钩子需 Node.js 22.6+）。

### 方式一：通用 CLI（推荐 · 支持 Claude Code / Cursor / Codex / Antigravity / OpenCode 等）

```bash
npx skills add yucben/geo-article-factory-skill
npx skills add yucben/anti-defensive-copy-skill
```

### 方式二：Claude Code 原生插件市场

```text
/plugin marketplace add yucben/geo-article-factory-skill
/plugin install geo-article-factory@geo-article-factory-marketplace
```

完整安装需要主仓库的四个必装技能和独立的 [anti-defensive-copy](https://github.com/yucben/anti-defensive-copy-skill)。使用插件市场时请另装这个文案检查技能。让 Agent 启动[新手引导](skills/setup-geo-factory-skill/SKILL.md)，检查五个技能并实测检查器。工作台 `geo-workbench` 按需安装。

### 方式三：复制安装提示词发给任意 Agent（适合 WorkBuddy / Cindy / 非命令行用户）

完整版见 [prompts/install-and-adapt-prompt-zh.txt](prompts/install-and-adapt-prompt-zh.txt)（英文版见 [prompts/install-and-adapt-prompt-en.txt](prompts/install-and-adapt-prompt-en.txt)）：

```text
请帮我安装 GEO 文章工厂，带我一步步开始。仓库在 https://github.com/yucben/geo-article-factory-skill

按 skills/geo-article-factory/references/installation-and-hosts.md 操作。
1. 确认当前 Agent 实际使用的技能目录，先核对本地改动，保留项目资料和私人配置。安装全部五个必装技能。主仓库提供 skills/setup-geo-factory-skill、skills/geo-topic-planner、skills/geo-article-factory 和 skills/geo-cms-publisher。另从 https://github.com/yucben/anti-defensive-copy-skill 安装 skills/anti-defensive-copy，包含文案检查脚本。没有 Git 可下载两个仓库的 ZIP，手动安装时将五个完整目录作为实文件放在同一级。
2. 进入 setup-geo-factory-skill。检查并补齐依赖，在主技能目录运行 python3 scripts/doctor.py --workspace . --offline。缺 sharp 或 markdown-it 时加 --install-deps，修复后重新检查。仅当 installation_complete=true 时告诉我安装完成。仍有缺项时，告诉我缺什么、能先做什么。
3. 直接使用我提供过的资料。还没有项目时，先让我看一篇本地示例。每个阶段把仍缺的信息一次列全，等我回答后再继续。
```

### 多厂商盲评的 4 级自适应策略（`doctor.py` 自动探测）

| 适配级别 | 适用环境 | 运行方式 |
| :--- | :--- | :--- |
| **Tier A** | 本机已装 `herdr-orch` 跨厂商编排 | `run_panel_review.py --mode herdr-orch`（默认 `--fallback`） |
| **Tier B** | 宿主支持原生多厂商子代理或切模型 | `--mode prompt-only` → 派发 2 个异厂商只读子代理 → `--mode ingest` |
| **Tier C** | 宿主单模型，但本机装有 `codex`/`claude`/`agy`/`gemini` 等 CLI 或外部 API | `--mode prompt-only` → 调用外部模型 CLI/API → `--mode ingest` |
| **Tier D** | 纯单模型环境 | 生成 `blind-prompt.md` 交由人工转发其他模型贴回 `--mode ingest`（或用户明确批准后标记 `single_vendor_fallback`） |

### 安全升级与版本更新提示

- **自动静默检测（24 小时缓存）**：`doctor.py` 与本地工作台 `/api/health` 每 24 小时向 GitHub 静默比对 `skills/geo-article-factory/version.json`（2 秒超时、离线零报错、工作台后台异步刷新不阻塞加载）。发现新版本时，工作台顶栏会显示克制的 `↑ vX.Y.Z` 徽章，点击即可查看更新要点并一键复制安全升级命令或 Agent 升级指令；如需关闭自动检测，可设置环境变量 `GEO_FACTORY_NO_UPDATE_CHECK=1`（或在 `doctor.py` 传入 `--offline`）。
- **CLI 用户升级**：在同一安装范围依次运行上面的两条 CLI 命令，再用 `python3 <SKILL_DIR>/scripts/doctor.py --workspace . --offline` 复查。
- **独立目录 / WorkBuddy 用户安全升级**：先核对本地改动，更新或补齐两个仓库的五个技能目录，按[安装说明](skills/geo-article-factory/references/installation-and-hosts.md)复查。保留本地定制和工作区里的 `profiles/`、`articles/`、`knowledge-bases/` 与 `.geo-factory-local.json`。

---

## 3 分钟接入新项目 & 开始写作

### 第一步：初始化独立项目文件夹

```bash
python3 skills/geo-article-factory/scripts/init_profile.py \
  --workspace . \
  --id my-brand \
  --name "My Brand" \
  --site-url https://example.com \
  --languages zh,en \
  --geo-audience b \
  --theme-preset modern-slate \
  --kb path/to/my-brand-kb.md
```

会在 `<workspace>/profiles/my-brand/` 下生成自包含项目文件夹（含 `profile.json`、`editorial-guide.md`、`publish-guide.md`、`knowledge-base/`、`assets/asset-library.json`、`batches/`，零软链接）。

### 第二步：用标准提示词开工写文章

复制 [prompts/quick-prompt-zh.txt](prompts/quick-prompt-zh.txt) 发给 Agent，提供站点 ID、标题、发布日期与核心 GEO 目的即可。

---

## 可选本地工作台 geo-workbench

[geo-workbench](skills/geo-workbench/SKILL.md) 提供双语预览、补图换图、验收结果和导出。每个照片图位在 `assets/manifest.json` 的 `shooting_brief` 中用 15–30 个汉字写清主体、景别和场景。上传和换图时，卡片都显示这段说明及清单中的位置。

工作台仅监听 `127.0.0.1`。默认与 `geo-article-factory` 同级安装。分开安装时，在宿主中将 `GEO_FACTORY_SKILL_DIR` 设为核心技能目录的绝对路径。

```bash
# 幂等启动并打开浏览器（支持 Linux / macOS / WSL / Windows）
python3 skills/geo-workbench/scripts/workbench.py --workspace . --ensure-running --open
# 或在克隆仓库根目录：
npm run workbench
```

- 支持三段闭环视图切换（**1 选题规划**：七大维度 D1–D7 核心词库、词库导入、市场路由评审团探活与非阻塞后台打分、一键转排期建篇；**2 文章生产**：站点筛选、知识库管理、Markdown 编辑与文案检查、拖拽配图、桌面/375px 手机预览；**3 发布复测**：锁定 slug 上线链接登记、导出含 `publish-manifest.json` 的纯净发布包与月度 `T0 / T+30d` AI 引用复测回填）。

**打开后直接查看。** Agent 负责改稿、配图、编译和验收。选择站点和文章后，优先展示已有的成品或预览。还没生成页面时，可以先读正文。切到「选题规划」看选题，切到「发布复测」看待发布数量和引用复测结果。Agent 更新了文件时，点「同步最新状态」载入新稿。

双语稿优先使用指定的英文标题。若未填写，请让 Agent 在 `draft.en.md` 首行写 `# English title`。改标题时重评对应语言，改共享事实表时重评所有语言。仅调整日期时重新编译验收。旧评审缺少核对标题和事实表的依据时，保留记录，重新评审后再交付。导出篇目变化时请使用新目录。

**需要手动操作时点「切换编辑」。** 点「返回查看」恢复查看模式。模式切换只影响当前页面，本地接口权限保持不变。

---

## 目录结构

```text
geo-article-factory-skill/
├── .claude-plugin/
│   ├── plugin.json                         # Claude Code 插件清单
│   └── marketplace.json                    # Claude Code 市场索引
├── skills/
│   ├── setup-geo-factory-skill/             # 新手引导、离线检查和中英文示例
│   ├── geo-topic-planner/                  # 选题规划与排期
│   ├── geo-article-factory/
│   │   ├── SKILL.md                        # 主工作流与 Fast-Path 规范
│   │   ├── package.json                    # 独立运行时 Node 依赖（sharp + markdown-it）
│   │   ├── profiles/                       # JSON Schema + 4 套内置 Profile（2 套通用示例 + daohe / huaxia 参考预设）
│   │   ├── references/                     # installation-and-hosts / site-profiles / geo-rubric / visuals-and-svg
│   │   └── scripts/
│   │       ├── doctor.py                   # 跨宿主环境自检与一键装依赖
│   │       ├── runtime_env.py              # 跨 Windows/Unix UTF-8 与后台进程辅助模块
│   │       ├── convert_md_to_html.py       # 零初始化 MD + 图片直转 Base64 HTML
│   │       ├── profile_loader.py / .mjs    # 站点 Profile + sitemap-links + local hooks 加载器
│   │       ├── init_profile.py             # 独立项目文件夹建档（零软链）
│   │       ├── sync_sitemap.py             # Sitemap 抓取同步（含 SSRF 校验）
│   │       ├── init_article.py / init_batch.py  # 单篇与零 404 批量互链初始化
│   │       ├── pre_review_lint.py          # 盲评前确定性预检门禁
│   │       ├── run_panel_review.py         # 多厂商盲评 + SHA-256 防过时锁
│   │       ├── asset_tool.mjs              # 图片 WebP 入库 / 黑名单 / SVG 192 DPI 栅格化
│   │       ├── build_html.mjs              # Token 化主题 + Base64 WebP 静态 HTML 编译
│   │       ├── verify_html.py              # 离线契约验收 + 本地 CMS 校验钩子
│   │       ├── export_publish_bundle.py    # 导出纯净 HTML + publish-manifest.json
│   │       ├── audit_site_links.py         # 上线后按需全站/单批验活
│   │       ├── publish_state.py / sync_publish.py  # 本地发布状态与回执同步
│   │       └── audit_helpers.py / net_safety.py
│   ├── geo-workbench/                      # 可选本地工作台
│   │   ├── SKILL.md
│   │   └── scripts/                        # workbench.py、workbench_planner.py、workbench_ui/
│   └── geo-cms-publisher/
│       └── SKILL.md                        # 宿主无关的伴生浏览器 CMS 发稿 Skill
├── scripts/run_py.mjs                      # 跨 Windows/macOS/Linux 的 npm Python 启动器
├── prompts/                                # 中英文安装适配与写作提示词
├── tests/                                  # 流水线、工作台与跨宿主/文档卫生测试
└── .github/workflows/ci.yml                # Ubuntu + macOS + Windows 三端 CI 矩阵
```

## 运行本地测试

先在主技能目录运行 `npm install`。完整测试会调用真实的文案检查器。开发时可将环境变量 `GEO_FACTORY_COPY_SKILL_DIR` 指向配套仓库中 `skills/anti-defensive-copy` 的绝对路径。

```bash
npm run doctor -- --offline
npm test
# 或直接运行 Python 单测：
python3 -m unittest discover -s tests -v
```

## 开源协议

[MIT License](LICENSE)
