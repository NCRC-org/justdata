/**
 * DataExplorer report panel (report_panel.html). One page, LendSight frame:
 *   Lender report: search and pick a lender, choose a geography, Run.
 *   Area report: pick a metro, untick counties if needed, Run.
 * Choices live in the URL query (DEPanelPayload.toQuery), so Back, refresh
 * and a shared link restore them. Run posts the wizard's payload to the
 * existing endpoint and opens /dataexplorer/report/<id>, which shows progress
 * until the report is ready.
 */
(function () {
  'use strict';

  var CFG = window.DE_PANEL || { baseUrl: '/dataexplorer' };
  var API = CFG.baseUrl + '/api';
  var U = window.DEPanelUtil;   // de_panel_util.js; boot() shows the load error if it is missing
  var P = null;          // window.DEPanelPayload, read in boot() once the scripts it needs are present
  var form = document.getElementById('dePanelForm');
  var $ = function (id) { return document.getElementById(id); };
  var F = U ? U.formHelpers(form) : null;

  var S = {
    type: 'lender',
    lender: null,          // selected lender record
    branch: undefined,     // {available, reason, ...} for the selected lender; null while loading
    markets: null,         // {year, total_loans, markets: [...]} for the selected lender
    allMetros: null,       // [{code, name}]
    lenders: null, peers: null,   // all lenders, for search; the peer chooser (de_peers.js)
    lenderMetro: null, lenderMetroName: null,
    areaMetro: null, areaMetroName: null,
    pendingExcluded: [],   // counties to untick once a restored list loads
    areaFill: null         // promise: area metro list filled and the URL's metro applied
  };

  function hint(text) { if (window.AppStates) window.AppStates.hint(text || ''); }

  // ---- Lender type and card --------------------------------------------------

  function showCard() {
    var l = S.lender;
    $('dePLenderField').hidden = !!l;
    $('dePLenderCard').hidden = !l;
    if (!l) { showBranchOption(); return; }
    $('dePCardName').textContent = l.name;
    $('dePCardMeta').textContent = [U.typeLabel(l.type), [l.city, l.state].filter(Boolean).join(', ')].filter(Boolean).join(' · ');
    $('dePCardLoans').textContent = S.markets
      ? U.num(S.markets.total_loans) + ' loans in ' + S.markets.year + (S.markets.markets.length ? ', in ' + U.num(S.markets.markets.length) + ' markets' : '')
      : 'Loading lending…';
    showBranchOption();
  }

  // The branches option is never hidden: grayed out with a short reason when this lender has no
  // usable branch records (S.branch comes from /lender-branch-option; U.branchOptionState).
  function showBranchOption() {
    var reason = U.branchOptionState($('dePBranchInput'), $('dePBranchOpt'), $('dePBranchReason'), S.lender ? S.branch : { available: true });
    if (reason === null) return;
    F.setRadio('geo', 'loan_cbsas');
    showGeo();
    hint('The geography was changed to metros with at least 1% of the lender’s loans. ' + reason);
  }

  // ---- Lender search -------------------------------------------------------------

  var activeIndex = -1;
  var shown = [];

  function loadLenders() {
    if (S.lenders) return Promise.resolve(S.lenders);
    if (!S.lendersLoading) {
      S.lendersLoading = U.getJSON(API + '/lenders').then(function (b) { S.lenders = b.lenders || []; return S.lenders; })
        .catch(function (e) { S.lendersLoading = null; throw e; });
    }
    return S.lendersLoading;
  }

  function renderResults(list, note) {
    var ul = $('dePLenderResults');
    shown = list;
    activeIndex = -1;
    ul.innerHTML = U.resultsHtml(list, note);
    ul.hidden = !note && !list.length;
    $('dePLenderSearch').setAttribute('aria-expanded', ul.hidden ? 'false' : 'true');
  }

  function search(term) {
    term = term.trim().toLowerCase();
    if (term.length < 2) { renderResults([]); return; }
    if (!S.lenders) { renderResults([], 'Loading lenders…'); }
    loadLenders().then(function (all) {
      if ($('dePLenderSearch').value.trim().toLowerCase() !== term) return;
      // Word-start matches first, then anywhere in a word; the list is already
      // largest lenders first, so ties keep that order.
      // Searched: display name, LEI and the server's aliases (GLEIF legal name), so "Navy Federal" finds NAVY FCU.
      var fields = function (l) { return [l.name, l.lei].concat(l.aliases || []); };
      var hits = window.DEPicker.rank(term, all, fields, 12, true);
      // Typed abbreviations ("navy fcu") are also tried written out.
      if (!hits.length) { var spelled = window.DEPicker.spellOut(term); if (spelled !== term) hits = window.DEPicker.rank(spelled, all, fields, 12, true); }
      renderResults(hits, hits.length ? null : 'No lenders match that search.');
    }).catch(function () { renderResults([], 'Lenders could not be loaded. Try again in a moment.'); });
  }

  function closeResults() { $('dePLenderResults').hidden = true; $('dePLenderSearch').setAttribute('aria-expanded', 'false'); }

  function setActive(i) {
    var opts = $('dePLenderResults').querySelectorAll('[role="option"]');
    if (!opts.length) return;
    activeIndex = (i + opts.length) % opts.length;
    Array.prototype.forEach.call(opts, function (o, k) { o.classList.toggle('is-active', k === activeIndex); });
    $('dePLenderSearch').setAttribute('aria-activedescendant', 'dePOpt' + activeIndex);
    opts[activeIndex].scrollIntoView({ block: 'nearest' });
  }

  function pickLender(l, restoring) {
    S.lender = {
      name: l.name || l.lender_name, lei: l.lei || l.lender_id, rssd: l.rssd || l.rssd_id || null,
      sb_resid: l.sb_resid || null, type: l.type || l.type_name, city: l.city || l.respondent_city, state: l.state || l.respondent_state
    };
    S.markets = null;
    S.branch = null;
    if (!restoring) { S.lenderMetro = null; S.lenderMetroName = null; }
    closeResults();
    $('dePLenderSearch').value = ''; if (S.peers) S.peers.setSubject(S.lender.lei);
    showCard();
    // Fill RSSD and small business id the same way the wizard did (lookup by LEI).
    fetch(API + '/lender/lookup-by-lei', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lei: S.lender.lei })
    }).then(function (r) { return r.json(); }).then(function (d) {
      if (!S.lender || !d) return;
      if (d.rssd && !S.lender.rssd) S.lender.rssd = d.rssd;
      if (d.sb_resid && !S.lender.sb_resid) S.lender.sb_resid = d.sb_resid;
      showCard();
    }).catch(function () {});
    var lei = S.lender.lei;
    U.getJSON(API + '/lender-branch-option?lei=' + encodeURIComponent(lei)).then(function (b) {
      if (!S.lender || S.lender.lei !== lei) return;
      S.branch = b;
      showBranchOption();
      sync();
    }).catch(function () {
      if (!S.lender || S.lender.lei !== lei) return;
      S.branch = { available: true };
      showBranchOption();
    });
    var marketsDone = U.getJSON(API + '/lender-markets?lei=' + encodeURIComponent(lei)).then(function (b) {
      if (!S.lender || S.lender.lei !== lei) return null;
      S.markets = b;
      showCard();
      return fillLenderMetros();
    }).catch(function () {
      if (!S.lender || S.lender.lei !== lei) return null;
      $('dePCardLoans').textContent = 'Lending by metro could not be loaded.';
      return fillLenderMetros();
    });
    sync();
    return marketsDone;
  }

  // ---- Metro lists -----------------------------------------------------------------

  function loadAllMetros() {
    if (S.allMetros) return Promise.resolve(S.allMetros);
    return U.getJSON(API + '/metros').then(function (b) {
      S.allMetros = (b.metros || []).map(function (m) { return { code: String(m.code), name: m.name }; })
        .sort(function (a, b2) { return a.name.localeCompare(b2.name); });
      return S.allMetros;
    });
  }

  /** The lender's metros first (ranked by loans), then every other metro. */
  function fillLenderMetros() {
    var sel = $('dePLMetro');
    if (!S.lender) { sel.replaceChildren(U.option('', 'Choose a lender first')); return Promise.resolve(); }
    return loadAllMetros().catch(function () { return []; }).then(function (all) {
      U.fillLenderMetroSelect(sel, all, S.markets);
      $('dePLMetroHint').textContent = S.markets ? 'Loan counts are all of the lender’s ' + S.markets.year + ' originations.' : '';
      var counties = null;
      if (S.lenderMetro) { sel.value = S.lenderMetro; if (sel.value) counties = loadLenderCounties(); }
      refreshPickers();
      return counties;
    });
  }

  // Type-to-search boxes in front of the two metro selects (de_picker.js). The
  // selects stay the value store; refresh after changing them in code.
  var pickers = [];
  function refreshPickers() { pickers.forEach(function (p) { p.refresh(); }); }

  function fillAreaMetros() {
    var sel = $('dePAMetro');
    S.areaFill = loadAllMetros().then(function (all) {
      sel.replaceChildren(U.option('', 'Choose a metro'));
      all.forEach(function (m) { sel.appendChild(U.option(m.code, m.name)); });
      var counties = null;
      if (S.areaMetro) { sel.value = S.areaMetro; if (sel.value) counties = loadAreaCounties(); }
      refreshPickers();
      return counties;
    }).catch(function () { sel.replaceChildren(U.option('', 'Metros could not be loaded')); refreshPickers(); });
    return S.areaFill;
  }

  // ---- County checklists -------------------------------------------------------

  function renderCounties(boxId, listId, counties, withLoans) {
    var excluded = S.pendingExcluded || [];
    $(listId).innerHTML = U.countiesHtml(counties, withLoans, excluded);
    S.pendingExcluded = [];
    var box = $(boxId);
    box.hidden = !counties.length;
    if (window.AppChoices) window.AppChoices.update(box);
    sync();
  }

  function loadLenderCounties() {
    var sel = $('dePLMetro');
    S.lenderMetro = sel.value || null;
    S.lenderMetroName = U.metroName(sel);
    $('dePLCountiesBox').hidden = true;
    if (!S.lenderMetro || !S.lender) { sync(); return Promise.resolve(); }
    var code = S.lenderMetro;
    $('dePLCounties').innerHTML = '';
    var done = U.getJSON(API + '/lender-markets/' + encodeURIComponent(code) + '/counties?lei=' + encodeURIComponent(S.lender.lei)).then(function (b) {
      if (S.lenderMetro !== code) return;
      renderCounties('dePLCountiesBox', 'dePLCounties', b.counties || [], true);
    }).catch(function () { hint('The counties for this metro could not be loaded.'); });
    sync();
    return done;
  }

  function loadAreaCounties() {
    var sel = $('dePAMetro');
    S.areaMetro = sel.value || null;
    S.areaMetroName = U.metroName(sel);
    $('dePACountiesBox').hidden = true;
    if (!S.areaMetro) { sync(); return Promise.resolve(); }
    var code = S.areaMetro;
    var done = U.getJSON(API + '/metros/' + encodeURIComponent(code) + '/counties').then(function (b) {
      if (S.areaMetro !== code) return;
      var list = (b.counties || []).map(function (c) {
        var name = String(c.name || '');
        if (c.state_name && name.indexOf(',') === -1 && c.state_name !== name) name += ', ' + c.state_name;  // DC: not repeated
        return { geoid: String(c.geoid), name: name };
      });
      renderCounties('dePACountiesBox', 'dePACounties', list, false);
    }).catch(function () { hint('The counties for this metro could not be loaded.'); });
    sync();
    return done;
  }

  function boxes(listId) { return Array.prototype.slice.call($(listId).querySelectorAll('input[type="checkbox"]')); }
  function ticked(listId) { return boxes(listId).filter(function (b) { return b.checked; }).map(function (b) { return b.value; }); }
  function unticked(listId) { return boxes(listId).filter(function (b) { return !b.checked; }).map(function (b) { return b.value; }); }

  // ---- Form state -------------------------------------------------------------------

  function state() {
    var area = S.type === 'area';
    var geo = F.radio('geo');
    return {
      type: S.type,
      lender: S.lender,
      geo: geo,
      cmp: F.radio('cmp'), peers: S.peers ? S.peers.value() : null,
      metro: area ? S.areaMetro : (geo === 'custom' ? S.lenderMetro : null),
      metroName: area ? S.areaMetroName : S.lenderMetroName,
      counties: area ? ticked('dePACounties') : ticked('dePLCounties'),
      excluded: area ? unticked('dePACounties') : (geo === 'custom' ? unticked('dePLCounties') : []),
      filters: F.filters()
    };
  }

  /** Keep the address bar in step with the choices (replaceState, no new history entries). */
  function sync() {
    var q = P.toQuery(state());
    var url = CFG.baseUrl + '/' + (q ? '?' + q : '');
    if (location.pathname + location.search !== url) history.replaceState(null, '', url);
  }

  function showType() {
    S.type = F.radio('type') === 'area' ? 'area' : 'lender';
    $('dePLender').hidden = S.type !== 'lender';
    $('dePArea').hidden = S.type !== 'area';
    $('dePCmpGroup').hidden = $('dePPeers').hidden = S.type !== 'lender';
    if (S.type === 'area' && !S.allMetros) fillAreaMetros();
    else if (S.type === 'area' && $('dePAMetro').options.length <= 1) fillAreaMetros();
    sync();
  }

  function showGeo() {
    $('dePLenderMetro').hidden = F.radio('geo') !== 'custom';
    if (F.radio('geo') === 'custom' && S.lender && $('dePLMetro').options.length <= 1) fillLenderMetros();
    sync();
  }

  // ---- Validation and run ---------------------------------------------------------

  function validate() {
    if (S.type === 'lender' && S.lender && S.branch === null) return 'Checking branch records…';
    var st = state();
    var f = st.filters;
    if (S.type === 'lender' && !S.lender) return 'Choose a lender.';
    if (S.type === 'lender' && S.peers && S.peers.problem()) { $('dePMore').open = true; return S.peers.problem(); }
    if (S.type === 'lender' && st.geo === 'custom' && !st.metro) return 'Choose a metro.';
    if ((S.type === 'area' || st.geo === 'custom') && !st.metro) return 'Choose a metro.';
    if ((S.type === 'area' || st.geo === 'custom') && !st.counties.length) return 'Select at least one county.';
    if (!f.occupancy.length || !f.construction.length || !f.loanPurpose.length || !f.loanType.length) {
      $('dePMore').open = true;
      return 'Each option under More options needs at least one box ticked.';
    }
    return null;
  }

  var running = false;
  var ready = false;     // true once the URL's choices are applied (Run stays disabled until then)

  // Run stays off while any filter group has no box ticked, and the group says so at once.
  function showEmptyGroups() {
    var empty = F.emptyGroups();
    Array.prototype.forEach.call(form.querySelectorAll('[data-empty-for]'), function (p) {
      p.hidden = empty.indexOf(p.getAttribute('data-empty-for')) === -1;
    });
    return empty.length > 0;
  }
  function setRun() { $('runBtn').disabled = running || !ready || showEmptyGroups(); }

  function run() {
    if (running || !ready) return;
    var problem = validate();
    if (problem) { hint(problem); return; }
    hint('');
    var st = state();
    var lender = S.type === 'lender';
    var payload = lender ? P.lenderPayload(st) : P.areaPayload(st);
    var url = API + (lender ? '/generate-lender-report' : '/generate-area-report');
    running = true;
    $('runBtn').disabled = true;
    if (window.AppStates) window.AppStates.loading({ maxRunS: 1800 });
    fetch(url, {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json().catch(function () { return {}; }); }).then(function (res) {
      if (res.no_data) {
        var q = new URLSearchParams({ lender_name: res.lender_name || (st.lender && st.lender.name) || '', county_count: res.county_count || '0', year_range: res.year_range || '' });
        location.assign(CFG.baseUrl + '/no-data?' + q.toString());
        return;
      }
      if (!res.success || !res.report_id) throw new Error(res.error || '');
      U.logReport(lender, st);
      // The panel URL (with the choices) stays in history, so Back returns here.
      sync();
      location.assign(CFG.baseUrl + '/report/' + encodeURIComponent(res.report_id));
    }).catch(function (err) {
      running = false;
      if (window.AppStates) window.AppStates.error(err && err.message ? err.message : 'The report could not be started. Try again in a moment.', null);
      setRun();
    });
  }

  // ---- Restore from the URL -----------------------------------------------------

  function restore() {
    var q = P.fromQuery(location.search);
    F.setRadio('type', q.type);
    F.setRadio('geo', q.geo);
    F.setRadio('cmp', q.cmp);
    F.setRadio('act', q.filters.actionTaken);
    F.setRadio('units', q.filters.totalUnits);
    F.setRadio('lien', q.filters.lienStatus || 'first');
    F.setChecks('occ', q.filters.occupancy);
    F.setChecks('cons', q.filters.construction);
    F.setChecks('purp', q.filters.loanPurpose);
    F.setChecks('ltype', q.filters.loanType);
    form.querySelector('input[name="rev"]').checked = q.filters.reverseMortgage;
    S.pendingExcluded = q.excluded;
    if (q.type === 'area') S.areaMetro = q.metro; else if (q.geo === 'custom') S.lenderMetro = q.metro;
    var changed = JSON.stringify(q.filters) !== JSON.stringify(P.DEFAULT_FILTERS) || q.cmp !== 'peers';
    if (changed) $('dePMore').open = true;
    showType();
    showGeo();
    if (q.type === 'area') return Promise.resolve(S.areaFill);
    if (q.lei) {
      return loadLenders().then(function (all) {
        var l = all.filter(function (x) { return (x.lei || x.lender_id) === q.lei; })[0];
        if (l) return pickLender(l, true);
        hint('The lender in this link was not found.');
        return null;
      }).catch(function () { hint('Lenders could not be loaded. Try again in a moment.'); });
    }
    return Promise.resolve();
  }

  // ---- Wiring ----------------------------------------------------------------------

  function init() {
    var input = $('dePLenderSearch');
    var timer = null;
    input.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(function () { search(input.value); }, 150); });
    input.addEventListener('focus', function () { loadLenders().catch(function () {}); });
    // Load the lender list when the page opens: the first load runs a large server query.
    loadLenders().catch(function () {});
    input.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') { e.preventDefault(); setActive(activeIndex + 1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(activeIndex - 1); }
      else if (e.key === 'Enter') { e.preventDefault(); if (activeIndex >= 0 && shown[activeIndex]) pickLender(shown[activeIndex]); }
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeResults(); }  // closes the list only
    });
    $('dePLenderResults').addEventListener('mousedown', function (e) {
      var li = e.target.closest('[role="option"]');
      if (li) { e.preventDefault(); pickLender(shown[Number(li.dataset.i)]); }
    });
    input.addEventListener('blur', function () { setTimeout(closeResults, 150); });
    $('dePLenderChange').addEventListener('click', function () {
      S.lender = null; S.markets = null; S.branch = undefined; S.lenderMetro = null; S.lenderMetroName = null;
      $('dePLMetro').replaceChildren(U.option('', 'Choose a lender first'));
      $('dePLCountiesBox').hidden = true;
      $('dePLCounties').innerHTML = '';
      refreshPickers();
      showCard();
      input.focus();
      sync();
    });
    S.peers = window.DEPeers.mount({ ids: { on: 'dePPeersOn', body: 'dePPeersBody', search: 'dePPeersSearch', results: 'dePPeersResults', count: 'dePPeersCount', chips: 'dePPeersChips', group: 'dePCmpGroup', message: 'dePPeersMessage' }, getLenders: loadLenders, onChange: function () { sync(); setRun(); } });
    pickers = [
      window.DEPicker.attach($('dePLMetro'), { placeholder: 'Type a metro name' }),
      window.DEPicker.attach($('dePAMetro'), { placeholder: 'Type a metro name, like Atlanta' })
    ];
    $('dePLMetro').addEventListener('change', loadLenderCounties);
    $('dePAMetro').addEventListener('change', loadAreaCounties);
    form.addEventListener('change', function (e) {
      if (e.target.name === 'type') showType();
      else if (e.target.name === 'geo') showGeo();
      else { sync(); setRun(); }
    });
    form.addEventListener('click', function (e) {
      var b = e.target.closest('[data-bulk]');
      if (!b) return;
      var on = b.dataset.bulk === 'all';
      var body = b.closest('.app-choices-body');
      Array.prototype.forEach.call(body.querySelectorAll('input[type="checkbox"]'), function (c) { c.checked = on; });
      if (window.AppChoices) window.AppChoices.update(b.closest('details'));
      sync();
      setRun();
    });
    form.addEventListener('submit', function (e) { e.preventDefault(); run(); });
    if (window.AppStates) {
      window.AppStates.on('reset', function () {
        S.lender = null; S.markets = null; S.branch = undefined; S.lenderMetro = S.lenderMetroName = S.areaMetro = S.areaMetroName = null;
        $('dePLCountiesBox').hidden = true; $('dePACountiesBox').hidden = true;
        $('dePLCounties').innerHTML = ''; $('dePACounties').innerHTML = '';
        $('dePLMetro').replaceChildren(U.option('', 'Choose a lender first'));
        $('dePAMetro').value = '';
        if (S.peers) S.peers.clear();   // form.reset() has already restored the default ticks
        setTimeout(function () { refreshPickers(); showCard(); showType(); showGeo(); history.replaceState(null, '', CFG.baseUrl + '/'); setRun(); }, 0);
      });
    }
    // Back to this page from a report: the browser may restore it from its cache.
    window.addEventListener('pageshow', function (e) {
      if (e.persisted) { running = false; if (window.AppStates) window.AppStates.idle(); setRun(); }
    });
    $('runBtn').textContent = 'Run report';
    showCard();
    // Run stays disabled until the URL's lender, metro and counties are in place. Whatever
    // happens while restoring (a failed list, an unknown lender), the person gets the
    // button back with a hint, never a silent reset.
    var applied = Promise.resolve();
    try { applied = Promise.resolve(restore()); } catch (e) { hint('Part of the link could not be applied.'); }
    applied.catch(function () {}).then(function () {
      ready = true;
      if (!running) setRun();
    });
  }

  // ---- Start: wait for the scripts this one depends on ---------------------------------

  // Scripts that must be present, in load order: [global name, config key, functions it must offer].
  var DEPS = [
    ['DEPicker', 'picker', ['attach', 'rank', 'spellOut']],
    ['DEPanelPayload', 'payload', ['fromQuery', 'toQuery', 'lenderPayload', 'areaPayload']],
    ['DEPeers', 'peers', ['mount', 'createModel']]
  ];

  function showLoadError() {
    var box = $('dePLoadError');
    if (box) box.hidden = false;
    else hint('Part of this page did not load. Please reload.');
    $('runBtn').disabled = true;
  }

  function boot() {
    // Disabled from the first moment: it is enabled only after the URL's choices are applied.
    $('runBtn').disabled = true;
    // If de_panel_util.js itself did not load there is no loader and no helpers: no retry, show the error.
    (U ? U.ensureDeps(DEPS, CFG.scripts || {}) : Promise.resolve(false)).then(function (ok) {
      if (!ok) { showLoadError(); return; }
      P = window.DEPanelPayload;
      init();
    }).catch(showLoadError);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
