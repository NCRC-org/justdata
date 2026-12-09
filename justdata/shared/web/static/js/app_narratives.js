/**
 * AppNarratives: wait for a report's narratives after its tables are shown
 * (tables first, text after; Jay, 2026-12-08). Loaded by app_page.html after
 * app_report.js; AppRun calls it.
 *
 *   var waiter = AppNarratives.wait({
 *     baseUrl: '/lendsight', jobId: id,
 *     onReady: function (body) {}    // /report-data body with the narratives
 *   });
 *   waiter.stop();                   // a new run, reset or cancel
 *
 * It first listens on <baseUrl>/progress/<id>?narratives=1, which ends with
 * {"narratives": "done" | "failed" | "unknown"} (backend/jobs.py). The open
 * stream also keeps the instance that writes the text running. After any
 * event, or a dropped stream, it reads /report-data, the shared record, until
 * the narratives are in: every POLL_MS at first, then every SLOW_POLL_MS. It
 * never gives up and never shows a failure: if the instance writing the text
 * goes away, a /report-data read starts it again on another, up to 3 times
 * (backend/staged.py); after that the placeholders stay and the server logs
 * an error.
 */
(function (root) {
  'use strict';

  var POLL_MS = 5000;
  var SLOW_POLL_MS = 20000;
  var SLOW_AFTER_MS = 600000;

  function wait(opts) {
    var stopped = false;
    var source = null;
    var timer = null;
    var started = Date.now();
    var pollMs = opts.pollMs || POLL_MS;
    var url = opts.baseUrl + '/report-data?job_id=' + encodeURIComponent(opts.jobId);

    function stop() {
      stopped = true;
      if (source) source.close();
      if (timer) clearTimeout(timer);
    }

    function later() {
      if (!stopped) timer = setTimeout(check, Date.now() - started < SLOW_AFTER_MS ? pollMs : SLOW_POLL_MS);
    }

    // One read of the shared record; again later while still pending.
    function check() {
      if (stopped) return;
      root.AppRun.getJSON(url).then(function (res) {
        if (stopped) return;
        var body = res.body || {};
        if (res.status === 200 && body.success && !body.narratives_pending) {
          stop();
          opts.onReady(body);
          return;
        }
        later();
      }, later);
    }

    if (typeof EventSource === 'undefined') {
      check();
    } else {
      source = new EventSource(opts.baseUrl + '/progress/' + encodeURIComponent(opts.jobId) + '?narratives=1');
      source.onmessage = function (e) {
        var event = {};
        try { event = JSON.parse(e.data); } catch (err) { return; }
        if (!event.narratives || stopped) return;
        source.close();
        check();
      };
      source.onerror = function () {
        // Do not let EventSource reconnect on its own: read the record instead.
        if (stopped) return;
        source.close();
        check();
      };
    }
    return { stop: stop };
  }

  root.AppNarratives = { wait: wait, POLL_MS: POLL_MS, SLOW_POLL_MS: SLOW_POLL_MS };
})(typeof window !== 'undefined' ? window : globalThis);
