import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { renderSlotCards } from '../skills/geo-workbench/scripts/workbench_ui/app.js';
import { initPublishModule, showExportWarnings } from '../skills/geo-workbench/scripts/workbench_ui/publish.js';
import { initPlannerModule } from '../skills/geo-workbench/scripts/workbench_ui/planner.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const UI_DIR = path.resolve(__dirname, '../skills/geo-workbench/scripts/workbench_ui');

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
    style: {},
    classList: { toggle() {}, add() {}, remove() {} },
    removeAttribute(key) { delete this[key]; },
    className: '',
    addEventListener(type, fn) {
      const list = listeners.get(type) || [];
      list.push(fn);
      listeners.set(type, list);
    },
    dispatch(type, eventObj = {}) {
      return Promise.all((listeners.get(type) || []).map(fn => fn({ target: this, ...eventObj })));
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

test('empty and filled cards show one escaped brief and placement outside upload and metadata controls', () => {
  const brief = '横版近景拍摄工人在车间检查<样品> & "包装"';
  const placement = '第二节 <工序> & "质检"';
  const slot = {
    id: 'scene', file: 'scene.webp', shooting_brief: '  ' + brief + '  ', placement,
    alt_zh: '样品', caption_zh: '质检', alt_en: 'Sample', caption_en: 'Inspection',
  };
  for (const url of [null, '/asset/scene.webp']) {
    const card = renderSlotCards([{ ...slot, url }], ['zh', 'en']);
    assert.match(card, url ? /点击或拖入图片替换/ : /待补图 · scene\.webp.*点击或拖入图片上传/);
    const box = card.match(/<div class="slot-brief-box">([\s\S]*?)<\/div>/)[1];
    assert.match(box, /配图说明/);
    assert.ok(box.includes('class="slot-brief-text">' + esc(brief) + '</span>'));
    assert.ok(box.includes('位置：' + esc(placement)));
    assert.doesNotMatch(box, /<input|<textarea|contenteditable/);
    assert.doesNotMatch(card, /<样品>|<工序>/);
    assert.equal(card.split(esc(brief)).length, 2);
    assert.ok(card.indexOf(box) < card.indexOf('class="slot-dropzone"'));
    const details = card.match(/<details class="slot-meta-details">([\s\S]*?)<\/details>/)[1];
    assert.ok(card.indexOf(box) < card.indexOf(details));
    assert.match(details, /<summary>编辑 Alt 与图注.*盲评<\/summary>/);
    for (const lang of ['zh', 'en']) {
      assert.ok(details.includes('class="inp-alt-' + lang + '"'));
      assert.ok(details.includes('class="inp-cap-' + lang + '"'));
    }
  }
});

test('legacy slots fall back in language order and expand incomplete metadata', () => {
  const slot = {
    file: 'scene.webp', file_en: 'en.webp', url_en: '/asset/en.webp',
    alt_zh: '中文<图>', caption_zh: '中文&图注', alt_en: '"Alt"', caption_en: '<Caption>',
  };
  for (const field of ['alt_zh', 'caption_zh', 'alt_en', 'caption_en']) {
    const card = renderSlotCards([slot], ['zh', 'en']);
    assert.ok(card.includes('class="slot-brief-text">' + esc(slot[field]) + '</span>'));
    assert.equal(card.match(/class="slot-brief-box"/g).length, 1);
    assert.doesNotMatch(card, /slot-placement-tag/);
    if (field !== 'alt_zh') assert.match(card, /<details class="slot-meta-details" open>/);
    slot.shooting_brief = '  ';
    slot[field] = '  ';
  }
  assert.match(renderSlotCards([slot], ['zh']), /class="slot-brief-text">待补充</);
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

function fakeSelectors() {
  const nodes = new Map();
  return sel => {
    if (!nodes.has(sel)) nodes.set(sel, makeFakeElement(sel));
    return nodes.get(sel);
  };
}

test('publication overview discards late responses and clears stale rows on a failed site switch', async () => {
  const $ = fakeSelectors();
  const errors = [];
  const pending = [];
  const mod = initPublishModule({
    $, esc, toast: msg => errors.push(msg),
    api: url => new Promise((resolve, reject) => pending.push({ url, resolve, reject })),
  });
  const old = mod.loadOverview({ site: 'old', month: '2026-11' });
  const newer = mod.loadOverview({ site: 'new' });
  assert.equal(pending[1].url, '/api/publish/overview?site=new');
  pending[1].resolve({ articles: [{ slug: 'new-post', site: 'new' }], counts: { drafting: 1 } });
  await newer;
  pending[0].resolve({ articles: [{ slug: 'old-post', site: 'old' }] });
  await old;
  assert.match($('#publishArticlesBody').innerHTML, /new-post/);
  assert.doesNotMatch($('#publishArticlesBody').innerHTML, /old-post/);
  const failed = mod.loadOverview({ site: 'empty' });
  assert.doesNotMatch($('#publishArticlesBody').innerHTML, /new-post/);
  pending[2].reject(new Error('offline'));
  await failed;
  assert.match($('#publishArticlesBody').innerHTML, /刷新/);
  assert.equal(errors.length, 1);
});

async function workbenchFixture(t, editing = false) {
  // Bind the actual UI listeners to a small in-memory document. No timers, browser, or network.
  const app = pathToFileURL(path.join(UI_DIR, 'app.js'));
  app.searchParams.set('test', t.name);
  const { init } = await import(app.href);
  const $ = fakeSelectors();
  const rows = [
    { slug: 'bag', site: 'paper', revision: 'a', verify_passed: true, latest_scores: { zh: { mean_score: 87.5 } } },
    { slug: 'box', site: 'tea', revision: 'b', verify_passed: null },
  ];
  const draft = makeFakeElement();
  draft.dataset.step = 'draft';
  const publish = makeFakeElement();
  publish.dataset.mode = 'publish';
  const articles = makeFakeElement();
  articles.dataset.mode = 'articles';
  const panels = [$('#panel-draft'), $('#panel-preview')];
  panels.forEach(p => { p.id = p.id.slice(1); });
  const caption = makeFakeElement();
  caption.defaultValue = '';
  const uploads = [makeFakeElement(), makeFakeElement()];
  uploads[0].dataset = { slotId: 'cover', lang: 'zh' };
  uploads[1].disabled = true;
  const card = { querySelector: sel => sel === '.inp-cap-zh' ? caption : null };
  Object.defineProperty($('#assetSlotsGrid'), 'innerHTML', {
    set(html) {
      caption.value = caption.defaultValue = /inp-cap-zh" value="([^"]*)"/.exec(html)?.[1] || '';
    },
  });
  $('#toastHost').appendChild = el => { $('#toastHost').textContent = el.textContent; };
  let buttons, tick, hold;
  const document = Object.assign(makeFakeElement(), {
    documentElement: {
      hasAttribute: name => name === 'data-viewing' && !editing,
      toggleAttribute(name) {
        assert.equal(name, 'data-viewing');
        editing = !editing;
      },
    },
    createElement: () => makeFakeElement(),
    querySelector: $,
    querySelectorAll(sel) {
      if (sel === '#assetSlotsGrid input[type="text"]') return [caption];
      if (sel === '#inpMetaDate, #inpMetaTitle, #draftTextarea') return sel.split(', ').map($);
      if (sel === 'input[type="file"]') return uploads;
      if (sel === '.slot-file-input') return [uploads[0]];
      if (sel === '.slot-card') return [card];
      if (sel === '.mode-btn') return [publish, articles];
      if (sel === '.step-tab') return [draft];
      if (sel === '.step-panel') return panels;
      if (sel !== '.article-item') return [];
      buttons = new Map();
      for (const [, slug] of $('#articleList').innerHTML.matchAll(/data-slug="([^"]+)"/g)) {
        const b = makeFakeElement();
        b.dataset.slug = slug;
        buttons.set(slug, b);
      }
      return [...buttons.values()];
    },
  });
  const writes = [];
  const request = async (url, opts) => {
    if (url.endsWith('/assets/upload')) {
      writes.push({ url, body: JSON.parse(opts.body) });
      const detail = await request(url.split('/assets/upload')[0], {});
      detail.manifest_sha256 = 'uploaded-image';
      detail.slots[0].file = 'new.svg';
      return { file: 'new.svg', bytes: 32, detail };
    }
    if (opts.method === 'PUT') {
      const body = JSON.parse(opts.body);
      writes.push({ url, body });
      const row = rows.find(r => url.startsWith('/api/articles/' + r.slug + '/'));
      if (url.endsWith('/draft')) {
        row.content = body.content;
        return { sha256: 'saved-draft' };
      }
      if (url.endsWith('/manifest')) {
        row.caption = body.images[0].caption_zh;
        row.imageSha = 'saved-image';
        return { manifest_sha256: 'saved-image' };
      }
      if (url.endsWith('/meta')) {
        row.titles = body.titles;
        return { state: { site: row.site, languages: ['zh'], titles: row.titles }, state_sha256: 'saved-title' };
      }
    }
    if (url === '/api/articles') return { articles: rows };
    if (url === '/api/health') return { installation_complete: true, profiles_count: 3 };
    if (url.startsWith('/api/publish/overview?')) return { articles: rows };
    const row = rows.find(a => url === '/api/articles/' + a.slug);
    if (!row) return {};
    if (hold?.slug === row.slug) await hold.wait;
    return {
      slug: row.slug, revision: row.revision,
      state: { site: row.site, languages: ['zh'], titles: row.titles || {} },
      drafts: { zh: { title: row.slug, content: row.content || row.slug, exists: true } },
      manifest_sha256: row.imageSha || 'original-image',
      slots: [{ id: 'cover', file: 'cover.webp', caption_zh: row.caption || 'original' }],
      reviews: { status: { zh: { status: row.verify_passed ? 'passed' : 'stale', missing_assets: [] } } },
      dist: { verify: { completed: row.verify_passed }, ready: { zh: row.verify_passed } },
    };
  };
  const stubs = {
    document, window: makeFakeElement(),
    FileReader: class {
      readAsDataURL() { this.result = 'data:image/svg+xml;base64,PHN2Zy8+'; this.onload(); }
    },
    confirm: () => true,
    setTimeout: () => 1,
    requestAnimationFrame: callback => callback(),
    setInterval: callback => { tick = callback; return 1; },
    fetch: async (url, opts) => {
      if (!editing) assert.equal(opts.method ?? 'GET', 'GET');
      const text = JSON.stringify(await request(url, opts));
      return { ok: true, text: async () => text };
    },
  };
  for (const [key, value] of Object.entries(stubs)) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    t.after(() => original ? Object.defineProperty(globalThis, key, original) : delete globalThis[key]);
    Object.defineProperty(globalThis, key, { configurable: true, value });
  }
  const click = slug => buttons.get(slug).dispatch('click');
  const pause = slug => {
    let release;
    hold = { slug, wait: new Promise(resolve => { release = resolve; }) };
    const response = click(slug);
    return () => { hold = null; release(); return response; };
  };
  const filter = async site => {
    $('#selSiteFilter').value = site;
    await $('#selSiteFilter').dispatch('change');
  };
  await init();
  return { $, rows, draft, publish, articles, tick, click, pause, filter, caption, writes, uploads };
}

test('viewing guards keyboard saves and file fields until the user opts into editing', async t => {
  const { $, draft, caption, writes, uploads } = await workbenchFixture(t);
  const fields = [$('#draftTextarea'), $('#inpMetaTitle'), $('#inpMetaDate'), caption];
  const toggle = () => $('#btnToggleViewer').dispatch('click');
  await draft.dispatch('click');
  assert.ok(fields.every(field => field.readOnly));
  assert.ok(uploads.every(input => input.disabled));
  let prevented = 0;
  const preventDefault = () => { prevented++; };
  await document.dispatch('keydown', { key: 's', ctrlKey: true, preventDefault });
  await document.dispatch('keydown', { key: 's', metaKey: true, preventDefault });
  await $('#inpMetaTitle').dispatch('keydown', { key: 'Enter', preventDefault });
  assert.equal(prevented, 3);
  await toggle();
  assert.ok(fields.every(field => !field.readOnly));
  assert.deepEqual(uploads.map(input => input.disabled), [false, true]);
  caption.value = 'unsaved caption';
  await toggle();
  assert.equal(caption.readOnly, false);
  assert.equal(caption.value, 'unsaved caption');
  caption.value = caption.defaultValue;
  await toggle();
  assert.ok(fields.every(field => field.readOnly));
  assert.ok(uploads.every(input => input.disabled));
  assert.deepEqual(writes, []);
});

test('the active article, its site, preview and score stay consistent across late replies and CLI changes', async t => {
  const { $, rows, draft, publish, articles, tick, click, pause, filter } = await workbenchFixture(t);
  assert.equal($('#panel-preview').hidden, false);
  assert.match($('#previewFrame').src, /bag\/html\?kind=dist/);
  const late = pause('bag');
  await click('box');
  await late();
  assert.equal($('#draftTextarea').value, 'box');
  assert.equal($('#inpMetaTitle').placeholder, 'box');
  assert.equal($('#inpMetaTitle').value, '');
  assert.equal($('#panel-draft').hidden, false);
  const lateSite = pause('bag');
  await filter('empty');
  await lateSite();
  assert.equal($('#workspaceView').hidden, true);
  assert.equal($('#articleQueueCount').textContent, '0');
  await draft.dispatch('click');
  await filter('paper');
  assert.equal($('#draftTextarea').value, 'bag');
  assert.equal($('#panel-draft').hidden, false, 'explicit tab choices survive site changes');
  assert.doesNotMatch($('#articleList').innerHTML, /data-slug="box"/);
  await publish.dispatch('click');
  assert.match($('#publishArticlesBody').innerHTML, /可导出发布包/);
  rows[0].revision = 'changed';
  rows[0].verify_passed = false;
  rows.push({ slug: 'next', site: 'paper', revision: 'c' });
  await tick();
  assert.doesNotMatch($('#publishArticlesBody').innerHTML, /可导出发布包/);
  await articles.dispatch('click');
  assert.equal($('#syncBanner').hidden, false);
  assert.equal($('#previewFrame').src, undefined);
  assert.match($('#articleList').innerHTML, /上次 87\.5/);
  assert.equal($('#articleQueueCount').textContent, '2');
  assert.match($('#envStatusText').textContent, /3 篇/);
  await $('#btnSyncRefresh').dispatch('click');
  assert.match($('#articleList').innerHTML, /历史分/);
  await click('next');
  assert.match($('#articleList').innerHTML, /上次 87\.5/);
});

test('confirming discard covers only edits made before the article request', async t => {
  const { $, pause, click } = await workbenchFixture(t, true);
  const body = $('#draftTextarea');
  body.value = 'confirmed discard';
  await body.dispatch('input');
  const finish = pause('box');
  body.value = 'new work';
  await body.dispatch('input');
  await finish();
  assert.equal(body.value, 'new work');
  assert.match($('#toastHost').textContent, /保留/);
  await click('box');
  assert.equal(body.value, 'box', 'an unchanged, confirmed discard still navigates');
});

test('a photo replacement keeps pending titles and advances the manifest before the next edit', async t => {
  const { $, caption, uploads, writes } = await workbenchFixture(t, true);
  const title = $('#inpMetaTitle');
  title.value = 'working title';
  uploads[0].files = [{ name: 'new.svg' }];
  await uploads[0].dispatch('change');
  assert.equal(writes[0].body.base_sha256, 'original-image');
  assert.equal(title.value, 'working title');
  caption.value = 'revised caption';
  await $('#btnSaveManifest').dispatch('click');
  assert.equal(writes[1].body.base_sha256, 'uploaded-image');
  assert.equal(writes[1].body.images[0].file, 'new.svg');
  assert.equal(title.value, 'working title');
  await $('#draftTextarea').dispatch('input');
  await uploads[0].dispatch('change');
  assert.equal(writes.length, 2, 'an upload can rewrite draft image references and needs a saved draft');
});

test('saving one section preserves edits and the original conflict token in the others', async t => {
  const { $, caption, writes, rows } = await workbenchFixture(t, true);
  const body = $('#draftTextarea');
  caption.value = 'new caption';
  body.value = 'new body';
  await body.dispatch('input');
  rows[0].imageSha = 'external-change';
  await $('#btnTopPrimary').dispatch('click');
  assert.equal(writes[0].body.content, 'new body');
  assert.equal(caption.value, 'new caption');
  assert.doesNotMatch($('#draftStatsLabel').textContent, /未保存/);
  $('#inpMetaTitle').value = 'new title';
  await $('#btnSaveManifest').dispatch('click');
  assert.equal(writes[1].body.base_sha256, 'original-image');
  assert.equal(writes[1].body.images[0].caption_zh, 'new caption');
  assert.equal($('#inpMetaTitle').value, 'new title');
  caption.value = 'next caption';
  await $('#btnSaveMeta').dispatch('click');
  assert.equal(caption.value, 'next caption');
  await $('#btnSaveManifest').dispatch('click');
  assert.equal(writes[3].body.base_sha256, 'saved-image');
  assert.equal(caption.defaultValue, 'next caption');
  assert.equal(body.value, 'new body');
});

test('edits made while a section is saving survive its response', async t => {
  const { $, caption, writes } = await workbenchFixture(t, true);
  caption.value = 'sent caption';
  const saving = $('#btnSaveManifest').dispatch('click');
  caption.value = 'later caption';
  await saving;
  assert.equal(caption.value, 'later caption');
  assert.equal(caption.defaultValue, 'sent caption');
  const title = $('#inpMetaTitle');
  title.value = 'sent title';
  const savingTitle = $('#btnSaveMeta').dispatch('click');
  title.value = 'later title';
  await savingTitle;
  assert.equal(title.value, 'later title');
  await $('#btnSaveManifest').dispatch('click');
  assert.equal(writes[2].body.images[0].caption_zh, 'later caption');
  assert.equal(writes[2].body.base_sha256, 'saved-image');
  await $('#btnSaveMeta').dispatch('click');
  assert.equal(writes[3].body.base_sha256, 'saved-title');
  assert.equal(writes[3].body.titles.zh, 'later title');
});

test('409 conflicts in saveMeta, saveManifest and uploadAssetToSlot reveal syncBanner', async t => {
  const appSrc = fs.readFileSync(path.join(UI_DIR, 'app.js'), 'utf8');
  for (const fnName of ['saveDraft', 'saveMeta', 'uploadAssetToSlot', 'saveManifest']) {
    const start = appSrc.indexOf(`async function ${fnName}(`);
    assert.ok(start >= 0, `missing ${fnName}`);
    const next = appSrc.indexOf('\nasync function ', start + 1);
    const body = next > 0 ? appSrc.slice(start, next) : appSrc.slice(start);
    assert.match(body, /e\.status === 409/, `${fnName} must handle 409 conflict`);
    assert.match(body, /#syncBanner['"]\)\.hidden = false/, `${fnName} must reveal #syncBanner on 409`);
  }
  const copyIdx = appSrc.indexOf('async function runCopyCheck(');
  const copySlice = appSrc.slice(copyIdx, copyIdx + 160);
  assert.match(copySlice, /if\s*\(!d\s*\|\|\s*isViewing\(\)\)\s*return;/, 'runCopyCheck must guard viewing mode');
});
