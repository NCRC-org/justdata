/* Pricing tab page wiring: loads /analytics/api/pricing and fills the tables rendered by pricing.js. */
(function (root) {
  'use strict';
  var P = root.PricingPage;
  if (!P || typeof document === 'undefined') return;
  var esc = P.esc,
      appKeys = P.appKeys,
      labelOf = P.labelOf,
      renderModels = P.renderModels,
      renderReportTypes = P.renderReportTypes,
      renderRuns = P.renderRuns,
      runsToggleText = P.runsToggleText,
      renderSummaryTable = P.renderSummaryTable,
      renderRunsNote = P.renderRunsNote,
      renderPerReport = P.renderPerReport,
      renderDataExplorerSizes = P.renderDataExplorerSizes,
      renderTopRuns = P.renderTopRuns,
      renderReconBigQuery = P.renderReconBigQuery,
      renderReconAnthropic = P.renderReconAnthropic,
      renderNotes = P.renderNotes,
      renderAssumptions = P.renderAssumptions,
      fmtGenerated = P.fmtGenerated;

  var state = { data: null, env: 'all', app: 'combined', expanded: false };

  function $(id) { return document.getElementById(id); }
  function setHtml(id, html) { var el = $(id); if (el) el.innerHTML = html; }

  function renderSelectors() {
    var sel = $('pricing-model-app');
    if (!sel || !state.data) return;
    var keys = ['combined'].concat(appKeys(state.data));
    sel.innerHTML = keys.map(function (k) {
      return '<option value="' + esc(k) + '"' + (k === state.app ? ' selected' : '') + '>' + esc(labelOf(state.data, k)) + '</option>';
    }).join('');
  }
  function renderAiPanels() {
    setHtml('pricing-models', renderModels(state.data, state.app));
    setHtml('pricing-sections', renderReportTypes(state.data, state.app));
  }
  function renderRunsPanel() {
    setHtml('pricing-runs', renderRuns(state.data));
    var wrapEl = $('pricing-runs-wrap');
    if (wrapEl) wrapEl.classList.toggle('is-expanded', state.expanded);
    var btn = $('pricing-runs-toggle');
    if (btn) {
      var t = runsToggleText(state.data, state.expanded);
      btn.hidden = !t;
      btn.textContent = t;
      btn.setAttribute('aria-expanded', state.expanded ? 'true' : 'false');
    }
  }
  function renderAll() {
    var d = state.data;
    setHtml('pricing-avg-table', renderSummaryTable(d, 'average'));
    setHtml('pricing-total-table', renderSummaryTable(d, 'total'));
    setHtml('pricing-runs-note', renderRunsNote(d));
    setHtml('pricing-per-report', renderPerReport(d));
    setHtml('pricing-de-sizes', renderDataExplorerSizes(d));
    renderSelectors();
    renderAiPanels();
    setHtml('pricing-top-runs', renderTopRuns(d));
    renderRunsPanel();
    setHtml('pricing-recon-bq', renderReconBigQuery(d));
    setHtml('pricing-recon-ai', renderReconAnthropic(d));
    setHtml('pricing-recon-notes', renderNotes(d));
    setHtml('pricing-assumptions', renderAssumptions(d));
    var g = $('pricing-generated');
    if (g) g.textContent = d.generated_at ? 'Numbers as of ' + fmtGenerated(d.generated_at) + '.' : '';
  }
  function setStatus(kind, msg) {
    var s = $('pricing-status'), content = $('pricing-content');
    if (!s) return;
    s.className = 'pricing-status' + (kind ? ' is-' + kind : '');
    s.hidden = !kind;
    s.innerHTML = kind === 'error'
      ? '<span>' + esc(msg) + '</span> <button type="button" class="tm-btn" id="pricing-retry">Refresh</button>'
      : esc(msg || '');
    if (content) content.hidden = kind === 'error' || (kind === 'loading' && !state.data);
    var retry = $('pricing-retry');
    if (retry) retry.addEventListener('click', function () { load(true); });
  }
  function load(skipCache) {
    var page = $('pricing-page');
    var base = (page && page.getAttribute('data-api')) || '/analytics/api/pricing';
    var url = base + '?env=' + encodeURIComponent(state.env) + (skipCache ? '&skip_cache=1' : '');
    setStatus('loading', 'Loading prices.');
    var btn = $('pricing-refresh');
    if (btn) btn.disabled = true;
    fetch(url, { credentials: 'same-origin' })
      .then(function (r) {
        if (!r.ok) throw new Error('status ' + r.status);
        return r.json();
      })
      .then(function (j) {
        if (!j || !j.success || !j.data) throw new Error('no data');
        state.data = j.data;
        renderAll();
        setStatus('', '');
      })
      .catch(function () {
        setStatus('error', 'The pricing numbers could not be loaded. Try Refresh in a minute.');
      })
      .then(function () { if (btn) btn.disabled = false; });
  }

  function init() {
    if (!$('pricing-page')) return;
    var btn = $('pricing-refresh');
    if (btn) btn.addEventListener('click', function () { load(true); });
    Array.prototype.forEach.call(document.querySelectorAll('input[name="pricing-env"]'), function (r) {
      r.addEventListener('change', function () { if (r.checked) { state.env = r.value; load(false); } });
    });
    var sel = $('pricing-model-app');
    if (sel) sel.addEventListener('change', function () {
      state.app = sel.value;
      if (state.data) renderAiPanels();
    });
    var tog = $('pricing-runs-toggle');
    if (tog) tog.addEventListener('click', function () { state.expanded = !state.expanded; renderRunsPanel(); });
    load(false);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})(window);
