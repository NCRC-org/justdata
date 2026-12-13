/**
 * AppReport.viewToggle: the Percent | Number switch above a table (Jay, 2026-12-13).
 * Loaded by app_page.html right after app_report.js, which has the size limit.
 */
(function (root) {
  'use strict';
  var esc = root.AppReport.esc;

  /** A Percent | Number switch above a table (Jay, 2026-12-13). Fills host with two buttons and calls
   *  opts.onChange(view) with 'percent' or 'number'. Percent is the default. Returns {get, set}. */
  function viewToggle(host, opts) {
    opts = opts || {};
    var view = opts.view === 'number' ? 'number' : 'percent';
    if (!host) return { get: function () { return view; }, set: function () {} };
    var names = opts.names || { percent: 'Percent', number: 'Number' };
    host.className = (host.className ? host.className + ' ' : '') + 'app-view-toggle';
    host.innerHTML = '<span class="app-view-toggle-label">Show values as</span>' +
      '<span class="app-view-toggle-buttons" role="group" aria-label="Show values as">' +
      ['percent', 'number'].map(function (v) {
        return '<button type="button" class="app-view-toggle-btn" data-view="' + v + '">' + esc(names[v]) + '</button>';
      }).join('') + '</span>';
    function paint() {
      Array.prototype.forEach.call(host.querySelectorAll('button'), function (b) {
        b.setAttribute('aria-pressed', b.getAttribute('data-view') === view ? 'true' : 'false');
      });
    }
    function set(v) { view = v === 'number' ? 'number' : 'percent'; paint(); if (opts.onChange) opts.onChange(view); }
    host.addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('button[data-view]') : null;
      if (b && b.getAttribute('data-view') !== view) set(b.getAttribute('data-view'));
    });
    paint();
    return { get: function () { return view; }, set: set };
  }

  root.AppReport.viewToggle = viewToggle;
})(typeof window !== 'undefined' ? window : globalThis);
