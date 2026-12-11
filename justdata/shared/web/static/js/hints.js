/* Question-mark hints beside things in a report (partials/app_hint.html). Testing deploy only.
 *
 * One click handler for the whole page, so hints inside a report that is drawn later (the report
 * skeleton is a <template>) work without any setup. A hint opens a small card next to its button;
 * a click elsewhere, Esc, scrolling or resizing closes it. "Read more" opens the early access questions
 * and answers (#eaFaq), whose AI section comes first. The card is positioned in the viewport so it never
 * runs off a narrow screen.
 */
(function () {
  'use strict';

  var open = null;   // {btn, pop} for the hint that is showing

  function close() {
    if (!open) return;
    open.pop.hidden = true;
    open.btn.setAttribute('aria-expanded', 'false');
    open = null;
  }

  function place(btn, pop) {
    var gap = 8;
    var r = btn.getBoundingClientRect();
    pop.style.left = '0px';
    pop.style.top = '0px';
    var w = pop.offsetWidth, h = pop.offsetHeight;
    var left = Math.max(gap, Math.min(r.left, window.innerWidth - w - gap));
    var top = r.bottom + 6;
    if (top + h > window.innerHeight - gap && r.top - h - 6 > gap) top = r.top - h - 6;
    pop.style.left = left + 'px';
    pop.style.top = top + 'px';
  }

  document.addEventListener('click', function (e) {
    var more = e.target.closest('.jd-hint-more');
    if (more) {
      var faq = document.getElementById('eaFaq');
      close();
      if (faq && typeof faq.showModal === 'function' && !faq.open) faq.showModal();
      return;
    }
    var btn = e.target.closest('.jd-hint');
    if (btn) {
      var pop = btn.parentNode.querySelector('.jd-hint-pop');
      var wasOpen = open && open.btn === btn;
      close();
      if (wasOpen || !pop) return;
      var moreBtn = pop.querySelector('.jd-hint-more');
      if (moreBtn) moreBtn.hidden = !document.getElementById('eaFaq');
      pop.hidden = false;
      btn.setAttribute('aria-expanded', 'true');
      open = { btn: btn, pop: pop };
      place(btn, pop);
      return;
    }
    if (open && !e.target.closest('.jd-hint-pop')) close();
  });

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && open) {
      var btn = open.btn;
      close();
      btn.focus();
    }
  });
  window.addEventListener('resize', close);
  window.addEventListener('scroll', close, true);
})();
