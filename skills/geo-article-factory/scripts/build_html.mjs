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
    else if (a === '--direct-assets') out.directAssets = true;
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

// Only a leading ATX heading is consumed. An H1 inside the article or a code
// sample must never silently become the title shown to an English reviewer.
function splitLeadingH1(md, source) {
  const match = /^\uFEFF?(?:[ \t]*\r?\n)* {0,3}#[ \t]+[^\r\n]*(?:\r?\n|$)/.exec(source);
  if (!match) return { leadingTitle: '', body: source };
  const heading = md.parse(match[0].replace(/^\uFEFF/, ''), {});
  return { leadingTitle: extractInlineVisibleText(heading[1]), body: source.slice(match[0].length) };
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
  font-size: 1rem;
  line-height: ${lang === 'en' ? '1.7' : '1.85'};
  box-sizing: border-box;
  width: 100%;
  padding: clamp(22px, 4%, 54px) clamp(14px, 6% - 25px, 42px) 56px;
  overflow-wrap: anywhere;
}
${p} *, ${p} *::before, ${p} *::after { box-sizing: border-box; }
${p} .gf-inner { container: gf-article / inline-size; max-width: ${t.max_width_px}px; margin: 0 auto; }
${p} .gf-header { margin-bottom: 1.25em; }
${p} .gf-kicker { display: flex; align-items: center; gap: 12px; margin: 0 0 12px; color: var(--gf-muted); font-size: .78rem; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; }
${p} .gf-kicker::before { content: ""; width: 32px; height: 2px; background: var(--gf-accent); flex: none; }
${p} .gf-title { font-size: clamp(1.65rem, 1.25rem + 2.5cqi, 3rem); font-weight: 700; line-height: 1.16; letter-spacing: ${lang === 'en' ? '-.025em' : '0'}; color: var(--gf-ink); margin: 0 0 16px; text-wrap: balance; }
${p} .gf-meta { display: flex; flex-wrap: wrap; gap: 4px 24px; font-size: .9rem; color: var(--gf-muted); margin: 0; }
${p} .gf-summary-card { background: var(--gf-tint); border-left: 3px solid var(--gf-accent); padding: .9em clamp(.8em, 3cqi, 1.2em); margin: 0 0 1.6em; }
${p} .gf-summary-card > :last-child, ${p} blockquote > :last-child, ${p} .gf-cta > :last-child { margin-bottom: 0; }
${p} .gf-hero-cta { margin-bottom: 1.5em; }
${p} .gf-cta-actions { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
${p} .gf-cta-actions a { max-width: 100%; font-size: .95rem; font-weight: 700; }
${p} .gf-pill-primary, ${p} .gf-pill-outline, ${p} .gf-cta-btn { padding: 10px 22px; border-radius: 999px; text-align: center; background: var(--gf-cta-btn-bg); color: var(--gf-cta-btn-ink); text-decoration: none; }
${p} .gf-pill-outline { background: var(--gf-surface); color: var(--gf-ink); border: 1px solid var(--gf-accent); }
${p} .gf-toc { padding: 16px 0; border-block: 1px solid var(--gf-border); margin-bottom: 1.6em; }
${p} .gf-toc-title { margin: 0 0 10px; font-size: .98rem; font-weight: 700; }
${p} .gf-toc ol { margin: 0; padding: 0; list-style: decimal-leading-zero inside; font-size: .95rem; line-height: 1.45; column-gap: 2rem; }
${p} .gf-toc li { margin: 0; break-inside: avoid; }
${p} .gf-toc li::marker { color: var(--gf-muted); font-size: .8rem; font-weight: 600; font-variant-numeric: tabular-nums; }
${p} .gf-toc a { display: inline-block; vertical-align: top; width: calc(100% - 2.5rem); margin-left: .4rem; padding-bottom: 8px; text-decoration: none; }
${p} .gf-toc a:hover { text-decoration: underline; text-decoration-color: var(--gf-accent); }
${p} .gf-main > :not(figure,.gf-table-wrap,.gf-layout-grid), ${p} .gf-lead > :not(figure) { max-width: ${lang === 'en' ? '46rem' : '43rem'}; margin-inline: auto; }
${p} h2, ${p} h3 { font-weight: 700; line-height: 1.3; color: var(--gf-ink); text-wrap: balance; scroll-margin-top: 24px; }
${p} h2 { font-size: 1.52em; margin: 1.7em 0 .6em; }
${p} h3 { font-size: 1.2em; margin: 1.4em 0 .5em; }
${p} p { margin: 0 0 1em; }
${p} ul, ${p} ol { margin: 0 0 1.2em; padding-left: 1.5em; }
${p} li { margin-bottom: .55em; }
${p} a { color: inherit; text-decoration: underline; text-decoration-color: var(--gf-accent); text-decoration-thickness: 2px; text-underline-offset: .18em; }
${p} :focus-visible { outline: 2px solid currentColor; outline-offset: 3px; }
${p} strong { font-weight: 700; }
${p} blockquote { margin: 1.4em 0; padding: .9em 1.2em; background: var(--gf-tint); border-left: 3px solid var(--gf-accent); }
${p} code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .9em; background: var(--gf-tint); padding: 2px 4px; }
${p} pre { white-space: pre-wrap; }
${p} figure { margin: 1.6em 0; padding: 0; }
${p} figure img { display: block; max-width: 100%; height: auto; margin: 0 auto; border-radius: 6px; background: var(--gf-surface); }
${p} figcaption { margin: .6em auto 0; max-width: 46rem; font-size: .92rem; line-height: 1.5; color: var(--gf-muted); text-align: center; }
${p} .gf-table-wrap { overflow-x: auto; margin: 1.6em 0; border: 1px solid var(--gf-border); border-radius: 6px; background: var(--gf-surface); }
${p} table { display: table; width: 100%; border-collapse: collapse; margin: 0; font-size: .94em; line-height: 1.55; }
${p} th, ${p} td { padding: .8em clamp(.35em, 1.5cqi, 1em); vertical-align: top; min-width: 7em; overflow-wrap: break-word; text-align: left; border: 1px solid var(--gf-border); }
${p} th { background: var(--gf-tint); font-weight: 700; }
${p} .gf-cta { margin-top: 2.4em; padding: 1.4em; background: var(--gf-cta-bg); color: var(--gf-cta-ink); border-radius: 8px; }
${p} .gf-cta h2, ${p} .gf-cta h3 { margin: 0 0 .5em; font-size: 1.25em; color: inherit; }
${p} .gf-cta a:not(.gf-cta-btn) { font-weight: 700; text-decoration-color: currentColor; }
${p} .gf-placeholder { border: 2px dashed var(--gf-accent); background: var(--gf-tint); border-radius: 10px; padding: 22px; margin: 24px 0; }
@container gf-article (min-width: 40rem) {
  ${p} .gf-headline, ${p} .gf-main { font-size: 1.125rem; }
  ${p} .gf-summary-card { font-size: 1.08em; }
  ${p} .gf-toc ol { column-count: 2; }
}
@container gf-article (min-width: 54rem) {
  ${p} .gf-layout-grid { display: grid; grid-template-columns: minmax(0, 1fr) 27%; column-gap: 5%; align-items: start; }
  ${p} .gf-layout-grid > .gf-headline { grid-column: 1; }
  ${p} .gf-layout-grid .gf-title { font-size: clamp(2rem, 3.5cqi, 2.6rem); }
  ${p} .gf-layout-grid > .gf-sidebar { grid-column: 2; grid-row: 1 / span 2; position: sticky; top: 24px; max-height: calc(100vh - 48px); overflow: auto; }
  ${p} .gf-sidebar .gf-toc { margin: 0; border-top: 2px solid var(--gf-accent); padding: 14px 4px; }
  ${p} .gf-sidebar .gf-toc ol { column-count: 1; }
  ${p} .gf-sidebar .gf-toc a { padding-block: 6px; }
  ${p} .gf-sidebar .gf-toc li::marker { line-height: 2.6; }
  ${p} .gf-layout-grid > .gf-main, ${p} .gf-lead { grid-column: 1; min-width: 0; }
  ${p} .gf-layout-grid > .gf-main > *, ${p} .gf-layout-grid > .gf-lead > * { margin-inline: 0; }
  ${p} .gf-layout-grid > .gf-main > :first-child, ${p} .gf-lead > :first-child { margin-top: 0; }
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

  const meta = await sharp(rawBuf).metadata();
  if ((meta.format === 'svg') !== (ext === '.svg')) {
    throw new Error(`SVG content and file extension disagree: ${path.basename(filePath)}`);
  }
  if (ext === '.svg') {
    pipeline = sharp(rawBuf, { density: 192 })
      .resize({ width: tier.svgMax, height: tier.svgMax, fit: 'inside', withoutEnlargement: true })
      .webp({ quality: tier.svgQ });
  } else {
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

// A button can replace a whole link paragraph or a flat list of links.
// Leave descriptions, mixed lists and nested blocks to Markdown-it.
function standaloneLinks(block) {
  const first = block[0].type;
  if (first === 'bullet_list_open' || first === 'ordered_list_open') {
    const items = block.slice(1, -1);
    if (items.some(t => t.type !== 'inline' && t.tag !== 'li' && t.tag !== 'p')) return [];
    if (items.some((t, i) => t.type === 'list_item_open' && items[i + 1].type !== 'paragraph_open')) return [];
  } else if (first !== 'paragraph_open') {
    return [];
  }

  const links = [];
  for (const t of block) {
    if (t.type !== 'inline') continue;
    const children = t.children;
    let i = 0;
    while (i < children.length) {
      const start = i;
      if (children[i].type !== 'link_open' || !/^https?:\/\//i.test(children[i].attrGet('href'))) return [];
      while (i < children.length && children[i].type !== 'link_close') i++;
      links.push(children.slice(start, i + 1));
      i++;
      if (i === children.length) break;
      if (!['softbreak', 'hardbreak'].includes(children[i].type)) return [];
      i++;
    }
  }
  return links;
}

function renderSpecialBlock(source, md, kind) {
  if (!source) return '';
  // Parse once so reference definitions resolve across the whole block.
  const env = {};
  const tokens = md.parse(source, env);
  if (tokens.some(t => t.children?.some(c => c.type === 'image'))) {
    throw new Error(`[!${kind}] does not support images. Place each image in a standalone paragraph in the article body.`);
  }
  const render = block => md.renderer.render(block, md.options, env);
  if (kind === 'SUMMARY') return `<div class="gf-summary-card">\n${render(tokens)}</div>`;

  const hero = kind === 'HERO-CTA';
  const classes = hero ? ['gf-pill-primary', 'gf-pill-outline'] : ['gf-cta-btn', 'gf-cta-link'];
  const parts = [];
  let primary = true;
  let start = 0;
  for (let i = 0; i < tokens.length; i++) {
    if (tokens[i].level !== 0 || tokens[i].nesting === 1) continue;
    const block = tokens.slice(start, i + 1);
    start = i + 1;
    const links = standaloneLinks(block);
    if (!links.length) {
      parts.push(render(block));
      continue;
    }
    const actions = links.map(link => {
      link[0].attrSet('class', primary ? classes[0] : classes[1]);
      primary = false;
      return md.renderer.renderInline(link, md.options, env);
    });
    parts.push(`<div class="gf-cta-actions">${actions.join('\n')}</div>`);
  }
  const tag = hero ? 'div' : 'section';
  return `<${tag} class="${hero ? 'gf-hero-cta' : 'gf-cta'}">\n${parts.join('\n')}\n</${tag}>`;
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
      const slot = { src, rawSrc, alt, caption, slotIndex };
      imageSlots.push(slot);
      tokens[i].type = 'gf_figure';
      tokens[i].meta = slot;
      tokens.splice(i + 1, 2);
    }
  }
  return imageSlots;
}

async function compileOneLanguage({ articleDir, state, profile, manifest, manifestShaSnapshot, directAssets, lang, mode, tier, outDir }) {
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
  const md = new MarkdownIt({ html: false, linkify: false, typographer: false });
  const { leadingTitle, body } = splitLeadingH1(md, rawMd);
  const title = String(state.titles?.[lang] || '').trim() ||
    (lang === 'en' ? leadingTitle : state.titles?.zh || state.titles?.en || state.slug);
  if (!title) throw new Error('Missing English title. Set --en-title or start draft.en.md with # Title.');
  const { bodyMd, summaryMd, heroCtaMd, ctaMd } = extractSpecialBlocks(body);
  const tokens = md.parse(bodyMd, {});

  const toc = [];
  let h2Idx = 0;
  let h3Idx = 0;
  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i];
    if (t.type === 'heading_open' && (t.tag === 'h2' || t.tag === 'h3')) {
      const inline = tokens[i + 1];
      const titleText = extractInlineVisibleText(inline) || inline?.content.trim() || '';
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

  const tableLabel = lang === 'en' ? 'Data table' : '数据表格';
  const defaultTableOpen = md.renderer.rules.table_open || ((t, idx, opt, env, self) => self.renderToken(t, idx, opt));
  const defaultTableClose = md.renderer.rules.table_close || ((t, idx, opt, env, self) => self.renderToken(t, idx, opt));
  md.renderer.rules.table_open = (t, idx, opt, env, self) => `<div class="gf-table-wrap" tabindex="0" role="region" aria-label="${tableLabel}">${defaultTableOpen(t, idx, opt, env, self)}`;
  md.renderer.rules.table_close = (t, idx, opt, env, self) => `${defaultTableClose(t, idx, opt, env, self)}</div>\n`;
  md.renderer.rules.th_open = (t, idx, opt, env, self) => {
    t[idx].attrSet('scope', 'col');
    return self.renderToken(t, idx, opt);
  };

  const imageSlots = extractImageSlots(tokens);

  md.renderer.rules.gf_figure = (t, idx) => `${t[idx].meta.html}\n`;
  md.renderer.rules.html_block = (t, idx) => escapeHtml(t[idx].content);
  const maxEdgeCap = Math.min(profile.cms_constraints.max_image_edge || 1800, 2000);

  const assetStats = [];
  const missingFiles = [];

  for (const slot of imageSlots) {
    const entry = directAssets ? null : findManifestEntry(manifest, slot.src);
    let relPath = directAssets ? directAssets.get(slot.src) : slot.src;
    if (directAssets && !relPath) throw new Error(`Unstaged Markdown image: ${slot.src}`);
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
    slot.html = replacementHtml;
    slot.wide = entry?.role === 'diagram' || (entry?.role !== 'cover' && path.extname(fullPath).toLowerCase() === '.svg');
  }

  if (mode === 'dist') {
    if (missingFiles.length > 0) {
      throw new Error(`Missing required image asset(s) for dist build (${lang}): ${missingFiles.join(', ')}`);
    }
    if (profile.cms_constraints.require_cover_image && assetStats.length < 1) {
      throw new Error(`At least 1 real body image is required for dist build (${lang}).`);
    }
  }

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
        .join('\n')}</ol></nav>`
    : '';

  const summaryHtml = renderSpecialBlock(summaryMd, md, 'SUMMARY');
  const heroCtaHtml = renderSpecialBlock(heroCtaMd, md, 'HERO-CTA');
  const ctaHtml = renderSpecialBlock(ctaMd, md, 'CTA');
  const htmlLang = lang === 'en' ? 'en' : 'zh-CN';
  const css = buildTokenizedCss(profile, lang);

  const metaItems = [
    mode === 'preview' && !pubDate
      ? `<span>${lang === 'en' ? 'Editorial preview' : '预览稿'}</span>`
      : `<span>${dateLabel}<time datetime="${escapeHtml(pubDate)}">${escapeHtml(formatDate(pubDate, lang))}</time></span>`,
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

  const headline = `<div class="gf-headline">
    ${headerHtml}
    ${summaryHtml}
    ${heroCtaHtml}
  </div>`;
  const sidebar = `<aside class="gf-sidebar">${tocHtml}</aside>`;
  const renderBody = (items) => md.renderer.render(items, md.options, {});
  const layout = profile.theme.layout;
  let innerContent;
  if (layout === 'sidebar-toc' && tocHtml) {
    innerContent = `<div class="gf-layout-grid">
      ${headline}
      ${sidebar}
      <div class="gf-main">${renderBody(tokens)}${ctaHtml}</div>
    </div>`;
  } else {
    // End the sticky rail before a full-width table or diagram. Only split
    // between top-level blocks so lists and quotations remain intact.
    const split = layout === 'adaptive' && tocHtml
      ? tokens.findIndex(t => t.level === 0 && (t.type === 'table_open' || t.type === 'gf_figure' && t.meta.wide))
      : 0;
    const intro = split === 0 ? '' : renderBody(split < 0 ? tokens : tokens.slice(0, split));
    const body = split < 0 ? '' : renderBody(tokens.slice(split));
    innerContent = `${headline}
    ${intro ? '' : tocHtml}
    <div class="gf-main">
      ${intro ? `<div class="gf-layout-grid">
        ${sidebar}
        <div class="gf-lead">${intro}</div>
      </div>` : ''}
      ${body}
      ${ctaHtml}
    </div>`;
  }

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
<div class="gf-inner gf-${layout}">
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
    const md = new MarkdownIt({ html: false, linkify: false, typographer: false });
    const { leadingTitle, body: raw } = splitLeadingH1(md, fs.readFileSync(0, 'utf8'));
    const { bodyMd, ...special } = extractSpecialBlocks(raw);
    // References are local to each independently rendered block.
    const blocks = [bodyMd, ...Object.values(special)].map(block => md.parse(block, {}));
    const hrefs = blocks.flat().flatMap(token => token.children || [])
      .filter(token => token.type === 'link_open').map(token => token.attrGet('href'));
    const images = extractImageSlots(blocks[0]);
    // extractImageSlots consumes standalone figures. Remaining images bypass asset compilation.
    const misplacedImages = blocks.flat().flatMap(token => token.children || [])
      .filter(token => token.type === 'image').map(token => token.attrGet('src'));
    console.log(JSON.stringify({ images, misplacedImages, hrefs, leadingTitle }));
    return;
  }
  const args = parseArgs(process.argv);
  const articleDir = fs.realpathSync(path.resolve(args.articleDir));
  const state = JSON.parse(fs.readFileSync(path.join(articleDir, 'state.json'), 'utf8'));
  // Only the standalone converter opts into its temporary source-to-file mapping.
  const directAssets = args.directAssets ? new Map(Object.entries(state.direct_assets)) : null;
  const profile = resolveProfile(state, articleDir, args.profilePath);
  const manifestPath = path.join(articleDir, 'assets', 'manifest.json');
  const manifestRaw = fs.existsSync(manifestPath) ? fs.readFileSync(manifestPath, 'utf8') : null;
  const manifestShaSnapshot = manifestRaw !== null ? sha256Text(manifestRaw) : null;
  const manifest = manifestRaw !== null ? JSON.parse(manifestRaw) : { images: [] };
  const requested = args.langs || state.languages || profile.languages || ['zh'];
  const langs = args.mode === 'preview' && !args.langs
    ? requested.filter(lang => fs.existsSync(path.join(articleDir, `draft.${lang}.md`)))
    : requested;
  if (!langs.length) throw new Error('Draft markdown missing: create a draft before building.');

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
      const attempt = await compileOneLanguage({ articleDir, state, profile, manifest, manifestShaSnapshot, directAssets, lang, mode: args.mode, tier, outDir });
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
