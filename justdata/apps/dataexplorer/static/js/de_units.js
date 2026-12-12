/**
 * DataExplorer report wording: the one place that decides whether the unit is
 * "loans" or "applications", and which loan purpose views a report offers.
 * Used by the Area Report and the Lender Report, on the page and in Excel.
 *
 *   DEUnits.isApplications(reportData, metadata)  true when applications were chosen
 *   DEUnits.t(apps, text)                         text with loan counts worded as applications
 *   DEUnits.relabelDom(apps, element)             the same for the static text of a page area
 *   DEUnits.purposeViews(apps, chosen, available) the purpose tabs to show
 *
 * With originations chosen the text is returned unchanged. With applications
 * chosen only the plural count words change ("loans", "Loans", "originations").
 * "Loan costs", "loan purpose" and "loan amount" are not counts and stay.
 */
(function (root) {
  'use strict';

  var RULES = [
    [/\bLoans\b/g, 'Applications'],
    [/\bloans\b/g, 'applications'],
    [/\bOriginations\b/g, 'Applications'],
    [/\boriginations\b/g, 'applications']
  ];

  function isApplications(rd, md) {
    rd = rd || {}; md = md || {};
    var f = md.filters || {};
    return rd.data_type === 'applications' || md.data_type === 'applications' || f.actionTaken === 'application';
  }

  function t(apps, text) {
    if (!apps || text === null || text === undefined) return text;
    var s = String(text);
    RULES.forEach(function (r) { s = s.replace(r[0], r[1]); });
    return s;
  }

  /** Reword the text nodes and aria-labels under el. Used for the page's fixed text, never for table cells. */
  function relabelDom(apps, el) {
    if (!apps || !el) return;
    var doc = el.ownerDocument;
    var walker = doc.createTreeWalker(el, 4 /* NodeFilter.SHOW_TEXT */, null);
    var n;
    while ((n = walker.nextNode())) {
      // A paragraph marked data-keep-unit states a fact about originations and keeps its words.
      // Table body cells hold names and figures, never fixed wording.
      if (n.parentNode && n.parentNode.closest && n.parentNode.closest('[data-keep-unit], tbody')) continue;
      n.nodeValue = t(true, n.nodeValue);
    }
    [el].concat([].slice.call(el.querySelectorAll('[aria-label]'))).forEach(function (e) {
      if (e.hasAttribute && e.hasAttribute('aria-label')) e.setAttribute('aria-label', t(true, e.getAttribute('aria-label')));
    });
  }

  var NAMES = { purchase: 'Purchase', refinance: 'Refinance', equity: 'Home equity' };
  var LONG = { purchase: 'Home purchase', refinance: 'Refinance', equity: 'Home equity' };
  var ORDER = ['purchase', 'refinance', 'equity'];
  var FROM_PANEL = { 'home-purchase': 'purchase', 'refinance': 'refinance', 'home-equity': 'equity' };

  /** Chosen purposes as 'purchase', 'refinance', 'equity' from panel names or query names. No list means all three. */
  function chosenPurposes(list) {
    var out = [];
    [].concat(list || []).forEach(function (p) {
      var k = FROM_PANEL[p] || p;
      if (ORDER.indexOf(k) !== -1 && out.indexOf(k) === -1) out.push(k);
    });
    return out.length ? ORDER.filter(function (k) { return out.indexOf(k) !== -1; }) : ORDER.slice();
  }

  /**
   * The tabs a report offers. chosen: the purposes the user picked. available: the keys the
   * report holds (by_purpose). Three chosen: All, then one each. Two: a combined tab named for
   * both, then one each. One: no tab bar (single is its name).
   * Returns {views: [{key, label}], single: name or null}.
   */
  function purposeViews(apps, chosen, available) {
    var c = chosenPurposes(chosen);
    var has = function (k) { return !available || available.indexOf(k) !== -1; };
    var views = [];
    if (c.length === 3) views.push({ key: 'all', label: apps ? 'All applications' : 'All loans' });
    else if (c.length === 2) views.push({ key: 'all', label: c.map(function (k, i) { return i ? LONG[k].toLowerCase() : NAMES[k]; }).join(' and ') });
    else views.push({ key: 'all', label: LONG[c[0]] });
    if (c.length >= 2) c.forEach(function (k) { views.push({ key: k, label: LONG[k] }); });
    views = views.filter(function (v) { return has(v.key); });
    return { views: views, single: c.length === 1 ? LONG[c[0]].toLowerCase() : null, chosen: c };
  }

  /** Redraw a tab bar (a .de-tabs element holding .de-tab buttons) to match the views. Hides it for one view. */
  function drawTabs(list, pv) {
    if (!list) return;
    if (pv.views.length <= 1) { list.hidden = true; return; }
    list.hidden = false;
    var doc = list.ownerDocument;
    list.innerHTML = '';
    pv.views.forEach(function (v, i) {
      var b = doc.createElement('button');
      b.type = 'button'; b.setAttribute('role', 'tab'); b.className = 'de-tab';
      b.setAttribute('data-purpose', v.key); b.setAttribute('aria-selected', i === 0 ? 'true' : 'false');
      b.textContent = v.label;
      list.appendChild(b);
    });
  }

  // Column order for a plain table sheet. The server's JSON (and a stored report) hands the keys back in
  // alphabetical order, so the order is set here: name first, then the code, then the numbers; years oldest first.
  var SHEET_ORDER = ['Metric', 'CBSA Name', 'CBSA Code', 'Peer Name', 'LEI', 'year', 'Year', 'All Loans', 'Home Purchase', 'Refinance', 'Home Equity', 'Originations', 'Applications'];
  function headerOrder(keys) {
    function rank(k) {
      var i = SHEET_ORDER.indexOf(k);
      if (i !== -1) return i;
      if (/^\d{4}$/.test(k)) return 100 + Number(k);
      return /^Change/.test(k) ? 5000 : /^Population Share/.test(k) ? 5001 : 1000;
    }
    return keys.map(function (k, i) { return { k: k, i: i }; })
      .sort(function (a, b) { return (rank(a.k) - rank(b.k)) || (a.i - b.i); })
      .map(function (x) { return x.k; });
  }
  root.DEUnits = { headerOrder: headerOrder, isApplications: isApplications, t: t, relabelDom: relabelDom, chosenPurposes: chosenPurposes, purposeViews: purposeViews, drawTabs: drawTabs };
  if (typeof module !== 'undefined' && module.exports) module.exports = root.DEUnits;
})(typeof window !== 'undefined' ? window : this);
