/**
 * Staff access request review (/admin/access-requests). Admin only.
 * Each button asks for confirmation inside the page (no browser dialogs), then POSTs JSON to
 * /admin/access-requests/<id>/<action>. Text from the server is only ever put in the page with textContent.
 * Nothing here is sent anywhere else, and nothing is logged.
 */
(function () {
  'use strict';

  var root = document.getElementById('accessReview');
  if (!root) return;
  var base = root.getAttribute('data-base');
  var live = document.getElementById('arStatus');

  var ASK = {
    approve: 'Approve this request? Choose the level, how long access lasts and why. Access starts right away, tied to the exact email address. Then you send the reply.',
    membership: 'Send to membership? Use this when the organization is a member. Its staff get access through the list the organization sends to NCRC, so this grants nothing.',
    decline: 'Decline this request? No access is granted. The person is not told automatically.',
    spam: 'Mark as spam? This deletes the name, email and everything the person typed right now. It cannot be undone.'
  };
  var DONE = {
    approved: 'Approved.',
    membership: 'Sent to membership.',
    declined: 'Declined.',
    spam: 'Marked as spam. The details were deleted.'
  };

  function q(card, sel) { return card.querySelector(sel); }

  function announce(text) { if (live) live.textContent = text; }

  function post(card, action, body) {
    return fetch(base + '/' + card.getAttribute('data-id') + '/' + action, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify(body || {})
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) { return { status: r.status, data: data }; });
    });
  }

  function openConfirm(card, action, button) {
    var panel = q(card, '[data-confirm]');
    panel.setAttribute('data-action', action);
    panel.hidden = false;
    q(panel, '[data-confirm-text]').textContent = ASK[action];
    q(panel, '[data-note]').value = '';
    // Spam keeps nothing, not even a note.
    var noteBox = q(panel, '[data-note]'), noteLabel = q(panel, '[data-note-label]');
    noteBox.hidden = noteLabel.hidden = (action === 'spam');
    q(panel, '[data-error]').hidden = true;
    var fields = q(panel, '[data-grant-fields]');
    if (fields) {
      fields.hidden = (action !== 'approve');
      showLevelText(fields);
    }
    panel._opener = button;
    q(panel, '[data-confirm-text]').focus();
  }

  function showLevelText(scope) {
    var select = q(scope, '[data-level]');
    var out = q(scope, '[data-level-description]');
    if (!select || !out) return;
    var option = select.options[select.selectedIndex];
    out.textContent = option ? option.getAttribute('data-description') : '';
  }

  function closeConfirm(card) {
    var panel = q(card, '[data-confirm]');
    panel.hidden = true;
    if (panel._opener) panel._opener.focus();
  }

  function showResult(card, text, bad) {
    var out = q(card, '[data-result]');
    out.textContent = text;
    out.hidden = false;
    out.classList.toggle('ar-result-bad', !!bad);
  }

  function nextSteps(card, reply, hubText, grant) {
    var ref = card.id.replace(/^r-/, '');
    var box = document.createElement('div');
    box.className = 'ar-next';
    var h = document.createElement('h3'); h.textContent = 'Next step'; box.appendChild(h);
    var p = document.createElement('p');
    p.textContent = 'Access is already on: ' + (grant.level || '') + ', until ' + (grant.ends || '') +
      '. Send this reply from your own email. Nothing is sent automatically.';
    box.appendChild(p);
    var label = document.createElement('label'); label.setAttribute('for', 'reply-' + ref); label.textContent = 'Reply to copy'; box.appendChild(label);
    var ta = document.createElement('textarea');
    ta.id = 'reply-' + ref; ta.className = 'ar-reply'; ta.rows = 8; ta.readOnly = true; ta.value = reply;
    box.appendChild(ta);
    var btn = document.createElement('button');
    btn.type = 'button'; btn.className = 'btn btn-secondary'; btn.setAttribute('data-copy', ta.id); btn.textContent = 'Copy reply';
    box.appendChild(btn);
    if (hubText) {
      var hub = document.createElement('div'); hub.className = 'ar-hubspot';
      var hp = document.createElement('p'); hp.className = 'ar-hubstate'; var s = document.createElement('strong'); s.textContent = hubText; hp.appendChild(s);
      hub.appendChild(hp);
      card.insertBefore(hub, q(card, '[data-result]'));
    }
    card.insertBefore(box, q(card, '[data-result]'));
  }

  function decide(card, action) {
    var panel = q(card, '[data-confirm]');
    var go = q(panel, '[data-do]');
    var err = q(panel, '[data-error]');
    var note = action === 'spam' ? '' : q(panel, '[data-note]').value;
    var body = { note: note };
    if (action === 'approve') {
      body.level = q(panel, '[data-level]').value;
      body.days = parseInt(q(panel, '[data-days]').value, 10);
      body.reason = q(panel, '[data-reason]').value.trim();
      if (!body.reason) {
        err.textContent = 'Say why this person is getting access.';
        err.hidden = false;
        q(panel, '[data-reason]').focus();
        return;
      }
    }
    go.disabled = true;
    err.hidden = true;
    post(card, action, body).then(function (res) {
      go.disabled = false;
      if (res.data && res.data.ok) {
        panel.hidden = true;
        q(card, '[data-actions]').hidden = true;
        var name = card.getAttribute('data-name') || 'This request';
        var text = DONE[res.data.status] || 'Done.';
        if (res.data.status === 'approved') {
          nextSteps(card, res.data.reply || '', res.data.hubspot || '', res.data.grant || {});
        }
        showResult(card, text, false);
        announce(name + ': ' + text + (res.data.hubspot ? ' ' + res.data.hubspot : ''));
        card.focus();
      } else {
        var msg = (res.data && res.data.error) || 'Something went wrong. Try again in a moment.';
        if (res.status === 409) {
          q(card, '[data-actions]').hidden = true;
          panel.hidden = true;
          showResult(card, msg, true);
          announce(msg);
        } else {
          err.textContent = msg;
          err.hidden = false;
        }
      }
    }).catch(function () {
      go.disabled = false;
      err.textContent = 'Something went wrong. Check your connection and try again.';
      err.hidden = false;
    });
  }

  function retry(card, button) {
    button.disabled = true;
    post(card, 'retry', {}).then(function (res) {
      button.disabled = false;
      var text = (res.data && (res.data.hubspot || res.data.error)) || 'Something went wrong. Try again in a moment.';
      var state = q(card, '.ar-hubstate strong');
      if (res.data && res.data.ok && state) {
        state.textContent = text;
        if (res.data.hubspot_state === 'written' || res.data.hubspot_state === 'would_send') button.hidden = true;
      } else {
        showResult(card, text, true);
      }
      announce(text);
    }).catch(function () {
      button.disabled = false;
      showResult(card, 'Something went wrong. Check your connection and try again.', true);
    });
  }

  function copy(id, button) {
    var ta = document.getElementById(id);
    if (!ta) return;
    function ok() { button.textContent = 'Copied'; announce('Reply copied.'); setTimeout(function () { button.textContent = 'Copy reply'; }, 2500); }
    function fallback() { ta.focus(); ta.select(); try { if (document.execCommand('copy')) ok(); } catch (e) { /* the text stays selected for a manual copy */ } }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(ta.value).then(ok, fallback);
    } else { fallback(); }
  }

  root.addEventListener('click', function (e) {
    var t = e.target;
    if (!(t instanceof Element)) return;
    var card = t.closest('.ar-card');
    if (!card) return;
    var ask = t.closest('[data-ask]');
    if (ask) { openConfirm(card, ask.getAttribute('data-ask'), ask); return; }
    if (t.closest('[data-cancel]')) { closeConfirm(card); return; }
    if (t.closest('[data-do]')) { decide(card, q(card, '[data-confirm]').getAttribute('data-action')); return; }
    var r = t.closest('[data-retry]');
    if (r) { retry(card, r); return; }
    var c = t.closest('[data-copy]');
    if (c) copy(c.getAttribute('data-copy'), c);
  });

  root.addEventListener('change', function (e) {
    var t = e.target;
    if (t instanceof Element && t.matches('[data-level]')) showLevelText(t.closest('[data-grant-fields]'));
  });

  root.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    var panel = e.target instanceof Element ? e.target.closest('[data-confirm]') : null;
    if (panel && !panel.hidden) closeConfirm(panel.closest('.ar-card'));
  });
})();
