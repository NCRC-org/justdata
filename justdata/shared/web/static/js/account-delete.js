/* Delete account on /account (Jay, 2026-12-04).
   Two steps on top of the button: sign in again (Firebase requires a recent
   sign-in to delete an account; the server checks the fresh token too) and type
   the confirm word. The server deletes the account and every record of it.
   Text is set with textContent only. */
(function () {
  var panel = document.getElementById('accountDeletePanel');
  var start = document.getElementById('accountDeleteStart');
  if (!panel || !start) return;

  var word = panel.getAttribute('data-confirm-word') || 'DELETE';
  var confirmInput = document.getElementById('accountDeleteConfirm');
  var go = document.getElementById('accountDeleteConfirmBtn');
  var cancel = document.getElementById('accountDeleteCancel');
  var status = document.getElementById('accountDeleteStatus');
  var passwordInput = document.getElementById('accountDeletePassword');

  function say(text) { status.textContent = text; }

  function open(show) {
    panel.hidden = !show;
    start.setAttribute('aria-expanded', show ? 'true' : 'false');
    start.hidden = show;
    if (show) { confirmInput.focus(); } else { confirmInput.value = ''; go.disabled = true; say(''); start.focus(); }
  }

  start.addEventListener('click', function () { open(true); });
  cancel.addEventListener('click', function () { open(false); });
  confirmInput.addEventListener('input', function () {
    go.disabled = confirmInput.value.trim().toUpperCase() !== word;
  });

  // Sign in again with the account's own method; resolves with a fresh ID token.
  function reauthenticate() {
    var user = window.firebase && firebase.auth().currentUser;
    if (!user) return Promise.reject({ code: 'no-user' });
    var how = panel.getAttribute('data-reauth');
    var step;
    if (how === 'password') {
      var cred = firebase.auth.EmailAuthProvider.credential(panel.getAttribute('data-email'), passwordInput.value);
      step = user.reauthenticateWithCredential(cred);
    } else {
      step = user.reauthenticateWithPopup(new firebase.auth.GoogleAuthProvider());
    }
    return step.then(function () { return user.getIdToken(true); });
  }

  function reauthMessage(err) {
    var code = (err && err.code) || '';
    if (code === 'no-user') return 'Sign out, sign in again, then come back to delete your account.';
    if (code === 'auth/popup-closed-by-user' || code === 'auth/cancelled-popup-request') return 'The sign-in window was closed. Nothing was deleted.';
    if (code === 'auth/popup-blocked') return 'Your browser blocked the sign-in window. Allow pop-ups for this site and try again.';
    if (code === 'auth/wrong-password' || code === 'auth/invalid-credential' || code === 'auth/invalid-login-credentials') return 'That password is not right. Nothing was deleted.';
    if (code === 'auth/user-mismatch') return 'Sign in with the same account you want to delete.';
    return "We couldn't confirm it's you. Nothing was deleted.";
  }

  go.addEventListener('click', function () {
    if (confirmInput.value.trim().toUpperCase() !== word) return;
    go.disabled = true;
    say('Confirming it’s you...');
    reauthenticate().then(function (token) {
      say('Deleting your account...');
      return fetch('/api/account/delete', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id_token: token, confirm: confirmInput.value.trim() })
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok || !d.success) { say(d.error || "We couldn't delete your account. Try again."); go.disabled = false; return; }
          var done = function () { window.location.href = d.redirect || '/account-deleted'; };
          try { firebase.auth().signOut().then(done, done); } catch (e) { done(); }
        });
      });
    }, function (err) {
      say(reauthMessage(err));
      go.disabled = false;
    }).catch(function () {
      say("We couldn't delete your account. Try again.");
      go.disabled = false;
    });
  });
})();
