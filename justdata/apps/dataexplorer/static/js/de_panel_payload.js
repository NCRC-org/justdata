/**
 * DEPanelPayload: the JSON the report panel posts, in the shape the
 * analysis routes expect (the shape the former wizard posted), so the analysis
 * code is unchanged. The one key left
 * out is disclaimer_accepted: the disclaimer step is gone and no server code
 * reads it.
 *
 * Also the URL query format that keeps the panel's choices (Back, refresh,
 * sharing): toQuery(state) and fromQuery(search).
 *
 * Pure functions, no DOM. Used by de_panel.js and by
 * tests/apps/dataexplorer/test_report_panel.py through node.
 */
(function (root) {
  'use strict';

  var DEFAULT_FILTERS = {
    actionTaken: 'origination',
    occupancy: ['owner-occupied'],
    totalUnits: '1-4',
    construction: ['site-built', 'manufactured'],
    loanPurpose: ['home-purchase', 'refinance', 'home-equity'],
    loanType: ['conventional', 'fha', 'va', 'rhs'],
    reverseMortgage: true,
    lienStatus: 'first'
  };

  function copyFilters(f) {
    f = f || DEFAULT_FILTERS;
    return {
      actionTaken: f.actionTaken,
      occupancy: (f.occupancy || []).slice(),
      totalUnits: f.totalUnits,
      construction: (f.construction || []).slice(),
      loanPurpose: (f.loanPurpose || []).slice(),
      loanType: (f.loanType || []).slice(),
      reverseMortgage: f.reverseMortgage,
      lienStatus: f.lienStatus || 'first'
    };
  }

  /** RSSD padded to 10 digits, as the wizard sent it (selectLender). */
  function padRssd(rssd) {
    if (rssd === null || rssd === undefined) return null;
    var s = String(rssd).trim();
    return s ? s.padStart(10, '0') : null;
  }

  /**
   * state: {lender: {name, lei, rssd, sb_resid, type, city, state},
   *         geo, metro, metroName, counties, cmp, filters}
   */
  function lenderPayload(state) {
    var l = state.lender || {};
    var custom = state.geo === 'custom';
    var out = {
      analysis_type: 'lender',
      lender: {
        name: l.name || null,
        lei: l.lei || null,
        rssd: padRssd(l.rssd),
        sb_resid: l.sb_resid || null,
        type: l.type || null,
        city: l.city || null,
        state: l.state || null
      },
      geography_scope: state.geo || 'loan_cbsas',
      custom_cbsa: custom ? (state.metro || null) : null,
      custom_cbsa_name: custom ? (state.metroName || null) : null,
      custom_counties: custom ? (state.counties || []).slice() : [],
      comparison_group: state.cmp || 'peers',
      filters: copyFilters(state.filters),
      timestamp: new Date().toISOString()
    };
    // "Choose your own peers": the LEIs chosen. The server checks them again and sets the group to custom.
    if (state.peers) { out.custom_peers = state.peers.slice(); out.comparison_group = 'custom'; }
    return out;
  }

  /** state: {metro, metroName, counties, filters} */
  function areaPayload(state) {
    return {
      analysis_type: 'area',
      geography: {
        counties: (state.counties || []).slice(),
        cbsa: state.metro || null,
        cbsa_name: state.metroName || null,
        state: null
      },
      filters: copyFilters(state.filters),
      timestamp: new Date().toISOString()
    };
  }

  // ---- URL query ----------------------------------------------------------
  // Only choices that differ from the defaults are written, so a default
  // lender report reads /dataexplorer/?lei=<LEI>.

  var LISTS = { occ: 'occupancy', cons: 'construction', purp: 'loanPurpose', ltype: 'loanType' };

  function sameList(a, b) {
    return a.length === b.length && a.every(function (v) { return b.indexOf(v) !== -1; });
  }

  function toQuery(state) {
    var q = new URLSearchParams();
    var f = state.filters || DEFAULT_FILTERS;
    if (state.type === 'area') q.set('type', 'area');
    if (state.type !== 'area' && state.lender && state.lender.lei) q.set('lei', state.lender.lei);
    if (state.type !== 'area' && state.geo && state.geo !== 'loan_cbsas') q.set('geo', state.geo);
    if ((state.type === 'area' || state.geo === 'custom') && state.metro) q.set('metro', state.metro);
    if (state.excluded && state.excluded.length) q.set('drop', state.excluded.join(','));
    if (state.type !== 'area' && state.cmp && state.cmp !== 'peers') q.set('cmp', state.cmp);
    if (f.actionTaken !== DEFAULT_FILTERS.actionTaken) q.set('act', f.actionTaken);
    if (f.totalUnits !== DEFAULT_FILTERS.totalUnits) q.set('units', f.totalUnits);
    if (f.reverseMortgage !== DEFAULT_FILTERS.reverseMortgage) q.set('rev', '0');
    if (f.lienStatus && f.lienStatus !== DEFAULT_FILTERS.lienStatus) q.set('lien', f.lienStatus);
    Object.keys(LISTS).forEach(function (k) {
      var v = f[LISTS[k]] || [];
      if (!sameList(v, DEFAULT_FILTERS[LISTS[k]])) q.set(k, v.join(',') || 'none');
    });
    return q.toString();
  }

  function fromQuery(search) {
    var q = new URLSearchParams(search || '');
    var f = copyFilters(DEFAULT_FILTERS);
    if (q.get('act') === 'application') f.actionTaken = 'application';
    if (q.get('units') === '5+') f.totalUnits = '5+';
    if (q.get('rev') === '0') f.reverseMortgage = false;
    if (q.get('lien') === 'all') f.lienStatus = 'all';
    Object.keys(LISTS).forEach(function (k) {
      if (q.has(k)) f[LISTS[k]] = q.get(k) === 'none' ? [] : q.get(k).split(',').filter(Boolean);
    });
    var geo = q.get('geo');
    return {
      type: q.get('type') === 'area' ? 'area' : 'lender',
      lei: q.get('lei') || null,
      geo: ['loan_cbsas', 'branch_cbsas', 'custom', 'all_cbsas'].indexOf(geo) !== -1 ? geo : 'loan_cbsas',
      metro: q.get('metro') || null,
      excluded: q.get('drop') ? q.get('drop').split(',').filter(Boolean) : [],
      cmp: ['peers', 'all', 'banks', 'mortgage', 'credit_unions'].indexOf(q.get('cmp')) !== -1 ? q.get('cmp') : 'peers',
      filters: f
    };
  }

  var api = {
    DEFAULT_FILTERS: DEFAULT_FILTERS, lenderPayload: lenderPayload, areaPayload: areaPayload,
    toQuery: toQuery, fromQuery: fromQuery, padRssd: padRssd
  };
  root.DEPanelPayload = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
