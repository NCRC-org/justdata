/*
 * "Email me when it's ready" on the report progress page. The address is the signed-in
 * owner's, held by the server; the page never sends one. Server side: report_email.py.
 */
(function (root) {
  'use strict';

  var FAILED = 'We could not set up the email. The report is still running; keep this page open or try again.';

  function create(opts) {
    var ui = opts.ui;
    var on = !!opts.on;
    var email = opts.email || '';
    var busy = false;

    function show() {
      ui.button(on ? 'Cancel the email' : "Email me when it's ready");
      ui.note(on ? 'We will email ' + email + ' when the report is done. You can close this page.' : '');
    }

    function toggle() {
      if (busy) { return Promise.resolve(); }
      busy = true;
      return Promise.resolve()
        .then(function () {
          return opts.fetch((opts.baseUrl || '/dataexplorer') + '/api/job/' + opts.jobId + '/email', {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on: !on })
          });
        })
        .then(function (response) {
          if (!response.ok || response.redirected) { throw new Error('refused'); }
          return response.json();
        })
        .then(function (data) {
          if (data.finished) { return; }           // the page is about to open the report
          on = !!data.on;
          show();
        })
        .catch(function () { ui.note(FAILED); })
        .then(function () { busy = false; });
    }

    show();
    return { toggle: toggle };
  }

  var api = { create: create };
  if (typeof module !== 'undefined' && module.exports) { module.exports = api; }
  root.DeJobEmail = api;
})(typeof window !== 'undefined' ? window : this);
