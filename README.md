# GEO Article Factory · 通用多站点 GEO 文章自动生产 Skill

**从任意项目知识库 Markdown 到单文件 Base64 自包含静态 HTML —— 面向 WorkBuddy / Antigravity / Claude Code / Codex / Cursor 的即插即用两阶段 Agent Skill**

[English README](README_EN.md) · [Skill 主规范](skills/geo-article-factory/SKILL.md) · [站点配置规范](skills/geo-article-factory/references/site-profiles.md) · [一键安装与适配提示词](prompts/install-and-adapt-prompt-zh.txt) · [中文写作提示词](prompts/quick-prompt-zh.txt) · [评分量表](skills/geo-article-factory/references/geo-rubric.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## 核心特性：即插即用的 Site Profile 架构

本仓库不含任何绑定特定公司或行业的写死逻辑。你可以用 **3 分钟**为任意网站、SaaS、制造业工厂或消费品牌接入独立站点配置 `profiles/<site-id>/`（仅需一份 `profile.json` + 一份可选 `editorial-guide.md`），无需改动任何脚本代码即可复用全套生产与验收流水线：

- **业务私有数据完全隔离**：公开仓库只内置两份通用行业示例（`example-b2b-bilingual` 工业制造双语模板、`example-brand-cn` 中文品牌指南模板）；你的真实站点配置保存在本地工作区 `<workspace>/profiles/<site-id>/`，运行时自动覆盖或扩展内置配置。
- **3 分钟自动建站 (`init_profile.py` 或工作台「+ 站点」)**：指定站点名称、域名、语言（`zh` / `en` / `zh,en`）、视觉预设（`warm-editorial` / `olive-gold` / `modern-slate`）以及知识库 `.md` 文件，即可自动抽取同域名白名单内链池并生成可直接开工的站点配置。
- **单文件 Base64 WebP 静态 HTML**：编译产物彻底自包含，图片等比压缩为 WebP、静态 SVG 流程图自动以 192 DPI 栅格化为高清 WebP 后内嵌为 Base64 Data URI，直接粘贴或导入任意 CMS 后台即可发布，不依赖外链图床或第三方脚本。

---

## 核心工作流（两阶段可暂停续跑）

![GEO 文章两阶段人机协同生产全流程](docs/assets/workflow-architecture-zh.svg)

### Phase 1：事实锁定 → 防防御门禁 → 跨厂商盲评收敛 → 本地预览 & 配图准备

1. **事实锁定 (`fact-sheet.md`)**：初始化单篇文章工作目录 `articles/<slug>/`，从所选知识库正向事实区抽取数字、资质、参数、周期与已核验内链，缺关键事实时先停下确认，杜绝编造。
2. **两段式起草 + 防 AI 防御性门禁**：隔离负面违禁词表撰写 Answer-First 正文，随后对照站点红线修剪并运行 `check-defensive-copy`（搭配 [anti-defensive-copy-skill](https://github.com/yucben/anti-defensive-copy-skill)），达到 `0 ERROR`。
3. **多厂商盲评循环（≥85 分 / 超 3 轮按 ≥80 分降级）**：
   - 自动注入当前站点的合规红线与术语锁，生成隔离作者模型与历史分数的 `blind-prompt.md`，交由至少 2 个异厂商模型独立打分（事实忠实 25 / AI 可引用密度 30 / 买方转化清晰度 25 / 操作清晰度 20）；
   - 过滤评审保守偏见，最多迭代 3 轮冲刺 **≥85 分**（第 3 轮未达 85 则改以 **≥80 分**且事实忠实度 ≥22/25 为达标标准）；
   - 达标后再跑二次 `check-defensive-copy` 复检；双语站点自动基于同一份 `fact-sheet.md` 完成英文 GEO 本土化改写与独立校验。
4. **人机接力断点（本地预览 + AI 静态 SVG 流程图）**：
   - 输出 `assets/image-brief.md` 配图清单与可编辑 `.svg` 流程图源码；
   - 生成本地 `preview/index.html`（显示渲染后的流程图 + 待补实拍图占位卡），暂停等待人工补充实拍/精修图。

### Phase 2：WebP/SVG 确定性编译 → 站点契约验收

5. **一键确定性打包 (`build_html.mjs`)**：
   - 自动等比压缩实拍图（长边 ≤1800px，绝不放大小图）为清晰 WebP；
   - 自动将 `.svg` 流程图以 192 DPI 栅格化为高清 WebP，避免 CMS 清洗器拒收 `<svg>` / `data:image/svg+xml` 或静默剥离 SVG 文字属性；
   - 完整 Base64 内嵌、零脚本/零 iframe/零外链资源、按站点 Profile 注入 CSS Custom Properties（`--gf-*`）与作用域外容器、宽表格容器横滚，并内置自动降档的体积预算守卫（默认 1.90 MB 安全线 / 2 MiB 硬上限，均可在 Profile 自定义）。
6. **客观契约验收 (`verify_html.py`)**：
   - 零外部依赖离线校验 H1、发布日期 `<time>`、首图与非空 `alt`、目录锚点、站点白名单内链池、禁用标签/CSS 与体积上限；
   - 支持可选直连本地自有 CMS 校验器钩子（`--cms-python-dir` / `--cms-ts-sanitizer`）。

---

## 快速安装（WorkBuddy / 任意 Agent 自动适配）

### 方式一：直接复制安装提示词发给 WorkBuddy / 你的 Agent（推荐）

不同用户的 **WorkBuddy**、Cursor、Claude Code、Codex 或 Antigravity 环境具备不同的多模型调用能力。直接复制下面这段安装提示词（完整版见 [prompts/install-and-adapt-prompt-zh.txt](prompts/install-and-adapt-prompt-zh.txt)），让 Agent 自动完成安装、多模型盲评适配与测试验证：

```text
请帮我安装并本地适配这个 GEO 文章生产 Skill：https://github.com/yucben/geo-article-factory-skill
并一并安装配套的防 AI 防御性检查命令：https://github.com/yucben/anti-defensive-copy-skill

请按仓库内 skills/geo-article-factory/SKILL.md 的「First-Time Installation & Host Adaptation」章节自动完成：
1. 克隆仓库、安装 Python/Node 依赖（npm install）并配置到当前工作区 Skills 目录；
2. 探测你当前环境（如 WorkBuddy）实际可用的多厂商模型调用能力（原生多模型子代理 / 本机其他模型 CLI 或 API / 或生成盲评 Prompt 由我转发其他模型），选择最适合的方案写入本地 .geo-factory-local.json，不要假设不存在的第三方编排工具；
3. 跑通仓库自带测试（python3 -m unittest discover -s tests -v）后，告诉我已启用的盲评适配模式和开始写第一篇文章的输入格式。
```

### 多厂商盲评的 4 级自适应策略（Agent 安装时自动选择）

| 适配级别 | 适用环境 | 运行方式 |
| :--- | :--- | :--- |
| **Tier A** | 本机已装 `herdr-orch` 跨厂商编排 | 自动运行 `run_panel_review.py --mode herdr-orch` 并行调度异厂商模型 |
| **Tier B** | WorkBuddy / IDE Agent 支持调用多厂商子代理或切换模型 | 生成 `blind-prompt.md` → 派发 2 个异厂商只读子代理盲评 → `--mode ingest` 自动算分裁决 |
| **Tier C** | 宿主单模型，但本机装有 `codex`/`claude` 等 CLI 或其他厂商 API | 生成 `blind-prompt.md` → 调用外部模型 CLI/API 盲评 → `--mode ingest` 汇总 |
| **Tier D** | 纯单模型环境（无任何自动异厂商调用能力） | 生成 `blind-prompt.md` 交由用户复制到其他模型盲评后贴回 `--mode ingest`（或经用户明确同意后显式标记 `single_vendor_fallback`） |

### 方式二：全新电脑 / 手动安装

本工具只需要 **Python 3.9+** 和 **Node.js 18+ LTS**（如果全新电脑都没装，先分别从 [python.org](https://www.python.org/downloads/) 和 [nodejs.org](https://nodejs.org/) 下载默认安装包，Windows 也可直接运行 `winget install Python.Python.3.12 OpenJS.NodeJS.LTS`）：

```bash
git clone https://github.com/yucben/geo-article-factory-skill.git
cd geo-article-factory-skill
# 在 skill 目录内安装 sharp 与 markdown-it（独立自带 package.json，复制到任意工作区都能直接运行）
cd skills/geo-article-factory && npm install && cd ../..
python3 -m unittest discover -s tests -v
```

> 启动本地工作台后，如果忘记跑 `npm install`，点击左上角 **「部分依赖未装 · 点此查看」→「一键自动安装」** 即可在浏览器里自动装好 `sharp` 和 `markdown-it`，无需手动敲命令。

将 `skills/geo-article-factory` 复制或软链接到你的工作区 `.agents/skills/geo-article-factory`（或 WorkBuddy 指定的 Skills 目录）。

---

## 3 分钟接入新项目 & 开始写作

### 第一步：初始化你的站点 Profile

在你的工作区运行 CLI（或在本地工作台点击顶部 **`+ 站点`** 直接选取 `.md` 知识库文件创建）：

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

脚本会自动从知识库 Markdown 中提取同域名页面链接作为白名单内链池，并生成 `profiles/my-brand/profile.json` 与 `profiles/my-brand/editorial-guide.md`。

### 第二步：用标准提示词开工写文章

复制 [prompts/quick-prompt-zh.txt](prompts/quick-prompt-zh.txt) 发给 Agent：

```text
请使用 geo-article-factory Skill 为我制作 GEO 文章：

目标站点（Profile ID）：my-brand（或内置示例 example-b2b-bilingual / example-brand-cn）
知识库文件：path/to/my-brand-kb.md（留空则使用该站点默认知识库）
文章的标题：《填入中文标题》
英文标题（双语站点选填）：<填入英文标题>
发布日期：今天（或 YYYY-MM-DD）
文章的核心目的（AI 引用定位 + 转化意图）：拆解关键交付节点与决策标准，凸显产品/服务可验证优势并引导高意向询盘。
```

Phase 1 完成后，将实拍图放入 `articles/<slug>/assets/`，回复“**配图已放好，生成最终 HTML**”即可自动产出单文件 Base64 WebP 静态 HTML。

---

## 本地伴生小工作台（零额外依赖 · 1 秒启动）

除了对话式 Agent 驱动，本 Skill 内置一套**暖象牙杂志编辑台风格的本地 Web 工作台**（纯 Python 3 标准库后端 + 零构建原生前端，无需 Next.js 或额外 pip 包）：

```bash
# 在你的文章工作区根目录运行（自动打开浏览器）
python3 skills/geo-article-factory/scripts/workbench.py --workspace . --open
# 或在仓库根目录直接：
npm run workbench
```

- **即插即用站点管理（`+ 站点`）**：顶部动态筛选已配置的任意站点 Profile；点击 `+ 站点` 即可在浏览器里新建项目配置，支持选择配色预设并自动从所选 `.md` 知识库抽取白名单链接；
- **原生 `.md` 知识库选择器**：在「新建文章」与「新建站点」弹窗中，直接点击 **`选择 .md 文件`** 即可从电脑选中任意 Markdown 知识库（自动上传保存至 `<workspace>/knowledge-bases/` 并立即填入），也支持从工作区已有知识库下拉复用；
- **选题导入与新建**：支持手动建任务，或直接拖拽导入 `.xlsx` / `.csv` 标题规划表一键挑选未写篇目，并复制带完整参数的 Agent 开工指令；
- **正文微调与防冲突**：支持中英文 Markdown 轻量编辑（`⌘/Ctrl+S` 保存）、右侧展开 `fact-sheet.md` 对照与一键 `check-defensive-copy` 检测；内置 `SHA-256` 乐观锁（`409 Conflict` 防覆盖 Agent 后台改稿）与原子写入；
- **评分轨迹与兜底盲评**：4 维分数进度条 + 85 / 第 3 轮 80 达标状态 + P0/P1 意见一键复制；折叠内置单模型兜底盲评 Prompt 生成与粘贴计分抽屉；
- **拖拽配图工位**：按 `manifest.json` 槽位直接拖入 `.jpg/.png/.webp/.jfif/.svg`，自动归档备份旧图至 `assets/raw/` 并同步更新双语 Markdown 引用；
- **真机预览与一键导出**：一键调用 `build_html.mjs` + `verify_html.py` 展示契约体检卡与体积条，内置桌面宽屏 / **375px 手机真机 `<iframe>` 预览**、一键复制整份 HTML 源码与下载 `.html`。

---

## 目录结构

```text
geo-article-factory-skill/
├── skills/geo-article-factory/
│   ├── SKILL.md                      # 两阶段通用工作流与门禁路由
│   ├── profiles/
│   │   ├── profile.schema.json       # Site Profile JSON Schema
│   │   ├── example-b2b-bilingual/    # 通用 B2B 双语示例 Profile
│   │   └── example-brand-cn/         # 通用中文品牌指南示例 Profile
│   ├── references/
│   │   ├── geo-rubric.md             # 100 分盲评量表与 85/80 降级规则
│   │   ├── site-profiles.md          # 3 分钟接入新站点与配置字段说明
│   │   └── visuals-and-svg.md        # 配图分工、SVG 与实拍感规范
│   └── scripts/
│       ├── profile_loader.py         # Python 站点 Profile 加载与校验器
│       ├── profile_loader.mjs        # Node 站点 Profile 加载与校验器
│       ├── init_profile.py           # 3 分钟新站点向导（自动提取知识库链接）
│       ├── init_article.py           # 初始化单篇文章状态工作区
│       ├── run_panel_review.py       # 盲评 Prompt 生成 / 多模型汇总 / herdr-orch 编排
│       ├── build_html.mjs            # Token 化主题 + WebP/SVG 单文件 Base64 HTML 编译
│       ├── verify_html.py            # Profile 契约验收 + 可选本地 CMS 钩子
│       ├── workbench.py              # 本地伴生工作台（127.0.0.1 + CSRF + 乐观锁 + .md 上传）
│       └── workbench_ui/             # 零构建现代编辑台前端（index.html / styles.css / app.js）
├── prompts/
│   ├── install-and-adapt-prompt-zh.txt
│   └── quick-prompt-zh.txt
├── tests/
│   ├── test_pipeline.py              # 多站点、零改代码新行业盲测、编译/校验/评分测试
│   └── test_workbench.py             # 工作台 Profile/KB 上传/安全/409 冲突/构建下载测试
└── package.json                      # sharp + markdown-it 依赖
```

## 运行本地测试

```bash
python3 -m unittest discover -s tests -v
```

## 开源协议

[MIT License](LICENSE)
