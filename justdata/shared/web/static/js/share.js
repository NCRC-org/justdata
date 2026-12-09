/**
 * Share links (shared/sharing). Loaded by base_app.html for admins (share_admin) and on
 * public share pages (public_share).
 *
 * Admin Share menu (partials/share_menu.html): opening the menu makes the share, or reuses
 * this admin's live one, through POST /api/share/create, then fills each channel's link.
 * Copy link uses the clipboard and says "Link copied" in the menu. Each channel click is
 * logged (POST /api/share/event). "Stop sharing" turns off every link to the report
 * (POST /api/share/revoke); the next link made for it has a new address. The server checks
 * the admin role on every call; hiding the menu is not the protection.
 *
 * Public share page: draws the Lucide icons (the shell scripts that do it on other pages
 * are not loaded there).
 */
(function (root) {
  'use strict';

  var doc = root.document;
  var FAILED = 'The link could not be made. Please try again.';

  function each(list, fn) { Array.prototype.forEach.call(list, fn); }

  function post(url, body) {
    return root.fetch(url, {
      method: 'POST', credentials: 'same-origin', keepalive: true,
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (b) { return { status: r.status, body: b }; });
    });
  }

  /** The stored job: from the menu (DataExplorer), or ?job_id= (the Sight pages set it after a run). */
  function jobIdFor(menu) {
    if (menu.dataset.shareJob) return menu.dataset.shareJob;
    try { return new URLSearchParams(root.location.search).get('job_id') || ''; } catch (e) { return ''; }
  }

  function setup(menu) {
    var toggle = menu.querySelector('[data-share-toggle]');
    var panel = menu.querySelector('.share-menu-panel');
    var status = menu.querySelector('.share-menu-status');
    var channels = menu.querySelectorAll('[data-share-channel]');
    var stop = menu.querySelector('[data-share-revoke]');
    var state = { job: null, token: null, links: null, stopped: false };

    function say(text, kind) {
      status.textContent = text || '';
      status.classList.toggle('is-ok', kind === 'ok');
      status.classList.toggle('is-error', kind === 'error');
    }

    function enable(on) {
      each(channels, function (el) {
        if (el.tagName === 'A') {
          if (on) {
            el.href = state.links[el.dataset.shareChannel];
            el.removeAttribute('aria-disabled');
          } else {
            el.removeAttribute('href');
            el.setAttribute('aria-disabled', 'true');
          }
        } else {
          el.disabled = !on;
        }
      });
      stop.textContent = state.stopped ? 'Make a new link' : 'Stop sharing';
    }

    function reset(job) {
      state.job = job;
      state.token = null;
      state.links = null;
      enable(false);
    }

    function load() {
      var job = jobIdFor(menu);
      if (job !== state.job) state.stopped = false;     // a different report on this page
      if (state.token && state.job === job) return;
      reset(job);
      if (state.stopped) return;
      if (!job) { say('Run the report first, then share it.', 'error'); return; }
      say('Preparing the link...');
      post('/api/share/create', { app: menu.dataset.shareApp, job_id: job }).then(function (res) {
        if (state.job !== job) return;
        if (res.status === 200 && res.body.success && res.body.links) {
          state.token = res.body.token;
          state.links = res.body.links;
          enable(true);
          say('');
        } else {
          say(res.body.error || FAILED, 'error');
        }
      }).catch(function () { say(FAILED, 'error'); });
    }

    function open(on) {
      panel.hidden = !on;
      toggle.setAttribute('aria-expanded', on ? 'true' : 'false');
      if (on) load();
    }

    function copy(text) {
      var clip = root.navigator && root.navigator.clipboard;
      if (clip && clip.writeText) {
        clip.writeText(text).then(function () { say('Link copied', 'ok'); },
          function () { say('Copy this link: ' + text); });
      } else {
        say('Copy this link: ' + text);
      }
    }

    toggle.addEventListener('click', function () { open(panel.hidden); });
    doc.addEventListener('click', function (e) {
      if (!panel.hidden && !menu.contains(e.target)) open(false);
    });
    menu.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && !panel.hidden) { open(false); toggle.focus(); }
    });

    each(channels, function (el) {
      el.addEventListener('click', function (e) {
        var channel = el.dataset.shareChannel;
        if (!state.links) { e.preventDefault(); return; }
        post('/api/share/event', { token: state.token, channel: channel }).catch(function () {});
        if (channel === 'copy') copy(state.links.copy);
      });
    });

    stop.addEventListener('click', function () {
      if (state.stopped) {            // "Make a new link"
        state.stopped = false;
        state.job = null;
        load();
        return;
      }
      var job = jobIdFor(menu);
      if (!job) return;
      say('Stopping...');
      post('/api/share/revoke', { app: menu.dataset.shareApp, job_id: job }).then(function (res) {
        if (res.status === 200 && res.body.success) {
          state.stopped = true;
          reset(job);
          say('Sharing stopped. Links sent earlier no longer open this report.', 'ok');
        } else {
          say(res.body.error || 'Sharing could not be stopped. Please try again.', 'error');
        }
      }).catch(function () { say('Sharing could not be stopped. Please try again.', 'error'); });
    });
  }

  each(doc.querySelectorAll('.share-menu'), setup);

  if (doc.body && doc.body.classList.contains('is-public-share') && root.lucide) {
    root.lucide.createIcons();
  }
})(window);
