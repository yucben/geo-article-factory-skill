import { initPlannerModule } from './planner.js';
import { initPublishModule, showExportWarnings } from './publish.js';

const CSRF_TOKEN = globalThis.document?.querySelector('meta[name="csrf-token"]')?.content || '';

const state = {
  health: null,
  profiles: [],
  knowledgeBases: [],
  articles: [],
  siteFilter: 'all',
  activeMode: 'articles',
  activeSlug: null,
  detail: null,
  activeStep: 'draft',
  stepChosen: false,
  draftLang: 'zh',
  reviewLang: 'zh',
  previewLang: 'zh',
  previewKind: 'dist',
  viewport: 'desktop',
  dirtyDraft: false,
  dirtyDraftBaseSha: null,
  pollTimer: null,
};

function markDraftDirty() {
  if (!state.dirtyDraft) {
    state.dirtyDraftBaseSha = state.detail?.drafts?.[state.draftLang]?.sha256 || '';
  }
  state.dirtyDraft = true;
}

function clearDraftDirty() {
  state.dirtyDraft = false;
  state.dirtyDraftBaseSha = null;
}

function hasUnsavedMeta() {
  const saved = state.detail?.state;
  return !!saved && ($('#inpMetaTitle').value !== (saved.titles?.[state.draftLang] || '') ||
    $('#inpMetaDate').value !== (saved.publish_date || ''));
}

function assetFields() {
  return $$('#assetSlotsGrid input[type="text"]');
}

function hasUnsavedAssets() {
  return assetFields().some(input => input.value !== input.defaultValue);
}

function hasUnsavedChanges() {
  return !isViewing() && (state.dirtyDraft || hasUnsavedMeta() || hasUnsavedAssets());
}

// Viewing is a preference for the current page. Server permissions are unchanged.
function isViewing() {
  return document.documentElement.hasAttribute('data-viewing');
}

// An upload may already be disabled because the slot has no id.
const pausedUploads = new WeakSet();
function syncViewerFields() {
  const viewing = isViewing();
  for (const field of [...$$('#inpMetaDate, #inpMetaTitle, #draftTextarea'), ...assetFields()]) {
    field.readOnly = viewing;
  }
  for (const file of $$('input[type="file"]')) {
    if (viewing && !file.disabled) {
      file.disabled = true;
      pausedUploads.add(file);
    } else if (!viewing && pausedUploads.delete(file)) {
      file.disabled = false;
    }
  }
}

function initViewer() {
  syncViewerFields();
  $('#btnToggleViewer').addEventListener('click', () => {
    if (hasUnsavedChanges()) {
      toast('有未保存的修改。请先保存，或刷新文章放弃修改，再返回查看。', true);
      return;
    }
    document.documentElement.toggleAttribute('data-viewing');
    syncViewerFields();
  });
}

function unsavedSnapshot() {
  if (!hasUnsavedChanges()) return null;
  return JSON.stringify([state.draftLang, $('#draftTextarea').value, $('#inpMetaTitle').value,
    $('#inpMetaDate').value, ...assetFields().map(input => input.value)]);
}

let plannerMod = null;
let publishMod = null;
const trackedJobTimers = new Map();
let linksSearchQuery = '';
let cmdIndex = 0;

export { init };

/* Shared Paper Drawers, Lightbox, Popovers & Instant ⌘K Command Palette */
function closeAllPopovers() {
  $$('.paper-popover').forEach((p) => { p.hidden = true; });
  $$('[aria-expanded="true"]').forEach((b) => b.setAttribute('aria-expanded', 'false'));
}

function closeAllDrawers() {
  $$('.paper-drawer').forEach((d) => { d.hidden = true; });
  const bd = $('#drawerBackdrop');
  if (bd) bd.hidden = true;
}

function openDrawer(drawerId) {
  closeAllPopovers();
  closeAllDrawers();
  const el = $(`#${drawerId}`);
  const bd = $('#drawerBackdrop');
  if (!el) return;
  if (bd) bd.hidden = false;
  el.hidden = false;
}

function openLightbox(url, caption = '') {
  const lb = $('#imageLightbox');
  const img = $('#lightboxImg');
  const cap = $('#lightboxCaption');
  if (!lb || !img) return;
  img.src = url;
  img.alt = caption;
  if (cap) cap.textContent = caption || url;
  lb.hidden = false;
}

function closeLightbox() {
  const lb = $('#imageLightbox');
  if (lb) lb.hidden = true;
  const img = $('#lightboxImg');
  if (img) img.removeAttribute('src');
}

