/**
 * DataExplorer Lender Report: the peer list in the Excel download.
 *
 * peersSheet(peerList, metadata) gives the rows of the Peers sheet (name, LEI,
 * type, loans in scope, who chose the peer) and applyNotes(rows, metadata) writes
 * the peer rule into the Notes and Methodology rows. Pure functions, no DOM.
 * Also the per-purpose peer wording of the page: with the 50% to 200% volume rule, peers are chosen
 * separately for each loan purpose (metadata.peers_by_purpose, and a "purpose" on each peer_list row);
 * with every other comparison group the peers are the same on every tab (purpose is null).
 * Used by de_lender_export.js, de_lender_tables.js and by tests/apps/dataexplorer/test_b_peers.py through node.
 */
(function (root) {
  'use strict';

  var HEADERS = ['Lender', 'LEI', 'Type', 'Loans in scope', 'Chosen by'];
  var PURPOSE_NAME = { purchase: 'Home purchase', refinance: 'Refinance', equity: 'Home equity' };

  /** The volume rule rewording shared by the Notes sheet and the page. */
  var VOLUME_RULE = 'Peers are chosen separately for each loan purpose and each year. For each purpose and year, peers are the lenders whose number of loans (or applications) in that purpose and year, ' +
    'over the selected geography, is between 50% and 200% of the subject lender\u2019s. If no lender falls in that range, the range widens to 25% to 400% and the 20 largest are kept (lenders tied at the 20th place are taken in order of their LEI). ' +
    'If there are still none, no peer comparison is shown for that purpose and year.';

  /** True when peer rows carry a loan purpose (peers chosen by the volume rule). */
  function hasPurpose(rows) { return (rows || []).some(function (p) { return p && p.purpose; }); }

  /** Peer rows for one purpose tab. Rows with no purpose belong to every tab, and a list with no purposes is one list. */
  function rowsFor(rows, purpose) {
    return (rows || []).filter(function (p) { return !p.purpose || p.purpose === purpose; });
  }

  /** metadata.peers_by_purpose[purpose], or null for a report stored before peers were chosen by purpose. */
  function purposeEntry(metadata, purpose) {
    var by = metadata && metadata.peers_by_purpose;
    return by && by[purpose] ? by[purpose] : null;
  }

  /**
   * One plain sentence for a purpose tab whose peers are missing or were widened; '' when nothing needs saying.
   * word: the purpose in words ("home equity"); unit: "loans" or "applications".
   */
  function statusNote(metadata, purpose, word, unit) {
    var e = purposeEntry(metadata, purpose);
    if (!e) return '';
    if (e.status === 'no_subject_loans') return 'The lender had no ' + word + ' ' + unit + ' in this geography with these filters, so no peer comparison is shown.';
    if (e.status === 'no_peers') {
      if (e.strategy === 'none') return 'No lenders had ' + word + ' volume between 50% and 200% of this lender\u2019s, or between 25% and 400% when the range was widened, so no peer comparison is shown.';
      if (e.strategy === 'custom') return 'None of the peers chosen had ' + word + ' ' + unit + ' in this geography with these filters, so no peer comparison is shown.';
      return 'No lenders in the comparison group had ' + word + ' ' + unit + ' in this geography with these filters, so no peer comparison is shown.';
    }
    if (e.strategy === 'expanded') return 'No lenders had ' + word + ' volume between 50% and 200% of this lender\u2019s, so the range was widened to 25% to 400% and the 20 largest were kept.';
    return '';
  }

  /** Why a report has no peers at all in the years shown, or '' when it has some (or the user chose them). */
  function noPeersText(metadata, n) {
    metadata = metadata || {};
    n = n === undefined ? metadata.peer_count : n;
    if (n === undefined || n === null || Number(n) !== 0 || metadata.peers_chosen_by_user) return '';
    if ((metadata.comparison_group || 'peers') !== 'peers') return '';
    var byPurpose = metadata.peers_by_purpose || {}, keys = Object.keys(byPurpose);
    if (keys.length && keys.every(function (k) { return byPurpose[k].status === 'no_subject_loans'; })) return '';   // said on the tab
    return 'None. No other lender in this geography made between 25% and 400% as many of these loans as this lender in any year shown.';
  }

  /** The "Peers: ..." sentence under the Section 2 heading for one purpose tab. Falls back to the whole report's peer figures. */
  function introText(metadata, purpose) {
    var e = purposeEntry(metadata, purpose) || {};
    var method = e.method !== undefined && e.method !== '' ? e.method : (metadata.peer_selection_method || 'see Methods');
    var n = e.count !== undefined ? e.count : metadata.peer_count;
    var shown = n !== undefined && !metadata.peers_chosen_by_user;
    var by = e.by_year, years = (metadata.years || []).map(String);
    var shownTotal = by && years.length && years.every(function (y) { return by[y]; })
      ? years.reduce(function (t, y) { return t + Number(by[y].count || 0); }, 0) : n;
    var noneAtAll = noPeersText(metadata, shownTotal);
    if (noneAtAll) return 'Peers: ' + noneAtAll + ' The tables show the lender without a peer comparison.';
    var perYear = by && years.length && years.every(function (y) { return by[y]; }) && !metadata.peers_chosen_by_user
      ? years.map(function (y) { return Number(by[y].count).toLocaleString('en-US') + ' in ' + y; }).join(', ') : '';
    var counts = perYear ? ' (' + perYear + ')' : (shown ? ' (' + Number(n).toLocaleString('en-US') + (Number(n) === 1 ? ' lender)' : ' lenders)') : '');
    return 'Each table compares the lender with its peer group, year by year. Peers: ' + method + counts + ', in the same geography and with the same filters.' +
      (n !== undefined && Number(n) > 0 && Number(n) < 5 ? ' This peer group is small, so the peer figures reflect only ' + (Number(n) === 1 ? 'one lender' : Number(n) + ' lenders') + ' and can swing widely from year to year.' : '');
  }

  function count(n) { return Number(n || 0).toLocaleString('en-US') + (Number(n) === 1 ? ' lender' : ' lenders'); }

  /** The sentence the report, the Notes sheet and the Peers sheet share. */
  function methodText(metadata) {
    metadata = metadata || {};
    if (metadata.peers_chosen_by_user) return 'Peers chosen by the user (' + count((metadata.custom_peers || []).length) + ')';
    return metadata.peer_selection_method || '';
  }

  /** {data, aoa, cols} for the Peers sheet; data is empty when the report has no peer list (older reports). A Loan Purpose column is added when rows carry one. */
  function peersSheet(peerList, metadata) {
    var peers = peerList || [];
    var custom = !!(metadata && metadata.peers_chosen_by_user);
    var byPurpose = hasPurpose(peers);
    var byYear = peers.some(function (p) { return p && p.year; });
    var headers = byPurpose ? ['Lender', 'LEI', 'Type', 'Loan Purpose', 'Loans in scope', 'Chosen by'] : HEADERS.slice();
    if (byYear) headers.splice(headers.indexOf('Loans in scope'), 0, 'Year');
    var data = peers.map(function (p) {
      var r = { Lender: p.name, LEI: p.lei, Type: p.type || '', 'Loans in scope': Number(p.loans || 0), 'Chosen by': p.chosen_by === 'user' ? 'User' : 'Default rule' };
      if (byPurpose) r['Loan Purpose'] = p.purpose ? PURPOSE_NAME[p.purpose] || p.purpose : 'All purposes';
      if (byYear) r.Year = p.year || '';
      return r;
    });
    var aoa = [headers].concat(data.map(function (r) { return headers.map(function (h) { return r[h]; }); }));
    aoa.push([], [methodText(metadata) ? 'Peer selection: ' + methodText(metadata) : 'Peer selection: see Notes & Methodology.']);
    aoa.push([byYear ? 'Loans in scope are the loans the lender made in the year shown' + (byPurpose ? ' and the loan purpose shown' : '') + ', in the same counties and with the same filters.'
      : 'Loans in scope are the loans counted in this report: the same counties, the web page years and the same filters' + (byPurpose ? ', in the loan purpose shown' : '') + '.' +
      (custom ? ' A peer with 0 loans had none in them and adds nothing to the peer figures.' : '')]);
    if (byPurpose) aoa.push([byYear ? 'A lender appears once for each loan purpose and year in which it is a peer. Peers are chosen separately for each loan purpose and each year.'
      : 'A lender appears once for each loan purpose in which it is a peer. Peers are chosen separately for each loan purpose.']);
    var width = { Lender: 44, LEI: 24, Type: 26, 'Loan Purpose': 16, Year: 8, 'Loans in scope': 16, 'Chosen by': 14 };
    return { data: data, aoa: aoa, cols: headers.map(function (h) { return { wch: width[h] }; }) };
  }

  var CUSTOM_RULE = 'The person who ran this report chose the peers. The report uses exactly those lenders in every peer figure: peer shares, peer loan costs and chi-squared comparisons. ' +
    'The peers are compared over the same counties, years and filters as the lender. The Peers sheet lists each one.';
  var CUSTOM_OPTION = 'On the setup page, "Choose your own peers" replaces the default rule with 1 to 50 lenders chosen by the user. The report then says "Peers chosen by the user." The Peers sheet lists the peers either way.';

  /** Notes rows with the peer rule that applies. Chosen peers replace the default rule text; otherwise the custom option is described. */
  function applyNotes(rows, metadata) {
    var at = function (label) { return rows.map(function (r) { return r[0]; }).indexOf(label); };
    if (metadata && metadata.peers_chosen_by_user) {
      var i = at('Volume-Based Peer Selection:');
      if (i !== -1) rows[i] = ['Peers Chosen by the User:', CUSTOM_RULE];
      var j = at('Comparison Group:');
      if (j !== -1) rows[j] = ['Default Rule:', 'When peers are not chosen, the report uses lenders whose number of loans (or applications) is between 50% and 200% of the subject lender’s, chosen separately for each loan purpose and each year, over the selected geography.'];
      var k = at('Geographic Scope:');
      if (k !== -1) rows[k] = ['Geographic Scope:', 'Chosen peers are compared over the same geographic area as the subject lender.'];
    } else {
      var g = at('Geographic Scope:');
      if (g !== -1) rows.splice(g + 1, 0, ['Custom Peers Option:', CUSTOM_OPTION]);
    }
    return rows;
  }

  var api = { peersSheet: peersSheet, applyNotes: applyNotes, methodText: methodText, HEADERS: HEADERS, VOLUME_RULE: VOLUME_RULE, hasPurpose: hasPurpose, rowsFor: rowsFor, purposeEntry: purposeEntry, statusNote: statusNote, introText: introText, noPeersText: noPeersText };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.DELenderPeers = api;
})(typeof window !== 'undefined' ? window : globalThis);
