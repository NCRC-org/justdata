// Node helper for test_b_peers.py. Usage: node peers_node_helper.js <case>; prints JSON.
// Runs the chip control's model (add, remove, limit at 50) and the Excel peer pieces, with no browser.
global.window = global;
const path = require('path');
const js = path.join(__dirname, '..', '..', '..', 'justdata', 'apps', 'dataexplorer', 'static', 'js');
const { createModel, countText, MAX, REASONS } = require(path.join(js, 'de_peers.js'));
const P = require(path.join(js, 'de_lender_peers.js'));
const E = require(path.join(js, 'de_lender_export.js'));
const PL = require(path.join(js, 'de_panel_payload.js'));

const peer = (i) => ({ lei: 'LEI' + String(i).padStart(3, '0'), name: 'Lender ' + i, type: 'Bank' });
const cases = {
  limit() {
    const m = createModel();
    const results = [];
    for (let i = 1; i <= 52; i++) results.push(m.add(peer(i)));
    return { okCount: results.filter(r => r.ok).length, count: m.count(), full: m.full(), last: results[51], max: MAX,
             text50: countText(50), text0: countText(0), text3: countText(3) };
  },
  duplicates_subject_remove() {
    const m = createModel();
    m.setSubject('lei999');
    const a = m.add(peer(1)), dup = m.add({ lei: 'lei001', name: 'again' }), subj = m.add({ lei: 'LEI999', name: 'Subject' }), bad = m.add({});
    const removed = m.remove('LEI001'), removedAgain = m.remove('LEI001');
    m.add(peer(2));
    const dropped = m.setSubject('LEI002');
    return { a, dup, subj, bad, removed, removedAgain, dropped, left: m.count(), problem: m.problem(), reasons: REASONS };
  },
  add_after_remove_at_50() {
    const m = createModel();
    for (let i = 1; i <= 50; i++) m.add(peer(i));
    const blocked = m.add(peer(51));
    m.remove('LEI007');
    const allowed = m.add(peer(51));
    return { blocked, allowed, count: m.count() };
  },
  payload() {
    const base = { lender: { lei: 'S' }, geo: 'loan_cbsas', cmp: 'peers', filters: PL.DEFAULT_FILTERS };
    const none = PL.lenderPayload(base);
    const some = PL.lenderPayload(Object.assign({}, base, { cmp: null, peers: ['B', 'A'] }));
    return { none: { has: 'custom_peers' in none, group: none.comparison_group }, some: { peers: some.custom_peers, group: some.comparison_group } };
  },
  sheet() {
    const peers = [{ name: 'A BANK', lei: 'LEIA', type: 'Bank', loans: 12, chosen_by: 'user' }, { name: 'B CU', lei: 'LEIB', type: 'Credit Union', loans: 0, chosen_by: 'user' }];
    const md = { peers_chosen_by_user: true, custom_peers: ['LEIA', 'LEIB'], peer_selection_method: 'Peers chosen by the user (2 lenders)' };
    const s = P.peersSheet(peers, md);
    const rule = P.peersSheet([{ name: 'C', lei: 'LEIC', type: '', loans: 5, chosen_by: 'rule' }], { peer_selection_method: '50% to 200% of subject lender volume' });
    const empty = P.peersSheet(undefined, {});
    const rows = (md2) => E.notesRows(Object.assign({ lender: { name: 'X' }, hmda_filters: {} }, md2), { years: [2025] }, 'now');
    const find = (rs, label) => (rs.filter(r => r[0] === label)[0] || [])[1];
    const custom = rows(md), dflt = rows({ peer_selection_method: '50% to 200% of subject lender volume' });
    return { header: s.aoa[0], first: s.aoa[1], second: s.aoa[2], note: s.aoa.slice(-2), dataLen: s.data.length,
             ruleChosen: rule.aoa[1][4], emptyLen: empty.data.length,
             customLabels: custom.map(r => r[0]).filter(l => /Peer|Default Rule|Volume-Based|Comparison Group/.test(l || '')),
             customMethod: find(custom, 'Peer Selection Method:'), customRule: find(custom, 'Peers Chosen by the User:'),
             defaultLabels: dflt.map(r => r[0]).filter(l => /Peer|Default Rule|Volume-Based|Comparison Group|Custom Peers/.test(l || '')) };
  }
};
console.log(JSON.stringify(cases[process.argv[2]]()));
