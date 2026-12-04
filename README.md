# GEO Article Factory · GEO 文章两阶段自动生产 Skill

**从知识库 Markdown 到可导入官网后台的自包含静态 HTML —— 面向 WorkBuddy / Antigravity / Claude Code / Codex / Cursor 的两阶段断点续跑 Agent Skill**

[English README](README_EN.md) · [Skill 主规范](skills/geo-article-factory/SKILL.md) · [评分量表](skills/geo-article-factory/references/geo-rubric.md) · [道和规范](skills/geo-article-factory/references/site-daohe.md) · [华厦规范](skills/geo-article-factory/references/site-huaxia.md) · [中文快捷提示词](prompts/quick-prompt-zh.txt)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## 核心工作流（两阶段可暂停续跑）

本 Skill 专为**道和时尚 (`daohefashion.com`)** 与**华厦官网 (`huaxia-cosmetic.com`)** 的 GEO 文章批量生产设计，把创意写作、跨模型盲评与确定性前端打包解耦为两个清晰阶段：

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

## 快速安装（支持 WorkBuddy / Antigravity / Claude Code / Codex / Cursor）

### 1. 克隆并安装 Node 图像与 Markdown 依赖

需要 **Python 3.9+** 和 **Node.js 18+**：

```bash
git clone https://github.com/yucben/geo-article-factory-skill.git
cd geo-article-factory-skill
npm install
```

### 2. 在 WorkBuddy 或其他 Agent 中加载 Skill

- **直接发给 Agent 自动配置**（推荐）：
  ```text
  帮我安装并启用这个工作区 Skill：https://github.com/yucben/geo-article-factory-skill
  同时安装配套的防 AI 防御性检查命令：https://github.com/yucben/anti-defensive-copy-skill
  ```
- **手动方式**：将 `skills/geo-article-factory` 复制或软链接到你的工作区 `.agents/skills/geo-article-factory`（或 WorkBuddy 指定的 Skills 目录）。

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
│       └── verify_html.py          # 双站 CMS 契约与静态审计验收
├── prompts/quick-prompt-zh.txt     # 开箱提问模板
├── tests/test_pipeline.py          # 端到端自动化测试
└── package.json                    # sharp + markdown-it 依赖
```

## 运行本地测试

```bash
python3 -m unittest discover -s tests -v
```

## 开源协议

[MIT License](LICENSE)
