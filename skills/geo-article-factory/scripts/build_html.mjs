#!/usr/bin/env node
/**
 * Generic Profile-Driven Deterministic GEO Article Builder.
 * Compiles Markdown + assets into offline self-contained Base64 WebP static HTML
 * using tokenized scoped CSS and automatic size-budget protection.
 */
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { resolveProfile } from './profile_loader.mjs';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

function loadLocalDeps() {
  const candidates = [
    path.resolve(__dirname, '../package.json'),
    path.resolve(__dirname, '../../../package.json'),
    path.resolve(__dirname, '../../../../package.json'),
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
    const skillDir = path.resolve(__dirname, '..');
    throw new Error(
      `Missing Node dependencies "sharp" and/or "markdown-it". Install them inside the skill directory:\n  npm --prefix "${skillDir}" install --no-audit --no-fund\n(Or set GEO_FACTORY_NODE_PKG to a package.json containing sharp and markdown-it.)`
    );
  }
  return { sharp, MarkdownIt };
}

const { sharp, MarkdownIt } = loadLocalDeps();

function parseArgs(argv) {
  const out = { articleDir: '', mode: 'dist', langs: null, profilePath: '' };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--article-dir') out.articleDir = argv[++i];
    else if (a === '--mode') out.mode = argv[++i];
    else if (a === '--lang') out.langs = [argv[++i]];
    else if (a === '--profile-path') out.profilePath = argv[++i];
  }
  if (!out.articleDir) throw new Error('Usage: build_html.mjs --article-dir <dir> [--mode preview|dist] [--lang zh|en]');
  if (!['preview', 'dist'].includes(out.mode)) throw new Error(`Invalid mode: ${out.mode}`);
  return out;
}

function sha256File(filePath) {
  if (!fs.existsSync(filePath)) return null;
  return crypto.createHash('sha256').update(fs.readFileSync(filePath)).digest('hex');
}

function sha256Text(text) {
  return crypto.createHash('sha256').update(text, 'utf8').digest('hex');
}

function safeResolveAsset(articleDir, relPath) {
  if (path.isAbsolute(relPath)) {
    throw new Error(`Asset path must be relative to article directory: ${relPath}`);
  }
  const baseReal = fs.realpathSync(articleDir);
  const candidate = path.resolve(baseReal, relPath);
  const rel = path.relative(baseReal, candidate);
  if (rel.startsWith('..') || path.isAbsolute(rel)) {
    throw new Error(`Asset path escapes article directory: ${relPath}`);
  }
  if (fs.existsSync(candidate)) {
    const realTarget = fs.realpathSync(candidate);
    const realRel = path.relative(baseReal, realTarget);
    if (realRel.startsWith('..') || path.isAbsolute(realRel)) {
      throw new Error(`Asset symlink escapes article directory: ${relPath}`);
    }
    return realTarget;
  }
  return candidate;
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

const NAMED_HTML_ENTITIES = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: ' ',
  mdash: '—',
  ndash: '–',
  hellip: '…',
  copy: '©',
  reg: '®',
  trade: '™',
};

function decodeHtmlEntities(str) {
  return String(str || '').replace(/&(#x[0-9a-fA-F]+|#[0-9]+|[a-zA-Z]+);/g, (full, body) => {
    if (body.startsWith('#x') || body.startsWith('#X')) {
      const cp = parseInt(body.slice(2), 16);
      if (Number.isInteger(cp) && cp >= 0 && cp <= 0x10ffff && !(cp >= 0xd800 && cp <= 0xdfff)) {
        return String.fromCodePoint(cp);
      }
      return full;
    }
    if (body.startsWith('#')) {
      const cp = parseInt(body.slice(1), 10);
      if (Number.isInteger(cp) && cp >= 0 && cp <= 0x10ffff && !(cp >= 0xd800 && cp <= 0xdfff)) {
        return String.fromCodePoint(cp);
      }
      return full;
    }
    const mapped = NAMED_HTML_ENTITIES[body.toLowerCase()];
    return mapped !== undefined ? mapped : full;
  });
}

