import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { initPublishModule, showExportWarnings } from '../skills/geo-article-factory/scripts/workbench_ui/publish.js';
import { initPlannerModule } from '../skills/geo-article-factory/scripts/workbench_ui/planner.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const UI_DIR = path.resolve(__dirname, '../skills/geo-article-factory/scripts/workbench_ui');

function esc(s) {
  return String(s ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function makeFakeElement(id = '') {
  const listeners = new Map();
  return {
    id,
    innerHTML: '',
    textContent: '',
    value: '',
    checked: false,
    hidden: false,
    disabled: false,
    dataset: {},
    className: '',
    addEventListener(type, fn) {
      const list = listeners.get(type) || [];
      list.push(fn);
      listeners.set(type, list);
    },
    dispatch(type, eventObj = {}) {
      for (const fn of (listeners.get(type) || [])) {
        fn(eventObj);
      }
    },
    querySelectorAll() {
      return [];
    },
  };
}

test('export keeps fresh copy warnings visible and clears them on a clean result', () => {
  const modal = makeFakeElement();
  const body = makeFakeElement();
  const btn = { focus() {} };
  const $ = (sel) => ({ '#modalExportWarnings': modal, '#exportWarnings': body, '#modalExportWarnings button': btn }[sel]);
  const warnings = ['sample (zh): CYA_HEDGE line 9', 'sample (en): INTERNAL_LEAK line 12'];
  showExportWarnings($, warnings);
  assert.equal(modal.hidden, false);
  assert.equal(body.textContent, warnings.join('\n'));
  showExportWarnings($, []);
  assert.equal(modal.hidden, true);
  assert.equal(body.textContent, '');
});

test('publish.js renders citation rate accurately (not mention rate), defaults modal safely, sends base_sha256, and avoids huaxia hardcode', async () => {
  const els = new Map();
  const $ = (sel) => {
    if (!els.has(sel)) els.set(sel, makeFakeElement(sel));
    return els.get(sel);
  };

  const apiCalls = [];
  const overviewPayload = {
    site: 'acme-global',
    probe_site: 'acme-global',
    probe_default_engine: 'gpt',
    active_month: '2026-12',
    months: ['2026-12'],
    counts: { drafting: 1, ready_to_publish: 1, published: 0, total: 2 },
    articles: [
      {
        slug: 'demo-post',
        site: 'acme-global',
        titles: { zh: '演示文章' },
        languages: ['zh', 'en'],
        publish_date: '2026-12-10',
        state_sha256: 'deadbeef1234',
        dist_ready: true,
        verify_passed: true,
        publish: { status: 'unpublished', live_urls: {}, notes: '' },
        stage: 'ready_to_publish',
      },
    ],
    monthly_sheet: {
      primary_engine: 'gpt',
      lift_summary: {
        t0_mention_rate: 80.0,
        t30_mention_rate: 90.0,
        t0_citation_rate: 10.0,
        t30_citation_rate: 45.0,
        paired_t0_citation_rate: 10.0,
        paired_t30_citation_rate: 45.0,
        paired_count: 5,
      },
      questions: [
        {
          id: 'CQ001',
          dimension: 'D1',
          question: 'Best supplier?',
          baseline_probes: { t0: { brand_mentioned: true, brand_cited: false }, t30: null },
        },
      ],
    },
  };

  const mod = initPublishModule({
    $,
    esc,
    api: async (url, opts) => {
      apiCalls.push({ url, opts });
      if (url.startsWith('/api/publish/overview')) return overviewPayload;
      return { ok: true };
    },
    toast: () => {},
    copyText: async () => {},
    getActiveSite: () => 'acme-global',
    onOpenArticle: () => {},
    onArticleUpdated: async () => {},
  });

  await mod.loadOverview({ site: 'acme-global' });

  const kpiHtml = $('#publishKpiStrip').innerHTML;
  assert.match(kpiHtml, /10%\s*→\s*45%/, 'AI 引用率 card must display citation_rate (10% -> 45%)');
  assert.match(kpiHtml, /\+35pp/, 'Paired lift must compute citation lift (+35pp), not mention lift (+10pp)');
  assert.match(kpiHtml, /品牌提及率 80% → 90%/, 'Mention rate should be shown separately and clearly labeled');

  const publishSrc = fs.readFileSync(path.join(UI_DIR, 'publish.js'), 'utf8');
  assert.doesNotMatch(publishSrc, /probe_site === 'huaxia'/, 'publish.js must not hardcode brand-specific engine selection');
  assert.match(publishSrc, /base_sha256:\s*pubState\.editingStateSha/, 'publish.js must send base_sha256 for optimistic locking');
  assert.match(publishSrc, /article\.publish\?\.status \|\| 'unpublished'/, 'publish modal must default to unpublished when status absent');
});

test('planner.js initializes cleanly with stub context', () => {
  const els = new Map();
  const $ = (sel) => {
    if (!els.has(sel)) els.set(sel, makeFakeElement(sel));
    return els.get(sel);
  };
  const mod = initPlannerModule({
    $,
    esc,
    api: async () => ({}),
    toast: () => {},
    getActiveSite: () => 'all',
    getProfiles: () => [],
    trackJob: () => {},
    openDrawer: () => {},
    closeAllDrawers: () => {},
    onArticlesCreated: async () => {},
  });
  assert.equal(typeof mod.loadOverview, 'function');
});

test('app.js escapes review scores/phases and preserves dirty draft buffer + base_sha256 across workspace re-renders', () => {
  const appSrc = fs.readFileSync(path.join(UI_DIR, 'app.js'), 'utf8');
  assert.match(appSrc, /\$\{esc\(x\.parsed\.total_score\)\}/, 'total_score must be escaped with esc()');
  assert.match(appSrc, /\$\{esc\(selected\?\.label \|\| phaseLabel\(a\.phase\)\)\}/, 'article list phaseLabel must be escaped with esc()');
  assert.match(appSrc, /if\s*\(!state\.dirtyDraft\)\s*\{\s*ta\.value\s*=\s*draft\.content/, 'renderDraftStep must preserve dirtyDraft buffer');
  assert.match(appSrc, /dirtyDraftBaseSha/, 'app.js must retain original base_sha256 while draft is dirty');
  assert.match(appSrc, /addEventListener\('beforeunload'/, 'app.js must warn on unload when draft is dirty');
});

test('workbench UI wires update badge and safely escapes remote version highlights and release_url', () => {
  const htmlSrc = fs.readFileSync(path.join(UI_DIR, 'index.html'), 'utf8');
  const appSrc = fs.readFileSync(path.join(UI_DIR, 'app.js'), 'utf8');

  assert.match(htmlSrc, /id="btnUpdateBadge"\s+hidden/, 'topbar update badge must start hidden');
  assert.match(htmlSrc, /id="modalSkillUpdate"\s+hidden/, 'skill update modal must exist and start hidden');
  assert.match(appSrc, /function safeHttpsUrl\(/, 'app.js must guard external release_url with https-only check');
  assert.match(appSrc, /highlights\.map\(\(h\) => `<li>\$\{esc\(h\)\}<\/li>`\)/, 'remote highlights must be escaped with esc()');
  assert.match(appSrc, /最新 v\$\{esc\(u\.latest/, 'remote latest version must be escaped with esc()');
  assert.match(appSrc, /\/api\/version-check/, 'app.js should re-check /api/version-check when background check is in flight');
  assert.match(appSrc, /MAX_UPDATE_RECHECKS/, 'app.js should use bounded retries for background update recheck');
  assert.match(appSrc, /finally\s*\{\s*updateRecheckTimer = null;/, 'app.js must reset updateRecheckTimer in finally');
  assert.match(appSrc, /upd\?\.status === 'ok'/, 'app.js must only claim 已是最新 when status === ok');
});
