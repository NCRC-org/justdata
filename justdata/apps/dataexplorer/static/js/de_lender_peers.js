/**
 * DataExplorer Lender Report: the peer list in the Excel download.
 *
 * peersSheet(peerList, metadata) gives the rows of the Peers sheet (name, LEI,
 * type, loans in scope, who chose the peer) and applyNotes(rows, metadata) writes
 * the peer rule into the Notes and Methodology rows. Pure functions, no DOM.
 * Used by de_lender_export.js and by tests/apps/dataexplorer/test_b_peers.py through node.
 */
(function (root) {
  'use strict';

  var HEADERS = ['Lender', 'LEI', 'Type', 'Loans in scope', 'Chosen by'];

  function count(n) { return Number(n || 0).toLocaleString('en-US') + (Number(n) === 1 ? ' lender' : ' lenders'); }

  /** The sentence the report, the Notes sheet and the Peers sheet share. */
  function methodText(metadata) {
    metadata = metadata || {};
    if (metadata.peers_chosen_by_user) return 'Peers chosen by the user (' + count((metadata.custom_peers || []).length) + ')';
    return metadata.peer_selection_method || '';
  }

  /** {data, aoa, cols} for the Peers sheet; data is empty when the report has no peer list (older reports). */
  function peersSheet(peerList, metadata) {
    var peers = peerList || [];
    var custom = !!(metadata && metadata.peers_chosen_by_user);
    var data = peers.map(function (p) {
      return { Lender: p.name, LEI: p.lei, Type: p.type || '', 'Loans in scope': Number(p.loans || 0), 'Chosen by': p.chosen_by === 'user' ? 'User' : 'Default rule' };
    });
    var aoa = [HEADERS].concat(data.map(function (r) { return HEADERS.map(function (h) { return r[h]; }); }));
    aoa.push([], [methodText(metadata) ? 'Peer selection: ' + methodText(metadata) : 'Peer selection: see Notes & Methodology.']);
    aoa.push(['Loans in scope are the loans counted in this report: the same counties, the web page years and the same filters.' +
      (custom ? ' A peer with 0 loans had none in them and adds nothing to the peer figures.' : '')]);
    return { data: data, aoa: aoa, cols: [{ wch: 44 }, { wch: 24 }, { wch: 26 }, { wch: 16 }, { wch: 14 }] };
  }

  var CUSTOM_RULE = 'The person who ran this report chose the peers. The report uses exactly those lenders in every peer figure: peer shares, peer loan costs and chi-squared comparisons. ' +
    'Loan volume and lender type do not change the list. The peers are compared over the same counties, years and filters as the lender. The Peers sheet lists each one.';
  var CUSTOM_OPTION = 'On the setup page, "Choose your own peers" replaces the default rule with 1 to 50 lenders chosen by the user. The report then says "Peers chosen by the user." The Peers sheet lists the peers either way.';

  /** Notes rows with the peer rule that applies. Chosen peers replace the default rule text; otherwise the custom option is described. */
  function applyNotes(rows, metadata) {
    var at = function (label) { return rows.map(function (r) { return r[0]; }).indexOf(label); };
    if (metadata && metadata.peers_chosen_by_user) {
      var i = at('Volume-Based Peer Selection:');
      if (i !== -1) rows[i] = ['Peers Chosen by the User:', CUSTOM_RULE];
      var j = at('Comparison Group:');
      if (j !== -1) rows[j] = ['Default Rule:', 'When peers are not chosen, the report uses lenders with loan volumes between 50% and 200% of the subject lender’s volume in the selected geography.'];
      var k = at('Geographic Scope:');
      if (k !== -1) rows[k] = ['Geographic Scope:', 'Chosen peers are compared over the same geographic area as the subject lender.'];
    } else {
      var g = at('Geographic Scope:');
      if (g !== -1) rows.splice(g + 1, 0, ['Custom Peers Option:', CUSTOM_OPTION]);
    }
    return rows;
  }

  var api = { peersSheet: peersSheet, applyNotes: applyNotes, methodText: methodText, HEADERS: HEADERS };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.DELenderPeers = api;
})(typeof window !== 'undefined' ? window : globalThis);
