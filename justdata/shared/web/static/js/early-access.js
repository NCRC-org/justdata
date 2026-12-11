/* Early access note (partials/_early_access.html). Testing deploy only.
 *
 * The gold badge in the header opens and closes the note. The note opens by itself on a
 * user's first visit, and again when VERSION changes (change it when the wording changes),
 * then collapses on its own after AUTO_CLOSE_MS. The timer pauses while the pointer or
 * keyboard focus is in the note, never takes focus, and applies only to the automatic
 * opening: a note the user opens stays open until they close it. On the home page the note
 * moves into the empty hero space (#eaHeroSlot). The FAQ and feedback open as dialogs.
 */
(function () {
  'use strict';

  var VERSION = '2026-12-11';
  var STORE_KEY = 'justdata.earlyAccessNote';
  var AUTO_CLOSE_MS = 20000;

  var note = document.getElementById('eaNote');
  var badge = document.getElementById('eaBadge');
  if (!note || !badge) return;

  // ---- remembered version (one browser; storage can be missing, so it never throws)
  function seenVersion() {
    try { return window.localStorage.getItem(STORE_KEY); } catch (e) { return null; }
  }
  function markSeen() {
    try { window.localStorage.setItem(STORE_KEY, VERSION); } catch (e) { /* ignore */ }
  }

  // ---- on the home page, the note lives in the hero's empty space
  var slot = document.getElementById('eaHeroSlot');
  if (slot) {
    slot.appendChild(note);
    note.classList.add('ea-note--hero');
  }

  // ---- open, close and the automatic collapse
  var autoOpened = false;
  var timer = null;
  var remaining = AUTO_CLOSE_MS;
  var startedAt = 0;

  function startTimer() {
    clearTimeout(timer);
    startedAt = Date.now();
    timer = setTimeout(function () { timer = null; closeNote(false); }, remaining);
  }
  function pauseTimer() {
    if (!timer) return;
    clearTimeout(timer);
    timer = null;
    remaining = Math.max(1500, remaining - (Date.now() - startedAt));
  }
  function resumeTimer() {
    if (autoOpened && !note.hidden && !timer) startTimer();
  }

  function openNote(auto) {
    note.hidden = false;
    badge.setAttribute('aria-expanded', 'true');
    autoOpened = !!auto;
    clearTimeout(timer);
    timer = null;
    remaining = AUTO_CLOSE_MS;
    if (auto) startTimer();
    markSeen();
  }
  function closeNote(returnFocus) {
    clearTimeout(timer);
    timer = null;
    autoOpened = false;
    note.hidden = true;
    badge.setAttribute('aria-expanded', 'false');
    if (returnFocus) badge.focus();
  }

  badge.addEventListener('click', function () {
    if (note.hidden) openNote(false); else closeNote(false);
  });
  document.getElementById('eaNoteClose').addEventListener('click', function () { closeNote(true); });
  note.addEventListener('mouseenter', pauseTimer);
  note.addEventListener('mouseleave', resumeTimer);
  note.addEventListener('focusin', pauseTimer);
  note.addEventListener('focusout', function (e) {
    if (!note.contains(e.relatedTarget)) resumeTimer();
  });
  note.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') closeNote(true);
  });

  if (seenVersion() !== VERSION) openNote(true);

  // ---- dialogs
  var faq = document.getElementById('eaFaq');
  var feedback = document.getElementById('eaFeedback');

  function openDialog(dialog) {
    if (!dialog || typeof dialog.showModal !== 'function') return false;
    if (!dialog.open) dialog.showModal();
    return true;
  }
  function closeDialog(dialog) {
    if (dialog && dialog.open) dialog.close();
  }

  Array.prototype.forEach.call(document.querySelectorAll('[data-ea-faq]'), function (el) {
    el.addEventListener('click', function () {
      if (!openDialog(faq)) window.location.href = '/contact';
    });
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-ea-feedback]'), function (el) {
    el.addEventListener('click', function () {
      closeDialog(faq);
      resetFeedback();
      openDialog(feedback);
    });
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-ea-close-dialog]'), function (el) {
    el.addEventListener('click', function () { closeDialog(el.closest('dialog')); });
  });

  // ---- feedback form: posts to /support/feedback (main/support/contact.py)
  var form = document.getElementById('eaFeedbackForm');
  var status = document.getElementById('eaFeedbackStatus');
  var sendButton = document.getElementById('eaFeedbackSend');

  function say(text) {
    status.textContent = text;
    status.hidden = !text;
  }
  function resetFeedback() {
    if (!form) return;
    say('');
    sendButton.disabled = false;
  }

  if (form) {
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var text = form.elements.message.value.trim();
      if (!text) { say('Type a message first.'); return; }
      sendButton.disabled = true;
      say('Sending…');
      fetch('/support/feedback', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message: text,
          page_url: window.location.href,
          website: form.elements.website.value
        })
      }).then(function (resp) {
        return resp.json().catch(function () { return {}; }).then(function (data) {
          return { ok: resp.ok, status: resp.status, data: data };
        });
      }).then(function (result) {
        if (result.ok) {
          form.reset();
          say('Thanks. Your feedback reached the JustData team.');
        } else if (result.status === 401) {
          say('Your session ended. Sign in again, then send your feedback.');
          sendButton.disabled = false;
        } else {
          say((result.data && result.data.error) || "Your feedback didn't go through. Please try again in a minute.");
          sendButton.disabled = false;
        }
      }).catch(function () {
        say("Your feedback didn't go through. Check your connection and try again.");
        sendButton.disabled = false;
      });
    });
  }
})();
