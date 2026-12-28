// Upstream GEO Topic Planner module (geo-topic-planner thin-shell UI)

export function initPlannerModule(ctx) {
  const { $, $$, esc, api, toast, readFileAsBase64, getActiveSite, onArticlesCreated, trackJob, openDrawer, closeAllDrawers } = ctx;

  const pState = {
    site: '',
    month: '',
    runId: '',
    dimFilter: 'all',
    statusFilter: 'all',
    searchQuery: '',
    overview: null,
    probeResult: null,
    selectedRunIds: new Set(),
    activeJobId: null,
    reqSeq: 0,
  };

  function resolveSite() {
    const sel = getActiveSite();
    if (sel && sel !== 'all') return sel;
    const profiles = ctx.getProfiles();
    return profiles[0]?.id || '';
  }

  async function loadOverview(opts = {}) {
    const site = opts.site || resolveSite();
    $('#plannerHeadActions').hidden = !site;
    $('#plannerContent').hidden = !site;
    $('#plannerEmpty').hidden = Boolean(site);
    if (!site) {
      ++pState.reqSeq;
      pState.overview = null;
      $('#plannerSiteBadge').textContent = '—';
      return;
    }
    const siteChanged = Boolean(pState.site && pState.site !== site);
    if (siteChanged) {
      pState.month = '';
      pState.runId = '';
      pState.dimFilter = 'all';
      pState.statusFilter = 'all';
      pState.probeResult = null;
      pState.selectedRunIds.clear();
      const scoreMarket = $('#plannerScoreMarket');
      if (scoreMarket) delete scoreMarket.dataset.userPicked;
    }
    pState.site = site;
    const reqMonth = opts.month !== undefined ? opts.month : pState.month;
    const reqRunId = opts.runId !== undefined ? opts.runId : pState.runId;
    const params = new URLSearchParams({ site });
    if (reqMonth) params.set('month', reqMonth);
    if (reqRunId) params.set('run_id', reqRunId);
    const seq = ++pState.reqSeq;
    try {
      const data = await api(`/api/planner/overview?${params.toString()}`);
      if (seq !== pState.reqSeq) return; // Ignore stale response superseded by newer switch
      pState.overview = data;
      pState.month = data.active_month || '';
      pState.runId = data.active_run?.run_id || '';
      const scoreMarket = $('#plannerScoreMarket');
      if (scoreMarket && !scoreMarket.dataset.userPicked) {
        scoreMarket.value = data.default_market || 'cn';
      }
      render();
    } catch (e) {
      if (seq === pState.reqSeq) toast(`加载选题台失败：${e.message}`, true);
    }
  }

  function render() {
    const ov = pState.overview;
    if (!ov) return;

    // Header month selector
    const mSel = $('#plannerMonthSelect');
    if (mSel) {
      const months = Array.from(new Set([ov.active_month, ...(ov.months || [])].filter(Boolean)));
      mSel.innerHTML = months.map((m) => `<option value="${esc(m)}"${m === ov.active_month ? ' selected' : ''}>${esc(m)}</option>`).join('');
    }

    const siteBadge = $('#plannerSiteBadge');
    if (siteBadge) siteBadge.textContent = ov.site;

    renderDimensions(ov);
    renderJudgePanel(ov);
    renderRunResults(ov);
    renderCoreBank(ov);
  }

  function renderDimensions(ov) {
    const grid = $('#plannerDimGrid');
    if (!grid) return;
    const cov = ov.bank?.dimension_coverage || {};
    const counts = cov.counts || {};
    const dims = ov.dimensions || [];
    const total = ov.bank?.total_questions || 0;

    grid.innerHTML = [
      `<button type="button" class="dim-card${pState.dimFilter === 'all' ? ' active' : ''}" data-dim="all">
        <span>全部</span><span class="dim-count">${total}</span>
      </button>`,
      ...dims.map((d) => {
        const n = counts[d.code] || 0;
        const active = pState.dimFilter === d.code ? ' active' : '';
        const empty = n === 0 ? ' dim-empty' : '';
        const shortName = String(d.name || '').replace(/类$/, '');
        return `<button type="button" class="dim-card${active}${empty}" data-dim="${esc(d.code)}" title="${esc(d.name)}">
          <span class="dim-code">${esc(d.code)}</span><span>${esc(shortName)}</span><span class="dim-count">${n}</span>
        </button>`;
      }),
    ].join('');

    grid.querySelectorAll('.dim-card').forEach((btn) => {
      btn.addEventListener('click', () => {
        pState.dimFilter = btn.dataset.dim || 'all';
        renderDimensions(ov);
        renderCoreBank(ov);
      });
    });

    const summaryEl = $('#plannerDimSummary');
    if (summaryEl) {
      summaryEl.textContent = `已覆盖 ${cov.covered_count || 0}/${cov.total_dimensions || 7} 个维度` +
        (cov.missing?.length ? ` · 缺口：${cov.missing.join(', ')}` : ' · 七大维度齐全');
    }
  }

  function renderJudgePanel(ov) {
    const box = $('#plannerJudgeStatus');
    const jc = ov.judge_config || {};
    const providers = Object.values(jc.providers || {});
    const sumEl = $('#plannerJudgeSummaryText');
    const dotEl = $('#plannerJudgeDot');
    if (sumEl) {
      if (!providers.length) {
        sumEl.textContent = '评审团未配置';
        if (dotEl) dotEl.className = 'status-dot dot-warn';
      } else {
        const readyCount = providers.filter((p) => p.credential_ready).length;
        const hasProbeErr = Boolean(pState.probeResult && !pState.probeResult.all_ok);
        sumEl.textContent = hasProbeErr ? `评审团部分异常 (${readyCount}/${providers.length})` : `评审团 ${readyCount}/${providers.length} 就绪`;
        if (dotEl) dotEl.className = `status-dot ${hasProbeErr ? 'dot-err' : (readyCount === providers.length ? 'dot-ok' : 'dot-warn')}`;
      }
    }
    if (!box) return;
    if (!providers.length) {
      box.innerHTML = `
        <div class="alert-box warn">
          尚未配置本机评审团（<code>.geo-factory-local.json</code>）。<span data-edit-only>可先使用「仅导出 Prompt」零 API 模式，或在终端运行 <code>configure_judges.py --from-pi-models ~/.pi/agent/models.json --pi-provider magpie</code> 一键接入。</span>
        </div>`;
      return;
    }

    const probeMap = {};
    if (pState.probeResult?.judges) {
      for (const j of pState.probeResult.judges) probeMap[j.judge] = j;
    }

    const market = $('#plannerScoreMarket')?.value || ov.default_market || 'cn';
    const panelList = (jc.market_panels || {})[market] || [];
    const weightMap = {};
    for (const item of panelList) {
      weightMap[item.judge] = item;
    }

    box.innerHTML = `<div class="judge-cards">${providers.map((p) => {
      const pr = probeMap[p.alias];
      const wm = weightMap[p.alias];
      const badge = pr
        ? (pr.ok ? `<span class="badge ok">通 · ${pr.latency_ms}ms</span>` : `<span class="badge err" title="${esc(pr.error)}">异常</span>`)
        : (p.credential_ready ? `<span class="badge ok">就绪</span>` : `<span class="badge warn">缺凭证</span>`);
      const roleTag = wm?.primary ? `<span class="badge badge-phase">主审 ${Math.round((wm.weight || 0) * 100)}%</span>`
        : (wm ? `<span class="badge">辅审 ${Math.round((wm.weight || 0) * 100)}%</span>` : '');
      return `<div class="judge-card">
        <div class="judge-card-head">
          <strong>${esc(p.alias)}</strong>
          <div style="display:flex;gap:4px;flex-wrap:wrap">${roleTag}${badge}</div>
        </div>
        <div class="mono-meta">${esc(p.model)}</div>
        <div class="muted small">${esc(p.api)} · ${esc(p.credential_source)}${pr && !pr.ok ? ` · <span style="color:var(--err-ink)">${esc(pr.error)}</span>` : ''}</div>
      </div>`;
    }).join('')}</div>`;
  }

  function renderRunResults(ov) {
    const runSel = $('#plannerRunSelect');
    const runs = ov.runs || [];
    const runBadge = $('#plannerRunCountBadge');
    if (runBadge) runBadge.textContent = String(runs.length);
    if (runSel) {
      if (!runs.length) {
        runSel.innerHTML = `<option value="">暂无评分记录</option>`;
      } else {
        runSel.innerHTML = runs.map((r) => {
          const sel = r.run_id === ov.active_run?.run_id ? ' selected' : '';
          return `<option value="${esc(r.run_id)}"${sel}>${esc(r.run_id)} (${r.selected_count} 优选 / ${r.vetoed_count} 否决)</option>`;
        }).join('');
      }
    }

    const wrap = $('#plannerRunResultWrap');
    if (!wrap) return;
    const run = ov.active_run;
    if (!run) {
      wrap.innerHTML = `<p class="muted small" style="margin:8px 0 0">暂无评审记录。<span data-edit-only>粘贴候选短问题或标题后点击「开始评审打分」。</span></p>`;
      return;
    }

    const selected = run.selected || [];
    const vetoed = run.vetoed || [];
    if (!pState.selectedRunIds.size) {
      selected.slice(0, 10).forEach((it) => pState.selectedRunIds.add(String(it.id)));
    }

    const partialWarn = run.status === 'partial'
      ? `<div class="alert-box warn" style="margin-bottom:10px">本次评审存在部分模型超时或未完成（status: partial），已自动按有效返回模型加权并标出未覆盖项。</div>`
      : '';

    const rowsHtml = selected.map((it) => {
      const id = String(it.id || '');
      const checked = pState.selectedRunIds.has(id) ? ' checked' : '';
      const dim = it.dimension ? `<span class="badge">${esc(it.dimension)}</span>` : '';
      const covStatus = it.cannibalization?.status || it.coverage?.status || 'new';
      const covCls = covStatus === 'covered' ? 'err' : (covStatus === 'adjacent' ? 'warn' : 'ok');
      const alerts = [];
      const alertList = it.alerts || [];
      if (it.primary_low || alertList.some((a) => String(a).includes('primary_low'))) alerts.push(`<span class="badge err" title="主引擎分数偏低">主引擎偏低</span>`);
      if (it.primary_divergence || alertList.some((a) => String(a).includes('divergence'))) alerts.push(`<span class="badge warn" title="主辅评审分歧显著">评审分歧</span>`);
      const text = it.text || it.title || it.question || '';
      const isTitleStage = (run.stage || '') === 'titles';
      const titlePurpose = it.purpose || it.core_purpose || '';
      const citationAngle = it.ai_citation_angle || '';
      const conversionIntent = it.conversion_intent || '';
      const purposeText = citationAngle || conversionIntent
        ? [citationAngle ? `引用定位：${citationAngle}` : '', conversionIntent ? `转化意图：${conversionIntent}` : ''].filter(Boolean).join(' · ')
        : titlePurpose;
      const rawScore = it.weighted_score ?? it.final_score;
      const score = rawScore != null ? Number(rawScore).toFixed(1) : '—';
      return `<tr>
        <td data-edit-only><input type="checkbox" class="chk-run-item" data-id="${esc(id)}"${checked}></td>
        <td class="mono-meta">${esc(id)}</td>
        <td>${dim}</td>
        <td>
          <div style="font-weight:600">${isTitleStage ? 'GEO 标题：' : ''}${esc(text)}</div>
          ${purposeText ? `<div class="muted small">${isTitleStage ? '<strong>AI 引用定位 + 转化意图：</strong>' : ''}${esc(purposeText)}</div>` : ''}
          ${alerts.length ? `<div style="display:flex;gap:4px;margin-top:4px;flex-wrap:wrap">${alerts.join('')}</div>` : ''}
        </td>
        <td class="mono-meta"><strong>${esc(score)}</strong></td>
        <td><span class="badge ${covCls}">${esc(covStatus)}</span></td>
      </tr>`;
    }).join('');

    const vetoHtml = vetoed.length
      ? `<details class="veto-drawer"><summary>查看被一票否决项（${vetoed.length} 条）</summary>
          <div class="veto-list">${vetoed.map((v) => `
            <div class="veto-item">
              <strong>${esc(v.id)} · ${esc(v.text || v.title || v.question || '')}</strong>
              <div class="muted small">${esc((v.veto_roles || v.veto_reasons || [v.veto_reason || '三角色否决']).join('；'))}</div>
            </div>`).join('')}
          </div>
        </details>`
      : '';

    wrap.innerHTML = `
      ${partialWarn}
      <div class="run-meta-bar">
        <span class="badge">${esc(run.stage || 'questions')}</span>
        <span class="badge">${esc((run.market || 'cn').toUpperCase())}</span>
        <span class="mono-meta">优选 ${selected.length} · 否决 ${vetoed.length} · 状态 ${esc(run.status || 'ok')}</span>
      </div>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr><th data-edit-only style="width:32px"></th><th style="width:76px">ID</th><th style="width:54px">维度</th><th>候选短问题 / 标题</th><th style="width:68px">综合分</th><th style="width:74px">去重态</th></tr>
          </thead>
          <tbody>${rowsHtml || '<tr><td colspan="6" class="muted">无优选结果</td></tr>'}</tbody>
        </table>
      </div>
      ${vetoHtml}
      <div class="run-action-bar" data-edit-only>
        <button type="button" class="btn btn-secondary btn-sm" id="btnPromoteSelected">晋升勾选到核心词库 & 月表</button>
        <div class="inline-export-controls">
          <input type="date" id="inpExportStartDate" value="${new Date().toISOString().slice(0, 10)}" aria-label="排期开始日期">
          <select id="selExportCadence" aria-label="排期频率">
            <option value="weekdays">工作日</option>
            <option value="daily">每日</option>
            <option value="every-2-days">隔日</option>
            <option value="same-day">同日</option>
          </select>
          <button type="button" class="btn btn-primary btn-sm" id="btnExportInitBatch">一键转排期并建篇</button>
        </div>
      </div>`;

    wrap.querySelectorAll('.chk-run-item').forEach((chk) => {
      chk.addEventListener('change', () => {
        const id = chk.dataset.id;
        if (chk.checked) pState.selectedRunIds.add(id);
        else pState.selectedRunIds.delete(id);
      });
    });

    $('#btnPromoteSelected')?.addEventListener('click', handlePromoteSelected);
    $('#btnExportInitBatch')?.addEventListener('click', handleExportInitBatch);
  }

  function renderCoreBank(ov) {
    const tbody = $('#plannerBankBody');
    if (!tbody) return;
    let list = ov.bank?.questions || [];
    if (pState.dimFilter !== 'all') {
      list = list.filter((q) => (q.dimension || '') === pState.dimFilter);
    }
    if (pState.statusFilter !== 'all') {
      list = list.filter((q) => {
        const st = q.status || q.coverage_status || 'active';
        if (pState.statusFilter === 'new') return st === 'active' || st === 'new';
        return st === pState.statusFilter;
      });
    }
    if (pState.searchQuery.trim()) {
      const kw = pState.searchQuery.trim().toLowerCase();
      list = list.filter((q) =>
        `${q.id} ${q.question} ${q.pillar || q.intent_cluster || ''} ${q.dimension || ''}`.toLowerCase().includes(kw)
      );
    }

    const countEl = $('#plannerBankCount');
    if (countEl) countEl.textContent = `显示 ${list.length} / ${ov.bank?.total_questions || 0} 条`;

    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center;padding:24px">暂无匹配的核心词库条目。<span data-edit-only>可导入词库或从评审结果中晋升。</span></td></tr>`;
      return;
    }

    tbody.innerHTML = list.map((q) => {
      const cov = q.matched_slug ? 'covered' : (q.status || q.coverage_status || 'new');
      const covDot = cov === 'covered' ? 'dot-ok' : (cov === 'adjacent' ? 'dot-warn' : 'dot-muted');
      const covLabel = cov === 'covered' ? '已覆盖' : (cov === 'adjacent' ? '相邻' : '未覆盖');
      const dim = q.dimension ? `<span class="dim-code">${esc(q.dimension)}</span>` : `<span class="faint">—</span>`;
      const slugInfo = q.matched_slug ? `<div class="mono-meta truncate">${esc(q.matched_slug)}</div>` : '';
      const qScore = q.weighted_score ?? q.latest_score;
      const highCls = qScore != null && Number(qScore) >= 85 ? ' style="color:var(--accent);font-weight:600"' : '';
      return `<tr>
        <td class="mono-meta">${esc(q.id)}</td>
        <td>${dim}</td>
        <td>
          <div class="truncate" style="font-weight:500" title="${esc(q.question)}">${esc(q.question)}</div>
          ${(q.pillar || q.intent_cluster) ? `<div class="faint small truncate">${esc(q.pillar || q.intent_cluster)}</div>` : ''}
        </td>
        <td class="mono-meta"${highCls}>${qScore != null ? Number(qScore).toFixed(1) : '—'}</td>
        <td><span class="status-text"><span class="status-dot ${covDot}"></span>${covLabel}</span>${slugInfo}</td>
        <td data-edit-only>
          <div class="row-actions">
            <button type="button" class="btn btn-link btn-xs hover-reveal btn-copy-q-to-score" data-q="${esc(q.question)}" data-dim="${esc(q.dimension || '')}">送去评标题 →</button>
          </div>
        </td>
      </tr>`;
    }).join('');

    tbody.querySelectorAll('.btn-copy-q-to-score').forEach((btn) => {
      btn.addEventListener('click', () => {
        const ta = $('#plannerCandidatesInput');
        const line = btn.dataset.dim ? `${btn.dataset.dim} | ${btn.dataset.q}` : btn.dataset.q;
        if (ta) {
          ta.value = ta.value.trim() ? `${ta.value.trim()}\n${line}` : line;
          if (openDrawer) openDrawer('drawerPlannerScore');
          ta.focus();
          toast('已加入评审抽屉');
        }
      });
    });
  }

  async function handlePromoteSelected() {
    if (!pState.overview?.active_run) return;
    const ids = Array.from(pState.selectedRunIds);
    try {
      const res = await api('/api/planner/promote', {
        method: 'POST',
        body: JSON.stringify({
          site: pState.site,
          run_id: pState.overview.active_run.run_id,
          month: pState.month,
          ids: ids.length ? ids : undefined,
        }),
      });
      pState.overview = res.overview;
      render();
      toast(`已晋升 ${ids.length || 'Top'} 条到核心词库与 ${pState.month} 抽样表`);
    } catch (e) {
      toast(`晋升失败：${e.message}`, true);
    }
  }

  async function handleExportInitBatch() {
    if (!pState.overview?.active_run) return;
    const ids = Array.from(pState.selectedRunIds);
    if (!ids.length) {
      toast('请先勾选至少 1 条要建篇的候选', true);
      return;
    }
    const start_date = $('#inpExportStartDate')?.value || new Date().toISOString().slice(0, 10);
    const cadence = $('#selExportCadence')?.value || 'weekdays';
    const btn = $('#btnExportInitBatch');
    if (btn) btn.disabled = true;
    try {
      const res = await api('/api/planner/export-batch', {
        method: 'POST',
        body: JSON.stringify({
          site: pState.site,
          run_id: pState.overview.active_run.run_id,
          start_date,
          cadence,
          count: ids.length,
          ids,
          init_batch: true,
        }),
      });
      const count = res.plan?.articles?.length || ids.length;
      toast(`已导出排期并初始化 ${count} 篇文章工单`);
      if (onArticlesCreated) await onArticlesCreated(res.plan?.articles?.[0]?.slug || null);
    } catch (e) {
      toast(`导出建篇失败：${e.message}`, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function handleStartScore() {
    const raw_text = ($('#plannerCandidatesInput')?.value || '').trim();
    if (!raw_text) {
      toast('请先输入至少 1 条候选短问题或标题', true);
      return;
    }
    const stage = $('#plannerScoreStage')?.value || 'questions';
    const market = $('#plannerScoreMarket')?.value || 'cn';
    const mode = $('#plannerScoreMode')?.value || 'gateway';
    const top_k = Number($('#plannerTopK')?.value || 20);
    const max_per_dimension = Number($('#plannerMaxPerDim')?.value || 0);

    try {
      const res = await api('/api/planner/score', {
        method: 'POST',
        body: JSON.stringify({
          site: pState.site || resolveSite(),
          stage,
          market,
          mode,
          top_k,
          max_per_dimension,
          raw_text,
        }),
      });
      toast(res.created ? '评审团后台任务已启动，可继续操作其他页面' : '已有相同评审任务在运行中，已接管进度');
      if (closeAllDrawers) closeAllDrawers();
      pState.activeJobId = res.job.id;
      trackJob(res.job, async (doneJob) => {
        if (doneJob.status === 'done') {
          const rid = doneJob.result?.run_id || '';
          pState.selectedRunIds.clear();
          await loadOverview({ runId: rid });
          if (openDrawer) openDrawer('drawerPlannerRuns');
          toast(`评审完成：优选 ${doneJob.result?.selected_count ?? 0} 条`);
        } else {
          toast(`评审失败：${doneJob.error || '未知错误'}`, true);
        }
      });
    } catch (e) {
      toast(`提交评审失败：${e.message}`, true);
    }
  }

  async function handleProbeJudges() {
    const btn = $('#btnProbeJudges');
    const market = $('#plannerScoreMarket')?.value || pState.overview?.default_market || 'cn';
    if (btn) { btn.disabled = true; btn.textContent = '探活中…'; }
    try {
      const res = await api('/api/planner/judges/probe', {
        method: 'POST',
        body: JSON.stringify({ market }),
      });
      pState.probeResult = res;
      renderJudgePanel(pState.overview);
      toast(res.all_ok ? '评审团全部模型连通正常' : '部分评审模型连通异常，请查看卡片提示', !res.all_ok);
    } catch (e) {
      if (e.data?.judges) {
        pState.probeResult = e.data;
        renderJudgePanel(pState.overview);
      }
      toast(`探活失败：${e.message}`, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '探活评审团'; }
    }
  }

  async function handleImportBankFile(file) {
    if (!file) return;
    const site = pState.site || resolveSite();
    if (!site) { toast('请先选择站点', true); return; }
    try {
      const content_base64 = await readFileAsBase64(file);
      const res = await api('/api/planner/bank/import', {
        method: 'POST',
        body: JSON.stringify({
          site,
          filename: file.name,
          content_base64,
          month: pState.month,
          market: pState.overview?.default_market || 'cn',
          limit: 120,
        }),
      });
      pState.overview = res.overview;
      pState.dimFilter = 'all';
      render();
      toast(`成功导入 ${res.imported_count} 条问题到核心词库`);
    } catch (e) {
      toast(`导入词库失败：${e.message}`, true);
    }
  }

  function bindEvents() {
    $('#plannerMonthSelect')?.addEventListener('change', (e) => {
      loadOverview({ month: e.target.value });
    });
    $('#plannerRunSelect')?.addEventListener('change', (e) => {
      pState.selectedRunIds.clear();
      loadOverview({ runId: e.target.value });
    });
    $('#plannerScoreMarket')?.addEventListener('change', (e) => {
      e.target.dataset.userPicked = '1';
      if (pState.overview) renderJudgePanel(pState.overview);
    });
    $('#btnProbeJudges')?.addEventListener('click', handleProbeJudges);
    $('#btnStartPlannerScore')?.addEventListener('click', handleStartScore);
    $('#btnSyncCoverage')?.addEventListener('click', async () => {
      try {
        const res = await api('/api/planner/bank/sync-coverage', {
          method: 'POST',
          body: JSON.stringify({ site: pState.site || resolveSite(), month: pState.month }),
        });
        pState.overview = res.overview;
        render();
        toast('已完成词库覆盖率与现有文章/Sitemap 对齐');
      } catch (e) { toast(`覆盖率对齐失败：${e.message}`, true); }
    });
    $('#btnSyncSitemap')?.addEventListener('click', async () => {
      const site = pState.site || resolveSite();
      try {
        const res = await api(`/api/sites/${encodeURIComponent(site)}/sync-sitemap`, { method: 'POST', body: '{}' });
        toast('已启动 Sitemap 异步同步任务');
        trackJob(res.job, async (doneJob) => {
          if (doneJob.status === 'done') {
            toast(`${site} Sitemap 同步完成`);
            await loadOverview();
          } else {
            toast(`Sitemap 同步失败：${doneJob.error}`, true);
          }
        });
      } catch (e) { toast(`启动同步失败：${e.message}`, true); }
    });
    $('#inpImportTopicBank')?.addEventListener('change', (e) => {
      if (e.target.files?.[0]) handleImportBankFile(e.target.files[0]);
      e.target.value = '';
    });
    $('#plannerBankSearch')?.addEventListener('input', (e) => {
      pState.searchQuery = e.target.value || '';
      if (pState.overview) renderCoreBank(pState.overview);
    });
    $('#plannerBankStatusFilter')?.addEventListener('change', (e) => {
      pState.statusFilter = e.target.value || 'all';
      if (pState.overview) renderCoreBank(pState.overview);
    });
    $('#btnFillSampleFromBank')?.addEventListener('click', () => {
      const qs = (pState.overview?.bank?.questions || []).slice(0, 8);
      if (!qs.length) { toast('核心词库为空', true); return; }
      const ta = $('#plannerCandidatesInput');
      if (ta) {
        ta.value = qs.map((q) => (q.dimension ? `${q.dimension} | ${q.question}` : q.question)).join('\n');
        toast(`已填入 ${qs.length} 条词库样本`);
      }
    });
  }

  bindEvents();
  return { loadOverview };
}