function extractInlineVisibleText(inlineToken) {
  if (!inlineToken || !Array.isArray(inlineToken.children)) return '';
  const pieces = [];
  for (const ch of inlineToken.children) {
    if (ch.type === 'text') {
      pieces.push(decodeHtmlEntities(ch.content));
    } else if (ch.type === 'code_inline') {
      pieces.push(ch.content);
    } else if (ch.type === 'softbreak' || ch.type === 'hardbreak') {
      pieces.push(' ');
    }
    // Skip image, html_inline, link_open/link_close, emphasis markers
  }
  return pieces.join('').replace(/\s+/g, ' ').trim();
}

function extractPlainParagraphsFromMd(mdParser, mdStr, title, { dropSummaryLabels = false } = {}) {
  const source = String(mdStr || '').trim();
  if (!source) return [];
  const tokens = mdParser.parse(source, {});
  const titleNorm = decodeHtmlEntities(String(title || '')).replace(/\s+/g, ' ').trim().toLowerCase();
  const parts = [];
  let headingDepth = 0;
  let tableDepth = 0;
  let inParagraph = false;

  for (const tok of tokens) {
    if (tok.type === 'heading_open') {
      headingDepth += 1;
      continue;
    }
    if (tok.type === 'heading_close') {
      headingDepth = Math.max(0, headingDepth - 1);
      continue;
    }
    if (tok.type === 'table_open') {
      tableDepth += 1;
      continue;
    }
    if (tok.type === 'table_close') {
      tableDepth = Math.max(0, tableDepth - 1);
      continue;
    }
    if (tok.type === 'paragraph_open') {
      inParagraph = true;
      continue;
    }
    if (tok.type === 'paragraph_close') {
      inParagraph = false;
      continue;
    }
    // Markdown-it automatically excludes fence, code_block, hr, html_block, and reference link definitions
    if (tok.type === 'inline' && inParagraph && headingDepth === 0 && tableDepth === 0) {
      const plain = extractInlineVisibleText(tok);
      if (!plain) continue;
      if (/^(?:发布日期\s*[：:]|Published\s*:)/i.test(plain)) continue;
      if (titleNorm && plain.toLowerCase() === titleNorm) continue;
      if (dropSummaryLabels && /^(?:核心结论|摘要|导语|TL;DR|Key Takeaways?)\s*[：:]?$/i.test(plain)) continue;
      parts.push(plain);
    }
  }
  return parts;
}

function truncateMetaDescription(text, lang) {
  const clean = String(text || '').replace(/\s+/g, ' ').trim();
  if (!clean) return '';
  if (lang === 'en') {
    const maxLen = 160;
    const minSentence = 90;
    if (clean.length <= maxLen) return clean;
    const slice = clean.slice(0, maxLen);
    let lastEnd = -1;
    for (const m of slice.matchAll(/[.!?](?=\s|$)/g)) {
      lastEnd = m.index + 1;
    }
    if (lastEnd >= minSentence) return slice.slice(0, lastEnd).trim();
    const cut = clean.slice(0, maxLen - 3);
    const sp = cut.lastIndexOf(' ');
    const base = (sp >= 60 ? cut.slice(0, sp) : cut).replace(/[,;:\-\s]+$/, '');
    return `${base}...`;
  }
  const maxLen = 115;
  const minSentence = 60;
  if (clean.length <= maxLen) return clean;
  const slice = clean.slice(0, maxLen);
  let lastEnd = -1;
  for (const m of slice.matchAll(/[。！？；]/g)) {
    lastEnd = m.index + 1;
  }
  if (lastEnd >= minSentence) return slice.slice(0, lastEnd).trim();
  let lastClause = -1;
  for (const m of slice.slice(0, maxLen - 1).matchAll(/[，、,]/g)) {
    lastClause = m.index;
  }
  if (lastClause >= minSentence) return `${slice.slice(0, lastClause).trim()}…`;
  return `${clean.slice(0, maxLen - 1).replace(/[，、,;:\s]+$/, '')}…`;
}

function extractCleanMetaDescription({ mdParser, summaryMd, bodyMd, title, lang, explicitMeta }) {
  const manual = decodeHtmlEntities(String(explicitMeta || '')).replace(/\s+/g, ' ').trim();
  if (manual) return truncateMetaDescription(manual, lang);

  const summaryParts = extractPlainParagraphsFromMd(mdParser, summaryMd, title, { dropSummaryLabels: true });
  const joiner = lang === 'en' ? ' ' : '';
  const minTarget = lang === 'en' ? 80 : 50;
  let combined = summaryParts.join(joiner).trim();
  if (combined.length < minTarget) {
    const bodyParts = extractPlainParagraphsFromMd(mdParser, bodyMd, title);
    for (const part of bodyParts) {
      if (combined && combined.includes(part)) continue;
      combined = combined ? `${combined}${joiner || ' '}${part}` : part;
      if (combined.length >= (lang === 'en' ? 180 : 130)) break;
    }
  }
  return truncateMetaDescription(combined || title, lang);
}

