# GEO Article Factory · GEO 文章两阶段自动生产 Skill

**从知识库 Markdown 到可导入官网后台的自包含静态 HTML —— 面向 WorkBuddy / Antigravity / Claude Code / Codex / Cursor 的两阶段断点续跑 Agent Skill**

[English README](README_EN.md) · [Skill 主规范](skills/geo-article-factory/SKILL.md) · [一键安装与适配提示词](prompts/install-and-adapt-prompt-zh.txt) · [中文写作提示词](prompts/quick-prompt-zh.txt) · [评分量表](skills/geo-article-factory/references/geo-rubric.md) · [道和规范](skills/geo-article-factory/references/site-daohe.md) · [华厦规范](skills/geo-article-factory/references/site-huaxia.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## 核心工作流（两阶段可暂停续跑）

![GEO 文章两阶段人机协同生产全流程](docs/assets/workflow-architecture-zh.svg)

本 Skill 专为**道和时尚 (`daohefashion.com`)** 与**华厦官网 (`huaxia-cosmetic.com`)** 的 GEO 文章批量生产设计，把创意写作、跨模型盲评、伴生编辑台与确定性前端打包解耦为清晰的人机闭环：

### Phase 1：起草 → 防防御门禁 → 跨厂商盲评收敛 → 本地预览 & 配图准备

1. **事实锁定 (`fact-sheet.md`)**：初始化单篇文章工作目录 `articles/<slug>/`，从知识库正向事实区抽取数字、资质、MOQ、交期与已核验内链，缺关键事实时先停下确认，杜绝编造。
2. **两段式起草 + 防 AI 防御性门禁**：隔离负面违禁词表撰写 Answer-First 正文，随后合规修剪并运行 `check-defensive-copy`（搭配 [anti-defensive-copy-skill](https://github.com/yucben/anti-defensive-copy-skill)），达到 `0 ERROR`。
3. **多厂商盲评循环（≥85 分 / 超 3 轮按 ≥80 分降级）**：
   - 自动生成隔离作者模型与历史分数的 `blind-prompt.md`，交由至少 2 个异厂商模型独立打分（事实忠实 25 / AI 可引用密度 30 / 买方转化清晰度 25 / 操作清晰度 20）；
   - 过滤评审保守偏见，最多迭代 3 轮冲刺 **≥85 分**（第 3 轮未达 85 则改以 **≥80 分**且事实忠实度 ≥22/25 为达标标准）；
   - 达标后再跑二次 `check-defensive-copy` 复检。
   - **华厦站点**在中文定稿过全部门禁后，自动基于同一份 `fact-sheet.md` 完成英文 GEO 本土化改写与独立校验。
4. **人机接力断点（本地预览 + AI 静态 SVG 流程图）**：
   - 输出 `assets/image-brief.md` 配图清单与可编辑 `.svg` 流程图源码；
   - 生成本地 `preview/index.html`（显示渲染后的流程图 + 待补实拍图占位卡），暂停等待人工补充实拍/精修图。

### Phase 2：WebP/SVG 确定性编译 → 真实 CMS 契约验收

5. **一键确定性打包 (`build_html.mjs`)**：
   - 自动等比压缩实拍图（长边 ≤1800px，绝不放大小图）为清晰 WebP；
   - 自动将 `.svg` 流程图以 192 DPI 栅格化为高清 WebP，解决**华厦 CMS 拒收 `<svg>` / `data:image/svg+xml`** 以及**道和清洗器静默剥离 SVG 文字属性**两大隐性坑；
   - 完整 Base64 内嵌、零脚本/零 iframe/零外链资源、作用域 CSS（`.daohe-article` / `.hx-article`）、宽表格容器横滚，并内置 **1.90 MB 安全预算守卫**（低于华厦 2 MiB 硬上限）。
6. **客观契约验收 (`verify_html.py`)**：
   - 零外部依赖离线校验 H1、发布日期 `<time>`、首图与非空 `alt`、目录锚点、站点白名单内链池、禁用标签/CSS 与 2 MiB 体积上限（支持可选直连本地 CMS 源码校验）。

---

## 快速安装（WorkBuddy / 任意 Agent 自动适配）

### 方式一：直接复制安装提示词发给 WorkBuddy / 你的 Agent（推荐）

因为每个人的 **WorkBuddy** 或 Agent 环境不同（有的支持多模型切换，有的只有单一模型，没有 `herdr-orch`），直接复制下面这段安装提示词（完整版见 [prompts/install-and-adapt-prompt-zh.txt](prompts/install-and-adapt-prompt-zh.txt)，也已内嵌在 [SKILL.md](skills/geo-article-factory/SKILL.md) 中），让对方自己的 Agent 自动完成安装与多模型盲评适配：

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

### 方式二：手动克隆安装

需要 **Python 3.9+** 和 **Node.js 18+**：

```bash
git clone https://github.com/yucben/geo-article-factory-skill.git
cd geo-article-factory-skill
npm install
python3 -m unittest discover -s tests -v
```

将 `skills/geo-article-factory` 复制或软链接到你的工作区 `.agents/skills/geo-article-factory`（或 WorkBuddy 指定的 Skills 目录）。

---

## 标准使用格式

复制 [prompts/quick-prompt-zh.txt](prompts/quick-prompt-zh.txt) 发给 Agent：

```text
请使用 geo-article-factory Skill 为我制作 GEO 文章：

目标站点：huaxia（或 daohe）
知识库文件：path/to/huaxia-知识库.md
文章的标题：《一站式化妆品 OEM/ODM 工厂怎么找？配方研发、包材采购到合规出货全流程》
英文标题（华厦选填）：Choosing a Full-Service Cosmetics OEM/ODM Partner: Formulation, Packaging, and Export Documentation
发布日期：今天（或 YYYY-MM-DD）
文章的核心目的（AI 引用定位 + 转化意图）：拆解配方、包材配套、检测备案到出货的全链路交付节点，凸显一体化托管实力并引导高客单询盘。
```

Phase 1 完成后，将实拍图放入 `articles/<slug>/assets/`，回复“**配图已放好，生成最终 HTML**”即可自动产出可直接导入官网后台的静态 HTML。

---

## 本地伴生小工作台（零额外依赖 · 1 秒启动）

除了对话式 Agent 驱动，本 Skill 内置一套**暖象牙杂志编辑台风格的本地 Web 工作台**（纯 Python 3 标准库后端 + 零构建原生前端，无需 Next.js 或额外 pip 包）：

```bash
# 在你的文章工作区根目录运行（自动打开浏览器）
python3 skills/geo-article-factory/scripts/workbench.py --workspace . --open
# 或在仓库根目录直接：
npm run workbench
```

- **选题与新建**：支持手动建任务，或直接拖拽导入 `.xlsx` / `.csv` 标题规划表一键挑选未写篇目，并复制带完整参数的 Agent 开工指令；
- **正文微调与防冲突**：支持中英文 Markdown 轻量编辑（`⌘/Ctrl+S` 保存）、右侧展开 `fact-sheet.md` 对照与一键 `check-defensive-copy` 检测；内置 `SHA-256` 乐观锁（`409 Conflict` 防覆盖 Agent 后台改稿）与原子写入；
- **评分轨迹与兜底盲评**：4 维分数进度条 + 85 / 第 3 轮 80 达标状态 + P0/P1 意见一键复制；折叠内置单模型兜底盲评 Prompt 生成与粘贴计分抽屉；
- **拖拽配图工位**：按 `manifest.json` 槽位直接拖入 `.jpg/.png/.webp/.jfif/.svg`，自动归档备份旧图至 `assets/raw/` 并同步更新双语 Markdown 引用；
- **真机预览与一键导出**：一键调用 `build_html.mjs` + `verify_html.py` 展示 CMS 体检卡与 2 MiB 体积条，内置桌面宽屏 / **375px 手机真机 `<iframe>` 预览**、一键复制整份 HTML 源码与下载 `.html`。

---

## 目录结构

```text
geo-article-factory-skill/
├── skills/geo-article-factory/
│   ├── SKILL.md                    # 两阶段工作流与门禁路由
│   ├── references/
│   │   ├── geo-rubric.md           # 100 分盲评量表与 85/80 降级规则
│   │   ├── site-daohe.md           # 道和时尚规范与白名单内链池
│   │   ├── site-huaxia.md          # 华厦官网规范与 2 MiB/无 SVG 契约
│   │   └── visuals-and-svg.md      # 配图分工、SVG 与实拍感规范
│   └── scripts/
│       ├── init_article.py         # 初始化单篇文章状态工作区
│       ├── run_panel_review.py     # 盲评 Prompt 生成 / 多模型结果汇总 / herdr-orch 编排
│       ├── build_html.mjs          # 确定性 WebP/SVG 编译与静态 HTML 打包
│       ├── verify_html.py          # 双站 CMS 契约与静态审计验收
│       ├── workbench.py            # 本地伴生工作台（Python 标准库，127.0.0.1 + CSRF + 乐观锁）
│       └── workbench_ui/           # 零构建现代编辑台前端（index.html / styles.css / app.js）
├── prompts/
│   ├── install-and-adapt-prompt-zh.txt
│   └── quick-prompt-zh.txt
├── tests/
│   ├── test_pipeline.py            # 编译/校验/评分端到端测试
│   └── test_workbench.py           # 工作台 API/安全/409 冲突/上传下载测试
└── package.json                    # sharp + markdown-it 依赖
```

## 运行本地测试

```bash
python3 -m unittest discover -s tests -v
```

## 开源协议

[MIT License](LICENSE)
