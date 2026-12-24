import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const BUILTIN_PROFILES_DIR = path.resolve(__dirname, '../profiles');
const GEO_AUDIENCES = new Set(['c', 'b', 'b_primary_c_secondary', 'c_primary_b_secondary']);

function normalizeProfile(data) {
  const pid = String(data.id || '').trim();
  const theme = data.theme || {};
  const layout = ['single-column', 'sidebar-toc', 'adaptive'].includes(theme.layout) ? theme.layout : 'single-column';
  const cms = data.cms_constraints || {};
  if (typeof cms !== 'object' || Array.isArray(cms)) {
    throw new Error(`profile '${pid}': cms_constraints must be an object`);
  }
  const rawSuffix = cms.title_suffix === undefined ? '' : cms.title_suffix;
  if (typeof rawSuffix !== 'string') {
    throw new Error(`profile '${pid}': cms_constraints.title_suffix must be a string`);
  }
  const rawSuffixChars = cms.title_suffix_chars === undefined ? 0 : cms.title_suffix_chars;
  if (typeof rawSuffixChars !== 'number' || !Number.isInteger(rawSuffixChars) || rawSuffixChars < 0) {
    throw new Error(`profile '${pid}': cms_constraints.title_suffix_chars must be a non-negative integer`);
  }
  const langs = Array.isArray(data.languages) && data.languages.length ? data.languages : ['zh'];
  const geoAudience = String(data.geo_audience || '').trim();
  if (geoAudience && !GEO_AUDIENCES.has(geoAudience)) {
    throw new Error(`profile '${pid}': invalid geo_audience '${geoAudience}'`);
  }
  return {
    id: pid,
    name: String(data.name || pid),
    site_url: String(data.site_url || ''),
    languages: langs,
    geo_audience: geoAudience,
    authors: data.authors || {},
    default_kickers: data.default_kickers || {},
    output_format: data.output_format || 'self_contained_html',
    verified_links: Array.isArray(data.verified_links) ? data.verified_links : [],
    allow_any_links: Boolean(data.allow_any_links),
    theme: {
      container_class: String(theme.container_class || `${pid}-article`),
      layout,
      max_width_px: Number(theme.max_width_px || (layout === 'single-column' ? 860 : 1120)),
      bg: String(theme.bg || '#FAF8F3'),
      surface: String(theme.surface || '#FFFFFF'),
      tint: String(theme.tint || '#F2EFE6'),
      ink: String(theme.ink || '#1F221A'),
      muted: String(theme.muted || '#5B5F52'),
      border: String(theme.border || 'rgba(31, 34, 26, 0.14)'),
      accent: String(theme.accent || '#8A6D1B'),
      cta_bg: String(theme.cta_bg || '#1F221A'),
      cta_ink: String(theme.cta_ink || '#FAF8F3'),
      cta_btn_bg: String(theme.cta_btn_bg || '#C5A500'),
      cta_btn_ink: String(theme.cta_btn_ink || '#1C1E15'),
      fonts_by_lang: {
        zh: '"PingFang SC", "Microsoft YaHei", "Noto Sans SC", system-ui, -apple-system, sans-serif',
        en: 'system-ui, -apple-system, "Segoe UI", Arial, sans-serif',
        ...(theme.fonts_by_lang || {}),
      },
    },
    cms_constraints: {
      max_html_bytes: Number(cms.max_html_bytes || 2 * 1024 * 1024),
      safe_budget_bytes: Number(cms.safe_budget_bytes || 1_900_000),
      forbid_inline_svg: cms.forbid_inline_svg !== false,
      rasterize_svg_to_webp: cms.rasterize_svg_to_webp !== false,
      max_image_edge: Number(cms.max_image_edge || 1800),
      require_cover_image: cms.require_cover_image !== false,
      title_suffix: rawSuffix,
      title_suffix_chars: rawSuffixChars,
    },
  };
}

export function resolveProfile(state, articleDir, explicitProfilePath = '') {
  const candidates = [];
  if (explicitProfilePath) candidates.push(path.resolve(explicitProfilePath));
  if (state.profile_path && fs.existsSync(state.profile_path)) candidates.push(path.resolve(state.profile_path));
  const pid = state.profile_id || state.site;
  if (pid) {
    // Workspace root is typically articleDir/../..
    const wsRoot = path.resolve(articleDir, '../..');
    candidates.push(path.join(wsRoot, 'profiles', pid, 'profile.json'));
    candidates.push(path.join(process.cwd(), 'profiles', pid, 'profile.json'));
    candidates.push(path.join(BUILTIN_PROFILES_DIR, pid, 'profile.json'));
  }
  for (const cand of candidates) {
    if (fs.existsSync(cand)) {
      const raw = JSON.parse(fs.readFileSync(cand, 'utf8'));
      const cacheCandidates = [path.join(path.dirname(cand), 'sitemap-links.json')];
      if (pid) {
        const wsOverlay = path.join(path.resolve(articleDir, '../..'), 'profiles', pid, 'sitemap-links.json');
        if (!cacheCandidates.includes(wsOverlay)) cacheCandidates.push(wsOverlay);
      }
      const baseLinks = Array.isArray(raw.verified_links) ? raw.verified_links : [];
      const merged = [...baseLinks];
      for (const scPath of cacheCandidates) {
        if (!fs.existsSync(scPath)) continue;
        try {
          const sc = JSON.parse(fs.readFileSync(scPath, 'utf8'));
          if (sc && Array.isArray(sc.urls) && sc.urls.length) {
            merged.push(...sc.urls.map((u) => String(u).trim()).filter(Boolean));
          }
        } catch {}
      }
      raw.verified_links = [...new Set(merged)];
      return normalizeProfile(raw);
    }
  }
  if (state.profile_snapshot && typeof state.profile_snapshot === 'object') {
    return normalizeProfile(state.profile_snapshot);
  }
  throw new Error(`Site profile '${pid}' not found. Checked: ${candidates.join(', ')}`);
}