function extractSpecialBlocks(md) {
  const lines = md.split(/\r?\n/);
  const kept = [];
  const blocks = { SUMMARY: [], 'HERO-CTA': [], CTA: [] };
  let active = null;
  for (const line of lines) {
    const startMatch = !active && line.match(/^\s*>\s*\[!(SUMMARY|HERO-CTA|CTA)\]\s*$/i);
    if (startMatch) {
      active = startMatch[1].toUpperCase();
      continue;
    }
    if (active) {
      if (/^\s*>/.test(line)) {
        blocks[active].push(line.replace(/^\s*>\s?/, ''));
        continue;
      }
      active = null;
    }
    kept.push(line);
  }
  return {
    bodyMd: kept.join('\n'),
    summaryMd: blocks.SUMMARY.join('\n').trim(),
    heroCtaMd: blocks['HERO-CTA'].join('\n').trim(),
    ctaMd: blocks.CTA.join('\n').trim(),
  };
}

function buildTokenizedCss(profile, lang) {
  const t = profile.theme;
  const p = `.${t.container_class}`;
  const fontStack = t.fonts_by_lang?.[lang] || t.fonts_by_lang?.zh || 'system-ui, -apple-system, sans-serif';
  return `
${p} {
  --gf-bg: ${t.bg};
  --gf-surface: ${t.surface};
  --gf-tint: ${t.tint};
  --gf-ink: ${t.ink};
  --gf-muted: ${t.muted};
  --gf-border: ${t.border};
  --gf-accent: ${t.accent};
  --gf-cta-bg: ${t.cta_bg};
  --gf-cta-ink: ${t.cta_ink};
  --gf-cta-btn-bg: ${t.cta_btn_bg};
  --gf-cta-btn-ink: ${t.cta_btn_ink};
  background-color: var(--gf-bg);
  color: var(--gf-ink);
  font-family: ${fontStack};
  font-size: 16px;
  line-height: 1.76;
  box-sizing: border-box;
  width: 100%;
  overflow-x: clip;
  padding: 38px 22px 58px;
}
${p} *, ${p} *::before, ${p} *::after { box-sizing: border-box; }
${p} .gf-inner { max-width: ${t.max_width_px}px; margin: 0 auto; }
${p} .gf-layout-grid { display: grid; grid-template-columns: minmax(0, 1fr) 280px; gap: 44px; align-items: start; }
${p} .gf-main { min-width: 0; }
${p} .gf-sidebar { position: sticky; top: 24px; min-width: 0; }
${p} .gf-header { padding-bottom: 20px; border-bottom: 1px solid var(--gf-border); margin-bottom: 24px; }
${p} .gf-kicker { display: inline-block; font-size: 12px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: var(--gf-accent); margin: 0 0 10px; }
${p} .gf-title { font-size: 32px; font-weight: 700; line-height: 1.28; letter-spacing: -0.015em; color: var(--gf-ink); margin: 0 0 14px; }
${p} .gf-meta { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px 18px; font-size: 13.5px; color: var(--gf-muted); margin: 0; }
${p} .gf-summary-card { background: var(--gf-tint); border: 1px solid var(--gf-border); border-radius: 12px; padding: 18px 22px; margin: 0 0 22px; box-shadow: 0 2px 10px rgba(17, 24, 39, 0.05); font-size: 15.5px; line-height: 1.7; color: var(--gf-ink); }
${p} .gf-summary-card p:last-child { margin-bottom: 0; }
${p} .gf-hero-cta { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin: 0 0 28px; }
${p} .gf-pill-primary { display: inline-block; padding: 10px 24px; border-radius: 999px; background: var(--gf-cta-btn-bg); color: var(--gf-cta-btn-ink); font-size: 14.5px; font-weight: 600; text-decoration: none; border: 1.5px solid var(--gf-cta-btn-bg); }
${p} .gf-pill-outline { display: inline-block; padding: 10px 24px; border-radius: 999px; background: var(--gf-surface); color: var(--gf-accent); font-size: 14.5px; font-weight: 600; text-decoration: none; border: 1.5px solid var(--gf-accent); }
${p} .gf-toc { background: var(--gf-tint); border: 1px solid var(--gf-border); border-radius: 12px; padding: 18px 22px; margin: 0 0 28px; }
${p} .gf-sidebar .gf-toc { background: var(--gf-surface); margin: 0; padding: 18px 20px; box-shadow: 0 2px 10px rgba(17, 24, 39, 0.04); }
${p} .gf-toc-title { font-size: 14px; font-weight: 700; color: var(--gf-ink); margin: 0 0 12px; padding-bottom: 8px; border-bottom: 1px solid var(--gf-border); }
${p} .gf-toc ol { margin: 0; padding-left: 18px; display: grid; gap: 8px; font-size: 13.5px; line-height: 1.48; }
${p} .gf-sidebar .gf-toc ol { list-style: disc; }
${p} .gf-toc a { color: var(--gf-ink); text-decoration: none; border-bottom: 1px solid transparent; }
${p} .gf-toc a:hover { color: var(--gf-accent); border-bottom-color: var(--gf-accent); }
${p} h2 { font-size: 23.5px; font-weight: 700; line-height: 1.36; color: var(--gf-ink); margin: 38px 0 14px; padding-bottom: 8px; border-bottom: 1px solid var(--gf-border); scroll-margin-top: 24px; }
${p} h3 { font-size: 18.5px; font-weight: 700; line-height: 1.42; color: var(--gf-ink); margin: 26px 0 10px; scroll-margin-top: 24px; }
${p} p { margin: 0 0 16px; }
${p} ul, ${p} ol { margin: 0 0 18px; padding-left: 22px; }
${p} li { margin-bottom: 8px; }
${p} a { color: var(--gf-ink); text-decoration: underline; text-decoration-color: var(--gf-accent); text-decoration-thickness: 2px; text-underline-offset: 3px; }
${p} strong { font-weight: 700; }
${p} blockquote { margin: 22px 0; padding: 15px 20px; background: var(--gf-tint); border-left: 4px solid var(--gf-accent); border-radius: 0 8px 8px 0; color: var(--gf-ink); }
${p} blockquote p:last-child { margin-bottom: 0; }
${p} code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.9em; background: var(--gf-tint); padding: 2px 6px; border-radius: 4px; }
${p} figure { margin: 26px 0; padding: 0; }
${p} figure img { display: block; max-width: 100%; height: auto; margin: 0 auto; border-radius: 10px; border: 1px solid var(--gf-border); background: var(--gf-surface); }
${p} figcaption { margin-top: 10px; font-size: 13.5px; line-height: 1.55; color: var(--gf-muted); text-align: center; }
${p} .gf-table-wrap { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; margin: 22px 0; border: 1px solid var(--gf-border); border-radius: 10px; background: var(--gf-surface); }
${p} table { width: 100%; border-collapse: collapse; min-width: 540px; font-size: 14.5px; line-height: 1.58; }
${p} th { background: var(--gf-tint); color: var(--gf-ink); font-weight: 700; text-align: left; padding: 11px 14px; border-bottom: 1px solid var(--gf-border); border-right: 1px solid var(--gf-border); }
${p} td { padding: 11px 14px; border-bottom: 1px solid var(--gf-border); border-right: 1px solid var(--gf-border); vertical-align: top; }
${p} th:last-child, ${p} td:last-child { border-right: none; }
${p} tr:last-child td { border-bottom: none; }
${p} .gf-cta { margin-top: 42px; padding: 26px 24px; background: var(--gf-cta-bg); color: var(--gf-cta-ink); border: 1px solid var(--gf-border); border-radius: 12px; }
${p} .gf-cta h2, ${p} .gf-cta h3 { margin: 0 0 10px; padding: 0; border: none; font-size: 20.5px; color: var(--gf-cta-ink); }
${p} .gf-cta p { margin: 0 0 16px; color: var(--gf-cta-ink); opacity: 0.92; }
${p} .gf-cta-actions { display: flex; flex-wrap: wrap; gap: 14px; align-items: center; }
${p} .gf-cta-btn { display: inline-block; padding: 11px 24px; background: var(--gf-cta-btn-bg); color: var(--gf-cta-btn-ink); font-weight: 700; text-decoration: none; border-radius: 999px; }
${p} .gf-cta-link { color: var(--gf-cta-ink); font-weight: 600; text-decoration: underline; text-decoration-color: var(--gf-accent); }
${p} .gf-placeholder { border: 2px dashed var(--gf-accent); background: var(--gf-tint); border-radius: 10px; padding: 22px; margin: 24px 0; color: var(--gf-ink); }
@media (max-width: 960px) {
  ${p} .gf-layout-grid { grid-template-columns: 1fr; gap: 20px; }
  ${p} .gf-sidebar { position: static; order: -1; }
}
@media (max-width: 680px) {
  ${p} { padding: 24px 16px 42px; font-size: 15.5px; }
  ${p} .gf-title { font-size: 24.5px; }
  ${p} h2 { font-size: 20px; margin-top: 30px; }
  ${p} h3 { font-size: 17px; }
  ${p} .gf-cta { padding: 20px 18px; }
}
`.trim();
}

