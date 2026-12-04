#!/usr/bin/env node
/**
 * Portable Deterministic Markdown -> Self-Contained CMS-Ready Static HTML compiler.
 * Supports target sites: daohe (daohefashion.com) and huaxia (huaxia-cosmetic.com).
 * Zero network fetches; rasterizes SVGs (192 DPI) and compresses photos to WebP Base64 via sharp.
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

function loadLocalDeps() {
  const candidates = [
    path.resolve(__dirname, '../../../package.json'),
    path.resolve(__dirname, '../package.json'),
    path.resolve(process.cwd(), 'package.json'),
  ];
  if (process.env.GEO_FACTORY_NODE_PKG) {
    candidates.unshift(path.resolve(process.env.GEO_FACTORY_NODE_PKG));
  }
  let sharp = null;
  let MarkdownIt = null;
  for (const pkg of candidates) {
    if (!fs.existsSync(pkg)) continue;
    const req = createRequire(pkg);
    if (!sharp) { try { sharp = req('sharp'); } catch {} }
    if (!MarkdownIt) { try { MarkdownIt = req('markdown-it'); } catch {} }
    if (sharp && MarkdownIt) break;
  }
  if (!sharp || !MarkdownIt) {
    throw new Error(
      'Missing Node dependencies "sharp" and/or "markdown-it". Run `npm install` in the geo-article-factory-skill root (or set GEO_FACTORY_NODE_PKG).'
    );
  }
  return { sharp, MarkdownIt };
}

const { sharp, MarkdownIt } = loadLocalDeps();

function parseArgs(argv) {
  const out = { articleDir: '', mode: 'dist', langs: null };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--article-dir') out.articleDir = argv[++i];
    else if (a === '--mode') out.mode = argv[++i];
    else if (a === '--lang') out.langs = [argv[++i]];
  }
  if (!out.articleDir) throw new Error('Usage: build_html.mjs --article-dir <dir> [--mode preview|dist] [--lang zh|en]');
  if (!['preview', 'dist'].includes(out.mode)) throw new Error(`Invalid mode: ${out.mode}`);
  return out;
}

function escapeHtml(s) {
  return String(s ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function formatDate(isoDate, lang) {
  if (lang !== 'en') return isoDate;
  const parts = isoDate.split('-').map(Number);
  if (parts.length !== 3 || parts.some(Number.isNaN)) return isoDate;
  const months = [
    'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December',
  ];
  return `${months[parts[1] - 1] || parts[1]} ${parts[2]}, ${parts[0]}`;
}

function stripLeadingH1(md) {
  return md.replace(/^\s*#\s+[^\n]+\n+/, '');
}

function extractCtaBlock(md) {
  const lines = md.split(/\r?\n/);
  const kept = [];
  let ctaLines = null;
  let inCta = false;
  for (const line of lines) {
    if (!inCta && /^\s*>\s*\[!CTA\]\s*$/i.test(line)) {
      inCta = true;
      ctaLines = [];
      continue;
    }
    if (inCta) {
      if (/^\s*>/.test(line)) {
        ctaLines.push(line.replace(/^\s*>\s?/, ''));
        continue;
      }
      inCta = false;
    }
    kept.push(line);
  }
  return { bodyMd: kept.join('\n'), ctaMd: ctaLines ? ctaLines.join('\n').trim() : '' };
}

function siteThemeCss(site, lang) {
  if (site === 'daohe') {
    const p = '.daohe-article';
    return `
${p} {
  background-color: #FDF9F3;
  color: #332D29;
  font-family: "PingFang SC", "Microsoft YaHei", "Noto Sans SC", system-ui, -apple-system, sans-serif;
  font-size: 16px;
  line-height: 1.8;
  box-sizing: border-box;
  width: 100%;
  overflow-x: clip;
  padding: 36px 20px 56px;
}
${p} *, ${p} *::before, ${p} *::after { box-sizing: border-box; }
${p} .dh-inner { max-width: 820px; margin: 0 auto; }
${p} .dh-header { padding-bottom: 22px; border-bottom: 1px solid rgba(51, 45, 41, 0.14); margin-bottom: 28px; }
${p} .dh-kicker { display: inline-block; font-size: 12px; font-weight: 700; letter-spacing: 0.08em; color: #84592E; margin: 0 0 10px; }
${p} .dh-title { font-size: 30px; font-weight: 700; line-height: 1.32; color: #332D29; margin: 0 0 14px; }
${p} .dh-meta { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 14px; color: #6B5E53; margin: 0; }
${p} .dh-toc { background: #F7EFE4; border: 1px solid rgba(132, 89, 46, 0.22); border-radius: 10px; padding: 18px 22px; margin: 0 0 28px; }
${p} .dh-toc-title { font-size: 14px; font-weight: 700; color: #84592E; margin: 0 0 10px; }
${p} .dh-toc ol { margin: 0; padding-left: 20px; display: grid; gap: 6px; }
${p} .dh-toc a { color: #332D29; text-decoration: none; border-bottom: 1px solid transparent; }
${p} .dh-toc a:hover { color: #84592E; border-bottom-color: #84592E; }
${p} h2 { font-size: 23px; font-weight: 700; line-height: 1.38; color: #332D29; margin: 38px 0 14px; padding-bottom: 8px; border-bottom: 1px solid rgba(51, 45, 41, 0.12); scroll-margin-top: 24px; }
${p} h3 { font-size: 18px; font-weight: 700; line-height: 1.45; color: #332D29; margin: 26px 0 10px; scroll-margin-top: 24px; }
${p} p { margin: 0 0 16px; }
${p} ul, ${p} ol { margin: 0 0 18px; padding-left: 22px; }
${p} li { margin-bottom: 8px; }
${p} a { color: #84592E; text-decoration: underline; text-underline-offset: 3px; }
${p} strong { font-weight: 700; color: #241F1C; }
${p} blockquote { margin: 20px 0; padding: 14px 18px; background: #F7EFE4; border-left: 4px solid #84592E; border-radius: 0 8px 8px 0; color: #332D29; }
${p} blockquote p:last-child { margin-bottom: 0; }
${p} code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.9em; background: rgba(132, 89, 46, 0.1); padding: 2px 6px; border-radius: 4px; }
${p} figure { margin: 26px 0; padding: 0; }
${p} figure img { display: block; max-width: 100%; height: auto; margin: 0 auto; border-radius: 10px; border: 1px solid rgba(51, 45, 41, 0.12); }
${p} figcaption { margin-top: 10px; font-size: 13px; line-height: 1.55; color: #6B5E53; text-align: center; }
${p} .dh-table-wrap { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; margin: 22px 0; border: 1px solid rgba(51, 45, 41, 0.14); border-radius: 10px; background: #FFFFFF; }
${p} table { width: 100%; border-collapse: collapse; min-width: 560px; font-size: 14.5px; line-height: 1.6; }
${p} th { background: #F5EBDD; color: #332D29; font-weight: 700; text-align: left; padding: 11px 14px; border-bottom: 1px solid rgba(51, 45, 41, 0.16); }
${p} td { padding: 11px 14px; border-bottom: 1px solid rgba(51, 45, 41, 0.1); vertical-align: top; }
${p} tr:last-child td { border-bottom: none; }
${p} .dh-cta { margin-top: 40px; padding: 26px 24px; background: #F5EBDD; border: 1px solid rgba(132, 89, 46, 0.28); border-radius: 12px; }
${p} .dh-cta h2, ${p} .dh-cta h3 { margin: 0 0 10px; padding: 0; border: none; font-size: 20px; color: #332D29; }
${p} .dh-cta p { margin: 0 0 16px; }
${p} .dh-cta-actions { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
${p} .dh-cta-btn { display: inline-block; padding: 11px 22px; background: #84592E; color: #FFFFFF; font-weight: 700; text-decoration: none; border-radius: 8px; }
${p} .dh-cta-link { color: #84592E; font-weight: 600; text-decoration: underline; }
${p} .dh-placeholder { border: 2px dashed #84592E; background: #FBF4E9; border-radius: 10px; padding: 22px; margin: 24px 0; color: #332D29; }
${p} .dh-placeholder strong { color: #84592E; }
@media (max-width: 680px) {
  ${p} { padding: 24px 16px 40px; font-size: 15.5px; }
  ${p} .dh-title { font-size: 24px; }
  ${p} h2 { font-size: 20px; margin-top: 30px; }
  ${p} h3 { font-size: 17px; }
  ${p} .dh-cta { padding: 20px 18px; }
}
`.trim();
  }

  const p = '.hx-article';
  const fontStack = lang === 'en'
    ? '"Source Sans 3", "Segoe UI", Arial, sans-serif'
    : '"Source Sans 3", "PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif';

  return `
${p} {
  background-color: #F6F5EC;
  color: #2A2C21;
  font-family: ${fontStack};
  font-size: 16px;
  line-height: 1.75;
  box-sizing: border-box;
  width: 100%;
  overflow-x: clip;
  padding: 40px 24px 60px;
}
${p} *, ${p} *::before, ${p} *::after { box-sizing: border-box; }
${p} .hx-inner { max-width: 880px; margin: 0 auto; }
${p} .hx-header { padding-bottom: 24px; border-bottom: 1px solid rgba(42, 44, 33, 0.16); margin-bottom: 28px; }
${p} .hx-kicker { display: inline-block; font-size: 12px; font-weight: 700; letter-spacing: 0.09em; text-transform: uppercase; color: #6B6D5B; margin: 0 0 12px; }
${p} .hx-title { font-size: 32px; font-weight: 700; line-height: 1.28; letter-spacing: -0.01em; color: #2A2C21; margin: 0 0 16px; }
${p} .hx-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 18px; font-size: 14px; color: #555847; margin: 0; }
${p} .hx-toc { background: #EFECE0; border: 1px solid rgba(42, 44, 33, 0.14); border-radius: 10px; padding: 18px 22px; margin: 0 0 30px; }
${p} .hx-toc-title { font-size: 14px; font-weight: 700; color: #2A2C21; margin: 0 0 10px; letter-spacing: 0.03em; }
${p} .hx-toc ol { margin: 0; padding-left: 20px; display: grid; gap: 6px; }
${p} .hx-toc a { color: #2A2C21; text-decoration: none; border-bottom: 1px solid rgba(42, 44, 33, 0.25); }
${p} .hx-toc a:hover { border-bottom-color: #C5A500; }
${p} h2 { font-size: 24px; font-weight: 700; line-height: 1.35; color: #2A2C21; margin: 40px 0 14px; padding-bottom: 8px; border-bottom: 1px solid rgba(42, 44, 33, 0.14); scroll-margin-top: 24px; }
${p} h3 { font-size: 18.5px; font-weight: 700; line-height: 1.42; color: #2A2C21; margin: 26px 0 10px; scroll-margin-top: 24px; }
${p} p { margin: 0 0 16px; }
${p} ul, ${p} ol { margin: 0 0 18px; padding-left: 22px; }
${p} li { margin-bottom: 8px; }
${p} a { color: #2A2C21; text-decoration: underline; text-decoration-color: #C5A500; text-decoration-thickness: 2px; text-underline-offset: 3px; }
${p} strong { font-weight: 700; color: #1C1E15; }
${p} blockquote { margin: 22px 0; padding: 15px 20px; background: #EFECE0; border-left: 4px solid #C5A500; border-radius: 0 8px 8px 0; color: #2A2C21; }
${p} blockquote p:last-child { margin-bottom: 0; }
${p} code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.9em; background: rgba(42, 44, 33, 0.08); padding: 2px 6px; border-radius: 4px; }
${p} figure { margin: 28px 0; padding: 0; }
${p} figure img { display: block; max-width: 100%; height: auto; margin: 0 auto; border-radius: 10px; border: 1px solid rgba(42, 44, 33, 0.14); background: #FFFFFF; }
${p} figcaption { margin-top: 10px; font-size: 13.5px; line-height: 1.55; color: #555847; text-align: center; }
${p} .hx-table-wrap { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; margin: 22px 0; border: 1px solid rgba(42, 44, 33, 0.16); border-radius: 10px; background: #FFFFFF; }
${p} table { width: 100%; border-collapse: collapse; min-width: 600px; font-size: 14.5px; line-height: 1.58; }
${p} th { background: #EAE7DA; color: #2A2C21; font-weight: 700; text-align: left; padding: 12px 14px; border-bottom: 1px solid rgba(42, 44, 33, 0.18); }
${p} td { padding: 11px 14px; border-bottom: 1px solid rgba(42, 44, 33, 0.1); vertical-align: top; }
${p} tr:last-child td { border-bottom: none; }
${p} .hx-cta { margin-top: 44px; padding: 28px 26px; background: #2A2C21; color: #F6F5EC; border-radius: 12px; }
${p} .hx-cta h2, ${p} .hx-cta h3 { margin: 0 0 10px; padding: 0; border: none; font-size: 21px; color: #F6F5EC; }
${p} .hx-cta p { margin: 0 0 18px; color: #E2E0D2; }
${p} .hx-cta strong { color: #FFFFFF; }
${p} .hx-cta-actions { display: flex; flex-wrap: wrap; gap: 14px; align-items: center; }
${p} .hx-cta-btn { display: inline-block; padding: 12px 24px; background: #C5A500; color: #1C1E15; font-weight: 700; text-decoration: none; border-radius: 8px; }
${p} .hx-cta-link { color: #F6F5EC; font-weight: 600; text-decoration: underline; text-decoration-color: #C5A500; }
${p} .hx-placeholder { border: 2px dashed #C5A500; background: #EFECE0; border-radius: 10px; padding: 22px; margin: 24px 0; color: #2A2C21; }
${p} .hx-placeholder strong { color: #7C6700; }
@media (max-width: 680px) {
  ${p} { padding: 24px 16px 44px; font-size: 15.5px; }
  ${p} .hx-title { font-size: 25px; }
  ${p} h2 { font-size: 20.5px; margin-top: 32px; }
  ${p} h3 { font-size: 17px; }
  ${p} .hx-cta { padding: 22px 18px; }
}
`.trim();
}

async function encodeImageToWebp(filePath, tier) {
  const ext = path.extname(filePath).toLowerCase();
  const rawBuf = fs.readFileSync(filePath);
  const origBytes = rawBuf.length;
  let pipeline;
  let origWidth = null;
  let origHeight = null;

  if (ext === '.svg') {
    pipeline = sharp(rawBuf, { density: 192 })
      .resize({ width: tier.svgMax, height: tier.svgMax, fit: 'inside', withoutEnlargement: true })
      .webp({ quality: tier.svgQ });
  } else {
    const meta = await sharp(rawBuf).metadata();
    origWidth = meta.width || null;
    origHeight = meta.height || null;
    const cap = Math.min(tier.maxEdge, 2000);
    pipeline = sharp(rawBuf)
      .rotate()
      .resize({ width: cap, height: cap, fit: 'inside', withoutEnlargement: true })
      .webp({ quality: tier.photoQ });
  }
  const outBuf = await pipeline.toBuffer();
  const outMeta = await sharp(outBuf).metadata();
  const b64 = outBuf.toString('base64');
  return {
    dataUri: `data:image/webp;base64,${b64}`,
    width: outMeta.width,
    height: outMeta.height,
    origWidth,
    origHeight,
    origBytes,
    webpBytes: outBuf.length,
    b64Bytes: b64.length,
    wasSvg: ext === '.svg',
  };
}

function findManifestEntry(manifest, relSrc) {
  const base = path.basename(relSrc);
  for (const item of manifest.images || []) {
    if (
      item.file === base ||
      item.file_en === base ||
      item.id === base ||
      `assets/${item.file}` === relSrc ||
      `assets/${item.file_en}` === relSrc
    ) {
      return item;
    }
  }
  return null;
}

function renderCtaHtml(ctaMd, site, mdParser) {
  if (!ctaMd) return '';
  const prefix = site === 'daohe' ? 'dh' : 'hx';
  const lines = ctaMd.split(/\r?\n/).filter(Boolean);
  const links = [];
  const textLines = [];
  for (const l of lines) {
    const m = l.match(/^\s*[-*]?\s*\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)\s*$/);
    if (m) links.push({ label: m[1].trim(), href: m[2].trim() });
    else textLines.push(l);
  }
  const innerHtml = mdParser.render(textLines.join('\n'));
  const actionsHtml = links.length
    ? `<div class="${prefix}-cta-actions">${links
        .map((lnk, idx) => `<a class="${idx === 0 ? `${prefix}-cta-btn` : `${prefix}-cta-link`}" href="${escapeHtml(lnk.href)}">${escapeHtml(lnk.label)}</a>`)
        .join('')}</div>`
    : '';
  return `<section class="${prefix}-cta">\n${innerHtml}\n${actionsHtml}\n</section>`;
}

async function compileOneLanguage({ articleDir, state, manifest, lang, mode, tier }) {
  const site = state.site;
  const prefix = site === 'daohe' ? 'dh' : 'hx';
  const wrapClass = site === 'daohe' ? 'daohe-article' : 'hx-article';
  const draftPath = path.join(articleDir, `draft.${lang}.md`);
  if (!fs.existsSync(draftPath)) {
    throw new Error(`Draft markdown missing: ${draftPath}`);
  }
  const rawMd = fs.readFileSync(draftPath, 'utf8');
  const { bodyMd, ctaMd } = extractCtaBlock(stripLeadingH1(rawMd));

  const md = new MarkdownIt({ html: false, linkify: false, typographer: false });
  const tokens = md.parse(bodyMd, {});

  const toc = [];
  let h2Idx = 0;
  let h3Idx = 0;
  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i];
    if (t.type === 'heading_open' && (t.tag === 'h2' || t.tag === 'h3')) {
      const inline = tokens[i + 1];
      const titleText = inline ? inline.content.trim() : '';
      let id;
      if (t.tag === 'h2') {
        h2Idx += 1;
        h3Idx = 0;
        id = `sec-${h2Idx}`;
        toc.push({ id, title: titleText });
      } else {
        h3Idx += 1;
        id = `sec-${h2Idx || 1}-${h3Idx}`;
      }
      t.attrSet('id', id);
    }
  }

  const defaultTableOpen = md.renderer.rules.table_open || ((t, idx, opt, env, self) => self.renderToken(t, idx, opt));
  const defaultTableClose = md.renderer.rules.table_close || ((t, idx, opt, env, self) => self.renderToken(t, idx, opt));
  md.renderer.rules.table_open = (t, idx, opt, env, self) => `<div class="${prefix}-table-wrap">${defaultTableOpen(t, idx, opt, env, self)}`;
  md.renderer.rules.table_close = (t, idx, opt, env, self) => `${defaultTableClose(t, idx, opt, env, self)}</div>`;

  const imageSlots = [];
  for (let i = 0; i < tokens.length; i++) {
    if (
      tokens[i].type === 'paragraph_open' &&
      tokens[i + 1]?.type === 'inline' &&
      tokens[i + 1].children?.length === 1 &&
      tokens[i + 1].children[0].type === 'image' &&
      tokens[i + 2]?.type === 'paragraph_close'
    ) {
      const imgTok = tokens[i + 1].children[0];
      const src = imgTok.attrGet('src') || '';
      const alt = imgTok.content || '';
      const caption = imgTok.attrGet('title') || '';
      const slotIndex = imageSlots.length;
      imageSlots.push({ src, alt, caption, slotIndex });
      tokens[i].hidden = true;
      tokens[i + 1].children = [];
      tokens[i + 1].content = `@@IMG_SLOT_${slotIndex}@@`;
      tokens[i + 1].type = 'html_block';
      tokens[i + 2].hidden = true;
    }
  }

  md.renderer.rules.html_block = (t, idx) => {
    const content = t[idx].content;
    if (/^@@IMG_SLOT_\d+@@$/.test(content)) return `\n${content}\n`;
    return escapeHtml(content);
  };

  let renderedBody = md.renderer.render(tokens, md.options, {});

  const assetStats = [];
  const missingFiles = [];
  for (const slot of imageSlots) {
    const entry = findManifestEntry(manifest, slot.src);
    let relPath = slot.src;
    if (entry && lang === 'en' && entry.file_en) relPath = `assets/${entry.file_en}`;
    else if (!relPath.startsWith('assets/') && entry?.file) relPath = `assets/${entry.file}`;
    const fullPath = path.isAbsolute(relPath) ? relPath : path.join(articleDir, relPath);
    const altText = slot.alt || (lang === 'en' ? entry?.alt_en : entry?.alt_zh) || entry?.alt_zh || '';
    const captionText = slot.caption || (lang === 'en' ? entry?.caption_en : entry?.caption_zh) || '';

    let replacementHtml = '';
    if (fs.existsSync(fullPath)) {
      const encoded = await encodeImageToWebp(fullPath, tier);
      assetStats.push({
        slot: slot.slotIndex,
        file: path.relative(articleDir, fullPath),
        alt: altText,
        ...encoded,
        dataUri: undefined,
      });
      const capHtml = captionText ? `<figcaption>${escapeHtml(captionText)}</figcaption>` : '';
      replacementHtml = `<figure><img src="${encoded.dataUri}" alt="${escapeHtml(altText)}" width="${encoded.width}" height="${encoded.height}" loading="lazy" decoding="async">${capHtml}</figure>`;
    } else {
      missingFiles.push(path.relative(articleDir, fullPath));
      if (mode === 'preview') {
        const brief = entry?.shooting_brief || '待补充实拍或设计配图';
        const roleTag = entry?.role === 'cover' ? ' [首图/封面]' : '';
        replacementHtml = `<div class="${prefix}-placeholder"><strong>[待补充配图${roleTag}] ${escapeHtml(path.basename(fullPath))}</strong><br>建议放置路径：<code>${escapeHtml(relPath)}</code><br>Alt：${escapeHtml(altText)}<br>要求：${escapeHtml(brief)}</div>`;
      }
    }
    renderedBody = renderedBody.replace(`@@IMG_SLOT_${slot.slotIndex}@@`, replacementHtml);
  }

  if (mode === 'dist') {
    if (missingFiles.length > 0) {
      throw new Error(`Missing required image asset(s) for dist build (${lang}): ${missingFiles.join(', ')}`);
    }
    if (assetStats.length < 1) {
      throw new Error(`At least 1 real body image is required for dist build (${lang}).`);
    }
  }

  const title = state.titles?.[lang] || state.titles?.zh || state.slug;
  const kicker = state.kickers?.[lang] || '';
  const author = state.authors?.[lang] || '';
  const metaExtra = state.meta_extra?.[lang] || '';
  const pubDate = state.publish_date;
  const dateLabel = lang === 'en' ? 'Published: ' : '发布日期：';
  const tocTitle = lang === 'en' ? 'In This Guide' : '本文目录';

  const tocHtml = toc.length >= 3
    ? `<nav class="${prefix}-toc" aria-label="${escapeHtml(tocTitle)}"><p class="${prefix}-toc-title">${escapeHtml(tocTitle)}</p><ol>${toc
        .map((item) => `<li><a href="#${item.id}">${escapeHtml(item.title)}</a></li>`)
        .join('')}</ol></nav>`
    : '';

  const ctaHtml = renderCtaHtml(ctaMd, site, md);
  const htmlLang = lang === 'en' ? 'en' : 'zh-CN';
  const css = siteThemeCss(site, lang);

  const metaItems = [
    `<span>${dateLabel}<time datetime="${escapeHtml(pubDate)}">${escapeHtml(formatDate(pubDate, lang))}</time></span>`,
    author ? `<span>${escapeHtml(author)}</span>` : '',
    metaExtra ? `<span>${escapeHtml(metaExtra)}</span>` : '',
  ].filter(Boolean).join('\n      ');

  const html = `<!doctype html>
<html lang="${htmlLang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(title)}</title>
</head>
<body>
<article class="${wrapClass}">
<style>
${css}
</style>
<div class="${prefix}-inner">
  <header class="${prefix}-header">
    ${kicker ? `<p class="${prefix}-kicker">${escapeHtml(kicker)}</p>` : ''}
    <h1 class="${prefix}-title">${escapeHtml(title)}</h1>
    <p class="${prefix}-meta">
      ${metaItems}
    </p>
  </header>
  ${tocHtml}
  ${renderedBody}
  ${ctaHtml}
</div>
</article>
</body>
</html>
`;

  return {
    html,
    bytes: Buffer.byteLength(html, 'utf8'),
    assetStats,
    missingFiles,
    tocCount: toc.length,
  };
}

async function main() {
  const args = parseArgs(process.argv);
  const articleDir = path.resolve(args.articleDir);
  const state = JSON.parse(fs.readFileSync(path.join(articleDir, 'state.json'), 'utf8'));
  const manifestPath = path.join(articleDir, 'assets', 'manifest.json');
  const manifest = fs.existsSync(manifestPath) ? JSON.parse(fs.readFileSync(manifestPath, 'utf8')) : { images: [] };
  const langs = args.langs || state.languages || ['zh'];

  const tiers = [
    { name: 'high', maxEdge: 1800, photoQ: 84, svgMax: 1600, svgQ: 86 },
    { name: 'balanced', maxEdge: 1600, photoQ: 80, svgMax: 1500, svgQ: 82 },
    { name: 'compact', maxEdge: 1400, photoQ: 76, svgMax: 1400, svgQ: 78 },
    { name: 'tight', maxEdge: 1200, photoQ: 74, svgMax: 1280, svgQ: 76 },
  ];
  const SAFE_BUDGET_BYTES = 1_900_000;

  const outDir = path.join(articleDir, args.mode === 'preview' ? 'preview' : 'dist');
  fs.mkdirSync(outDir, { recursive: true });

  const buildReport = { mode: args.mode, site: state.site, slug: state.slug, outputs: [] };

  for (const lang of langs) {
    let chosen = null;
    let chosenTier = null;
    for (const tier of tiers) {
      const attempt = await compileOneLanguage({ articleDir, state, manifest, lang, mode: args.mode, tier });
      chosen = attempt;
      chosenTier = tier.name;
      if (attempt.bytes <= SAFE_BUDGET_BYTES || args.mode === 'preview') break;
    }
    const filename = args.mode === 'preview' ? `preview-${lang}.html` : `${state.slug}-${lang}.html`;
    const outPath = path.join(outDir, filename);
    fs.writeFileSync(outPath, chosen.html, 'utf8');
    buildReport.outputs.push({
      lang,
      file: outPath,
      tier: chosenTier,
      bytes: chosen.bytes,
      mib: Number((chosen.bytes / (1024 * 1024)).toFixed(3)),
      tocCount: chosen.tocCount,
      imageCount: chosen.assetStats.length,
      missingFiles: chosen.missingFiles,
      assets: chosen.assetStats,
    });
  }

  if (args.mode === 'preview') {
    const links = buildReport.outputs
      .map((o) => `<li><a href="${path.basename(o.file)}">${o.lang.toUpperCase()} 预览页（${o.mib} MiB，已就位图片 ${o.imageCount} 张，待补 ${o.missingFiles.length} 张）</a></li>`)
      .join('\n');
    const indexHtml = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>Preview: ${escapeHtml(state.slug)}</title><style>body{font-family:system-ui,sans-serif;max-width:720px;margin:40px auto;padding:0 20px;line-height:1.7;background:#faf9f5;color:#222}a{color:#84592E}</style></head><body><h1>GEO 文章预览：${escapeHtml(state.titles.zh)}</h1><p>站点：<code>${escapeHtml(state.site)}</code> ｜ 发布日期：<code>${escapeHtml(state.publish_date)}</code></p><ul>${links}</ul><p>配图说明见：<code>../assets/image-brief.md</code></p></body></html>`;
    fs.writeFileSync(path.join(outDir, 'index.html'), indexHtml, 'utf8');
  }

  fs.writeFileSync(path.join(outDir, 'build-manifest.json'), JSON.stringify(buildReport, null, 2) + '\n', 'utf8');
  console.log(JSON.stringify(buildReport, null, 2));
}

main().catch((err) => {
  console.error(`ERROR: ${err.message}`);
  process.exit(1);
});
