/**
 * BizSight dollar amounts (T6, 2026-12-01). Stored amounts are whole
 * dollars; every amount on the page goes through BizSightMoney.format, the
 * twin of justdata/apps/bizsight/money.py format_money:
 *   true zero $0; no data the em dash; under $1,000 the exact amount ($400);
 *   under $1M the nearest thousand ($25K, never $0K); under $1B one decimal
 *   ($361.2M); $1B and up one decimal ($26.3B). Halves round up, and a value
 *   that rounds up to the next scale is shown at that scale ($999.5K is $1.0M).
 */
(function (root) {
  'use strict';

  var NO_DATA = '—';

  function number(v) {
    if (v === null || v === undefined || v === '' || typeof v === 'boolean') return null;
    var n = typeof v === 'number' ? v : parseFloat(v);
    return isFinite(n) ? n : null;
  }

  // Half-up rounding to `places` decimals on the decimal digits, so 26.25
  // gives 26.3 regardless of binary representation.
  function halfUp(x, places) {
    var s = Math.pow(10, places);
    return Math.round(Number((x * s).toPrecision(15))) / s;
  }

  function format(v) {
    var n = number(v);
    if (n === null) return NO_DATA;
    var sign = n < 0 ? '-' : '';
    var a = Math.abs(n);
    if (a === 0) return '$0';
    if (a < 1000) return sign + '$' + Math.max(halfUp(a, 0), 1).toLocaleString('en-US');
    if (a < 1e6) {
      var k = halfUp(a / 1000, 0);
      if (k < 1000) return sign + '$' + Math.max(k, 1).toLocaleString('en-US') + 'K';
      a = 1e6;
    }
    if (a < 1e9) {
      var m = halfUp(a / 1e6, 1);
      if (m < 1000) return sign + '$' + m.toFixed(1) + 'M';
      a = 1e9;
    }
    var b = halfUp(a / 1e9, 1);
    return sign + '$' + b.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + 'B';
  }

  root.BizSightMoney = { format: format, NO_DATA: NO_DATA };
})(typeof window !== 'undefined' ? window : globalThis);