async function encodeImageToWebp(filePath, tier, maxEdgeCap = 2000) {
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
    const cap = Math.min(tier.maxEdge, maxEdgeCap);
    pipeline = sharp(rawBuf)
      .rotate()
      .resize({ width: cap, height: cap, fit: 'inside', withoutEnlargement: true })
      .webp({ quality: tier.photoQ });
  }
  const outBuf = await pipeline.toBuffer();
  const outMeta = await sharp(outBuf).metadata();
  const b64 = outBuf.toString('base64');
  return {
    inputSha256: crypto.createHash('sha256').update(rawBuf).digest('hex'),
    buffer: outBuf,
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

function renderHeroCtaHtml(heroCtaMd) {
  if (!heroCtaMd) return '';
  const links = [];
  for (const l of heroCtaMd.split(/\r?\n/).filter(Boolean)) {
    const m = l.match(/^\s*[-*]?\s*\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)\s*$/);
    if (m) links.push({ label: m[1].trim(), href: m[2].trim() });
  }
  if (!links.length) return '';
  return `<div class="gf-hero-cta">${links
    .map((lnk, idx) => `<a class="${idx === 0 ? 'gf-pill-primary' : 'gf-pill-outline'}" href="${escapeHtml(lnk.href)}">${escapeHtml(lnk.label)}</a>`)
    .join('')}</div>`;
}

