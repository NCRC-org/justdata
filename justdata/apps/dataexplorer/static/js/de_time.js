/**
 * DataExplorer export times in Eastern time, NCRC style (decision of 2026-11-17; the Python twin is
 * justdata/shared/utils/report_time.py): "Nov. 20, 2026, 2:15 pm ET", "9 am ET", "noon ET".
 * etStamp(value) takes the analysis time stored with the report (metadata.generated_at). A value with
 * no time zone is UTC, as the server writes it. With no usable value it uses the current time.
 */
(function (root) {
  'use strict';

  var AP_MONTHS = ['Jan.', 'Feb.', 'March', 'April', 'May', 'June', 'July', 'Aug.', 'Sept.', 'Oct.', 'Nov.', 'Dec.'];

  function parse(value) {
    if (value instanceof Date) return isNaN(value.getTime()) ? null : value;
    if (!value) return null;
    var s = String(value).trim();
    if (!/(Z|[+-]\d\d:?\d\d)$/.test(s)) s += 'Z';
    var d = new Date(s);
    return isNaN(d.getTime()) ? null : d;
  }

  function parts(d) {
    var f = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', hourCycle: 'h23' });
    var o = {};
    f.formatToParts(d).forEach(function (p) { o[p.type] = p.value; });
    return { year: +o.year, month: +o.month, day: +o.day, hour: +o.hour % 24, minute: +o.minute };
  }

  function etDate(value) {
    var p = parts(parse(value) || new Date());
    return AP_MONTHS[p.month - 1] + ' ' + p.day + ', ' + p.year;
  }

  function etTime(value) {
    var p = parts(parse(value) || new Date());
    if (p.hour === 12 && p.minute === 0) return 'noon ET';
    if (p.hour === 0 && p.minute === 0) return 'midnight ET';
    return (p.hour % 12 || 12) + (p.minute ? ':' + (p.minute < 10 ? '0' : '') + p.minute : '') + ' ' + (p.hour < 12 ? 'am' : 'pm') + ' ET';
  }

  function etStamp(value) {
    var d = parse(value) || new Date();
    return etDate(d) + ', ' + etTime(d);
  }

  var api = { etDate: etDate, etTime: etTime, etStamp: etStamp };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.DETime = api;
})(typeof window !== 'undefined' ? window : this);
