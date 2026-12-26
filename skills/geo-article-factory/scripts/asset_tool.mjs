#!/usr/bin/env node
/**
 * Deterministic Visual Asset CLI for geo-article-factory.
 * Replaces ad-hoc `node -e sharp` scripts:
 *   - prepare-upload: Validate a workbench raster and prepare it for its reserved file format.
 *   - ingest        : Fill the reserved raster in file/file_en, or create a new WebP slot.
 *   - rasterize-svg : Render an .svg flowchart to PNG at 192 DPI for visual self-check.
 *   - library-add   : Copy vetted real photos into profiles/<site-id>/assets/ and register in asset-library.json (no symlinks).
 *   - library-block : Add a filename (e.g., AI-rendered fake photo / old collage) to blocked_files in asset-library.json.
 */
import { randomUUID } from 'node:crypto';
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
      if (a.includes('=')) {
        const eq = a.indexOf('=');
        flags[a.slice(2, eq)] = a.slice(eq + 1);
        continue;
      }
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

function rasterFormat(name) {
  const ext = path.extname(name).toLowerCase();
  if (!IMAGE_EXTS.has(ext)) throw new Error('Unsupported raster format');
  return ['.jpg', '.jpeg', '.jfif'].includes(ext) ? 'jpeg' : ext.slice(1);
}

function encodeRaster(image, format, quality) {
  return image.toFormat(format, ['webp', 'jpeg'].includes(format) ? { quality } : {}).toBuffer();
}

// Only handles scratch files. The workbench owns archiving and atomic replacement.
async function cmdPrepareUpload({ input, output }) {
  const from = rasterFormat(input);
  const to = rasterFormat(output);
  const sharp = loadSharp();
  const raw = fs.readFileSync(input);
  const image = sharp(raw, { limitInputPixels: 64000000 });
  if ((await image.metadata()).format !== from) throw new Error('Image format differs from filename');
  if (from === to) {
    await image.stats(); // Decode before accepting, preserving original bytes and metadata.
    fs.writeFileSync(output, raw, { flag: 'wx' });
    return;
  }
  const converted = await encodeRaster(image.rotate(), to, 90);
  fs.writeFileSync(output, converted, { flag: 'wx' });
}

function commitIngest(outPath, outBuf, manifestPath, manifest, rawDir) {
  const token = randomUUID();
  const tmpImage = path.join(path.dirname(outPath), `.${token}.image.tmp`);
  const tmpManifest = path.join(path.dirname(manifestPath), `.${token}.manifest.tmp`);
  const backup = fs.existsSync(outPath) ? path.join(rawDir, `backup-${token}-${path.basename(outPath)}`) : null;
  try {
    const options = (file) => ({ flag: 'wx', mode: fs.statSync(file, { throwIfNoEntry: false })?.mode ?? 0o666 });
    fs.writeFileSync(tmpImage, outBuf, options(outPath));
    fs.writeFileSync(tmpManifest, JSON.stringify(manifest, null, 2) + '\n', options(manifestPath));
    if (backup) fs.copyFileSync(outPath, backup, fs.constants.COPYFILE_EXCL);
    fs.renameSync(tmpImage, outPath);
    try {
      fs.renameSync(tmpManifest, manifestPath);
    } catch (error) {
      if (backup) fs.renameSync(backup, outPath);
      else fs.unlinkSync(outPath);
      throw error;
    }
  } finally {
    fs.rmSync(tmpImage, { force: true });
    fs.rmSync(tmpManifest, { force: true });
  }
}