function renderCtaHtml(ctaMd, mdParser) {
  if (!ctaMd) return '';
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
    ? `<div class="gf-cta-actions">${links
        .map((lnk, idx) => `<a class="${idx === 0 ? 'gf-cta-btn' : 'gf-cta-link'}" href="${escapeHtml(lnk.href)}">${escapeHtml(lnk.label)}</a>`)
        .join('')}</div>`
    : '';
  return `<section class="gf-cta">\n${innerHtml}\n${actionsHtml}\n</section>`;
}

function extractImageSlots(tokens) {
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
      const rawSrc = imgTok.attrGet('src') || '';
      let src = rawSrc;
      try {
        src = decodeURIComponent(rawSrc);
      } catch {}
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
  return imageSlots;
}

async function compileOneLanguage({ articleDir, state, profile, manifest, manifestShaSnapshot, lang, mode, tier, outDir }) {
  const wrapClass = profile.theme.container_class;
  const draftPath = path.join(articleDir, `draft.${lang}.md`);
  if (!fs.existsSync(draftPath)) {
    throw new Error(`Draft markdown missing: ${draftPath}`);
  }
  const rawMd = fs.readFileSync(draftPath, 'utf8');
  const draftShaSnapshot = sha256Text(rawMd);
  const manifestFile = path.join(articleDir, 'assets', 'manifest.json');
  const svgHashesSnapshot = {};
  const rasterHashesSnapshot = {};
  const { bodyMd, summaryMd, heroCtaMd, ctaMd } = extractSpecialBlocks(stripLeadingH1(rawMd));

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
  md.renderer.rules.table_open = (t, idx, opt, env, self) => `<div class="gf-table-wrap">${defaultTableOpen(t, idx, opt, env, self)}`;
  md.renderer.rules.table_close = (t, idx, opt, env, self) => `${defaultTableClose(t, idx, opt, env, self)}</div>`;

  const imageSlots = extractImageSlots(tokens);

  md.renderer.rules.html_block = (t, idx) => {
    const content = t[idx].content;
    if (/^@@IMG_SLOT_\d+@@$/.test(content)) return `\n${content}\n`;
    return escapeHtml(content);
  };

  let renderedBody = md.renderer.render(tokens, md.options, {});
  const maxEdgeCap = Math.min(profile.cms_constraints.max_image_edge || 1800, 2000);

  const assetStats = [];
  const missingFiles = [];

  for (const slot of imageSlots) {
    const entry = findManifestEntry(manifest, slot.src);
    let relPath = slot.src;
    if (entry && lang === 'en' && entry.file_en) relPath = `assets/${entry.file_en}`;
    else if (!relPath.startsWith('assets/') && entry?.file) relPath = `assets/${entry.file}`;
    const fullPath = safeResolveAsset(articleDir, relPath);
    const altText = slot.alt || (lang === 'en' ? entry?.alt_en : entry?.alt_zh) || entry?.alt_zh || '';
    const captionText = slot.caption || (lang === 'en' ? entry?.caption_en : entry?.caption_zh) || '';

    let replacementHtml = '';
    if (fs.existsSync(fullPath)) {
      const normalizedRel = path.relative(articleDir, fullPath).split(path.sep).join('/');
      const encoded = await encodeImageToWebp(fullPath, tier, maxEdgeCap);
      const hashes = encoded.wasSvg ? svgHashesSnapshot : rasterHashesSnapshot;
      if (hashes[normalizedRel] && hashes[normalizedRel] !== encoded.inputSha256) {
        throw new Error(`BUILD_INPUT_CHANGED_MID_BUILD (${lang}): ${normalizedRel}`);
      }
      hashes[normalizedRel] = encoded.inputSha256;
      assetStats.push({
        slot: slot.slotIndex,
        file: path.relative(articleDir, fullPath),
        alt: altText,
        width: encoded.width,
        height: encoded.height,
        origWidth: encoded.origWidth,
        origHeight: encoded.origHeight,
        origBytes: encoded.origBytes,
        webpBytes: encoded.webpBytes,
        b64Bytes: encoded.b64Bytes,
        wasSvg: encoded.wasSvg,
      });
      const capHtml = captionText ? `<figcaption>${escapeHtml(captionText)}</figcaption>` : '';
      replacementHtml = `<figure><img src="${encoded.dataUri}" alt="${escapeHtml(altText)}" width="${encoded.width}" height="${encoded.height}" loading="lazy" decoding="async">${capHtml}</figure>`;
    } else {
      missingFiles.push(path.relative(articleDir, fullPath));
      if (mode === 'preview') {
        const brief = entry?.shooting_brief || '待补充实拍或设计配图';
        const roleTag = entry?.role === 'cover' ? ' [首图/封面]' : '';
        replacementHtml = `<div class="gf-placeholder"><strong>[待补充配图${roleTag}] ${escapeHtml(path.basename(fullPath))}</strong><br>建议放置路径：<code>${escapeHtml(relPath)}</code><br>Alt：${escapeHtml(altText)}<br>要求：${escapeHtml(brief)}</div>`;
      }
    }
    renderedBody = renderedBody.replace(`@@IMG_SLOT_${slot.slotIndex}@@`, replacementHtml);
  }

  if (mode === 'dist') {
    if (missingFiles.length > 0) {
      throw new Error(`Missing required image asset(s) for dist build (${lang}): ${missingFiles.join(', ')}`);
    }
    if (profile.cms_constraints.require_cover_image && assetStats.length < 1) {
      throw new Error(`At least 1 real body image is required for dist build (${lang}).`);
    }
  }

  const title = state.titles?.[lang] || state.titles?.zh || state.titles?.en || state.slug;
  const explicitMetaDescription = String(state.meta_descriptions?.[lang] || '').trim();
  const metaDescription = extractCleanMetaDescription({
    mdParser: md,
    summaryMd,
    bodyMd,
    title,
    lang,
    explicitMeta: explicitMetaDescription,
  });
  const kicker = state.kickers?.[lang] || profile.default_kickers?.[lang] || '';
  const author = state.authors?.[lang] || profile.authors?.[lang] || profile.name;
  const metaExtra = state.meta_extra?.[lang] || '';
  const pubDate = state.publish_date;
  const dateLabel = lang === 'en' ? 'Published: ' : '发布日期：';
  const tocTitle = lang === 'en' ? 'In This Guide' : '本文目录';

  const tocHtml = toc.length >= 3
    ? `<nav class="gf-toc" aria-label="${escapeHtml(tocTitle)}"><p class="gf-toc-title">${escapeHtml(tocTitle)}</p><ol>${toc
        .map((item) => `<li><a href="#${item.id}">${escapeHtml(item.title)}</a></li>`)
        .join('')}</ol></nav>`
    : '';

  const summaryHtml = summaryMd ? `<div class="gf-summary-card">\n${md.render(summaryMd)}</div>` : '';
  const heroCtaHtml = renderHeroCtaHtml(heroCtaMd);
  const ctaHtml = renderCtaHtml(ctaMd, md);
  const htmlLang = lang === 'en' ? 'en' : 'zh-CN';
  const css = buildTokenizedCss(profile, lang);
  const useSidebar = profile.theme.layout === 'sidebar-toc' && Boolean(tocHtml);

  const metaItems = [
    `<span>${dateLabel}<time datetime="${escapeHtml(pubDate)}">${escapeHtml(formatDate(pubDate, lang))}</time></span>`,
    author ? `<span>${escapeHtml(author)}</span>` : '',
    metaExtra ? `<span>${escapeHtml(metaExtra)}</span>` : '',
  ].filter(Boolean).join('\n      ');

  const headerHtml = `<header class="gf-header">
    ${kicker ? `<p class="gf-kicker">${escapeHtml(kicker)}</p>` : ''}
    <h1 class="gf-title">${escapeHtml(title)}</h1>
    <p class="gf-meta">
      ${metaItems}
    </p>
  </header>`;

  const innerContent = useSidebar
    ? `<div class="gf-layout-grid">
    <div class="gf-main">
      ${headerHtml}
      ${summaryHtml}
      ${heroCtaHtml}
      ${renderedBody}
      ${ctaHtml}
    </div>
    <aside class="gf-sidebar">
      ${tocHtml}
    </aside>
  </div>`
    : `${headerHtml}
  ${summaryHtml}
  ${heroCtaHtml}
  ${tocHtml}
  ${renderedBody}
  ${ctaHtml}`;

  const html = `<!doctype html>
<html lang="${htmlLang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(title)}</title>
${metaDescription ? `<meta name="description" content="${escapeHtml(metaDescription)}">\n` : ''}</head>
<body>
<article class="${wrapClass}">
<style>
${css}
</style>
<div class="gf-inner">
  ${innerContent}
</div>
</article>
</body>
</html>
`;

  if (sha256File(draftPath) !== draftShaSnapshot) {
    throw new Error(`BUILD_INPUT_CHANGED_MID_BUILD (${lang}): draft.${lang}.md changed during compilation; re-run build_html.mjs.`);
  }
  if (sha256File(manifestFile) !== manifestShaSnapshot) {
    throw new Error(`BUILD_INPUT_CHANGED_MID_BUILD (${lang}): assets/manifest.json changed during compilation; re-run build_html.mjs.`);
  }

  return {
    html,
    html_sha256: sha256Text(html),
    bytes: Buffer.byteLength(html, 'utf8'),
    assetStats,
    missingFiles,
    tocCount: toc.length,
    metaDescription,
    inputs: {
      draft_sha256: draftShaSnapshot,
      manifest_sha256: manifestShaSnapshot,
      svg_hashes: svgHashesSnapshot,
      raster_hashes: rasterHashesSnapshot,
      title,
      explicit_meta_description: explicitMetaDescription,
      publish_date: pubDate,
      slug: state.slug,
    },
  };
}

