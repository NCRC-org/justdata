/**
 * "Forgot password?" in the sign-in modal (partials/_auth_modal.html).
 *
 * Sends the same Firebase reset email as the account page (account.js). The
 * reply is one neutral sentence whether or not an account exists for the
 * address, so the form never confirms who has an account. Only two other
 * replies exist, and neither depends on the address having an account: a
 * malformed address, and a failure to reach Firebase at all.
 *
 * Kept out of auth.js and shell-auth.js on purpose: it only reads the
 * modal's ids and watches the modal's display to reset itself.
 */
(function () {
  'use strict';

  var NEUTRAL = 'If an account exists for that address, we sent a reset link.';
  var BAD_ADDRESS = 'Enter a full email address, like name@example.org.';
  var NOT_SENT = "We couldn't send the email right now. Try again in a few minutes.";
  // Errors about the request itself, not about whether the account exists.
  var FORMAT_ERRORS = ['auth/invalid-email', 'auth/missing-email'];
  var DELIVERY_ERRORS = ['auth/network-request-failed', 'auth/too-many-requests', 'auth/internal-error'];

  function el(id) { return document.getElementById(id); }

  // The reply for a Firebase error code. Anything not listed (account not
  // found, account disabled, ...) gets the neutral sentence, like success.
  function replyFor(code) {
    if (FORMAT_ERRORS.indexOf(code) !== -1) return { text: BAD_ADDRESS, ok: false };
    if (DELIVERY_ERRORS.indexOf(code) !== -1) return { text: NOT_SENT, ok: false };
    return { text: NEUTRAL, ok: true };
  }

  function say(text, ok) {
    var box = el('forgotPasswordStatus');
    if (!box) return;
    box.textContent = text;
    box.className = 'alert ' + (ok ? 'alert-success' : 'alert-danger');
    box.hidden = false;
  }

  function showReset(on) {
    var login = el('emailLoginForm');
    var reset = el('forgotPasswordForm');
    if (!login || !reset) return;
    login.style.display = on ? 'none' : '';
    reset.hidden = !on;
    var status = el('forgotPasswordStatus');
    if (status) status.hidden = true;
    var submit = el('forgotPasswordSubmit');
    if (submit) submit.disabled = false;
    if (on) {
      var email = el('forgotPasswordEmail');
      var typed = el('loginEmail');
      // Start from what was typed on the sign-in form, never a stale address.
      if (email) email.value = typed ? typed.value.trim() : '';
      if (email) email.focus();
    }
  }

  function send(event) {
    event.preventDefault();
    var email = (el('forgotPasswordEmail').value || '').trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { say(BAD_ADDRESS, false); return; }
    var submit = el('forgotPasswordSubmit');
    submit.disabled = true;
    var done = function (reply) { submit.disabled = false; say(reply.text, reply.ok); };
    try {
      firebase.auth().sendPasswordResetEmail(email)
        .then(function () { done(replyFor(null)); })
        .catch(function (err) { done(replyFor(err && err.code)); });
    } catch (err) {
      done({ text: NOT_SENT, ok: false });
    }
  }

  function init() {
    var link = el('forgotPasswordLink');
    var form = el('forgotPasswordForm');
    if (!link || !form) return;
    link.addEventListener('click', function () { showReset(true); });
    el('forgotPasswordBack').addEventListener('click', function () { showReset(false); });
    form.addEventListener('submit', send);
    // Opening, closing or switching tabs always starts from the sign-in form.
    var modal = el('loginModal');
    if (modal && window.MutationObserver) {
      new MutationObserver(function () { showReset(false); })
        .observe(modal, { attributes: true, attributeFilter: ['style'] });
    }
    ['signInTab', 'registerTab'].forEach(function (id) {
      var tab = el(id);
      if (tab) tab.addEventListener('click', function () { showReset(false); });
    });
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { replyFor: replyFor, NEUTRAL: NEUTRAL };
  }
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
  }
})();