async function cmdIngest(flags) {
  const articleDir = path.resolve(String(flags['article-dir'] || ''));
  const inputPath = path.resolve(String(flags.input || ''));
  const slotId = String(flags.slot || '').trim();
  if (!flags['article-dir'] || !flags.input || !slotId) {
    throw new Error('Usage: asset_tool.mjs ingest --article-dir <dir> --input <file> --slot <id> [--lang zh|en] [--out-name <filename>] [--role cover|body] [--source real_photo|ai_generated]');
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

  const lang = flags.lang ?? 'zh';
  if (!['zh', 'en'].includes(lang)) throw new Error('Expected --lang zh or --lang en');
  const field = lang === 'en' ? 'file_en' : 'file';
  const assetsDir = path.join(articleDir, 'assets');
  const rawDir = path.join(assetsDir, 'raw');
  const manifestPath = path.join(assetsDir, 'manifest.json');
  function checkPaths(...files) {
    for (const file of files) {
      const stat = fs.lstatSync(file, { throwIfNoEntry: false });
      const directory = file === assetsDir || file === rawDir;
      if (stat && (directory ? !stat.isDirectory() : !stat.isFile() || stat.nlink > 1)) {
        throw new Error(`Unsafe asset path: ${file}`);
      }
    }
  }
  checkPaths(assetsDir, manifestPath);
  const readManifest = () => fs.existsSync(manifestPath) ? fs.readFileSync(manifestPath, 'utf8') : null;
  const before = readManifest();
  const manifest = before === null ? { images: [] } : JSON.parse(before);
  if (!Array.isArray(manifest.images)) throw new Error('Expected an images list in assets/manifest.json');
  const matches = manifest.images.filter((it) => it.id === slotId);
  if (matches.length > 1) throw new Error(`Duplicate slot id: ${slotId}`);
  const entry = matches[0] || {};
  if (lang === 'en' && !entry.file_en) throw new Error('--lang en requires a reserved file_en');
  if (entry[field] && flags['out-name'] && flags['out-name'] !== entry[field]) {
    throw new Error(`--out-name must match the reserved ${field}: ${entry[field]}`);
  }
  const outName = flags['out-name'] || entry[field] || `${slotId}.webp`;
  if (typeof outName !== 'string' || !/^[\p{L}\p{N}_-][\p{L}\p{N}_.-]*$/u.test(outName)
      || outName.includes('..') || /^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])\./i.test(outName)
      || !IMAGE_EXTS.has(path.extname(outName).toLowerCase())) {
    throw new Error(`Invalid --out-name '${outName}'. Must be a single safe raster filename inside assets/.`);
  }
  for (const item of manifest.images) {
    for (const key of ['file', 'file_en']) {
      if (item === entry && key === field) continue;
      if (String(item[key] || '').toLowerCase() === outName.toLowerCase()) {
        throw new Error(`Output already reserved by another slot or language: ${outName}`);
      }
    }
  }
  const outPath = path.join(assetsDir, outName);
  const maxEdge = Number(flags['max-edge'] || 1800);
  const quality = Number(flags.quality || 84);
  const sharp = loadSharp();
  const raw = fs.readFileSync(inputPath);
  const image = sharp(raw);
  if ((await image.metadata()).format === 'svg') throw new Error('Use ingest for raster images only');
  image.rotate().resize({ width: maxEdge, height: maxEdge, fit: 'inside', withoutEnlargement: true });
  const outBuf = await encodeRaster(image, rasterFormat(outName), quality);
  const meta = await sharp(outBuf).metadata();

  checkPaths(assetsDir, rawDir, manifestPath, outPath);
  if (readManifest() !== before) throw new Error('Image manifest changed during ingest. Retry with the current slot.');
  // POSIX rename can replace a read-only file in a writable directory.
  for (const file of [manifestPath, outPath]) {
    if (fs.existsSync(file)) fs.accessSync(file, fs.constants.W_OK);
  }
  fs.mkdirSync(rawDir, { recursive: true });
  let rawBackup = path.join(rawDir, origName);
  if (inputPath !== rawBackup) {
    if (fs.existsSync(rawBackup)) rawBackup = path.join(rawDir, `${randomUUID()}-${origName}`);
    fs.writeFileSync(rawBackup, raw, { flag: 'wx' });
  }
  Object.assign(entry, {
    id: slotId,
    [field]: outName,
    source: String(flags.source || entry.source || 'real_photo'),
    role: String(flags.role || entry.role || (slotId === 'cover' ? 'cover' : 'body')),
    ...(flags['alt-zh'] ? { alt_zh: String(flags['alt-zh']) } : {}),
    ...(flags['alt-en'] ? { alt_en: String(flags['alt-en']) } : {}),
    ...(flags['caption-zh'] ? { caption_zh: String(flags['caption-zh']) } : {}),
    ...(flags['caption-en'] ? { caption_en: String(flags['caption-en']) } : {}),
    [lang === 'en' ? 'raw_archive_en' : 'raw_archive']: `assets/raw/${path.basename(rawBackup)}`,
  });
  if (!matches.length) manifest.images.push(entry);
  commitIngest(outPath, outBuf, manifestPath, manifest, rawDir);

  console.log(JSON.stringify({
    status: 'ok',
    command: 'ingest',
    slot: slotId,
    file: outPath,
    raw_backup: rawBackup,
    width: meta.width,
    height: meta.height,
    bytes: outBuf.length,
    source: entry.source,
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
  if (cmd === 'prepare-upload') return cmdPrepareUpload(flags);
  if (cmd === 'ingest') return cmdIngest(flags);
  if (cmd === 'rasterize-svg') return cmdRasterizeSvg(flags);
  if (cmd === 'library-add') return cmdLibraryAdd(flags);
  if (cmd === 'library-block') return cmdLibraryBlock(flags);
  throw new Error('Unknown command. Use: prepare-upload | ingest | rasterize-svg | library-add | library-block');
}

main().catch((err) => {
  console.error(`ERROR: ${err.message}`);
  process.exit(1);
});