async function main() {
  if (process.argv[2] === '--inspect-markdown') {
    const raw = stripLeadingH1(fs.readFileSync(0, 'utf8'));
    const { bodyMd } = extractSpecialBlocks(raw);
    const md = new MarkdownIt({ html: false, linkify: false, typographer: false });
    const hrefs = md.parse(raw, {}).flatMap(token => token.children || [])
      .filter(token => token.type === 'link_open').map(token => token.attrGet('href'));
    console.log(JSON.stringify({ images: extractImageSlots(md.parse(bodyMd, {})), hrefs }));
    return;
  }
  const args = parseArgs(process.argv);
  const articleDir = fs.realpathSync(path.resolve(args.articleDir));
  const state = JSON.parse(fs.readFileSync(path.join(articleDir, 'state.json'), 'utf8'));
  const profile = resolveProfile(state, articleDir, args.profilePath);
  const manifestPath = path.join(articleDir, 'assets', 'manifest.json');
  const manifestRaw = fs.existsSync(manifestPath) ? fs.readFileSync(manifestPath, 'utf8') : null;
  const manifestShaSnapshot = manifestRaw !== null ? sha256Text(manifestRaw) : null;
  const manifest = manifestRaw !== null ? JSON.parse(manifestRaw) : { images: [] };
  const langs = args.langs || state.languages || profile.languages || ['zh'];

  const tiers = [
    { name: 'high', maxEdge: 1800, photoQ: 84, svgMax: 1600, svgQ: 86 },
    { name: 'balanced', maxEdge: 1600, photoQ: 80, svgMax: 1500, svgQ: 82 },
    { name: 'compact', maxEdge: 1400, photoQ: 76, svgMax: 1400, svgQ: 78 },
    { name: 'tight', maxEdge: 1200, photoQ: 74, svgMax: 1280, svgQ: 76 },
  ];
  const safeBudget = profile.cms_constraints.safe_budget_bytes || 1_900_000;

  const outDir = path.join(articleDir, args.mode === 'preview' ? 'preview' : 'dist');
  fs.mkdirSync(outDir, { recursive: true });

  const buildReport = {
    mode: args.mode,
    site: profile.id,
    output_format: profile.output_format,
    slug: state.slug,
    outputs: [],
  };

  for (const lang of langs) {
    let chosen = null;
    let chosenTier = null;
    for (const tier of tiers) {
      const attempt = await compileOneLanguage({ articleDir, state, profile, manifest, manifestShaSnapshot, lang, mode: args.mode, tier, outDir });
      chosen = attempt;
      chosenTier = tier.name;
      if (attempt.bytes <= safeBudget || args.mode === 'preview') break;
    }
    const htmlFilename = args.mode === 'preview' ? `preview-${lang}.html` : `${state.slug}-${lang}.html`;
    const htmlOutPath = path.join(outDir, htmlFilename);
    fs.writeFileSync(htmlOutPath, chosen.html, 'utf8');

    buildReport.outputs.push({
      lang,
      file: htmlOutPath,
      html_sha256: chosen.html_sha256,
      tier: chosenTier,
      bytes: chosen.bytes,
      mib: Number((chosen.bytes / (1024 * 1024)).toFixed(3)),
      tocCount: chosen.tocCount,
      meta_description: chosen.metaDescription,
      imageCount: chosen.assetStats.length,
      missingFiles: chosen.missingFiles,
      inputs: chosen.inputs,
      assets: chosen.assetStats,
    });
  }

  if (args.mode === 'preview') {
    const links = buildReport.outputs
      .map((o) => `<li><a href="${path.basename(o.file)}">${o.lang.toUpperCase()} 预览页（${o.mib} MiB，已就位图片 ${o.imageCount} 张，待补 ${o.missingFiles.length} 张）</a></li>`)
      .join('\n');
    const title0 = state.titles?.zh || state.titles?.en || state.slug;
    const indexHtml = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>Preview: ${escapeHtml(state.slug)}</title><style>body{font-family:system-ui,sans-serif;max-width:720px;margin:40px auto;padding:0 20px;line-height:1.7;background:#faf8f3;color:#222}a{color:#84592E}</style></head><body><h1>GEO 文章预览：${escapeHtml(title0)}</h1><p>Profile：<code>${escapeHtml(profile.id)}</code> ｜ 发布日期：<code>${escapeHtml(state.publish_date)}</code></p><ul>${links}</ul><p>配图说明见：<code>../assets/image-brief.md</code></p></body></html>`;
    fs.writeFileSync(path.join(outDir, 'index.html'), indexHtml, 'utf8');
  }

  fs.writeFileSync(path.join(outDir, 'build-manifest.json'), JSON.stringify(buildReport, null, 2) + '\n', 'utf8');
  console.log(JSON.stringify(buildReport, null, 2));
}

main().catch((err) => {
  console.error(`ERROR: ${err.message}`);
  process.exit(1);
});