function closeCmdPalette() {
  const bd = $('#cmdBackdrop');
  if (bd) bd.hidden = true;
}

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function esc(s) {
  return String(s ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function fmtBytes(n) {
  if (!n) return '0 B';
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(2)} MiB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${n} B`;
}

function phaseLabel(p) {
  return {
    initialized: '已初始化',
    awaiting_human_assets: '待配图',
    pending_verification: '待重新验收',
    completed: '已验收就绪',
  }[p] || p;
}

function profileById(id) {
  return state.profiles.find((p) => p.id === id) || null;
}

function toast(msg, isError = false) {
  const host = $('#toastHost');
  const el = document.createElement('div');
  el.className = `toast${isError ? ' err' : ''}`;
  el.textContent = msg;
  host.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

async function api(url, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (opts.method && opts.method !== 'GET') {
    if (isViewing()) throw new Error('请先切换到编辑模式。');
    headers['X-Workbench-Token'] = CSRF_TOKEN;
    if (opts.body && !headers['Content-Type']) {
      headers['Content-Type'] = 'application/json';
    }
  }
  const res = await fetch(url, { ...opts, headers });
  const text = await res.text();
  let data = null;
  try { data = JSON.parse(text); } catch { data = { raw: text }; }
  if (!res.ok) {
    const err = new Error(data?.error || `HTTP ${res.status}`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

async function copyText(text, okMsg = '已复制到剪贴板') {
  try {
    await navigator.clipboard.writeText(text);
    toast(okMsg);
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
    toast(okMsg);
  }
}

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const s = String(reader.result || '');
      resolve(s.includes(',') ? s.split(',')[1] : s);
    };
    reader.onerror = () => reject(new Error('文件读取失败'));
    reader.readAsDataURL(file);
  });
}

function safeHttpsUrl(url, fallback = 'https://github.com/yucben/geo-article-factory-skill/releases') {
  const s = String(url ?? '').trim();
  if (!s || /\s/.test(s)) return fallback;
  try {
    const u = new URL(s);
    return u.protocol === 'https:' ? u.href : fallback;
  } catch {
    return fallback;
  }
}

let updateRecheckTimer = null;
let updateRecheckAttempts = 0;
const MAX_UPDATE_RECHECKS = 4;

function scheduleUpdateRecheck() {
  if (updateRecheckTimer || updateRecheckAttempts >= MAX_UPDATE_RECHECKS) return;
  const delayMs = 2000 + updateRecheckAttempts * 1000;
  updateRecheckAttempts += 1;
  updateRecheckTimer = setTimeout(async () => {
    let keepPolling = false;
    try {
      const fresh = await api('/api/version-check');
      if (state.health) state.health.update = fresh;
      renderUpdateBadge(fresh);
      keepPolling = Boolean(fresh?.checking);
    } catch {
      keepPolling = updateRecheckAttempts < MAX_UPDATE_RECHECKS;
    } finally {
      updateRecheckTimer = null;
    }
    if (keepPolling) scheduleUpdateRecheck();
  }, delayMs);
}

function renderUpdateBadge(update) {
  const badge = $('#btnUpdateBadge');
  const label = $('#updateBadgeLabel');
  if (!badge || !label) return;
  if (update && update.has_update && update.latest) {
    label.textContent = `v${update.latest}`;
    badge.title = `发现新版本 v${update.latest}（当前 v${update.current || ''}），点击查看安全升级方式`;
    badge.hidden = false;
  } else {
    badge.hidden = true;
  }
}

function renderSkillUpdateModal() {
  const u = state.health?.update;
  const body = $('#skillUpdateBody');
  if (!u || !body) return;
  const releaseHref = safeHttpsUrl(u.release_url);
  const cliCmd = u.update_commands?.npx_skills || 'npx skills add yucben/geo-article-factory-skill\nnpx skills add yucben/anti-defensive-copy-skill';
  const agentPrompt = u.update_commands?.agent_prompt || '';
  const highlights = Array.isArray(u.highlights) ? u.highlights : [];
  body.innerHTML = [
    `<div class="update-summary-bar">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <span class="badge">当前 v${esc(u.current || '—')}</span>
        <span class="faint">→</span>
        <span class="badge accent">最新 v${esc(u.latest || '—')}</span>
        ${u.released_at ? `<span class="mono-meta">${esc(u.released_at)}</span>` : ''}
      </div>
      <a class="btn btn-quiet btn-xs" href="${esc(releaseHref)}" target="_blank" rel="noopener noreferrer">查看 Release 说明 ↗</a>
    </div>`,
    highlights.length
      ? `<div><div class="eyebrow" style="margin-bottom:6px">本次更新要点</div><ul class="update-highlights">${highlights.map((h) => `<li>${esc(h)}</li>`).join('')}</ul></div>`
      : '',
    `<p class="muted small">升级前先核对本地修改。保留项目资料和私人配置，更新四个必装 GEO 技能、文案检查技能与同级 geo-workbench 后重新自检。</p>`,
    `<div class="update-cmd-card">
      <div class="update-cmd-head">
        <strong>用命令行依次更新两个仓库</strong>
        <button type="button" class="btn btn-quiet btn-xs" id="btnCopyUpdateCli">复制命令</button>
      </div>
      <pre class="update-cmd-code">${esc(cliCmd)}</pre>
    </div>`,
    `<div class="update-cmd-card">
      <div class="update-cmd-head">
        <strong>方式二：发给 AI 助手安全升级（WorkBuddy / 独立文件夹安装）</strong>
        <button type="button" class="btn btn-primary btn-xs" id="btnCopyUpdatePrompt">复制升级指令</button>
      </div>
      <pre class="update-cmd-code">${esc(agentPrompt)}</pre>
    </div>`,
  ].join('');
  $('#btnCopyUpdateCli')?.addEventListener('click', () => copyText(cliCmd, '已复制升级命令'));
  $('#btnCopyUpdatePrompt')?.addEventListener('click', () => copyText(agentPrompt, '已复制安全升级指令给 Agent'));
  $('#modalSkillUpdate').hidden = false;
}

/* Health, Profiles & Knowledge Bases */
async function loadHealth() {
  try {
    state.health = await api('/api/health');
    const ok = state.health.installation_complete;
    const txt = $('#envStatusText');
    const dot = $('#envStatusDot');
    if (txt) {
      txt.textContent = ok
        ? `${state.health.profiles_count} 站点 · ${state.health.articles_count} 篇`
        : state.health.preview_ready ? '可预览 · 待补装' : '环境待修复';
    }
    if (dot) dot.className = `status-dot ${ok ? 'dot-ok' : 'dot-warn'}`;
    renderUpdateBadge(state.health.update);
    if (state.health.update?.checking) {
      updateRecheckAttempts = 0;
      scheduleUpdateRecheck();
    }
  } catch {
    state.health = null;
    const txt = $('#envStatusText');
    const dot = $('#envStatusDot');
    if (txt) txt.textContent = '连接异常';
    if (dot) dot.className = 'status-dot dot-err';
  }
}

async function loadProfiles() {
  const data = await api('/api/profiles');
  state.profiles = data.profiles || [];
  renderProfileSelectors();
}

async function loadKnowledgeBases() {
  const data = await api('/api/knowledge-bases');
  state.knowledgeBases = data.knowledge_bases || [];
  renderKbSelects();
}

function renderSitePickerMenu() {
  const labelEl = $('#sitePickerLabel');
  const menuEl = $('#sitePickerPopover');
  if (!labelEl || !menuEl) return;

  const cur = state.siteFilter || 'all';
  if (cur === 'all') {
    labelEl.textContent = `全部站点 (${state.profiles.length})`;
  } else {
    const p = profileById(cur);
    labelEl.textContent = p ? p.name : cur;
  }

  const workspaceSites = state.profiles.filter((p) => p._meta?.scope === 'workspace');
  const exampleSites = state.profiles.filter((p) => p._meta?.scope !== 'workspace');

  const renderOpt = (p) => {
    const selected = p.id === cur;
    const langs = (p.languages || ['zh']).join(' / ').toUpperCase();
    const count = state.articles.filter((a) => a.site === p.id).length;
    return `
      <button type="button" class="site-option${selected ? ' selected' : ''}" role="option" aria-selected="${selected ? 'true' : 'false'}" data-site-val="${esc(p.id)}">
        <span class="site-option-main">
          <span class="site-option-name">${esc(p.name)}</span>
          <span class="site-option-sub">${esc(p.id)} · ${langs}${count ? ` · ${count} 篇` : ''}</span>
        </span>
        <span class="site-option-check">${selected ? '✓' : ''}</span>
      </button>`;
  };

  menuEl.innerHTML = [
    `<button type="button" class="site-option${cur === 'all' ? ' selected' : ''}" role="option" aria-selected="${cur === 'all' ? 'true' : 'false'}" data-site-val="all">
      <span class="site-option-main">
        <span class="site-option-name">全部站点</span>
        <span class="site-option-sub">${state.profiles.length} 个站点 · ${state.articles.length} 篇文章</span>
      </span>
      <span class="site-option-check">${cur === 'all' ? '✓' : ''}</span>
    </button>`,
    workspaceSites.length ? `<div class="popover-sep"></div><div class="picker-group-label">工作区站点</div>${workspaceSites.map(renderOpt).join('')}` : '',
    exampleSites.length ? `<div class="popover-sep"></div><div class="picker-group-label">内置示例</div>${exampleSites.map(renderOpt).join('')}` : '',
    `<div class="popover-sep"></div>
     <button type="button" class="popover-item" id="btnSitePickerNew">+ 新建站点 Profile</button>`,
  ].join('');

  menuEl.querySelectorAll('[data-site-val]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const val = btn.dataset.siteVal;
      closeAllPopovers();
      const sel = $('#selSiteFilter');
      if (sel) {
        sel.value = val;
        sel.dispatchEvent(new Event('change', { bubbles: true }));
      }
    });
  });
  $('#btnSitePickerNew')?.addEventListener('click', () => {
    closeAllPopovers();
    $('#btnNewProfile')?.click();
  });
}

function enhancePaperSelects() {
  const chevron = '<svg class="chevron-svg" width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="M3 4.5L6 7.5L9 4.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  $$('select.paper-select-enhanced').forEach((sel) => {
    if (sel.dataset.enhanced === '1') return;
    sel.dataset.enhanced = '1';
    const wrap = document.createElement('div');
    wrap.className = 'popover-wrap paper-select-wrap';
    sel.parentNode.insertBefore(wrap, sel);
    wrap.appendChild(sel);
    sel.hidden = true;

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'paper-select-trigger';
    btn.setAttribute('aria-haspopup', 'listbox');
    btn.setAttribute('aria-expanded', 'false');
    btn.innerHTML = `<span class="paper-select-text">—</span>${chevron}`;
    wrap.appendChild(btn);

    const menu = document.createElement('div');
    menu.className = 'paper-popover paper-select-menu';
    menu.setAttribute('role', 'listbox');
    menu.hidden = true;
    wrap.appendChild(menu);

    const sync = () => {
      const opts = Array.from(sel.options);
      const active = opts.find((o) => o.value === sel.value) || opts[0];
      btn.querySelector('.paper-select-text').textContent = active ? active.textContent : '—';
      menu.innerHTML = opts.map((o) => {
        const isSel = o.value === sel.value;
        return `<button type="button" class="paper-select-opt${isSel ? ' selected' : ''}" role="option" aria-selected="${isSel ? 'true' : 'false'}" data-opt-val="${esc(o.value)}">
          <span>${esc(o.textContent)}</span>
          <span class="site-option-check">${isSel ? '✓' : ''}</span>
        </button>`;
      }).join('');
      menu.querySelectorAll('[data-opt-val]').forEach((item) => {
        item.addEventListener('click', () => {
          sel.value = item.dataset.optVal;
          closeAllPopovers();
          sync();
          sel.dispatchEvent(new Event('change', { bubbles: true }));
        });
      });
    };

    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const willOpen = menu.hidden;
      closeAllPopovers();
      if (willOpen) {
        sync();
        menu.hidden = false;
        btn.setAttribute('aria-expanded', 'true');
      }
    });

    sel.addEventListener('change', sync);
    const mo = new MutationObserver(sync);
    mo.observe(sel, { childList: true, subtree: true, attributes: true });
    sync();
  });
}

function renderProfileSelectors() {
  const filterSel = $('#selSiteFilter');
  const prevFilter = state.siteFilter;
  filterSel.innerHTML = [
    `<option value="all">全部站点 (${state.profiles.length})</option>`,
    ...state.profiles.map((p) => `<option value="${esc(p.id)}">${esc(p.name)} (${esc(p.id)})</option>`),
  ].join('');
  filterSel.value = state.profiles.some((p) => p.id === prevFilter) ? prevFilter : 'all';
  state.siteFilter = filterSel.value;
  renderSitePickerMenu();
  renderSiteKbMeta();

  const newSiteSel = $('#newSite');
  const prevSite = newSiteSel.value;
  newSiteSel.innerHTML = state.profiles.map((p) => {
    const langStr = (p.languages || ['zh']).join('/');
    const scopeStr = p._meta?.scope === 'workspace' ? '工作区' : '示例';
    return `<option value="${esc(p.id)}">${esc(p.name)} [${langStr} · ${scopeStr}]</option>`;
  }).join('');
  if (prevSite && state.profiles.some((p) => p.id === prevSite)) {
    newSiteSel.value = prevSite;
  }
  syncNewModalByProfile();
}

function renderSiteKbMeta() {
  const el = $('#profileKbMeta');
  if (!el) return;
  if (!state.siteFilter || state.siteFilter === 'all') {
    el.hidden = true;
    el.textContent = '';
    return;
  }
  const prof = profileById(state.siteFilter);
  const info = prof?.default_kb_info;
  if (!info || !info.name) {
    el.hidden = true;
    el.textContent = '';
    return;
  }
  el.hidden = false;
  el.title = info.path || '';
  el.textContent = info.exists
    ? `知识库：${info.name}（更新 ${info.mtime}）`
    : `知识库：${info.name}（未找到）`;
}

function renderKbSelects() {
  const opts = [
    '<option value="">— 从已入库知识库选择 —</option>',
    ...state.knowledgeBases.map((kb) => `<option value="${esc(kb.path)}">${esc(kb.name)} (${fmtBytes(kb.bytes)})</option>`),
  ].join('');
  $('#selNewKb').innerHTML = opts;
  $('#selProfKb').innerHTML = opts;
}

function syncNewModalByProfile() {
  const prof = profileById($('#newSite').value);
  if (!prof) return;
  $('#newEnTitleWrap').hidden = !(prof.languages || []).includes('en');
  const remembered = localStorage.getItem(`geo_kb_${prof.id}`) || prof.default_kb || '';
  if (remembered && !$('#newKb').value) {
    $('#newKb').value = remembered;
  }
}

async function uploadKbFile(file, targetInputSel, targetSelectSel) {
  toast(`正在导入知识库 ${file.name}…`);
  try {
    const content_base64 = await readFileAsBase64(file);
    const res = await api('/api/knowledge-bases/upload', {
      method: 'POST',
      body: JSON.stringify({ filename: file.name, content_base64 }),
    });
    state.knowledgeBases = res.knowledge_bases || [];
    renderKbSelects();
    $(targetInputSel).value = res.path;
    $(targetSelectSel).value = res.path;
    toast(`已选中并入库知识库：${res.name} (${fmtBytes(res.bytes)})`);
  } catch (e) {
    toast(e.message, true);
  }
}

async function openEnvModal() {
  await loadHealth();
  const h = state.health;
  if (!h) {
    $('#modalEnv').hidden = true;
    toast('暂时无法读取自检结果，请检查工作台连接。', true);
    return;
  }
  const skills = h.skills || {};
  const coreMissing = (h.missing_skills || []).filter(name => ['setup-geo-factory-skill', 'geo-article-factory'].includes(name));
  const copyHint = h.check_defensive_copy_available
    ? '正常和违规样稿均已实测。评审与正式导出会复查当前原稿。'
    : skills['anti-defensive-copy']
      ? '检查器运行失败。请恢复配套技能的 scripts/check_defensive_copy.py，再点环境自检。'
      : '请从 github.com/yucben/anti-defensive-copy-skill 安装到主技能同级目录，再点环境自检。';
  const nodeBinOk = Boolean(h.node_available);
  const nodeOk = Boolean(nodeBinOk && h.sharp_ok && h.markdown_it_ok);
  const installTarget = h.skill_dir || h.workspace || '.';
  const installCmd = `npm install --prefix "${installTarget}" sharp markdown-it`;
  const row = (label, ok, hint, extraHtml = '', badgeText = null) => `
    <div class="bank-row">
      <div style="min-width:0;flex:1"><strong>${esc(label)}</strong><p class="muted small">${esc(hint)}</p>${extraHtml}</div>
      <span class="badge ${ok ? 'ok' : 'warn'}">${esc(badgeText || (ok ? '正常' : '缺失'))}</span>
    </div>`;
  let nodeHint = 'WebP 压缩、SVG 栅格化与 HTML 编译均已就绪';
  let nodeExtra = '';
  if (!nodeBinOk) {
    nodeHint = '需要 Node.js 18 或更高版本。请从 nodejs.org 安装 LTS 版本并重启工作台。';
  } else if (!nodeOk) {
    nodeHint = '请在主技能目录安装或修复 sharp 和 markdown-it。';
    nodeExtra = `
      <div class="env-cmd-box">
        <button type="button" class="btn btn-primary btn-sm" id="btnAutoInstallNode">一键自动安装</button>
        <code>${esc(installCmd)}</code>
        <button type="button" class="btn btn-ghost btn-sm" id="btnCopyNodeCmd">复制</button>
      </div>`;
  }
  const upd = h.update;
  const verCur = h.version || upd?.current || '—';
  let verHint = `当前 v${verCur}（暂未连网核验，离线不影响使用）`;
  let verBadge = '离线';
  let verOk = true;
  if (upd?.has_update) {
    verHint = `当前 v${verCur} · 检测到新版本 v${upd.latest}`;
    verBadge = '有更新';
    verOk = false;
  } else if (upd?.status === 'ok') {
    verHint = `当前 v${verCur}（已是最新）`;
    verBadge = '最新';
  } else if (upd?.status === 'checking' || upd?.checking) {
    verHint = `当前 v${verCur}（正在后台检查更新…）`;
    verBadge = '检查中';
  } else if (upd?.status === 'disabled' || upd?.disabled) {
    verHint = `当前 v${verCur}（已关闭自动检查）`;
    verBadge = '已关闭';
  }
  const verExtra = upd?.has_update
    ? `<div class="env-cmd-box"><button type="button" class="btn btn-quiet btn-xs" id="btnEnvOpenUpdate">查看安全升级方式</button></div>`
    : '';
  $('#envDetailBody').innerHTML = [
    `<p class="mono-meta">工作区：${esc(h.workspace || '—')}</p>`,
    row('GEO Article Factory 版本', verOk, verHint, verExtra, verBadge),
    row('新手引导与文章生产', skills['setup-geo-factory-skill'] && skills['geo-article-factory'],
      coreMissing.length ? `请修复 ${coreMissing.join('、')}。` : h.preview_ready ? '可查看本地样稿并整理项目资料。' : '请检查下方运行环境。'),
    row('文案检查 · anti-defensive-copy（必装）', h.check_defensive_copy_available, copyHint, '',
      h.check_defensive_copy_available ? '已通过' : skills['anti-defensive-copy'] ? '待修复' : '待补装'),
    row('Python 3.9+', h.python_ok, `当前版本 ${h.python_version || ''}`),
    row('Node.js + sharp + markdown-it', nodeOk, nodeHint, nodeExtra),
    row('上游选题规划 Skill (geo-topic-planner)', Boolean(h.companion_planner_installed), '七大维度核心词库、市场路由多模型评审团与一键排期建篇'),
    row('本机评审团配置（可选）', Boolean(h.judge_panel_configured), '未配置时可导出评审提示词，手动录入评分。', '', h.judge_panel_configured ? '已配置' : '手动评审'),
    row('下游发布 Skill (geo-cms-publisher)', Boolean(h.companion_publisher_installed), '锁定 slug 发版与线上回填复测'),
  ].join('');
  const copyBtn = $('#btnCopyNodeCmd');
  if (copyBtn) copyBtn.addEventListener('click', () => copyText(installCmd, '已复制 Node 依赖安装命令'));
  const envUpdBtn = $('#btnEnvOpenUpdate');
  if (envUpdBtn) {
    envUpdBtn.addEventListener('click', () => {
      $('#modalEnv').hidden = true;
      renderSkillUpdateModal();
    });
  }
  const autoBtn = $('#btnAutoInstallNode');
  if (autoBtn) {
    autoBtn.addEventListener('click', async () => {
      autoBtn.disabled = true;
      autoBtn.textContent = '正在安装（约 5–20 秒）…';
      try {
        await api('/api/env/install-node-deps', { method: 'POST', body: '{}' });
        await openEnvModal();
        toast('Node 依赖 sharp 与 markdown-it 安装成功！');
      } catch (e) {
        autoBtn.disabled = false;
        autoBtn.textContent = '一键自动安装';
        toast(e.message, true);
      }
    });
  }
  $('#modalEnv').hidden = false;
}

/* Articles List */
function autoGrow(el) {
  if (!el) return;
  el.style.height = 'auto';
  el.style.height = `${el.scrollHeight}px`;
}

function updateTopPrimaryButton() {
  const topBtn = $('#btnTopPrimary');
  if (!topBtn) return;
  if (state.activeMode === 'planner') {
    topBtn.textContent = '发起评审';
  } else if (state.activeMode === 'publish') {
    topBtn.textContent = '导出 HTML';
  } else if (state.activeStep === 'assets') {
    topBtn.textContent = '保存配图';
  } else if (state.activeStep === 'preview') {
    topBtn.textContent = '编译验收 HTML';
  } else {
    topBtn.innerHTML = '保存草稿 <kbd class="kbd kbd-inv">⌘S</kbd>';
  }
}

function syncModeVisibility() {
  const mode = state.activeMode;
  $$('.mode-btn').forEach((b) => b.classList.toggle('active', b.dataset.mode === mode));
  $('#plannerView').hidden = mode !== 'planner';
  $('#articlesView').hidden = mode !== 'articles';
  $('#publishView').hidden = mode !== 'publish';
  if (mode === 'articles') {
    const hasArts = visibleArticles().length > 0;
    $('#emptyState').hidden = hasArts;
    $('#workspaceView').hidden = !hasArts || !state.detail;
    if (hasArts && state.activeStep === 'draft') {
      requestAnimationFrame(() => {
        autoGrow($('#inpMetaTitle'));
        autoGrow($('#draftTextarea'));
      });
    }
  } else {
    $('#emptyState').hidden = true;
    $('#workspaceView').hidden = true;
  }
  updateTopPrimaryButton();
}

async function switchMode(mode) {
  if (!['planner', 'articles', 'publish'].includes(mode)) return;
  state.activeMode = mode;
  syncModeVisibility();
  if (mode === 'articles') {
    renderArticleList();
    await alignArticleWithFilter();
  } else if (mode === 'planner' && plannerMod) {
    await plannerMod.loadOverview();
  } else if (mode === 'publish' && publishMod) {
    await publishMod.loadOverview();
  }
}

function renderJobBar(job) {
  const bar = $('#jobStatusBar');
  if (!bar || !job) return;
  bar.hidden = false;
  bar.classList.remove('done', 'failed');
  if (job.status === 'done') bar.classList.add('done');
  if (job.status === 'failed') bar.classList.add('failed');
  $('#jobStatusLabel').textContent = job.label || job.kind;
  $('#jobStatusElapsed').textContent = `${job.elapsed_sec ?? 0}s`;
  $('#jobStatusStage').textContent = job.error ? `失败：${job.error}` : (job.stage || job.status);
  const logEl = $('#jobLogTail');
  if (logEl) {
    const lines = job.log_tail || [];
    logEl.hidden = lines.length === 0;
    logEl.textContent = lines.slice(-6).join('\n');
  }
}

function trackJob(job, onComplete) {
  if (!job?.id) return;
  renderJobBar(job);
  if (job.status === 'done' || job.status === 'failed') {
    if (onComplete) onComplete(job);
    return;
  }
  if (trackedJobTimers.has(job.id)) {
    clearInterval(trackedJobTimers.get(job.id));
  }
  const timer = setInterval(async () => {
    try {
      const res = await api(`/api/jobs/${encodeURIComponent(job.id)}`);
      const cur = res.job;
      renderJobBar(cur);
      if (cur.status === 'done' || cur.status === 'failed') {
        clearInterval(timer);
        trackedJobTimers.delete(job.id);
        if (onComplete) await onComplete(cur);
      }
    } catch {
      clearInterval(timer);
      trackedJobTimers.delete(job.id);
    }
  }, 850);
  trackedJobTimers.set(job.id, timer);
}

async function resumeActiveJobs() {
  try {
    const res = await api('/api/jobs');
    const active = (res.jobs || []).find((j) => j.status === 'queued' || j.status === 'running');
    if (active) {
      trackJob(active, async (doneJob) => {
        if (state.activeMode === 'planner' && plannerMod) await plannerMod.loadOverview();
        if (doneJob.status === 'done') toast(`${doneJob.label} 已完成`);
      });
    }
  } catch { /* ignore */ }
}

let listRequest = 0;
let pendingSelection = null;

function visibleArticles() {
  return state.articles.filter(a => state.siteFilter === 'all' || a.site === state.siteFilter);
}

function setSiteFilter(site) {
  // Invalidate requests even if the new site is empty and will not start a new selection.
  pendingSelection = null;
  state.siteFilter = site;
  $('#selSiteFilter').value = site;
  renderSitePickerMenu();
  renderSiteKbMeta();
  renderArticleList();
}

async function openCreatedArticle(slug) {
  await loadArticles(false);
  const item = state.articles.find(a => a.slug === slug);
  if (!item) return;
  if (state.siteFilter !== 'all' && state.siteFilter !== item.site) {
    if (hasUnsavedChanges()) return toast('新文章已创建，请先保存当前文章的修改。', true);
    setSiteFilter(item.site);
  }
  state.activeMode = 'articles';
  syncModeVisibility();
  await selectArticle(slug);
}

async function alignArticleWithFilter() {
  const items = visibleArticles();
  if (!items.some(a => a.slug === pendingSelection?.slug)) pendingSelection = null;
  if (items.some(a => a.slug === state.activeSlug)) return;
  if (hasUnsavedChanges()) {
    $('#syncBanner').hidden = false;
    return;
  }
  state.activeSlug = null;
  state.detail = null;
  $('#previewFrame').removeAttribute('src');
  syncModeVisibility();
  if (state.activeMode === 'articles' && items.length && !pendingSelection) {
    await selectArticle(items[0].slug);
  }
}

async function loadArticles(selectFirstIfNone = true, polling = false) {
  const request = ++listRequest;
  const { articles = [] } = await api('/api/articles');
  if (request !== listRequest) return;
  if (polling && JSON.stringify(articles) === JSON.stringify(state.articles)) return;
  state.articles = articles;
  if (state.health?.installation_complete) {
    state.health.articles_count = articles.length;
    $('#envStatusText').textContent = `${state.health.profiles_count} 站点 · ${articles.length} 篇`;
  }
  renderSitePickerMenu();
  renderArticleList();
  syncModeVisibility();
  if (selectFirstIfNone) await alignArticleWithFilter();
  if (polling && state.activeMode === 'publish') await publishMod.loadOverview();
}

function renderArticleList() {
  const list = $('#articleList');
  const filtered = visibleArticles();
  const cntEl = $('#articleQueueCount');
  if (cntEl) cntEl.textContent = String(filtered.length);
  if (!filtered.length) {
    list.innerHTML = `<p class="muted small" style="padding:12px 6px">该站点筛选下暂无文章。</p>`;
    return;
  }
  list.innerHTML = filtered.map((a) => {
    // Only an up-to-date detail can confirm a review independently of HTML verification.
    const selected = state.detail?.slug === a.slug && state.detail.revision === a.revision
      ? articleProgress(state.detail) : null;
    const primaryLang = (a.languages || ['zh'])[0];
    const score = a.latest_scores?.[primaryLang]?.mean_score ?? a.latest_scores?.zh?.mean_score;
    const scoreBadge = selected && !selected.passed && typeof score === 'number'
      ? '<span class="score-pill warn">历史分</span>'
      : !selected && a.verify_passed !== true && typeof score === 'number'
      ? `<span class="score-pill muted">上次 ${score}</span>`
      : typeof score === 'number'
      ? `<span class="score-pill ${score >= 85 ? '' : 'warn'}">${score}</span>`
      : `<span class="score-pill muted">未评</span>`;
    const title = a.titles?.zh || a.titles?.en || a.slug;
    const siteTag = a.profile_name || a.site;
    const pubTag = a.publish?.status === 'published' ? ' · <span style="color:var(--ok-ink);font-weight:600">已发布</span>' : '';
    return `
      <button type="button" class="article-item ${a.slug === state.activeSlug && state.activeMode === 'articles' ? 'active' : ''}" data-slug="${esc(a.slug)}">
        <div class="article-item-title">${esc(title)}</div>
        <div class="article-item-meta">
          <span>${esc(siteTag)} · ${esc(selected?.label || phaseLabel(a.phase))}${pubTag}</span>
          ${scoreBadge}
        </div>
      </button>`;
  }).join('');
  $$('.article-item').forEach((btn) => {
    btn.addEventListener('click', async () => {
      if (state.activeMode !== 'articles') {
        state.activeMode = 'articles';
        syncModeVisibility();
      }
      await selectArticle(btn.dataset.slug);
    });
  });
}

async function selectArticle(slug) {
  if (!visibleArticles().some(a => a.slug === slug)) return;
  pendingSelection = null;
  const discard = unsavedSnapshot();
  if (discard && !confirm('当前文章有未保存的修改。确定放弃修改并载入文章？')) return;
  // Keep the previous article and its selection together until the newest request succeeds.
  const request = { slug };
  pendingSelection = request;
  try {
    const detail = await api(`/api/articles/${encodeURIComponent(slug)}`);
    if (pendingSelection !== request) return;
    const site = detail.state.profile_id || detail.state.site;
    if (detail.slug !== slug || (state.siteFilter !== 'all' && site !== state.siteFilter)) {
      throw new Error('文章所在站点已改变，请刷新列表。');
    }
    // A discard confirmation only covers the text visible when it was given.
    const latest = unsavedSnapshot();
    if (latest && latest !== discard) return toast('已保留刚才的修改，请先保存。', true);
    const changed = state.activeSlug !== slug;
    state.activeSlug = slug;
    state.detail = detail;
    clearDraftDirty();
    $('#syncBanner').hidden = true;
    const langs = detail.state.languages || ['zh'];
    if (!langs.includes(state.draftLang)) state.draftLang = langs[0];
    if (!langs.includes(state.reviewLang)) state.reviewLang = langs[0];
    if (!langs.includes(state.previewLang)) state.previewLang = langs[0];
    state.previewKind = detail.dist?.verify?.completed ? 'dist' : 'preview';
    if (isViewing() && !state.stepChosen) {
      const available = detail[state.previewKind]?.ready || {};
      const lang = available[state.previewLang] ? state.previewLang : langs.find(l => available[l]);
      if (lang) state.previewLang = lang;
      switchStep(lang ? 'preview' : 'draft', false);
    }
    renderWorkspace();
    syncModeVisibility();
    if (changed && state.activeMode === 'articles') {
      $('#articleList .article-item.active')?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    }
  } catch (e) {
    if (pendingSelection === request) toast(e.message, true);
  } finally {
    if (pendingSelection === request) pendingSelection = null;
  }
}

/* Workspace Rendering */
function renderLangSegs(containerSel, currentLang, onChange) {
  const langs = state.detail?.state?.languages || ['zh'];
  const el = $(containerSel);
  el.innerHTML = langs.map((l) => `
    <button type="button" class="seg-btn ${l === currentLang ? 'active' : ''}" data-lang="${l}">
      ${l === 'zh' ? '中文 (ZH)' : '英文 (EN)'}
    </button>`).join('');
  el.querySelectorAll('.seg-btn').forEach((b) => {
    b.addEventListener('click', () => onChange(b.dataset.lang));
  });
}

function articleProgress(d) {
  const langs = d.state.languages || ['zh'];
  const byLang = d.reviews?.status || {};
  const passed = langs.every(l => byLang[l]?.status === 'passed');
  const missing = new Set(langs.flatMap(l => byLang[l]?.missing_assets || []));
  let label = '待盲评';
  for (const [status, text] of [['error', '评审记录待核对'], ['stale', '需重新盲评'], ['failed', '盲评未通过']]) {
    const affected = langs.filter(l => byLang[l]?.status === status);
    if (affected.length) {
      label = affected.map(l => l === 'en' ? '英文' : '中文').join('、') + text;
      break;
    }
  }
  if (passed) {
    label = d.dist?.verify?.completed ? '已验收，可导出'
      : missing.size ? `盲评已通过，待补 ${missing.size} 张图` : '盲评已通过，待编译验收';
  } else if (label === '待盲评' && langs.some(l => !d.drafts?.[l]?.exists)) {
    label = '待完成草稿';
  }
  return { label, passed, missing };
}

function renderWorkspace() {
  const d = state.detail;
  if (!d) return;
  const st = d.state;
  const prof = d.profile || profileById(st.profile_id || st.site);

  const siteBadge = $('#hdrSiteBadge');
  if (siteBadge) {
    siteBadge.textContent = prof?.name || st.profile_name || st.site;
    siteBadge.className = 'status-text';
    siteBadge.style.background = '';
    siteBadge.style.color = '';
  }

  $('#hdrDate').textContent = st.publish_date || '';
  $('#hdrTitle').textContent = st.titles?.zh || st.titles?.en || d.slug;

  renderArticleList();
  const progress = articleProgress(d);
  $('#dotStep1').className = `step-dot ${st.languages.every(l => d.drafts?.[l]?.exists) ? 'ok' : ''}`;
  $('#dotStep2').className = `step-dot ${progress.passed ? 'ok' : d.reviews?.history?.length ? 'warn' : ''}`;
  $('#dotStep3').className = `step-dot ${progress.missing.size ? 'warn' : d.slots?.length ? 'ok' : ''}`;

  renderDraftStep();
  renderReviewStep();
  renderAssetsStep();
  for (const note of $$('#assetSlotsGrid .round-card .muted')) {
    note.setAttribute('data-edit-only', '');
    note.insertAdjacentHTML('afterend', '<p class="muted" data-view-only>Agent 尚未提交配图计划。生成图位后即可查看配图和图注。</p>');
  }
  renderPreviewStep();
}

/* Step 1: Draft & Fact Sheet */
function shortUrlLabel(u, primaryHost = '') {
  try {
    const parsed = new URL(u);
    const p = (parsed.pathname || '/').replace(/\/$/, '') || '/';
    const suffix = p + (parsed.search || '') + (parsed.hash || '');
    if (primaryHost && parsed.hostname !== primaryHost) {
      return `${parsed.hostname}${suffix}`;
    }
    return suffix;
  } catch {
    return u;
  }
}

function insertLinkAtCursor(url) {
  if (isViewing()) return;
  const ta = $('#draftTextarea');
  if (!ta) return;
  const start = ta.selectionStart ?? ta.value.length;
  const end = ta.selectionEnd ?? ta.value.length;
  const selected = ta.value.slice(start, end).trim();
  const label = selected || (state.draftLang === 'en' ? 'Learn more' : '相关页面说明');
  const mdLink = `[${label}](${url})`;
  ta.value = ta.value.slice(0, start) + mdLink + ta.value.slice(end);
  const anchorStart = start + 1;
  ta.focus();
  ta.setSelectionRange(anchorStart, anchorStart + label.length);
  markDraftDirty();
  $('#draftStatsLabel').textContent = `${ta.value.length} 字符（未保存）`;
  renderInternalLinksBar();
  toast(`已插入内链：${shortUrlLabel(url)}`);
}

function renderInternalLinksBar() {
  const d = state.detail;
  const bar = $('#internalLinksBar');
  const countEl = $('#linksCountInline');
  if (!d || !bar) return;
  const prof = d.profile || profileById(d.state?.profile_id || d.state?.site);
  const allowed = prof?.verified_links || [];
  if (!allowed.length) {
    if (countEl) countEl.textContent = '0/0';
    bar.innerHTML = `<p class="muted small">当前站点未配置白名单内链，可在「01 选题规划 → 词库操作 → 同步 Sitemap」拉取。</p>`;
    return;
  }
  const md = $('#draftTextarea')?.value || '';
  const found = [...md.matchAll(/\[[^\]]+\]\((https?:\/\/[^)\s]+)\)/g)].map((m) => m[1]);
  const allowedSet = new Set(allowed);
  const usedVerified = found.filter((u) => allowedSet.has(u));
  const usedSet = new Set(usedVerified);
  const unverified = [...new Set(found.filter((u) => !allowedSet.has(u)))];

  if (countEl) countEl.textContent = `${usedSet.size}/${allowed.length}`;

  let primaryHost = '';
  try { primaryHost = prof?.site_url ? new URL(prof.site_url).hostname : ''; } catch {}
  const kw = linksSearchQuery.trim().toLowerCase();
  const indexed = allowed
    .map((u, idx) => ({ u, idx, label: shortUrlLabel(u, primaryHost), isUsed: usedSet.has(u) }))
    .filter((item) => !kw || item.label.toLowerCase().includes(kw) || item.u.toLowerCase().includes(kw));

  const unverifiedHtml = unverified.length
    ? `<span class="badge err" title="${esc(unverified.join(', '))}">含 ${unverified.length} 条非白名单</span>`
    : '';

  const rowsHtml = indexed.slice(0, 80).map((item) => `
    <div class="link-drawer-row">
      <span class="link-drawer-path${item.isUsed ? ' used' : ''}" title="${esc(item.u)}">${item.isUsed ? '✓ ' : '+ '}${esc(item.label)}</span>
      <button type="button" class="btn btn-quiet btn-xs link-pill" data-link-idx="${item.idx}">插入</button>
    </div>
  `).join('');

  bar.innerHTML = `
    <div class="link-drawer-summary">
      <span>已插 ${usedVerified.length} 处 · 覆盖 ${usedSet.size}/${allowed.length} 页${kw ? `（筛选出 ${indexed.length} 条）` : ''}</span>
      ${unverifiedHtml}
    </div>
    ${rowsHtml || '<p class="muted small" style="padding:12px 0">无匹配白名单路径</p>'}`;
  bar.querySelectorAll('.link-pill').forEach((btn) => {
    btn.addEventListener('click', () => insertLinkAtCursor(allowed[Number(btn.dataset.linkIdx)]));
  });
}

function renderDraftStep() {
  const d = state.detail;
  renderLangSegs('#draftLangToggle', state.draftLang, (lang) => {
    if (lang === state.draftLang) return;
    if ((state.dirtyDraft || hasUnsavedMeta()) && !confirm('有未保存的修改，确定放弃修改并切换语言？')) return;
    state.draftLang = lang;
    clearDraftDirty();
    renderDraftStep();
  });
  const draft = d.drafts?.[state.draftLang] || { content: '', exists: false };
  $('#draftFilenameLabel').textContent = `draft.${state.draftLang}.md`;
  const ta = $('#draftTextarea');
  if (!state.dirtyDraft) {
    ta.value = draft.content || '';
    $('#draftStatsLabel').textContent = `${(draft.content || '').length} 字符`;
  } else {
    $('#draftStatsLabel').textContent = `${ta.value.length} 字符（未保存）`;
  }
  const titleEl = $('#inpMetaTitle');
  titleEl.value = d.state.titles?.[state.draftLang] || '';
  titleEl.placeholder = draft.title || '文章主标题 (H1)';
  $('#inpMetaDate').value = d.state.publish_date || '';
  $('#factsContent').textContent = d.fact_sheet?.content || '尚未生成 fact-sheet.md';
  $('#copyGateBox').hidden = true;
  requestAnimationFrame(() => {
    autoGrow(titleEl);
    autoGrow(ta);
  });
  renderInternalLinksBar();
}

async function refreshSavedArticle(previous, detail) {
  const updated = detail || await api(`/api/articles/${encodeURIComponent(previous.slug)}`);
  if (state.detail !== previous) return;
  // Keep the other sections' input values AND their original conflict tokens.
  // The last section to be saved will refresh the whole article.
  if (hasUnsavedChanges()) {
    $('#syncBanner').hidden = false;
    return;
  }
  state.detail = updated;
  $('#syncBanner').hidden = true;
  renderWorkspace();
}

async function saveDraft() {
  const d = state.detail;
  if (!d || isViewing()) return;
  const lang = state.draftLang;
  const content = $('#draftTextarea').value;
  const base_sha256 = (state.dirtyDraft && state.dirtyDraftBaseSha !== null)
    ? state.dirtyDraftBaseSha
    : (d.drafts?.[lang]?.sha256 || '');
  try {
    const res = await api(`/api/articles/${encodeURIComponent(d.slug)}/draft`, {
      method: 'PUT',
      body: JSON.stringify({ lang, content, base_sha256 }),
    });
    if (state.detail !== d || state.draftLang !== lang) return;
    d.drafts[lang] = { ...d.drafts[lang], content, sha256: res.sha256, exists: true };
    if ($('#draftTextarea').value === content) {
      clearDraftDirty();
      $('#draftStatsLabel').textContent = `${content.length} 字符`;
    } else state.dirtyDraftBaseSha = res.sha256;
    await refreshSavedArticle(d);
    toast(`已保存 draft.${lang}.md`);
  } catch (e) {
    if (state.detail !== d) return;
    if (e.status === 409) {
      toast('磁盘上的稿件已有更新。请先复制本地修改，再刷新核对。', true);
      $('#syncBanner').hidden = false;
    } else {
      toast(e.message, true);
    }
  }
}

async function saveMeta() {
  const d = state.detail;
  if (!d || isViewing()) return;
  const lang = state.draftLang;
  const title = $('#inpMetaTitle').value;
  const titles = { ...(d.state.titles || {}), [lang]: title.trim() };
  const publish_date = $('#inpMetaDate').value.trim();
  const changes = { base_sha256: d.state_sha256, titles };
  if (publish_date !== (d.state.publish_date || '')) changes.publish_date = publish_date;
  try {
    const res = await api(`/api/articles/${encodeURIComponent(d.slug)}/meta`, {
      method: 'PUT',
      body: JSON.stringify(changes),
    });
    if (state.detail !== d) return;
    if (state.draftLang === lang && $('#inpMetaTitle').value === title) {
      $('#inpMetaTitle').value = res.state.titles?.[lang] || '';
    }
    d.state = res.state;
    d.dist.verify = res.verify;
    d.state_sha256 = res.state_sha256;
    d.revision = res.revision;
    await refreshSavedArticle(d);
    toast('已更新标题与发布日期');
  } catch (e) {
    if (state.detail !== d) return;
    if (e.status === 409) {
      toast('磁盘上的文章信息已有更新。请先复制本地修改，再刷新核对。', true);
      $('#syncBanner').hidden = false;
    } else {
      toast(e.message, true);
    }
  }
}

async function runCopyCheck() {
  const d = state.detail;
  if (!d || isViewing()) return;
  if (state.dirtyDraft) return toast('请先保存当前正文再检查', true);
  const box = $('#copyGateBox');
  box.hidden = false;
  box.className = 'copy-gate-box';
  box.textContent = '正在检查已保存的正文…';
  try {
    const res = await api(`/api/articles/${encodeURIComponent(d.slug)}/check-copy`, {
      method: 'POST',
      body: JSON.stringify({ lang: state.draftLang }),
    });
    if (!res.available) {
      box.className = 'copy-gate-box warn';
      box.textContent = res.message;
      return;
    }
    box.className = `copy-gate-box ${!res.passed ? 'err' : res.warnings?.length ? 'warn' : 'ok'}`;
    box.textContent = res.output || (res.passed ? '文案检查通过' : '文案检查未通过');
  } catch (e) {
    box.className = 'copy-gate-box err';
    box.textContent = e.message;
  }
}

/* Step 2: Reviews */
function showReviewWarnings(warnings = []) {
  const box = $('#reviewWarnings');
  box.hidden = !warnings.length;
  box.textContent = warnings.join('\n');
}

function renderReviewStep() {
  showReviewWarnings();
  const d = state.detail;
  renderLangSegs('#reviewLangToggle', state.reviewLang, (lang) => {
    state.reviewLang = lang;
    renderReviewStep();
  });
  const gate = d.reviews?.status?.[state.reviewLang];
  const rounds = (d.reviews?.rounds || [])
    .filter((r) => r.lang === state.reviewLang)
    .sort((a, b) => (b.round || 0) - (a.round || 0));

  const container = $('#reviewRoundsContainer');
  $('#btnCopyRevisionPrompt').disabled = rounds.length === 0;
  if (!rounds.length) {
    container.innerHTML = `<div class="round-card"><p class="muted">当前语言（${state.reviewLang.toUpperCase()}）尚无盲评记录。Agent 完成评审后，结果会显示在这里。</p></div>`;
    return;
  }

  const dimMeta = [
    ['factual_fidelity', '事实忠实度', 25],
    ['geo_extractability', 'AI 引用密度', 30],
    ['conversion_clarity', '转化清晰度', 25],
    ['operator_clarity', '操作清晰度', 20],
  ];

  container.innerHTML = rounds.map((r) => {
    const dec = r.decision || '';
    const decBadge = dec.startsWith('pass') && (gate?.status !== 'passed' || gate.round !== r.round)
      ? '<span class="badge warn">历史成绩</span>'
      : dec.startsWith('pass')
      ? `<span class="badge ok">${dec === 'pass_fallback_80' ? '第 3 轮 ≥80 达标' : '≥85 达标通过'}</span>`
      : `<span class="badge warn">${esc(dec)}</span>`;
    const modeTag = r.review_mode === 'single_vendor_fallback' ? '<span class="badge warn">单厂商兜底</span>' : '';

    const reviewerCards = (r.results || []).filter((x) => x.parsed).map((x) => {
      const sc = x.parsed.scores || {};
      const bars = dimMeta.map(([k, lbl, max]) => {
        const val = Number(sc[k] ?? 0);
        const pct = Math.min(100, Math.round((val / max) * 100));
        return `<div class="dim-row"><span>${lbl}</span><div class="dim-bar"><div class="dim-fill" style="width:${pct}%"></div></div><span class="dim-val">${val}/${max}</span></div>`;
      }).join('');
      return `
        <div class="reviewer-box">
          <div class="slot-header-row">
            <strong>${esc(x.reviewer_model)}</strong>
            <span class="score-pill ${Number(x.parsed.total_score) >= 85 ? '' : 'warn'}">${esc(x.parsed.total_score)} 分</span>
          </div>
          ${bars}
        </div>`;
    }).join('');

    const p0Html = r.p0_blockers?.length
      ? `<div class="p0-box"><strong>P0 必改项（${r.p0_blockers.length} 条）</strong><ul class="issue-list">${r.p0_blockers.map((x) => `<li><code>${esc(x.reviewer)}</code>：${esc(x.item)}</li>`).join('')}</ul></div>`
      : '';
    const p1Html = r.p1_improvements?.length
      ? `<details><summary style="cursor:pointer;font-weight:600">P1 优化建议（${r.p1_improvements.length} 条）</summary><ul class="issue-list" style="margin-top:8px">${r.p1_improvements.map((x) => `<li><code>${esc(x.reviewer)}</code>：${esc(x.item)}</li>`).join('')}</ul></details>`
      : '';

    return `
      <article class="round-card">
        <div class="round-head">
          <div>
            <span class="mono-meta">Round ${r.round} · ${esc(r.timestamp || '')}</span>
            <div style="display:flex;align-items:center;gap:10px;margin-top:4px;flex-wrap:wrap">
              <span class="score-big">${r.mean_score ?? '—'}</span>
              ${decBadge}
              ${modeTag}
              <span class="mono-meta">事实底线最低：${r.min_factual_fidelity ?? '—'}/25</span>
            </div>
          </div>
        </div>
        <div class="reviewers-grid">${reviewerCards}</div>
        ${p0Html}
        ${p1Html}
      </article>`;
  }).join('');
}

/* Step 3: Assets Station */
function slotShortDescription(slot) {
  for (const field of ['shooting_brief', 'alt_zh', 'caption_zh', 'alt_en', 'caption_en']) {
    const text = String(slot[field] ?? '').trim();
    if (text) return text;
  }
  return '';
}

function slotImage(slot, lang, label) {
  const separate = lang === 'en' && slot.file_en;
  const file = separate ? slot.file_en : slot.file;
  const url = separate ? slot.url_en : slot.url;
  const bytes = separate ? slot.bytes_en : slot.bytes;
  const alt = slot[`alt_${lang}`] || '';
  const src = url ? `${esc(url)}?t=${Date.now()}` : '';
  const attrs = `data-slot-id="${esc(slot.id || '')}" data-lang="${lang}"`;
  return `
    <div class="slot-visual-wrap">
      ${url ? `<button type="button" class="slot-zoom-btn" data-zoom-url="${src}" data-zoom-cap="${esc(file + ' · ' + alt)}">查看大图 ↗</button>` : ''}
      <label class="slot-dropzone" ${attrs}>
        <input type="file" class="slot-file-input" ${attrs} accept=".jpg,.jpeg,.png,.webp,.jfif,.gif,.svg" ${slot.id ? '' : 'disabled'} hidden>
        ${url ? `<img src="${src}" alt="${esc(alt)}"><span class="slot-overlay-hint">点击或拖入图片替换</span>`
          : `<div class="slot-empty-msg"><strong>待补图 · ${esc(file || slot.id)}</strong><br><span class="small" data-edit-only>点击或拖入图片上传</span></div>`}
      </label>
    </div>
    <div class="slot-body">
      <div class="slot-header-row">
        <div>${label} <code style="font-size:12px">${esc(file || '')}</code></div>
        <span class="mono-meta">${url ? fmtBytes(bytes) : '待补图'}</span>
      </div>
      ${slot.id ? '' : '<span class="muted small">此图位缺少唯一编号，暂时无法绑定图片。</span>'}
    </div>`;
}

export function renderSlotCards(slots, langs) {
  return slots.map((s, idx) => {
    const role = s.role === 'cover' ? '封面' : s.role === 'diagram' ? '示意图' : '正文配图';
    const separate = langs.includes('en') && s.file_en && s.file_en !== s.file;
    const images = separate ? langs : [langs[0]];
    const placement = String(s.placement ?? '').trim();
    const hasEmptyMeta = langs.some(l => !String(s['alt_' + l] ?? '').trim() || !String(s['caption_' + l] ?? '').trim());
    return `
      <article class="slot-card" data-slot-index="${idx}" data-slot-id="${esc(s.id || '')}">
        <div class="slot-brief-box">
          <span class="slot-brief-label">配图说明</span>
          <span class="slot-brief-text">${esc(slotShortDescription(s) || '待补充')}</span>
          ${placement ? `<span class="slot-placement-tag">位置：${esc(placement)}</span>` : ''}
        </div>
        ${images.map(l => slotImage(s, l, `<span class="badge">${separate ? l === 'en' ? '英文' : '中文' : ''}${role}</span>`)).join('')}
        <details class="slot-meta-details"${hasEmptyMeta ? ' open' : ''}>
          <summary>编辑 Alt 与图注 · 修改后需重跑盲评</summary>
          ${langs.map(l => `
            <label class="field-stack">
              <span>${l === 'en' ? '英文' : '中文'} Alt</span>
              <input type="text" class="inp-alt-${l}" value="${esc(s['alt_' + l] || '')}">
            </label>
            <label class="field-stack">
              <span>${l === 'en' ? '英文' : '中文'}图注</span>
              <input type="text" class="inp-cap-${l}" value="${esc(s['caption_' + l] || '')}">
            </label>`).join('')}
        </details>
      </article>`;
  }).join('');
}

function renderAssetsStep() {
  const d = state.detail;
  const slots = d.slots || [];
  const grid = $('#assetSlotsGrid');
  if (!slots.length) {
    grid.innerHTML = '<div class="round-card"><p class="muted">盲评前，请先在 assets/manifest.json 写好配图计划，并在正文中引用对应文件。照片可以稍后上传。</p></div>';
    return;
  }
  const langs = (d.state.languages || ['zh']).filter(l => l === 'zh' || l === 'en');
  grid.innerHTML = renderSlotCards(slots, langs);
  syncViewerFields();
  grid.querySelectorAll('.slot-zoom-btn').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      openLightbox(btn.dataset.zoomUrl, btn.dataset.zoomCap);
    });
  });

  $$('.slot-file-input').forEach((inp) => {
    inp.addEventListener('change', async () => {
      const file = inp.files?.[0];
      inp.value = '';
      if (file) await uploadAssetToSlot(file, inp.dataset.slotId, inp.dataset.lang);
    });
  });

  $$('.slot-dropzone').forEach((zone) => {
    zone.addEventListener('dragover', (e) => {
      e.preventDefault();
      if (!isViewing()) zone.classList.add('drag-over');
    });
    zone.addEventListener('dragleave', () => zone.classList.remove('drag-over'));
    zone.addEventListener('drop', async (e) => {
      e.preventDefault();
      zone.classList.remove('drag-over');
      if (isViewing()) return;
      const f = e.dataTransfer?.files?.[0];
      if (f && zone.dataset.slotId) await uploadAssetToSlot(f, zone.dataset.slotId, zone.dataset.lang);
    });
  });
}

async function uploadAssetToSlot(file, slotId = '', langSlot = 'zh') {
  const d = state.detail;
  if (!d || isViewing()) return;
  // Switching to or from SVG can also rewrite the draft's image references.
  if (state.dirtyDraft || hasUnsavedAssets()) return toast('请先保存改过的正文、Alt 和图注，再上传图片。', true);
  toast(`正在上传 ${file.name}…`);
  try {
    const content_base64 = await readFileAsBase64(file);
    if (state.detail !== d || isViewing()) return;
    const res = await api(`/api/articles/${encodeURIComponent(d.slug)}/assets/upload`, {
      method: 'POST',
      body: JSON.stringify({ filename: file.name, content_base64, slot_id: slotId, lang_slot: langSlot, base_sha256: d.manifest_sha256 }),
    });
    if (state.detail !== d) return;
    // A pending title or newly typed caption defers a full render. The next
    // save must still refer to the uploaded file and its new manifest.
    d.manifest_sha256 = res.detail.manifest_sha256;
    d.slots = res.detail.slots;
    if (hasUnsavedChanges() && !hasUnsavedAssets()) renderAssetsStep();
    await refreshSavedArticle(d, res.detail);
    toast(`已归档并绑定：${res.file} (${fmtBytes(res.bytes)})`);
  } catch (e) {
    if (state.detail !== d) return;
    if (e.status === 409) {
      toast('磁盘上的配图清单已有更新。请先刷新核对后再上传。', true);
      $('#syncBanner').hidden = false;
    } else {
      toast(e.message, true);
    }
  }
}

async function saveManifest() {
  const d = state.detail;
  if (!d || isViewing()) return;
  const submitted = assetFields().map(input => [input, input.value]);
  const cards = $$('.slot-card');
  const images = (d.slots || []).map((orig, idx) => {
    const card = cards[idx];
    return {
      id: orig.id,
      file: orig.file,
      ...(orig.file_en ? { file_en: orig.file_en } : {}),
      source: orig.source,
      role: orig.role,
      placement: orig.placement,
      shooting_brief: orig.shooting_brief,
      alt_zh: card?.querySelector('.inp-alt-zh')?.value.trim() ?? orig.alt_zh ?? '',
      caption_zh: card?.querySelector('.inp-cap-zh')?.value.trim() ?? orig.caption_zh ?? '',
      alt_en: card?.querySelector('.inp-alt-en')?.value.trim() ?? orig.alt_en ?? '',
      caption_en: card?.querySelector('.inp-cap-en')?.value.trim() ?? orig.caption_en ?? '',
    };
  });
  try {
    const res = await api(`/api/articles/${encodeURIComponent(d.slug)}/manifest`, {
      method: 'PUT',
      body: JSON.stringify({ base_sha256: d.manifest_sha256, images }),
    });
    if (state.detail !== d) return;
    d.manifest_sha256 = res.manifest_sha256;
    for (const [input, value] of submitted) {
      if (input.value === value) input.value = value.trim();
      input.defaultValue = value.trim();
    }
    await refreshSavedArticle(d);
    toast('已保存配图 Alt 与图注');
  } catch (e) {
    if (state.detail !== d) return;
    if (e.status === 409) {
      toast('磁盘上的配图清单已有更新。请先复制本地修改，再刷新核对。', true);
      $('#syncBanner').hidden = false;
    } else {
      toast(e.message, true);
    }
  }
}

/* Step 4: Preview & Export */
function renderPreviewStep() {
  const d = state.detail;
  if (!d) return;
  if (isViewing() && !$('#syncBanner').hidden) {
    $('#hdrPhaseBadge').textContent = '等待同步';
    $('#deviceFrame').hidden = true;
    $('#previewFrame').removeAttribute('src');
    $('#previewEmpty').hidden = false;
    $('#verifySummary').textContent = '当前稿件有更新，点击「同步最新状态」查看最新版本。';
    $('#btnCopyHtml').disabled = true;
    $('#btnDownloadHtml').removeAttribute('href');
    return;
  }
  const pBadge = $('#hdrPhaseBadge');
  if (pBadge) {
    const dotCls = d.dist?.verify?.completed ? 'dot-ok' : 'dot-warn';
    pBadge.className = 'status-text';
    pBadge.innerHTML = `<span class="status-dot ${dotCls}"></span>${esc(articleProgress(d).label)}`;
  }
  $('#dotStep4').className = `step-dot ${d.dist?.verify?.completed ? 'ok' : ''}`;
  renderLangSegs('#previewLangToggle', state.previewLang, (lang) => {
    state.previewLang = lang;
    renderPreviewStep();
  });

  $$('#previewKindToggle .seg-btn').forEach((b) => b.classList.toggle('active', b.dataset.kind === state.previewKind));
  $$('#viewportToggle .seg-btn').forEach((b) => b.classList.toggle('active', b.dataset.vp === state.viewport));

  const frame = $('#deviceFrame');
  frame.className = `device-frame ${state.viewport}`;

  const ready = state.previewKind === 'dist'
    ? d.dist?.verify?.completed && d.dist?.ready?.[state.previewLang]
    : d.preview?.ready?.[state.previewLang];
  const iframe = $('#previewFrame');
  const empty = $('#previewEmpty');

  if (ready) {
    frame.hidden = false;
    empty.hidden = true;
    iframe.src = `/api/articles/${encodeURIComponent(d.slug)}/html?kind=${state.previewKind}&lang=${state.previewLang}&t=${Date.now()}`;
  } else {
    frame.hidden = true;
    empty.hidden = false;
    iframe.removeAttribute('src');
  }

  const verify = d.dist?.verify;
  const rep = Array.isArray(verify?.reports)
    ? verify.reports.find((r) => typeof r?.file === 'string' && r.file.endsWith(`-${state.previewLang}.html`))
    : null;
  const summaryEl = $('#verifySummary');
  const gate = d.reviews?.status?.[state.previewLang];
  if (gate?.status !== 'passed' || gate.missing_assets.length) {
    summaryEl.textContent = gate?.status === 'stale'
      ? '本语言的盲评依据已变，待重新盲评。'
      : gate?.status === 'passed' ? `还缺 ${gate.missing_assets.join('、')}。补齐后可编译验收。`
      : '待 Agent 完成盲评和正式验收。';
  } else if (rep) {
    const cap = rep.max_bytes || 2 * 1024 * 1024;
    const capMib = (cap / (1024 * 1024)).toFixed(2);
    const pct = Math.min(100, Math.round((rep.bytes / cap) * 100));
    const fillCls = pct > 90 ? 'err' : pct > 75 ? 'warn' : '';
    summaryEl.innerHTML = `
      <span class="badge ${verify.completed ? 'ok' : rep.passed === true ? 'warn' : 'err'}">${verify.completed ? '正式验收通过' : rep.passed === true ? '待正式验收' : '验收未通过'}</span>
      ${verify.reasons?.length ? `<span class="muted small">${esc(verify.reasons[0])}</span>` : ''}
      <span class="budget-meter">
        <span>${rep.mib} / ${capMib} MiB (${pct}%)</span>
        <span class="budget-track"><span class="budget-fill ${fillCls}" style="width:${pct}%"></span></span>
      </span>
      <span class="mono-meta">${rep.image_count} 图内嵌 · ${rep.anchor_count} 锚点 · ${rep.table_count} 表格</span>
      ${rep.errors?.length ? `<span class="badge err">${esc(rep.errors[0])}</span>` : ''}
      ${Array.isArray(rep.warnings) && rep.warnings.length ? `<span class="muted small">${esc(rep.warnings.join(' · '))}</span>` : ''}`;
  } else {
    summaryEl.textContent = '编译并验收后，这里会显示正式 HTML 的检查结果。';
  }

  const distReady = Boolean(articleProgress(d).passed && d.dist?.ready?.[state.previewLang] && verify?.completed && rep?.passed);
  $('#btnCopyHtml').disabled = !distReady;
  const dl = $('#btnDownloadHtml');
  dl.classList.toggle('disabled', !distReady);
  if (distReady) {
    dl.href = `/api/articles/${encodeURIComponent(d.slug)}/html?kind=dist&lang=${state.previewLang}&download=1`;
    dl.download = `${d.slug}-${state.previewLang}.html`;
  } else {
    dl.removeAttribute('href');
    dl.removeAttribute('download');
  }
}

async function runBuild(mode) {
  const d = state.detail;
  if (!d || isViewing()) return;
  if (hasUnsavedChanges()) return toast('请先保存文章修改，再开始编译。', true);
  toast(mode === 'dist' ? '正在编译并执行 CMS 验收…' : '正在编译本地预览…');
  try {
    const res = await api(`/api/articles/${encodeURIComponent(d.slug)}/build`, {
      method: 'POST',
      body: JSON.stringify({ mode }),
    });
    if (state.detail !== d || hasUnsavedChanges()) return;
    state.detail = res.detail;
    state.previewKind = mode;
    renderWorkspace();
    loadArticles(false);
    if (mode === 'dist') {
      toast(res.verify?.completed ? '正式验收通过，可导出 HTML' : '正式验收未通过，请查看检查结果', !res.verify?.completed);
    } else {
      toast('预览编译完成');
    }
  } catch (e) {
    toast(e.message, true);
  }
}

function switchStep(step, explicit = true) {
  if (explicit) state.stepChosen = true;
  state.activeStep = step;
  $$('.step-tab').forEach((t) => t.classList.toggle('active', t.dataset.step === step));
  $$('.step-panel').forEach((p) => { p.hidden = p.id !== `panel-${step}`; });
  updateTopPrimaryButton();
  if (step === 'draft') {
    requestAnimationFrame(() => {
      autoGrow($('#inpMetaTitle'));
      autoGrow($('#draftTextarea'));
    });
  }
}

function startRevisionPoll() {
  if (state.pollTimer) clearInterval(state.pollTimer);
  let checking = false;
  async function check() {
    if (document.hidden || checking) return;
    checking = true;
    try {
      await loadArticles(true, true);
      if (state.activeSlug && state.detail) {
        const cur = state.articles.find((a) => a.slug === state.activeSlug);
        const detail = state.detail;
        if (cur && cur.revision !== detail.revision) {
          $('#syncBanner').hidden = false;
          if (isViewing()) renderPreviewStep();
        } else if (cur && cur.verify_passed !== (detail.dist?.verify?.completed ?? null)) {
          // The checker can change without an article edit. Leave unsaved text alone.
          const updated = await api(`/api/articles/${encodeURIComponent(cur.slug)}`);
          if (state.detail !== detail || updated.revision !== detail.revision) return;
          detail.dist = updated.dist;
          detail.state.phase = updated.state.phase;
          renderArticleList();
          renderPreviewStep();
        }
      }
    } catch {} finally {
      checking = false;
    }
  }
  state.pollTimer = setInterval(check, 4000);
  document.addEventListener('visibilitychange', check);
}

async function exportHtmlFolder() {
  const btn = $('#btnExportHtmlFolder');
  if (!btn || btn.disabled) return;
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = '导出中…';
  try {
    const res = await api('/api/export-html-folder', {
      method: 'POST',
      body: JSON.stringify({ site: state.siteFilter || 'all' }),
    });
    const shown = res.display_path || res.folder;
    showExportWarnings($, res.warnings);
    toast(`已导出 ${res.count} 份正式 HTML → ${shown}`);
  } catch (e) {
    toast(e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

function getCommandItems() {
  const cmds = [
    { cat: '阶段', label: '前往 01 选题规划台账', run: () => switchMode('planner') },
    { cat: '阶段', label: '前往 02 文章生产双栏', run: () => switchMode('articles') },
    { cat: '阶段', label: '前往 03 发布与 AI 引用复测分栏', run: () => switchMode('publish') },
    { cat: '抽屉', label: '发起多模型评审打分', run: async () => { await switchMode('planner'); openDrawer('drawerPlannerScore'); } },
    { cat: '抽屉', label: '查看并探活多模型评审团', run: async () => { await switchMode('planner'); openDrawer('drawerPlannerJudges'); } },
    { cat: '抽屉', label: '查看历史评审结果与转建篇', run: async () => { await switchMode('planner'); openDrawer('drawerPlannerRuns'); } },
    { cat: '写作', label: '检索白名单内链助手', run: () => { if (state.activeMode !== 'articles') switchMode('articles'); openDrawer('drawerInternalLinks'); $('#inpLinksSearch')?.focus(); } },
    { cat: '写作', label: '打开 Fact Sheet 事实账本', run: () => { if (state.activeMode !== 'articles') switchMode('articles'); openDrawer('drawerFactSheet'); } },
    { cat: '写作', label: '切换到 3 配图工位（查看/替换图片）', run: () => { if (state.activeMode !== 'articles') switchMode('articles'); switchStep('assets'); } },
    { cat: '写作', label: '切换到 4 预览与导出 HTML', run: () => { if (state.activeMode !== 'articles') switchMode('articles'); switchStep('preview'); } },
    { cat: '运维', label: '新建 GEO 文章任务', run: () => $('#btnNewArticle')?.click() },
    { cat: '运维', label: '新建项目站点 Profile', run: () => $('#btnNewProfile')?.click() },
    { cat: '运维', label: '导入选题规划表 (.xlsx/.csv)', run: () => $('#btnImportBank')?.click() },
    { cat: '运维', label: '导出正式 HTML 文件夹', run: () => exportHtmlFolder() },
    { cat: '运维', label: '本地运行环境自检', run: openEnvModal },
  ];
  for (const p of state.profiles) {
    cmds.push({
      cat: '站点',
      label: `切换站点 → ${p.name} (${p.id})`,
      run: () => {
        const sel = $('#selSiteFilter');
        if (sel) { sel.value = p.id; sel.dispatchEvent(new Event('change')); }
      },
    });
  }
  for (const a of visibleArticles().slice(0, 12)) {
    cmds.push({
      cat: '文章',
      label: a.titles?.zh || a.titles?.en || a.slug,
      run: async () => {
        state.activeMode = 'articles';
        syncModeVisibility();
        await selectArticle(a.slug);
      },
    });
  }
  return cmds;
}

function renderCmdList() {
  const inp = $('#cmdInput');
  const listEl = $('#cmdList');
  if (!inp || !listEl) return;
  const kw = (inp.value || '').trim().toLowerCase();
  const items = getCommandItems().filter((c) => !kw || `${c.cat} ${c.label}`.toLowerCase().includes(kw));
  if (cmdIndex >= items.length) cmdIndex = Math.max(0, items.length - 1);
  listEl.innerHTML = items.map((c, idx) => `
    <button type="button" class="cmd-item${idx === cmdIndex ? ' selected' : ''}" data-cmd-idx="${idx}">
      <span class="truncate">${esc(c.label)}</span>
      <span class="cmd-cat">${esc(c.cat)}</span>
    </button>
  `).join('') || `<div class="muted small" style="padding:12px">没有匹配的命令</div>`;
  listEl.querySelectorAll('[data-cmd-idx]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const it = items[Number(btn.dataset.cmdIdx)];
      closeCmdPalette();
      if (it) it.run();
    });
  });
}

function openCmdPalette() {
  if (isViewing()) return;
  closeAllPopovers();
  const bd = $('#cmdBackdrop');
  const inp = $('#cmdInput');
  if (!bd || !inp) return;
  cmdIndex = 0;
  inp.value = '';
  bd.hidden = false;
  renderCmdList();
  inp.focus();
}

/* Wire Events */
function bindEvents() {
  initViewer();
  for (const type of ['dragover', 'drop']) {
    document.addEventListener(type, e => {
      if (isViewing()) {
        e.preventDefault();
        e.stopPropagation();
      }
    }, true);
  }
  $('#envStatusTrigger').addEventListener('click', openEnvModal);
  $('#btnUpdateBadge')?.addEventListener('click', renderSkillUpdateModal);
  $('#btnMenuEnv')?.addEventListener('click', () => { closeAllPopovers(); openEnvModal(); });
  $('#btnMenuNewArticle')?.addEventListener('click', () => { closeAllPopovers(); $('#btnNewArticle')?.click(); });
  $('#btnMenuImportBank')?.addEventListener('click', () => { closeAllPopovers(); $('#btnImportBank')?.click(); });

  // Topbar & Planner popover menus
  const bindPopover = (btnSel, popSel) => {
    const btn = $(btnSel);
    const pop = $(popSel);
    if (!btn || !pop) return;
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const willOpen = pop.hidden;
      closeAllPopovers();
      pop.hidden = !willOpen;
      btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    });
  };
  bindPopover('#sitePickerBtn', '#sitePickerPopover');
  bindPopover('#btnOpsMenu', '#opsPopover');
  bindPopover('#btnPlannerOpsMenu', '#plannerOpsPopover');
  enhancePaperSelects();
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.popover-wrap')) closeAllPopovers();
  });

  // Right-slide drawers triggers & backdrop
  $('#btnOpenScoreDrawer')?.addEventListener('click', () => openDrawer('drawerPlannerScore'));
  $('#btnOpenJudgesDrawer')?.addEventListener('click', () => openDrawer('drawerPlannerJudges'));
  $('#btnOpenRunsDrawer')?.addEventListener('click', () => openDrawer('drawerPlannerRuns'));
  $('#btnOpenLinksDrawer')?.addEventListener('click', () => {
    openDrawer('drawerInternalLinks');
    setTimeout(() => $('#inpLinksSearch')?.focus(), 60);
  });
  $('#jobStatusBar')?.addEventListener('click', () => openDrawer('drawerJobLog'));
  $('#drawerBackdrop')?.addEventListener('click', closeAllDrawers);
  $$('[data-close-drawer]').forEach((b) => b.addEventListener('click', closeAllDrawers));

  // Search inside Internal Links Drawer
  $('#inpLinksSearch')?.addEventListener('input', (e) => {
    linksSearchQuery = e.target.value || '';
    renderInternalLinksBar();
  });

  // Image Lightbox
  $('#btnCloseLightbox')?.addEventListener('click', closeLightbox);
  $('#imageLightbox')?.addEventListener('click', (e) => {
    if (e.target === $('#imageLightbox')) closeLightbox();
  });

  // Instant ⌘K Command Palette
  $('#btnOpenCmd')?.addEventListener('click', openCmdPalette);
  $('#cmdBackdrop')?.addEventListener('click', (e) => {
    if (e.target === $('#cmdBackdrop')) closeCmdPalette();
  });
  $('#cmdInput')?.addEventListener('input', () => { cmdIndex = 0; renderCmdList(); });
  $('#cmdInput')?.addEventListener('keydown', (e) => {
    const items = $$('#cmdList .cmd-item');
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      cmdIndex = Math.min(items.length - 1, cmdIndex + 1);
      renderCmdList();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      cmdIndex = Math.max(0, cmdIndex - 1);
      renderCmdList();
    } else if (e.key === 'Enter') {
      e.preventDefault();
      items[cmdIndex]?.click();
    }
  });

  // Topbar stage-adaptive Primary CTA
  $('#btnTopPrimary')?.addEventListener('click', () => {
    if (isViewing()) return;
    if (state.activeMode === 'planner') openDrawer('drawerPlannerScore');
    else if (state.activeMode === 'publish') exportHtmlFolder();
    else if (state.activeStep === 'assets') saveManifest();
    else if (state.activeStep === 'preview') runBuild('dist');
    else return saveDraft();
  });

  $$('.mode-btn').forEach((b) => b.addEventListener('click', () => switchMode(b.dataset.mode)));
  $('#selSiteFilter').addEventListener('change', async (e) => {
    const site = e.target.value;
    const current = state.detail?.state;
    if (site !== 'all' && site !== (current?.profile_id || current?.site) && hasUnsavedChanges()) {
      e.target.value = state.siteFilter;
      return toast('请先保存文章修改，再切换站点。', true);
    }
    setSiteFilter(site);
    await alignArticleWithFilter();
    if (state.activeMode === 'planner' && plannerMod) plannerMod.loadOverview();
    if (state.activeMode === 'publish' && publishMod) publishMod.loadOverview();
  });
  $('#btnExportHtmlFolder')?.addEventListener('click', () => { closeAllPopovers(); exportHtmlFolder(); });

  $$('.step-tab').forEach((t) => t.addEventListener('click', () => switchStep(t.dataset.step)));

  $('#btnRefreshArticle').addEventListener('click', () => state.activeSlug && selectArticle(state.activeSlug));
  $('#btnSyncRefresh').addEventListener('click', () => state.activeSlug && selectArticle(state.activeSlug));
  $('#btnCopyAgentPrompt').addEventListener('click', () => state.detail && copyText(state.detail.agent_prompt, '已复制 Agent 开工指令'));

  // Step 1 (Single Continuous Paper Scroll autoGrow + single Primary CTA)
  $('#inpMetaTitle').addEventListener('input', () => autoGrow($('#inpMetaTitle')));
  $('#inpMetaTitle').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); if (!isViewing()) saveMeta(); }
  });
  $('#draftTextarea').addEventListener('input', () => {
    markDraftDirty();
    const ta = $('#draftTextarea');
    $('#draftStatsLabel').textContent = `${ta.value.length} 字符（未保存）`;
    autoGrow(ta);
    renderInternalLinksBar();
  });
  window.addEventListener('resize', () => {
    if (state.activeMode === 'articles' && state.activeStep === 'draft') {
      autoGrow($('#inpMetaTitle'));
      autoGrow($('#draftTextarea'));
    }
  });
  $('#btnSaveDraft')?.addEventListener('click', saveDraft);
  $('#btnSaveMeta').addEventListener('click', saveMeta);
  $('#btnCheckCopy').addEventListener('click', runCopyCheck);
  $('#btnToggleFactSheet').addEventListener('click', () => openDrawer('drawerFactSheet'));
  $('#btnCloseFacts').addEventListener('click', closeAllDrawers);

  document.addEventListener('keydown', (e) => {
    if (isViewing() && (e.metaKey || e.ctrlKey) && ['k', 's'].includes(e.key.toLowerCase())) {
      e.preventDefault();
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if ($('#cmdBackdrop')?.hidden) openCmdPalette();
      else closeCmdPalette();
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
      if (state.activeMode === 'articles' && state.activeStep === 'draft' && state.activeSlug) {
        e.preventDefault();
        saveDraft();
      }
    } else if (e.key === 'Escape') {
      closeCmdPalette();
      closeLightbox();
      closeAllDrawers();
      closeAllPopovers();
      $$('.modal-backdrop').forEach((m) => { m.hidden = true; });
    }
  });

  // Step 2
  $('#btnToggleManualReview').addEventListener('click', () => {
    const d = $('#manualReviewDrawer');
    d.hidden = !d.hidden;
  });
  $('#btnGenBlindPrompt').addEventListener('click', async () => {
    const d = state.detail;
    if (!d) return;
    try {
      const res = await api(`/api/articles/${encodeURIComponent(d.slug)}/review/prompt`, {
        method: 'POST',
        body: JSON.stringify({ lang: state.reviewLang, round: Number($('#selManualRound').value) }),
      });
      showReviewWarnings(res.warnings);
      await copyText(res.prompt, '已生成并复制本轮盲评 Prompt');
    } catch (e) { toast(e.message, true); }
  });
  $('#btnIngestReview').addEventListener('click', async () => {
    const d = state.detail;
    if (!d) return;
    const responses = [];
    const rev1Model = ($('#inpRev1Model')?.value || '').trim() || 'gpt-6.1-sol';
    const rev2Model = ($('#inpRev2Model')?.value || '').trim() || 'claude-opus-5-5';
    if ($('#txtRev1').value.trim()) responses.push({ model: rev1Model, text: $('#txtRev1').value });
    if ($('#txtRev2').value.trim()) responses.push({ model: rev2Model, text: $('#txtRev2').value });
    if (!responses.length) return toast('请至少粘贴一份模型评审回复', true);
    try {
      const res = await api(`/api/articles/${encodeURIComponent(d.slug)}/review/ingest`, {
        method: 'POST',
        body: JSON.stringify({
          lang: state.reviewLang,
          round: Number($('#selManualRound').value),
          review_mode: $('#selReviewMode').value,
          responses,
        }),
      });
      if (state.detail !== d) return;
      $('#txtRev1').value = '';
      $('#txtRev2').value = '';
      await refreshSavedArticle(d, res.detail);
      showReviewWarnings(res.summary.warnings);
      toast(`计分完成：均分 ${res.summary.mean_score}（${res.summary.decision}）`);
    } catch (e) { toast(e.message, true); }
  });
  $('#btnCopyRevisionPrompt').addEventListener('click', () => {
    const rounds = (state.detail?.reviews?.rounds || []).filter((r) => r.lang === state.reviewLang);
    const latest = rounds.sort((a, b) => b.round - a.round)[0];
    if (!latest) return toast('当前暂无评分意见可复制', true);
    const lines = [
      `请根据以下 ${state.reviewLang.toUpperCase()} Round ${latest.round} 盲评意见修订 ${state.detail.article_dir}/draft.${state.reviewLang}.md（严禁引入 fact-sheet.md 之外的新数字，并过滤评审保守偏见）：`,
      ...(latest.p0_blockers || []).map((x) => `- [P0/${x.reviewer}] ${x.item}`),
      ...(latest.p1_improvements || []).map((x) => `- [P1/${x.reviewer}] ${x.item}`),
    ];
    copyText(lines.join('\n'), '已复制改稿意见给 Agent');
  });

  // Step 3
  $('#btnSaveManifest').addEventListener('click', saveManifest);
  $('#inpNewAsset').addEventListener('change', async (e) => {
    if (e.target.files?.[0]) await uploadAssetToSlot(e.target.files[0], '');
    e.target.value = '';
  });

  // Step 4
  $$('#previewKindToggle .seg-btn').forEach((b) => {
    b.addEventListener('click', () => { state.previewKind = b.dataset.kind; renderPreviewStep(); });
  });
  $$('#viewportToggle .seg-btn').forEach((b) => {
    b.addEventListener('click', () => { state.viewport = b.dataset.vp; renderPreviewStep(); });
  });
  $('#btnBuildPreview').addEventListener('click', () => runBuild('preview'));
  $('#btnQuickBuildPreview').addEventListener('click', () => runBuild('preview'));
  $('#btnBuildDist').addEventListener('click', () => runBuild('dist'));
  $('#btnCopyHtml').addEventListener('click', async () => {
    const d = state.detail;
    if (!d) return;
    try {
      const res = await fetch(`/api/articles/${encodeURIComponent(d.slug)}/html?kind=dist&lang=${state.previewLang}&download=1`);
      if (!res.ok) throw new Error((await res.json()).error || '请先完成正式验收');
      const html = await res.text();
      await copyText(html, `已复制 ${d.slug}-${state.previewLang}.html 完整源码`);
    } catch (e) { toast(e.message, true); }
  });

  // Native .md file picker for New Article & New Profile modals
  $('#selNewKb').addEventListener('change', (e) => {
    if (e.target.value) $('#newKb').value = e.target.value;
  });
  $('#inpPickArticleKb').addEventListener('change', async (e) => {
    if (e.target.files?.[0]) await uploadKbFile(e.target.files[0], '#newKb', '#selNewKb');
    e.target.value = '';
  });
  $('#selProfKb').addEventListener('change', (e) => {
    if (e.target.value) $('#profKb').value = e.target.value;
  });
  $('#inpPickProfKb').addEventListener('change', async (e) => {
    if (e.target.files?.[0]) await uploadKbFile(e.target.files[0], '#profKb', '#selProfKb');
    e.target.value = '';
  });

  // Modal: New Article
  const openNewModal = (prefill = {}) => {
    const today = new Date().toISOString().slice(0, 10);
    $('#newDate').value = prefill.date || today;
    if (prefill.site && state.profiles.some((p) => p.id === prefill.site)) {
      $('#newSite').value = prefill.site;
    } else if (state.siteFilter !== 'all' && state.profiles.some((p) => p.id === state.siteFilter)) {
      $('#newSite').value = state.siteFilter;
    }
    $('#newTitle').value = prefill.title || '';
    $('#newEnTitle').value = prefill.en_title || '';
    $('#newSlug').value = prefill.slug || '';
    $('#newPurpose').value = prefill.purpose || '';
    $('#newKb').value = prefill.kb || '';
    syncNewModalByProfile();
    if ($('#newKb').value) $('#selNewKb').value = $('#newKb').value;
    $('#modalNew').hidden = false;
  };
  $('#btnNewArticle').addEventListener('click', () => openNewModal());
  $('#btnEmptyNew').addEventListener('click', () => openNewModal());
  $('#newSite').addEventListener('change', () => {
    $('#newKb').value = '';
    syncNewModalByProfile();
    $('#selNewKb').value = $('#newKb').value || '';
  });

  $('#formNewArticle').addEventListener('submit', async (e) => {
    e.preventDefault();
    const payload = {
      site: $('#newSite').value,
      publish_date: $('#newDate').value,
      title: $('#newTitle').value.trim(),
      en_title: $('#newEnTitle').value.trim(),
      slug: $('#newSlug').value.trim(),
      kb: $('#newKb').value.trim(),
      purpose: $('#newPurpose').value.trim(),
    };
    localStorage.setItem(`geo_kb_${payload.site}`, payload.kb);
    try {
      const created = await api('/api/articles', { method: 'POST', body: JSON.stringify(payload) });
      $('#modalNew').hidden = true;
      await openCreatedArticle(created.slug);
      await copyText(created.agent_prompt, '工作区已创建，并已复制 Agent 开工指令');
    } catch (err) { toast(err.message, true); }
  });

  // Modal: New Site Profile
  const syncRedlineChipStates = () => {
    const lines = new Set($('#profRedlines').value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean));
    $$('#redlineChips .chip-btn').forEach((btn) => {
      btn.classList.toggle('selected', lines.has(btn.dataset.redline));
    });
  };
  $$('#themePickerGrid .theme-card').forEach((card) => {
    card.addEventListener('click', () => {
      $$('#themePickerGrid .theme-card').forEach((c) => {
        const active = c === card;
        c.classList.toggle('active', active);
        c.setAttribute('aria-checked', active ? 'true' : 'false');
      });
      $('#profTheme').value = card.dataset.theme;
    });
  });
  $$('#redlineChips .chip-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const rule = btn.dataset.redline;
      const lines = $('#profRedlines').value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      const idx = lines.indexOf(rule);
      if (idx >= 0) lines.splice(idx, 1);
      else lines.push(rule);
      $('#profRedlines').value = lines.join('\n');
      syncRedlineChipStates();
    });
  });
  $('#profRedlines').addEventListener('input', syncRedlineChipStates);

  $('#btnNewProfile').addEventListener('click', () => {
    closeAllPopovers();
    $('#formNewProfile').reset();
    $('#profTheme').value = 'emerald-clean';
    $$('#themePickerGrid .theme-card').forEach((c) => {
      const active = c.dataset.theme === 'emerald-clean';
      c.classList.toggle('active', active);
      c.setAttribute('aria-checked', active ? 'true' : 'false');
    });
    syncRedlineChipStates();
    renderKbSelects();
    $('#modalProfile').hidden = false;
  });
  $('#formNewProfile').addEventListener('submit', async (e) => {
    e.preventDefault();
    const redlines = $('#profRedlines').value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    const payload = {
      id: $('#profId').value.trim().toLowerCase(),
      name: $('#profName').value.trim(),
      site_url: $('#profUrl').value.trim(),
      languages: $('#profLangs').value,
      geo_audience: $('#profGeoAudience').value,
      theme_preset: $('#profTheme').value,
      layout: $('#profLayout').value,
      author_zh: $('#profAuthorZh').value.trim(),
      kb: $('#profKb').value.trim(),
      redlines,
    };
    try {
      const res = await api('/api/profiles', { method: 'POST', body: JSON.stringify(payload) });
      state.profiles = res.profiles || [];
      renderProfileSelectors();
      await loadHealth();
      $('#modalProfile').hidden = true;
      toast(`已创建站点 Profile：${payload.name}（自动提取 ${res.created.extracted_links_count} 条内链）`);
    } catch (err) { toast(err.message, true); }
  });

  // Modal: Title Bank
  const openBank = () => { $('#modalBank').hidden = false; };
  $('#btnImportBank').addEventListener('click', openBank);
  $('#btnEmptyImport').addEventListener('click', openBank);

  const handleBankFile = async (file) => {
    try {
      const content_base64 = await readFileAsBase64(file);
      const res = await api('/api/title-bank/parse', {
        method: 'POST',
        body: JSON.stringify({ filename: file.name, content_base64 }),
      });
      const wrap = $('#bankTableWrap');
      wrap.hidden = false;
      wrap.innerHTML = (res.items || []).map((it, idx) => {
        const done = it.already_in_workspace || (it.status && !it.status.includes('未'));
        return `
          <div class="bank-row">
            <div style="min-width:0">
              <div style="display:flex;align-items:center;gap:6px;margin-bottom:3px">
                ${it.rank ? `<span class="mono-meta">#${esc(it.rank)}</span>` : ''}
                <span class="badge ${done ? 'ok' : 'warn'}">${it.already_in_workspace ? '已在工作区' : esc(it.status)}</span>
              </div>
              <strong style="font-size:13.5px">${esc(it.title)}</strong>
              ${it.purpose ? `<p class="muted small" style="margin-top:3px">${esc(it.purpose)}</p>` : ''}
            </div>
            <button type="button" class="btn btn-sm ${done ? 'btn-ghost' : 'btn-primary'} btn-pick-bank" data-idx="${idx}">
              ${done ? '再建一篇' : '开写这篇'}
            </button>
          </div>`;
      }).join('');
      $$('.btn-pick-bank').forEach((b) => {
        b.addEventListener('click', () => {
          const it = res.items[Number(b.dataset.idx)];
          $('#modalBank').hidden = true;
          openNewModal({
            title: it.title,
            en_title: it.en_title,
            slug: it.suggested_slug,
            purpose: it.safety_note ? `${it.purpose}\n合规注意：${it.safety_note}` : it.purpose,
          });
        });
      });
      toast(`成功解析 ${res.count} 篇选题`);
    } catch (e) { toast(e.message, true); }
  };

  $('#inpBankFile').addEventListener('change', (e) => {
    if (e.target.files?.[0]) handleBankFile(e.target.files[0]);
    e.target.value = '';
  });
  const bankDz = $('#bankDropzone');
  bankDz.addEventListener('dragover', (e) => { e.preventDefault(); bankDz.style.borderColor = '#2A2C21'; });
  bankDz.addEventListener('dragleave', () => { bankDz.style.borderColor = ''; });
  bankDz.addEventListener('drop', (e) => {
    e.preventDefault();
    bankDz.style.borderColor = '';
    if (e.dataTransfer?.files?.[0]) handleBankFile(e.dataTransfer.files[0]);
  });

  $$('[data-close-modal]').forEach((btn) => {
    btn.addEventListener('click', () => { $(`#${btn.dataset.closeModal}`).hidden = true; });
  });
  $$('.modal-backdrop').forEach((m) => {
    m.addEventListener('click', (e) => { if (e.target === m) m.hidden = true; });
  });
}

