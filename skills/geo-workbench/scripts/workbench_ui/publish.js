// Downstream Publishing Board & t0/t30 AI Citation Probe Tracker

export function showExportWarnings($, warnings) {
  const modal = $('#modalExportWarnings');
  modal.hidden = !warnings?.length;
  $('#exportWarnings').textContent = (warnings || []).join('\n');
  if (!modal.hidden) $('#modalExportWarnings button').focus();
}

export function initPublishModule(ctx) {
  const { $, esc, api, toast, copyText, getActiveSite, onOpenArticle, onArticleUpdated } = ctx;

  const pubState = {
    site: 'all',
    month: '',
    overview: null,
    editingSlug: null,
    editingStateSha: '',
  };

  let latestOverview = 0;

  function clearOverview(message) {
    pubState.overview = null;
    $('#publishKpiStrip').innerHTML = '';
    $('#publishProbeSiteTag').textContent = '—';
    $('#publishMonthSelect').innerHTML = '';
    for (const id of ['#publishArticlesBody', '#publishProbesBody']) {
      $(id).innerHTML = `<tr><td colspan="5" class="muted">${esc(message)}</td></tr>`;
    }
  }

  async function loadOverview(opts = {}) {
    const request = ++latestOverview;
    const site = opts.site ?? getActiveSite() ?? 'all';
    if (pubState.site !== site) {
      pubState.month = '';
      clearOverview('正在加载当前站点…');
    }
    pubState.site = site;
    pubState.month = opts.month ?? pubState.month;
    const params = new URLSearchParams({ site });
    if (pubState.month) params.set('month', pubState.month);
    try {
      const data = await api(`/api/publish/overview?${params.toString()}`);
      if (request !== latestOverview) return;
      pubState.overview = data;
      pubState.month = data.active_month || '';
      render();
    } catch (e) {
      if (request !== latestOverview) return;
      clearOverview('加载失败，请刷新状态。');
      toast(`加载发布与复测台失败：${e.message}`, true);
    }
  }

  function render() {
    const ov = pubState.overview;
    if (!ov) return;

    const c = ov.counts || {};
    const mSummary = ov.monthly_sheet?.lift_summary || {};
    const t0Cite = mSummary.t0_citation_rate != null ? `${mSummary.t0_citation_rate}%` : '—';
    const t30Cite = mSummary.t30_citation_rate != null ? `${mSummary.t30_citation_rate}%` : '—';
    const t0Mention = mSummary.t0_mention_rate != null ? `${mSummary.t0_mention_rate}%` : '—';
    const t30Mention = mSummary.t30_mention_rate != null ? `${mSummary.t30_mention_rate}%` : '—';
    const pairedCiteLift = (mSummary.paired_t30_citation_rate != null && mSummary.paired_t0_citation_rate != null)
      ? Math.round((mSummary.paired_t30_citation_rate - mSummary.paired_t0_citation_rate) * 10) / 10
      : null;
    const citeLift = pairedCiteLift != null
      ? `${pairedCiteLift >= 0 ? '+' : ''}${pairedCiteLift}pp (${mSummary.paired_count || 0} 题配对)`
      : '待录入';

    $('#publishKpiStrip').innerHTML = `
      <div class="kpi-card"><div class="kpi-label">草稿 / 生产中</div><div class="kpi-value">${c.drafting ?? 0}</div></div>
      <div class="kpi-card"><div class="kpi-label">待发布（已验收）</div><div class="kpi-value" style="color:var(--warn-ink)">${c.ready_to_publish ?? 0}</div></div>
      <div class="kpi-card"><div class="kpi-label">已发布上线</div><div class="kpi-value" style="color:var(--ok-ink)">${c.published ?? 0}</div></div>
      <div class="kpi-card"><div class="kpi-label">AI 引用率（T0 → T+30d）</div><div class="kpi-value">${esc(t0Cite)} → ${esc(t30Cite)}</div><div class="muted small">配对净提升：${esc(citeLift)} · 品牌提及率 ${esc(t0Mention)} → ${esc(t30Mention)}</div></div>
    `;

    renderArticleBoard(ov);
    renderProbesPanel(ov);
  }

  function renderArticleBoard(ov) {
    const tbody = $('#publishArticlesBody');
    if (!tbody) return;
    const rows = ov.articles || [];
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="muted" style="text-align:center;padding:24px">当前筛选下暂无文章。</td></tr>`;
      return;
    }

    tbody.innerHTML = rows.map((a) => {
      const title = a.titles?.zh || a.titles?.en || a.slug;
      const stageDot = a.stage === 'published' ? 'dot-ok' : (a.stage === 'ready_to_publish' ? 'dot-warn' : 'dot-muted');
      const stageLabel = a.stage === 'published' ? '已上线' : (a.stage === 'ready_to_publish' ? '待发布' : '生产中');
      const liveLinks = Object.entries(a.publish?.live_urls || {})
        .map(([lang, url]) => `<a href="${esc(url)}" target="_blank" rel="noopener" class="live-link-chip">${esc(lang.toUpperCase())} ↗</a>`)
        .join('');
      const statusHint = a.verify_passed
        ? '可导出发布包'
        : (a.verify_reasons?.length ? `待校验` : '未编译');
      return `<tr>
        <td>
          <div class="truncate" style="font-weight:500" title="${esc(title)}">${esc(title)}</div>
          <div class="mono-meta truncate">${esc(a.site)} · ${esc(a.slug)}</div>
        </td>
        <td><span class="status-text"><span class="status-dot ${stageDot}"></span>${stageLabel}</span></td>
        <td class="mono-meta">${esc(a.publish_date || '—')}</td>
        <td class="truncate">${liveLinks || `<span class="faint small" title="${esc((a.verify_reasons || []).join('; '))}">${esc(statusHint)}</span>`}</td>
        <td>
          <div class="row-actions">
            <button type="button" class="btn btn-quiet btn-xs btn-edit-pub" data-slug="${esc(a.slug)}">${a.stage === 'published' ? '链接' : '记录上线'}</button>
            <button type="button" class="btn btn-ghost btn-xs hover-reveal btn-copy-pub-prompt" data-slug="${esc(a.slug)}" title="导出 publish-manifest.json 并复制 geo-cms-publisher 指令">发布包</button>
            <button type="button" class="btn btn-ghost btn-xs hover-reveal btn-open-art" data-slug="${esc(a.slug)}"><span data-view-only>查看</span><span data-edit-only>编辑</span></button>
          </div>
        </td>
      </tr>`;
    }).join('');

    tbody.querySelectorAll('.btn-open-art').forEach((btn) => {
      btn.addEventListener('click', () => onOpenArticle && onOpenArticle(btn.dataset.slug));
    });

    tbody.querySelectorAll('.btn-copy-pub-prompt').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const a = rows.find((x) => x.slug === btn.dataset.slug);
        if (!a) return;
        btn.disabled = true;
        try {
          const exp = await api('/api/export-html-folder', {
            method: 'POST',
            body: JSON.stringify({ site: a.site || 'all', slug: a.slug }),
          });
          const prompt = [
            `请使用 geo-cms-publisher 技能发布已验收的发布包：`,
            `- 目标站点：${a.site}`,
            `- 锁定 Slug：${a.slug}（严格按 publish-manifest.json 原样使用，严禁改写）`,
            `- 发布清单（publish-manifest.json）：${exp.manifest_path}`,
            `- 发布包目录：${exp.display_path || exp.folder}`,
            `- 请先读取 profiles/${a.site}/publish-guide.md 核对发版方式，并在上线后返回最终线上 URL，回填至工作台。`,
          ].join('\n');
          try {
            await copyText(prompt, '已导出验收发布包并复制 geo-cms-publisher 指令');
          } finally {
            showExportWarnings($, exp.warnings);
          }
        } catch (err) {
          toast(`无法导出发布包（请先在步骤 4 编译并校验正式版）：${err.message}`, true);
        } finally {
          btn.disabled = false;
        }
      });
    });

    tbody.querySelectorAll('.btn-edit-pub').forEach((btn) => {
      btn.addEventListener('click', () => openPublishModal(rows.find((x) => x.slug === btn.dataset.slug)));
    });
  }

  function openPublishModal(article) {
    if (!article) return;
    pubState.editingSlug = article.slug;
    pubState.editingStateSha = article.state_sha256 || '';
    $('#pubModalSlugLabel').textContent = `${article.site} / ${article.slug}`;
    $('#pubStatusSelect').value = article.publish?.status || 'unpublished';
    $('#pubUrlZh').value = article.publish?.live_urls?.zh || '';
    $('#pubUrlEn').value = article.publish?.live_urls?.en || '';
    $('#pubUrlEnWrap').hidden = !(article.languages || []).includes('en');
    $('#pubNotesInput').value = article.publish?.notes || '';
    $('#modalPublishRecord').hidden = false;
  }

  async function savePublishRecord(e) {
    e.preventDefault();
    const slug = pubState.editingSlug;
    if (!slug) return;
    const live_urls = {};
    const zh = ($('#pubUrlZh')?.value || '').trim();
    const en = ($('#pubUrlEn')?.value || '').trim();
    if (zh) live_urls.zh = zh;
    if (en) live_urls.en = en;
    try {
      await api(`/api/articles/${encodeURIComponent(slug)}/publish`, {
        method: 'PUT',
        body: JSON.stringify({
          base_sha256: pubState.editingStateSha,
          status: $('#pubStatusSelect').value,
          live_urls,
          notes: $('#pubNotesInput').value || '',
        }),
      });
      $('#modalPublishRecord').hidden = true;
      toast('已保存文章发布状态与线上链接');
      await loadOverview();
      if (onArticleUpdated) await onArticleUpdated();
    } catch (err) {
      toast(`保存发布状态失败：${err.message}`, true);
    }
  }

  function renderProbesPanel(ov) {
    const mSel = $('#publishMonthSelect');
    if (mSel) {
      const months = Array.from(new Set([ov.active_month, ...(ov.months || [])].filter(Boolean)));
      mSel.innerHTML = months.length
        ? months.map((m) => `<option value="${esc(m)}"${m === ov.active_month ? ' selected' : ''}>${esc(m)}</option>`).join('')
        : `<option value="">暂无月度抽样表</option>`;
    }

    const siteTag = $('#publishProbeSiteTag');
    if (siteTag) siteTag.textContent = ov.probe_site || '—';

    const tbody = $('#publishProbesBody');
    if (!tbody) return;
    const items = ov.monthly_sheet?.questions || [];
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="muted" style="text-align:center;padding:20px">当前月份暂无月度抽样表。请先在「01 选题规划」导入核心词库或晋升候选。</td></tr>`;
      return;
    }

    tbody.innerHTML = items.map((it) => {
      const t0 = it.baseline_probes?.t0 || null;
      const t30 = it.baseline_probes?.t30 || null;
      const fmtProbe = (p) => {
        if (!p || (p.brand_mentioned == null && p.brand_cited == null)) return `<span class="faint mono-meta">待测</span>`;
        const dot = p.brand_mentioned ? 'dot-ok' : 'dot-warn';
        const txt = p.brand_mentioned ? (p.brand_cited ? '引用✓' : '提及✓') : '未提';
        return `<span class="status-text"><span class="status-dot ${dot}"></span>${txt}</span>`;
      };
      return `<tr>
        <td class="dim-code">${esc(it.dimension || '—')}</td>
        <td class="truncate" title="${esc(it.question)}">${esc(it.question)}</td>
        <td>${fmtProbe(t0)}</td>
        <td>${fmtProbe(t30)}</td>
        <td>
          <div class="row-actions">
            <button type="button" class="btn btn-ghost btn-xs hover-reveal btn-probe-rec" data-id="${esc(it.id)}" data-cp="t0">T0</button>
            <button type="button" class="btn btn-link btn-xs hover-reveal btn-probe-rec" data-id="${esc(it.id)}" data-cp="t30">T+30</button>
          </div>
        </td>
      </tr>`;
    }).join('');

    tbody.querySelectorAll('.btn-probe-rec').forEach((btn) => {
      btn.addEventListener('click', () => {
        const it = items.find((x) => x.id === btn.dataset.id);
        if (!it) return;
        const cp = btn.dataset.cp;
        const existing = it.baseline_probes?.[cp] || {};
        $('#probeModalTitle').textContent = `录入 ${cp.toUpperCase()} AI 引用复测 · ${it.id}`;
        $('#probeQuestionPreview').textContent = it.question;
        $('#probeItemId').value = it.id;
        $('#probeCheckpoint').value = cp;
        $('#probeEngine').value = existing.engine || ov.probe_default_engine || 'doubao';
        $('#probeMentioned').checked = Boolean(existing.brand_mentioned);
        $('#probeCited').checked = Boolean(existing.brand_cited);
        $('#probeCitedUrl').value = (existing.cited_urls || [])[0] || '';
        $('#probeNotes').value = existing.notes || '';
        $('#modalProbeRecord').hidden = false;
      });
    });
  }

  async function saveProbeRecord(e) {
    e.preventDefault();
    const ov = pubState.overview;
    if (!ov?.probe_site || !ov?.active_month) return;
    try {
      await api('/api/planner/probes/record', {
        method: 'POST',
        body: JSON.stringify({
          site: ov.probe_site,
          month: ov.active_month,
          checkpoint: $('#probeCheckpoint').value,
          probes: [{
            id: $('#probeItemId').value,
            engine: ($('#probeEngine').value || '').trim(),
            brand_mentioned: $('#probeMentioned').checked,
            brand_cited: $('#probeCited').checked,
            cited_url: ($('#probeCitedUrl').value || '').trim(),
            notes: ($('#probeNotes').value || '').trim(),
          }],
        }),
      });
      $('#modalProbeRecord').hidden = true;
      toast('已记录 AI 引用复测并刷新月度提升指标');
      await loadOverview();
    } catch (err) {
      toast(`记录复测失败：${err.message}`, true);
    }
  }

  $('#publishMonthSelect')?.addEventListener('change', (e) => {
    loadOverview({ month: e.target.value });
  });
  $('#btnRefreshPublish')?.addEventListener('click', () => loadOverview());
  $('#formPublishRecord')?.addEventListener('submit', savePublishRecord);
  $('#formProbeRecord')?.addEventListener('submit', saveProbeRecord);

  return { loadOverview };
}
