/* JustData tours (testing deploy, signed-in users). One or more tours per page: files in js/tours/
 * register them with JustDataTour.register(). Built on driver.js (MIT, static/vendor/driver).
 *
 * The rules (Jay, 2026-12-11; scripts in the "JustData tour scripts" review page):
 *   - The first time someone opens a page, a small card in the corner offers the tour:
 *     Start the tour, Not now, and a Don't show this again box. It never dims or blocks the page.
 *   - Starting, Not now and closing all count as seen, so the offer is not repeated. When a tour's
 *     version changes the offer returns once, unless the person ticked Don't show this again.
 *   - The Tour link in the header replays a tour at any time and never changes the saved choice.
 *   - A tour waits if a sign-in window is open. On a first visit it goes before the early access note
 *     (early-access.js waits for the justdata:tour-done event).
 *   - Steps whose target is not on the page are skipped.
 *
 * A tour is {id, version, offerTitle, offerText, steps: [{target, title, text, side, align}]}.
 * With waitFor (a selector) the tour is offered when that element appears, for tours about something
 * that shows up later, such as a finished report. Without it the offer comes when the page loads.
 * Saved choices live in this browser's localStorage, one key per tour (justdata.tour.<id>).
 */
(function (root) {
  'use strict';

  var PREFIX = 'justdata.tour.';
  var OFFER_DELAY_MS = 900;
  var WAIT_POLL_MS = 500;
  var WAIT_MAX_MS = 10 * 60 * 1000;

  var tours = [];            // every tour registered on this page, in order
  var loadOffers = 0;        // load-time offers not yet answered (early-access.js waits for these)
  var offering = false;      // an offer card is on screen
  var running = null;        // the driver instance while a tour runs

  // ---- saved choices (storage can be missing, so none of this throws)
  function read(id) {
    try { return JSON.parse(root.localStorage.getItem(PREFIX + id)) || {}; } catch (e) { return {}; }
  }
  function write(id, patch) {
    try {
      var saved = read(id);
      Object.keys(patch).forEach(function (k) { saved[k] = patch[k]; });
      root.localStorage.setItem(PREFIX + id, JSON.stringify(saved));
    } catch (e) { /* ignore */ }
  }
  function shouldOffer(tour) {
    var saved = read(tour.id);
    return !saved.optOut && saved.seen !== tour.version;
  }

  function driverFactory() {
    return root.driver && root.driver.js && root.driver.js.driver;
  }
  function isVisible(el) {
    return !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  }
  // The first element matching the selector that is actually showing (the first match can sit in a hidden section).
  function pick(selector) {
    var all = document.querySelectorAll(selector);
    for (var i = 0; i < all.length; i++) { if (isVisible(all[i])) return all[i]; }
    return null;
  }
  function liveSteps(tour) {
    return tour.steps.map(function (s) {
      var el = pick(s.target);
      return el ? { el: el, title: s.title, text: s.text, side: s.side, align: s.align } : null;
    }).filter(Boolean);
  }
  function signInOpen() {
    var modal = document.getElementById('loginModal');
    return !!(modal && modal.style.display && modal.style.display !== 'none');
  }
  function busy() {
    return offering || running || document.querySelector('dialog[open]') || signInOpen();
  }

  function done(wasLoadOffer) {
    if (wasLoadOffer && loadOffers > 0) loadOffers -= 1;
    document.dispatchEvent(new CustomEvent('justdata:tour-done'));
  }

  // ---- the tour itself
  function addOptOut(popover, checked, getBox) {
    var label = document.createElement('label');
    label.className = 'jd-tour-opt';
    var box = document.createElement('input');
    box.type = 'checkbox';
    box.checked = !!checked;
    label.appendChild(box);
    label.appendChild(document.createTextNode(" Don't show this again"));
    popover.wrapper.insertBefore(label, popover.footer);
    getBox(box);
  }

  // withOptOut: a tour started from the offer card carries its own Don't show this again box.
  // A replay from the Tour link has none and never changes the saved choice.
  function run(tour, withOptOut, optOutChecked, wasLoadOffer) {
    var create = driverFactory();
    var steps = liveSteps(tour);
    if (!create || !steps.length || running) return false;
    var optOutBox = null;
    var finished = false;
    var d = create({
      steps: steps.map(function (s) {
        return { element: s.el, popover: { title: s.title, description: s.text, side: s.side || 'bottom', align: s.align || 'start' } };
      }),
      showProgress: true,
      progressText: '{{current}} of {{total}}',
      nextBtnText: 'Next',
      prevBtnText: 'Back',
      doneBtnText: 'Done',
      allowClose: true,
      overlayOpacity: 0.3,
      stagePadding: 6,
      stageRadius: 4,
      smoothScroll: true,
      popoverClass: 'jd-tour',
      onPopoverRender: function (popover) {
        if (withOptOut) addOptOut(popover, optOutChecked, function (box) { optOutBox = box; });
      },
      onNextClick: function () {
        if (d.isLastStep()) d.destroy(); else d.moveNext();
      },
      onDestroyed: function () {
        if (finished) return;
        finished = true;
        running = null;
        if (withOptOut) write(tour.id, { seen: tour.version, optOut: !!(optOutBox && optOutBox.checked) || !!read(tour.id).optOut });
        done(wasLoadOffer);
      }
    });
    running = d;
    d.drive();
    return true;
  }

  // ---- the offer card
  function showOffer(tour, wasLoadOffer) {
    offering = true;
    var card = document.createElement('section');
    card.className = 'jd-tour-offer';
    card.setAttribute('role', 'region');
    card.setAttribute('aria-labelledby', 'jdTourOfferH');
    card.innerHTML =
      '<h2 id="jdTourOfferH">' + tour.offerTitle + '</h2>' +
      '<p>' + tour.offerText + '</p>' +
      '<div class="jd-tour-offer-row">' +
      '<button type="button" class="jd-tour-btn jd-tour-btn--primary" data-jd-start>Start the tour</button>' +
      '<button type="button" class="jd-tour-btn" data-jd-later>Not now</button>' +
      '</div>' +
      '<label class="jd-tour-opt"><input type="checkbox" data-jd-optout> Don\'t show this again</label>';
    document.body.appendChild(card);

    var box = card.querySelector('[data-jd-optout]');
    function close(startTour) {
      write(tour.id, { seen: tour.version, optOut: box.checked || !!read(tour.id).optOut });
      card.remove();
      offering = false;
      if (startTour && run(tour, true, box.checked, wasLoadOffer)) return;
      done(wasLoadOffer);
    }
    card.querySelector('[data-jd-start]').addEventListener('click', function () { close(true); });
    card.querySelector('[data-jd-later]').addEventListener('click', function () { close(false); });
    card.addEventListener('keydown', function (e) { if (e.key === 'Escape') close(false); });
  }

  // ---- when to offer
  function scheduleOffer(tour, wasLoadOffer) {
    setTimeout(function () {
      if (busy()) { done(wasLoadOffer); return; }
      showOffer(tour, wasLoadOffer);
    }, OFFER_DELAY_MS);
  }

  function waitForElement(tour) {
    var waited = 0;
    var timer = setInterval(function () {
      waited += WAIT_POLL_MS;
      if (pick(tour.waitFor)) {
        clearInterval(timer);
        scheduleOffer(tour, false);
      } else if (waited >= WAIT_MAX_MS) {
        clearInterval(timer);
      }
    }, WAIT_POLL_MS);
  }

  // The tour a replay starts: the one about a finished report when one is on screen, else the first.
  function replayTour() {
    var later = tours.filter(function (t) { return t.waitFor && liveSteps(t).length; })[0];
    return later || tours.filter(function (t) { return !t.waitFor; })[0] || tours[0];
  }

  // Every Tour control (the header button and the account menu item) replays the page's tour.
  function revealLink() {
    Array.prototype.forEach.call(document.querySelectorAll('[data-tour-start]'), function (link) {
      if (link.dataset.tourBound) return;
      link.dataset.tourBound = '1';
      link.hidden = false;
      link.addEventListener('click', function () {
        var t = replayTour();
        if (t) run(t, false, false, false);
      });
    });
  }

  // ---- public
  function register(tour) {
    tours.push(tour);
    revealLink();
    if (!driverFactory() || !shouldOffer(tour)) {
      if (!tour.waitFor) document.dispatchEvent(new CustomEvent('justdata:tour-done'));
      return;
    }
    if (tour.waitFor) { waitForElement(tour); return; }
    loadOffers += 1;
    var begin = function () { scheduleOffer(tour, true); };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', begin); else begin();
  }

  root.JustDataTour = {
    register: register,
    pending: function () { return loadOffers > 0; },
    start: function () { var t = replayTour(); return t ? run(t, false, false, false) : false; }
  };
})(window);