async function init() {
  bindEvents();
  plannerMod = initPlannerModule({
    $, $$, esc, api, toast, readFileAsBase64,
    getActiveSite: () => state.siteFilter,
    getProfiles: () => state.profiles,
    trackJob,
    openDrawer,
    closeAllDrawers,
    onArticlesCreated: async (firstSlug) => {
      if (firstSlug) await openCreatedArticle(firstSlug);
      else await loadArticles(false);
    },
  });
  publishMod = initPublishModule({
    $, esc, api, toast, copyText,
    getActiveSite: () => state.siteFilter,
    onOpenArticle: async (slug) => {
      if (!visibleArticles().some(a => a.slug === slug)) await loadArticles(false);
      if (!visibleArticles().some(a => a.slug === slug)) return toast('当前筛选下已没有这篇文章。', true);
      state.activeMode = 'articles';
      syncModeVisibility();
      await selectArticle(slug);
    },
    onArticleUpdated: async () => {
      await loadArticles(false);
    },
  });
  window.addEventListener('beforeunload', (e) => {
    if (hasUnsavedChanges()) {
      e.preventDefault();
      e.returnValue = '';
    }
  });
  await Promise.all([loadProfiles(), loadKnowledgeBases(), loadHealth()]);
  await loadArticles(true);
  await resumeActiveJobs();
  startRevisionPoll();
}

if (globalThis.document) init();
