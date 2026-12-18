/**
 * DataExplorer report wording: the one place that decides whether the unit is
 * "loans" or "applications", and which loan purpose views a report offers.
 * Used by the Area Report and the Lender Report, on the page and in Excel.
 *
 *   DEUnits.isApplications(reportData, metadata)  true when applications were chosen
 *   DEUnits.t(apps, text)                         text with loan counts worded as applications
 *   DEUnits.relabelDom(apps, element)             the same for the static text of a page area
 *   DEUnits.purposeViews(apps, chosen, available) the purpose tabs to show (one per purpose, never a combined view)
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
   * report holds (by_purpose). One tab per chosen purpose, in the order purchase, refinance,
   * equity. There is no combined view: purposes are never pooled. One chosen purpose: no tab bar
   * (single is its name).
   *
   * A report stored before the combined view was removed holds an "all" key. When it also holds
   * purpose keys, "all" is ignored. When "all" is all it holds (a report run for one purpose), it
   * is shown as that one purpose.
   *
   * Each view is {key, label, word, purpose}: key is the by_purpose key, label the tab text,
   * word the lowercase name for sentences, purpose the purpose it stands for (purchase,
   * refinance or equity), which for a stored "all" view is the one chosen purpose.
   * Returns {views, single: lowercase name or null, chosen, first: key of the first view}.
   */
  function purposeViews(apps, chosen, available) {
    var c = chosenPurposes(chosen);
    var known = available && available.length ? available : null;
    var has = function (k) { return !known || known.indexOf(k) !== -1; };
    var views = c.filter(has).map(function (k) { return { key: k, label: LONG[k], word: LONG[k].toLowerCase(), purpose: k }; });
    if (!views.length && known && known.indexOf('all') !== -1) {
      // Stored report with only the old combined view: show it as the one chosen purpose.
      var only = c.length === 1 ? c[0] : null;
      views = [{ key: 'all', label: only ? LONG[only] : (apps ? 'All applications' : 'All loans'), word: only ? LONG[only].toLowerCase() : (apps ? 'all applications' : 'all loans'), purpose: only }];
    }
    return { views: views, single: views.length === 1 ? views[0].word : null, chosen: c, first: views.length ? views[0].key : c[0] };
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
  var SHEET_ORDER = ['Metric', 'CBSA Name', 'CBSA Code', 'Area', 'Area code', 'Peer Name', 'LEI', 'year', 'Year', 'Populated tracts', 'All Loans', 'Home Purchase', 'Refinance', 'Home Equity', 'Originations', 'Applications'];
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
