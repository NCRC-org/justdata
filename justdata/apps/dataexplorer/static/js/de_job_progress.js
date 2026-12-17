/*
 * Progress page logic for a DataExplorer report job.
 *
 * The event stream (/progress/<job_id>) is the primary channel and stays open for
 * the whole run: the server starts or restarts the job from that open request, and
 * Cloud Run gives CPU to an instance only while a request is open on it. When the
 * stream errors or closes it is reopened with backoff. Between reconnects the JSON
 * status endpoint (/api/job/<job_id>, read-only) keeps the display moving and is
 * how done, failed and "no longer available" are detected.
 *
 * A job that stays queued for 60 seconds with no stream message means the stream never
 * opened (nothing starts a queued job but an open stream), so the page says so and offers
 * a reload instead of spinning. Only one status check runs at a time, so a dropped stream
 * and the poll loop do not count the same failure twice.
 *
 * A 401, 403 or a redirect to sign-in stops everything with a "sign in again"
 * message. A non-OK reply never resets the failure counter.
 */
(function (root) {
  'use strict';

  var POLL_MS = 3000;
  var MAX_FAILURES = 20;          // failed status checks in a row (about a minute)
  var MAX_BACKOFF_MS = 15000;
  var QUEUED_LIMIT_MS = 60000;     // queued this long with no stream message: could not start
  var COULD_NOT_START = 'This report could not start. Please reload the page.';
  var SIGN_IN_MESSAGE = 'Your session has ended. Sign in again, then reopen this report.';
  var GONE_MESSAGE = 'This report is no longer available.';

  function create(opts) {
    var jobId = opts.jobId;
    var base = opts.baseUrl || '/dataexplorer';
    var ui = opts.ui;
    var doFetch = opts.fetch;
    var EventSourceCtor = opts.EventSource;
    var setT = opts.setTimeout || setTimeout;
    var clearT = opts.clearTimeout || clearTimeout;
    var now = opts.now || Date.now;
    var startedAt = now();
    var sawMessage = false;
    var lastStatus = null;
    var inFlight = null;

    var es = null;
    var stopped = false;
    var failures = 0;
    var reconnects = 0;
    var reconnectTimer = null;
    var pollTimer = null;

    function stop() {
      stopped = true;
      if (es) { es.close(); es = null; }
      if (reconnectTimer) { clearT(reconnectTimer); reconnectTimer = null; }
      if (pollTimer) { clearT(pollTimer); pollTimer = null; }
    }

    function fail(message) {
      stop();
      ui.error(message);
    }

    function handle(view) {
      if (stopped) { return; }
      lastStatus = view.status || null;
      if (view.status === 'unknown') { fail(view.error || GONE_MESSAGE); return; }
      ui.update(view.percent || 0, view.step || 'Processing...');
      if (view.done) {
        if (view.error) { fail(view.error); return; }
        stop();
        ui.redirect(view.report_url || (base + '/report/' + jobId));
      }
    }

    function streamOpen() {
      return es !== null && es.readyState === 1;
    }

    function couldNotStart() {
      return !sawMessage && lastStatus === 'queued' && now() - startedAt >= QUEUED_LIMIT_MS;
    }

    function checkStatus() {
      if (inFlight) { return inFlight; }
      inFlight = checkStatusOnce().then(function () { inFlight = null; }, function () { inFlight = null; });
      return inFlight;
    }

    function checkStatusOnce() {
      return Promise.resolve()
        .then(function () { return doFetch(base + '/api/job/' + jobId, { credentials: 'same-origin' }); })
        .then(function (response) {
          if (stopped) { return; }
          if (response.status === 401 || response.status === 403 || response.redirected) {
            fail(SIGN_IN_MESSAGE);
            return;
          }
          if (response.status === 404) {
            return response.json().then(handle, function () { fail(GONE_MESSAGE); });
          }
          if (!response.ok) {
            failures += 1;                       // 503 and the like: keep trying, count it
            return;
          }
          return response.json().then(function (view) { failures = 0; handle(view); });
        })
        .catch(function () { failures += 1; })
        .then(function () {
          if (!stopped && failures >= MAX_FAILURES) {
            fail('Connection lost. Reload this page to check the report again.');
          } else if (!stopped && couldNotStart()) {
            stop();
            (ui.stuck || ui.error)(COULD_NOT_START);
          }
        });
    }

    function pollLoop() {
      if (stopped) { return; }
      var next = function () {
        if (!stopped) { pollTimer = setT(pollLoop, POLL_MS); }
      };
      if (streamOpen()) { next(); return; }      // the stream is carrying the display
      checkStatus().then(next, next);
    }

    function scheduleReconnect() {
      if (stopped || reconnectTimer) { return; }
      reconnects += 1;
      var delay = Math.min(1000 * reconnects, MAX_BACKOFF_MS);
      reconnectTimer = setT(function () { reconnectTimer = null; openStream(); }, delay);
    }

    function openStream() {
      if (stopped) { return; }
      if (es) { es.close(); }
      es = new EventSourceCtor(base + '/progress/' + jobId);
      es.onmessage = function (event) {
        reconnects = 0;
        sawMessage = true;
        var view;
        try { view = JSON.parse(event.data); } catch (e) { return; }
        handle(view);
      };
      es.onerror = function () {
        if (stopped) { return; }
        if (es) { es.close(); es = null; }
        checkStatus();                           // learn why: signed out, gone, or just a dropped stream
        scheduleReconnect();
      };
    }

    function start() {
      openStream();
      pollTimer = setT(pollLoop, POLL_MS);
    }

    return {
      start: start, stop: stop,
      state: function () { return { stopped: stopped, failures: failures, reconnects: reconnects, streaming: streamOpen() }; },
      _checkStatus: checkStatus
    };
  }

  var api = { create: create };
  if (typeof module !== 'undefined' && module.exports) { module.exports = api; }
  root.DeJobProgress = api;
})(typeof window !== 'undefined' ? window : this);
