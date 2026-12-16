/**
 * DataExplorer data download for R and Stata (Lender Report and Area Report).
 * window.DEDataExport.download(reportType, jobId, buttonEl) posts to the server, which builds the zip from the
 * stored report, then saves it. The button is disabled while the file is prepared. Errors are shown in plain words.
 */
(function (root) {
  'use strict';

  function status(text, isError) {
    var el = root.document && root.document.getElementById && root.document.getElementById('deStatus');
    if (!el) { if (isError && root.alert) root.alert(text); return; }
    el.hidden = !text; el.textContent = text || ''; el.classList.toggle('is-error', !!isError);
  }

  function busy(btn, on) {
    if (!btn) return;
    if (on) { btn._label = btn.textContent; btn.textContent = 'Preparing…'; }
    else if (btn._label) { btn.textContent = btn._label; }
    btn.disabled = on;
    if (btn.setAttribute) btn.setAttribute('aria-busy', on ? 'true' : 'false');
  }

  function fileName(res, reportType) {
    var m = /filename="?([^";]+)"?/i.exec((res.headers && res.headers.get('Content-Disposition')) || '');
    return m ? m[1] : 'dataexplorer_' + reportType + '_data.zip';
  }

  function save(blob, name) {
    var url = root.URL.createObjectURL(blob), a = root.document.createElement('a');
    a.href = url; a.download = name; root.document.body.appendChild(a); a.click();
    root.document.body.removeChild(a);
    setTimeout(function () { root.URL.revokeObjectURL(url); }, 1000);
  }

  var running = false;
  function download(reportType, jobId, buttonEl) {
    if (running) return Promise.resolve();   // a second click while the file is prepared is ignored
    if (!jobId) { status('This report cannot be downloaded as data. Run it again to download it.', true); return Promise.resolve(); }
    running = true; busy(buttonEl, true); status('Preparing the data file…');
    return root.fetch('/dataexplorer/api/export-report-data', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ report_type: reportType, job_id: jobId })
    }).then(function (res) {
      if (!res.ok) {
        return res.json().catch(function () { return {}; }).then(function (d) {
          throw new Error(d.error || 'The data file could not be created. Please try again.');
        });
      }
      return res.blob().then(function (blob) { save(blob, fileName(res, reportType)); status('The data file was downloaded.'); });
    }).catch(function (e) {
      status((e && e.message) || 'The data file could not be created. Please try again.', true);
    }).then(function () { running = false; busy(buttonEl, false); });
  }

  root.DEDataExport = { download: download };
  if (typeof module !== 'undefined' && module.exports) module.exports = root.DEDataExport;
})(typeof window !== 'undefined' ? window : this);
