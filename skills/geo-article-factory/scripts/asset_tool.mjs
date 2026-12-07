#!/usr/bin/env node
/**
 * Deterministic Visual Asset CLI for geo-article-factory.
 * Replaces ad-hoc `node -e sharp` scripts with 4 clean subcommands:
 *   - ingest        : Archive raw image to assets/raw/, convert to WebP, check asset-library blacklist, update manifest.json.
 *   - rasterize-svg : Render an .svg flowchart to PNG at 192 DPI for visual self-check.
 *   - library-add   : Copy vetted real photos into profiles/<site-id>/assets/ and register in asset-library.json (no symlinks).
 *   - library-block : Add a filename (e.g., AI-rendered fake photo / old collage) to blocked_files in asset-library.json.
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const IMAGE_EXTS = new Set(['.jpg', '.jpeg', '.png', '.webp', '.gif', '.jfif']);

function loadSharp() {
  const candidates = [
    path.resolve(__dirname, '../package.json'),
    path.resolve(__dirname, '../../../package.json'),
    path.resolve(__dirname, '../../../../package.json'),
    path.resolve(process.cwd(), 'package.json'),
  ];
  if (process.env.GEO_FACTORY_NODE_PKG) {
    candidates.unshift(path.resolve(process.env.GEO_FACTORY_NODE_PKG));
  }
  for (const pkg of candidates) {
    if (!fs.existsSync(pkg)) continue;
    try {
      return createRequire(pkg)('sharp');
    } catch {}
  }
  const skillDir = path.resolve(__dirname, '..');
  throw new Error(
    `Missing Node dependency "sharp". Install it inside the skill directory:\n  npm --prefix "${skillDir}" install --no-audit --no-fund`
  );
}

function parseFlags(argv) {
  const flags = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith('--')) {
      const k = a.slice(2);
      const next = argv[i + 1];
      if (!next || next.startsWith('--')) {
        flags[k] = true;
      } else {
        flags[k] = next;
        i += 1;
      }
    }
  }
  return flags;
}

function loadBlockedFiles(articleDir) {
  const statePath = path.join(articleDir, 'state.json');
  if (!fs.existsSync(statePath)) return new Set();
  try {
    const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
    const pid = state.profile_id || state.site;
    if (!pid) return new Set();
    const wsRoot = path.resolve(articleDir, '../..');
    const libPath = path.join(wsRoot, 'profiles', pid, 'assets', 'asset-library.json');
    if (!fs.existsSync(libPath)) return new Set();
    const lib = JSON.parse(fs.readFileSync(libPath, 'utf8'));
    return new Set((lib.blocked_files || []).map((f) => String(f).toLowerCase()));
  } catch {
    return new Set();
  }
}

async function cmdIngest(flags) {
  const articleDir = path.resolve(String(flags['article-dir'] || ''));
  const inputPath = path.resolve(String(flags.input || ''));
  const slotId = String(flags.slot || '').trim();
  if (!articleDir || !inputPath || !slotId) {
    throw new Error('Usage: asset_tool.mjs ingest --article-dir <dir> --input <file> --slot <id> [--role cover|body] [--source real_photo|ai_generated]');
  }
  if (!/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}$/.test(slotId) || slotId.includes('..')) {
    throw new Error(`Invalid --slot '${slotId}'. Use a safe identifier without path separators or '..'.`);
  }
  if (!fs.existsSync(inputPath)) {
    throw new Error(`Input file not found: ${inputPath}`);
  }
  const origName = path.basename(inputPath);
  const blocked = loadBlockedFiles(articleDir);
  if (blocked.has(origName.toLowerCase()) && !flags['allow-blocked']) {
    throw new Error(`Image '${origName}' is listed in the project asset-library blocked_files blacklist.`);
  }

  const sharp = loadSharp();
  const assetsDir = path.join(articleDir, 'assets');
  const rawDir = path.join(assetsDir, 'raw');
  fs.mkdirSync(rawDir, { recursive: true });
  const realAssetsDir = fs.realpathSync(assetsDir);

  const rawBackup = path.join(rawDir, origName);
  if (path.resolve(rawBackup) !== path.resolve(inputPath)) {
    fs.copyFileSync(inputPath, rawBackup);
  }

  const maxEdge = Number(flags['max-edge'] || 1800);
  const quality = Number(flags.quality || 84);
  const outName = String(flags['out-name'] || `${slotId}.webp`).trim();
  if (
    outName !== path.basename(outName) ||
    outName.includes('..') ||
    !/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,100}\.(?:webp|png|jpe?g)$/i.test(outName)
  ) {
    throw new Error(`Invalid --out-name '${outName}'. Must be a single safe filename inside assets/.`);
  }
  const outPath = path.resolve(realAssetsDir, outName);
  if (!outPath.startsWith(realAssetsDir + path.sep)) {
    throw new Error(`Output path escapes assets/ directory: ${outName}`);
  }
  if (fs.existsSync(outPath) && fs.lstatSync(outPath).isSymbolicLink()) {
    throw new Error(`Refusing to write through symbolic link inside assets/: ${outName}`);
  }

  const outBuf = await sharp(inputPath)
    .rotate()
    .resize({ width: maxEdge, height: maxEdge, fit: 'inside', withoutEnlargement: true })
    .webp({ quality })
    .toBuffer();
  fs.writeFileSync(outPath, outBuf);
  const meta = await sharp(outBuf).metadata();

  const manifestPath = path.join(assetsDir, 'manifest.json');
  const manifest = fs.existsSync(manifestPath)
    ? JSON.parse(fs.readFileSync(manifestPath, 'utf8'))
    : { images: [] };
  if (!Array.isArray(manifest.images)) manifest.images = [];

  const existingIdx = manifest.images.findIndex((it) => it && it.id === slotId);
  const prev = existingIdx >= 0 ? manifest.images[existingIdx] : {};
  const updated = {
    ...prev,
    id: slotId,
    file: outName,
    source: String(flags.source || prev.source || 'real_photo'),
    role: String(flags.role || prev.role || (slotId === 'cover' ? 'cover' : 'body')),
    ...(flags['alt-zh'] ? { alt_zh: String(flags['alt-zh']) } : {}),
    ...(flags['alt-en'] ? { alt_en: String(flags['alt-en']) } : {}),
    ...(flags['caption-zh'] ? { caption_zh: String(flags['caption-zh']) } : {}),
    ...(flags['caption-en'] ? { caption_en: String(flags['caption-en']) } : {}),
    raw_archive: `assets/raw/${origName}`,
  };
  if (existingIdx >= 0) manifest.images[existingIdx] = updated;
  else manifest.images.push(updated);
  fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n', 'utf8');

  console.log(JSON.stringify({
    status: 'ok',
    command: 'ingest',
    slot: slotId,
    file: outPath,
    raw_backup: rawBackup,
    width: meta.width,
    height: meta.height,
    bytes: outBuf.length,
    source: updated.source,
  }, null, 2));
}

async function cmdRasterizeSvg(flags) {
  const inputPath = path.resolve(String(flags.input || ''));
  if (!inputPath || !fs.existsSync(inputPath)) {
    throw new Error('Usage: asset_tool.mjs rasterize-svg --input <file.svg> [--output <file.png>] [--density 192]');
  }
  const sharp = loadSharp();
  const density = Number(flags.density || 192);
  const outPath = flags.output
    ? path.resolve(String(flags.output))
    : path.join(path.dirname(inputPath), `${path.basename(inputPath, path.extname(inputPath))}-check.png`);
  const buf = await sharp(inputPath, { density }).png().toBuffer();
  fs.writeFileSync(outPath, buf);
  const meta = await sharp(buf).metadata();
  console.log(JSON.stringify({
    status: 'ok',
    command: 'rasterize-svg',
    input: inputPath,
    output: outPath,
    width: meta.width,
    height: meta.height,
    bytes: buf.length,
  }, null, 2));
}

function loadOrCreateLibrary(profileDir) {
  const assetsDir = path.join(profileDir, 'assets');
  fs.mkdirSync(assetsDir, { recursive: true });
  const libPath = path.join(assetsDir, 'asset-library.json');
  let lib = { site_id: path.basename(profileDir), blocked_files: [], items: [] };
  if (fs.existsSync(libPath)) {
    lib = JSON.parse(fs.readFileSync(libPath, 'utf8'));
    if (!Array.isArray(lib.blocked_files)) lib.blocked_files = [];
    if (!Array.isArray(lib.items)) lib.items = [];
  }
  return { assetsDir, libPath, lib };
}

function cmdLibraryAdd(flags) {
  const profileDir = path.resolve(String(flags['profile-dir'] || ''));
  const inputPath = path.resolve(String(flags.input || ''));
  if (!profileDir || !inputPath || !fs.existsSync(inputPath)) {
    throw new Error('Usage: asset_tool.mjs library-add --profile-dir <profiles/id> --input <file-or-dir> [--tags a,b] [--notes "..."]');
  }
  const { assetsDir, libPath, lib } = loadOrCreateLibrary(profileDir);
  const blocked = new Set(lib.blocked_files.map((x) => String(x).toLowerCase()));
  const tags = flags.tags ? String(flags.tags).split(',').map((s) => s.trim()).filter(Boolean) : [];
  const notes = String(flags.notes || '');

  const stat = fs.statSync(inputPath);
  const files = stat.isDirectory()
    ? fs.readdirSync(inputPath).sort().map((n) => path.join(inputPath, n)).filter((p) => fs.statSync(p).isFile() && IMAGE_EXTS.has(path.extname(p).toLowerCase()))
    : [inputPath];

  const added = [];
  const skippedBlocked = [];
  for (const src of files) {
    const name = path.basename(src);
    if (blocked.has(name.toLowerCase())) {
      skippedBlocked.push(name);
      continue;
    }
    const dst = path.join(assetsDir, name);
    if (path.resolve(dst) !== path.resolve(src)) {
      fs.copyFileSync(src, dst);
    }
    const idx = lib.items.findIndex((it) => it && it.file === name);
    const record = {
      file: name,
      source: 'real_photo',
      tags: tags.length ? tags : (idx >= 0 ? lib.items[idx].tags || [] : []),
      notes: notes || (idx >= 0 ? lib.items[idx].notes || '' : ''),
      added_at: new Date().toISOString().slice(0, 19),
    };
    if (idx >= 0) lib.items[idx] = record;
    else lib.items.push(record);
    added.push(name);
  }
  fs.writeFileSync(libPath, JSON.stringify(lib, null, 2) + '\n', 'utf8');
  console.log(JSON.stringify({
    status: 'ok',
    command: 'library-add',
    library_path: libPath,
    added,
    skipped_blocked: skippedBlocked,
  }, null, 2));
}

function cmdLibraryBlock(flags) {
  const profileDir = path.resolve(String(flags['profile-dir'] || ''));
  const file = String(flags.file || '').trim();
  if (!profileDir || !file) {
    throw new Error('Usage: asset_tool.mjs library-block --profile-dir <profiles/id> --file <filename>');
  }
  const { libPath, lib } = loadOrCreateLibrary(profileDir);
  const base = path.basename(file);
  if (!lib.blocked_files.includes(base)) lib.blocked_files.push(base);
  lib.items = lib.items.filter((it) => it && it.file !== base);
  fs.writeFileSync(libPath, JSON.stringify(lib, null, 2) + '\n', 'utf8');
  console.log(JSON.stringify({
    status: 'ok',
    command: 'library-block',
    library_path: libPath,
    blocked_files: lib.blocked_files,
  }, null, 2));
}

async function main() {
  const [cmd, ...rest] = process.argv.slice(2);
  const flags = parseFlags(rest);
  if (cmd === 'ingest') return cmdIngest(flags);
  if (cmd === 'rasterize-svg') return cmdRasterizeSvg(flags);
  if (cmd === 'library-add') return cmdLibraryAdd(flags);
  if (cmd === 'library-block') return cmdLibraryBlock(flags);
  throw new Error('Unknown command. Use: ingest | rasterize-svg | library-add | library-block');
}

main().catch((err) => {
  console.error(`ERROR: ${err.message}`);
  process.exit(1);
});
