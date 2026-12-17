/**
 * Helpers for the DataExplorer report panel (de_panel.js). Nothing here reads
 * the panel's own state: each function takes what it needs and returns a
 * result. Loaded before de_panel.js; exposes one global, window.DEPanelUtil.
 */
(function () {
  'use strict';

  var esc = function (s) {
    return String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };
  var num = function (n) { return Number(n || 0).toLocaleString('en-US'); };

  function getJSON(url) {
    return fetch(url, { credentials: 'same-origin' }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (b) {
        if (!r.ok || b.success === false) throw new Error(b.error || ('HTTP ' + r.status));
        return b;
      });
    });
  }

  function typeLabel(t) {
    var s = String(t || '').toLowerCase();
    if (s.indexOf('credit union') !== -1) return 'Credit union';
    if (s.indexOf('mortgage') !== -1) return 'Mortgage company';
    if (s.indexOf('bank') !== -1 || s.indexOf('affiliate') !== -1) return 'Bank';
    return t || '';
  }

  function option(value, text) { var o = document.createElement('option'); o.value = value; o.textContent = text; return o; }

  function metroName(sel) {
    var o = sel.options[sel.selectedIndex];
    return o && o.value ? String(o.textContent).split(' · ')[0] : null;
  }

  /** Readers and setters for the named radios and checkboxes inside a form. */
  /**
   * Branch option state. b is the /lender-branch-option answer: null while the check runs,
   * {available: false, reason} when the lender has no usable branch records. The option is
   * disabled only once the server says it cannot be used; while the check runs it stays
   * selectable (so a shared link's choice survives) and Run waits (de_panel.js validate).
   * Returns the reason when a checked option was just blocked (the caller moves the choice), else null.
   */
  function branchOptionState(input, label, reasonEl, b) {
    var reason = '';
    if (b === null) reason = 'Checking branch records…';
    else if (b && b.available === false) reason = b.reason || '';
    var blocked = !!(b && b.available === false);
    input.disabled = blocked;
    label.classList.toggle('is-disabled', blocked);
    reasonEl.textContent = reason;  // always in the page so the change is announced (aria-live)
    if (reason) input.setAttribute('aria-describedby', 'dePBranchReason'); else input.removeAttribute('aria-describedby');
    return blocked && input.checked ? reason : null;
  }

  function formHelpers(form) {
    var h = {
      // A disabled radio is never a selection, so a choice the lender cannot use is never submitted.
      radio: function (name) { var r = form.querySelector('input[name="' + name + '"]:checked:not(:disabled)'); return r ? r.value : null; },
      setRadio: function (name, value) { var r = form.querySelector('input[name="' + name + '"][value="' + value + '"]'); if (r) r.checked = true; },
      checks: function (name) { return Array.prototype.map.call(form.querySelectorAll('input[name="' + name + '"]:checked'), function (b) { return b.value; }); },
      setChecks: function (name, values) {
        Array.prototype.forEach.call(form.querySelectorAll('input[name="' + name + '"]'), function (b) { b.checked = values.indexOf(b.value) !== -1; });
      }
    };
    /** Names of the filter groups with no box ticked: purpose, occupancy, construction, loan type. */
    h.emptyGroups = function () {
      return ['purp', 'occ', 'cons', 'ltype'].filter(function (n) { return !h.checks(n).length; });
    };
    /** The wizard's filter choices, in the shape DEPanelPayload expects. */
    h.filters = function () {
      return {
        actionTaken: h.radio('act') || 'origination',
        occupancy: h.checks('occ'),
        totalUnits: h.radio('units') || '1-4',
        construction: h.checks('cons'),
        loanPurpose: h.checks('purp'),
        loanType: h.checks('ltype'),
        reverseMortgage: form.querySelector('input[name="rev"]').checked,
        lienStatus: h.radio('lien') || 'first'
      };
    };
    return h;
  }

  /** The lender search list: one option per lender, or a single note. */
  function resultsHtml(list, note) {
    if (note) return '<li class="de-p-results-note">' + esc(note) + '</li>';
    return list.map(function (l, i) {
      return '<li role="option" id="dePOpt' + i + '" data-i="' + i + '"><span class="de-p-opt-name">' + esc(l.name) + '</span>' +
        '<span class="de-p-opt-meta">' + esc([typeLabel(l.type), [l.city, l.state].filter(Boolean).join(', ')].filter(Boolean).join(' · ')) + '</span></li>';
    }).join('');
  }

  /** A county checklist; counties named in "excluded" start unticked. */
  function countiesHtml(counties, withLoans, excluded) {
    return counties.map(function (c) {
      var off = excluded.indexOf(c.geoid) !== -1;
      return '<label class="app-check"><input type="checkbox" name="county" value="' + esc(c.geoid) + '"' + (off ? '' : ' checked') + '>' +
        '<span>' + esc(c.name) + (withLoans ? '<span class="app-check-hint">' + num(c.loans) + ' loans</span>' : '') + '</span></label>';
    }).join('');
  }

  /** Fill the lender's metro select: the lender's own metros first (ranked by loans), then every other metro. */
  function fillLenderMetroSelect(sel, all, markets) {
    var mine = (markets && markets.markets) || [];
    var seen = {};
    sel.replaceChildren(option('', 'Choose a metro'));
    if (mine.length) {
      var g1 = document.createElement('optgroup');
      g1.label = 'Where the lender lends, ' + markets.year;
      mine.forEach(function (m) {
        seen[m.code] = true;
        g1.appendChild(option(m.code, m.name + ' · ' + num(m.loans) + ' loans · ' + (m.share_pct === null ? '' : m.share_pct.toFixed(1) + '%')));
      });
      sel.appendChild(g1);
    }
    var rest = all.filter(function (m) { return !seen[m.code]; });
    if (rest.length) {
      var g2 = document.createElement('optgroup');
      g2.label = 'Other metros';
      rest.forEach(function (m) { g2.appendChild(option(m.code, m.name)); });
      sel.appendChild(g2);
    }
  }

  /** Tell analytics a report was started. Never throws: analytics never blocks a report. */
  function logReport(lender, st) {
    var A = window.JustDataAnalytics;
    if (!A) return;
    try {
      if (lender && A.logDataExplorerLenderReport) {
        A.logDataExplorerLenderReport({ lenderName: st.lender.name || '', lei: st.lender.lei || '', year: '', dataTypes: '', reportType: 'lender_exploration' });
      } else if (!lender && A.logDataExplorerAreaReport) {
        A.logDataExplorerAreaReport({ countyFips: st.counties.join(','), countyName: st.metroName || '', state: '', year: '', dataTypes: '', reportType: 'area_exploration' });
      }
    } catch (e) { /* analytics never blocks a report */ }
  }

  // ---- Waiting for the scripts the panel depends on ----------------------------------

  // A dependency is [global name, config key, functions it must offer].
  function depReady(dep) {
    var obj = window[dep[0]];
    return !!obj && dep[2].every(function (fn) { return typeof obj[fn] === 'function'; });
  }

  /** Load a script again once, for a request that failed under load. Resolves either way. */
  function reloadScript(url) {
    return new Promise(function (resolve) {
      var done = false;
      var finish = function () { if (!done) { done = true; resolve(); } };
      var el = document.createElement('script');
      el.src = url + (url.indexOf('?') === -1 ? '?' : '&') + 'retry=' + Date.now();
      el.onload = finish;
      el.onerror = finish;
      document.head.appendChild(el);
      setTimeout(finish, 10000);
    });
  }

  /** Resolves true when every dependency is usable, after one retry of any that are missing. */
  function ensureDeps(deps, urls) {
    return deps.reduce(function (chain, dep) {
      return chain.then(function () {
        if (depReady(dep) || !urls[dep[1]]) return null;
        return reloadScript(urls[dep[1]]);
      });
    }, Promise.resolve()).then(function () { return deps.every(depReady); });
  }

  window.DEPanelUtil = {
    esc: esc, num: num, getJSON: getJSON, typeLabel: typeLabel, option: option, metroName: metroName,
    formHelpers: formHelpers, branchOptionState: branchOptionState, resultsHtml: resultsHtml, countiesHtml: countiesHtml,
    fillLenderMetroSelect: fillLenderMetroSelect, logReport: logReport,
    depReady: depReady, reloadScript: reloadScript, ensureDeps: ensureDeps
  };
})();
