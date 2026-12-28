---
name: geo-workbench
description: >-
  Optional local visual companion for geo-article-factory. Use when the user
  wants to preview bilingual articles in a browser, upload or replace photos,
  inspect verification results or export a verified article bundle.
compatibility: >-
  Python 3.9+ and a browser. Uses the installed geo-article-factory scripts
  and Node.js dependencies for image processing, builds and verification.
---

# GEO 本地工作台

`geo-workbench` 是 `geo-article-factory` 的可选伴生技能。用户需要在浏览器中操作文章时再启动。
写作、盲评、编译、验收和导出都可以直接使用核心技能的命令行。

## 打开工作区

将 `<SKILL_DIR>` 替换为本技能目录，`<workspace>` 指向包含 `profiles/` 和 `articles/` 的项目目录。

```bash
python3 <SKILL_DIR>/scripts/workbench.py --workspace "<workspace>" --ensure-running --open
```

在仓库根目录使用当前目录作为工作区时，也可运行 `npm run workbench`。
工作台监听 `127.0.0.1`，重复启动会复用同一工作区的服务。

默认将两个技能并排安装。分开安装时，在宿主中把 `GEO_FACTORY_SKILL_DIR` 设为可信的
`geo-article-factory` 绝对目录。相对路径会回退到同级目录。详见[安装指南](../geo-article-factory/references/installation-and-hosts.md)。

## 预览、配图与导出

1. 页面默认处于只读查看模式。选中站点和文章，切换中英文及桌面、手机视图，核对正文与配图位置。
2. 在配图页查看每个图位的只读说明和位置。空图位与已有图片都显示说明。
   优先读取 `assets/manifest.json` 中的 `shooting_brief`，旧清单依次取中文 Alt、中文图注、英文 Alt、英文图注。
3. 需要补图、换图或导出时，点击右上角「切换编辑」。点击或拖入照片按预留文件名补图或换图；有独立英文图位时分别上传两张图片。
4. 展开编辑区修改 Alt 或图注，保存后重跑受影响语言的盲评。
5. 补图或换图后重新编译，查看逐语言验收结果。验收通过后导出 HTML 与 `publish-manifest.json`。

用户明确要求发布时，将导出包交给 [geo-cms-publisher](../geo-cms-publisher/SKILL.md)。
