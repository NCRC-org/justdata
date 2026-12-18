/**
 * DataExplorer Lender Report, Excel download. Carried over from the former
 * page's exportToExcel(). The server returns the cached run (by job id), so
 * the analysis is not run again. Adds the Lender Background tables as sheets.
 * Status goes to #deStatus instead of browser alert dialogs.
 */
(function (root) {
  'use strict';

  var U = root.DEUnits || (typeof require === 'function' ? require('./de_units.js') : null); var RD = root.DERaceDisclosure || (typeof require === 'function' ? require('./de_race_disclosure.js') : null); var PE = root.DELenderPeers || (typeof require === 'function' ? require('./de_lender_peers.js') : null);
  var APPS = false;   // set per workbook; every label goes through unitText
  function unitText(s) { return U.t(APPS, s); }
  // Spelled out as the page's HMDA filters line does (de_lender_report.js).
  var FILTER_NAMES = {
    action_taken: { 1: 'Originations', 2: 'Approved but not accepted', 3: 'Denied', 4: 'Withdrawn', 5: 'File closed', 6: 'Purchased' },
    occupancy_type: { 1: 'Owner-occupied', 2: 'Second home', 3: 'Investment' }, construction_method: { 1: 'Site-built', 2: 'Manufactured' },
    loan_type: { 1: 'Conventional', 2: 'FHA', 3: 'VA', 4: 'USDA' }, loan_purpose: { purchase: 'Home purchase', refinance: 'Refinance', equity: 'Home equity' }
  };
  function status(text, isError) {
    var el = document.getElementById('deStatus'); if (!el) return;
    el.hidden = !text; el.textContent = text || ''; el.classList.toggle('is-error', !!isError);
  }
  var DASH = '\u2014';
  // Columns that hold identifiers (LEI, RSSD, codes): always written as text, never as numbers.
  var TEXT_HEADER = /(^|[\s_-])(lei|rssd|cert|geoid|fips|code|charter|id)($|[\s_-])/i;
  // A whole string that is a plain number ("1,234", "12.5" or "12.5%") becomes a number; anything else stays text.
  function toNumber(value) {
    if (typeof value !== 'string') return value;
    var t = value.trim();
    if (!/^(\d[\d,]*\.?\d*|\.\d+)%?$/.test(t)) return value;
    if (/^0\d/.test(t)) return value; // zero-padded ("0123") stays text so the zeros are kept
    var n = parseFloat(t.replace(/,/g, '').replace(/%$/, ''));
    return isNaN(n) ? value : n;
  }
  // One cell of a data sheet. A lone dash, or a replacement character where a dash was meant, is written as an em dash.
  function cell(header, value) {
    if (value === null || value === undefined) return value;
    if (typeof value === 'string' && /^[\s\u2014\u2013\u2212\uFFFD-]+$/.test(value) && value.trim() !== '') return DASH;
    if (TEXT_HEADER.test(String(header))) return value === null ? value : String(value);
    return toNumber(value);
  }
  // Number formats. Values are stored as numbers; the format carries the unit (percent sign, dollars, signed differences).
  var F = { N0: '#,##0', P1: '0.0', P2: '0.00', PC: '0.0"%"', M0: '$#,##0', M1: '$#,##0.0', D1: '+0.0;-0.0;0.0', D2: '+0.00;-0.00;0.00', DD: '+$#,##0;-$#,##0;$0', DT: 'mmm d, yyyy' };
  // A number from a number or a display string ("+1.4pp", "-$1,234", "$-111,364", "12.5%"); null for a dash, N/A or blank.
  function num(v) {
    if (typeof v === 'number') return isFinite(v) ? v : null;
    if (typeof v !== 'string') return null;
    var t = v.replace(/\u2212/g, '-').replace(/pp/g, '').replace(/[$,%*+\s]/g, '');
    return /^-?(\d+\.?\d*|\.\d+)$/.test(t) ? parseFloat(t) : null;
  }
  function nc(v, z) { var n = num(v); return n === null ? null : { t: 'n', v: n, z: z }; }
  function tx(v) { return (v === null || v === undefined || v === '') ? null : String(v); }
  function dc(iso) {   // a real Excel date; anything that is not an ISO date stays text
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
    return m ? { t: 'n', v: Date.UTC(+m[1], +m[2] - 1, +m[3]) / 864e5 + 25569, z: F.DT } : tx(iso);
  }
  // Column widths from the longest short text in each column; single-cell rows (notes, titles) are skipped.
  function autoCols(aoa) {
    var w = [];
    (aoa || []).slice(0, 300).forEach(function (r) {
      if (r && r.length > 1) r.forEach(function (c, i) { var s = c && typeof c === 'object' ? String(c.v === undefined ? '' : c.v) : String(c === null || c === undefined ? '' : c); w[i] = Math.max(w[i] || 0, Math.min(s.length, 60)); });
    });
    return w.map(function (n) { return { wch: Math.max(10, n + 2) }; });
  }
  function sheet(data, note) {
    if (!data || !data.length) return XLSX.utils.aoa_to_sheet([['No data available']]);
    var headers = U.headerOrder(Object.keys(data[0]));   // columns in report order (de_units.js)
    // Headers and the total row say applications when chosen; a note goes on the first row; counts get a separator, a year stays plain.
    var rows = (note ? [[unitText(note)], []] : []).concat([headers.map(unitText)]).concat(data.map(function (r) {
      return headers.map(function (h) { var v = cell(h, r[h]); return typeof v === 'number' && Number.isInteger(v) && !/^year$/i.test(h) ? { t: 'n', v: v, z: F.N0 } : (h === 'Metric' && v === 'Total Loans' ? unitText(v) : v); });
    }));
    var ws = XLSX.utils.aoa_to_sheet(rows);
    ws['!cols'] = autoCols(rows);
    return ws;
  }
  // The workbook is collected first so the Contents sheet can list every sheet. A sheet with its own layout passes aoa and cols (widths); note prints above the table.
  function add(wb, data, name, desc, aoa, cols, note) {
    if (data && data.length) wb.sheets.push({ name: name.substring(0, 30), data: data, desc: unitText(desc || ''), aoa: aoa || null, cols: cols || null, note: note || '' });
  }
  // Only https links are opened, the same rule as the report page.
  function isHttps(url) { return typeof url === 'string' && /^https:\/\//.test(url); }
  // BG-CRA Ratings: the page's columns, exam dates as real dates, and the PDF column as a real Excel hyperlink that shows "Open PDF".
  var CRA_HEADERS = ['Exam date', 'Regulator', 'Overall rating', 'Exam type', 'Performance evaluation'];
  function craAoa(rows) {
    return [CRA_HEADERS].concat((rows || []).map(function (r) {
      var url = r.pdf_url ? String(r.pdf_url).trim() : '';
      return [dc(r.exam_date), tx(r.agency_name), tx(r.rating_name), tx(r.exam_method_name),
        isHttps(url) ? { t: 's', v: 'Open PDF', l: { Target: url, Tooltip: 'Open the CRA performance evaluation' } } : null];
    }));
  }
  var CRA_COLS = [{ wch: 14 }, { wch: 12 }, { wch: 26 }, { wch: 22 }, { wch: 24 }];
  // Notes under the BG-Financials rows, the same context as the page's Table C caption.
  var CRE_NOTE = 'Commercial real estate follows the 2006 interagency guidance on commercial real estate concentrations (OCC, Federal Reserve, FDIC): ' +
    'construction and land, multifamily and non-owner-occupied nonfarm nonresidential loans, plus commercial real estate loans not secured by real estate, divided by total risk-based capital ' +
    '(Tier 1 capital plus the allowance for loan losses stands in on dates when the bank did not report total risk-based capital). A \u25B2 marks 300% or more of capital for commercial real estate, or 100% or more for construction and land loans. ' +
    'Regulators look more closely at 300% or more with 50% or more growth over the prior 36 months, or at construction and land loans of 100% or more. It is a screen for closer supervisory review.';
  var CRE_OLD_NOTE = 'Commercial real estate to capital in this stored report is construction, multifamily and all nonfarm nonresidential loans divided by Tier 1 capital plus the allowance for loan losses. ' +
    'It is broader than the 2006 interagency guidance measure and not directly comparable with its 300% screen.';
  function financialRows(fin) {
    if (!fin || !fin.length) return fin;
    var guidance = fin.every(function (f) { return f.cre_definition === 'interagency_2006'; });
    return fin.concat([{ report_date: '' }, { report_date: 'Note: ' + (guidance ? CRE_NOTE : CRE_OLD_NOTE) }]);
  }
  // Loan costs: the lender's loan count per year (race table Total Loans row) and a caution under COST_CAUTION_BASE loans.
  var COST_CAUTION_BASE = 50;
  function costRows(rows, raceRows) {
    if (!rows || !rows.length) return rows;
    var total = (raceRows || []).filter(function (r) { return /^Total Loans/.test(r.Metric || ''); })[0] || {};
    var counts = { Metric: unitText('Lender loans counted') }, small = [];
    Object.keys(rows[0]).forEach(function (k) {
      var m = k.match(/^(\d{4})_Subject$/), n = m && total[k] !== undefined ? parseFloat(String(total[k]).replace(/,/g, '')) : NaN;
      if (!m || total[k] === undefined) return;
      counts[k] = isNaN(n) ? null : n;
      if (!isNaN(n) && n < COST_CAUTION_BASE) small.push(m[1]);
    });
    var out = rows.concat([counts]);
    if (small.length) out.push({ Metric: '' }, { Metric: unitText('Note: The lender’s average rests on fewer than ' + COST_CAUTION_BASE + ' loans in ' + small.join(', ') + '. A few large loans can move these averages a lot, so treat them with caution.') });
    return out;
  }

  // Section 2 sheet: Metric, then Lender, Peers, Difference per year. Numbers carry formats; a blank cell has no value. The Note column holds
  // * (significantly different from peers), the dagger (too few loans to test) and, for loan costs, the double dagger (average rests on fewer than 50 loans).
  var DAG = '†', DDAG = '‡';
  function s2Aoa(rows, costs) {
    var years = Object.keys(rows[0]).map(function (k) { var m = k.match(/^(\d{4})_Subject$/); return m && m[1]; }).filter(Boolean).sort();
    var counted = rows.filter(function (r) { return r.Metric === unitText('Lender loans counted'); })[0], small = {}, used = {};
    years.forEach(function (y) { var n = counted ? num(counted[y + '_Subject']) : null; small[y] = costs && n !== null && n < COST_CAUTION_BASE; });
    function mark(r, y) {
      var d = String(r[y + '_Diff'] === null || r[y + '_Diff'] === undefined ? '' : r[y + '_Diff']), m = '';
      if (/\*$/.test(d)) m += '*';
      if (!costs && r[y + '_Diff_Tested'] === false && /^[+-]/.test(d) && !/^[+-]\$?0(\.0+)?(pp)?\*?$/i.test(d)) m += DAG;
      if (small[y] && r !== counted && num(r[y + '_Subject']) !== null) m += DDAG;
      m.split('').forEach(function (c) { used[c] = true; });
      return m || null;
    }
    var body = rows.map(function (r) {
      if (Object.keys(r).length === 1) return [tx(unitText(r.Metric))];
      var tot = /^Total Loans/.test(r.Metric || ''), out = [unitText(r.Metric)];
      years.forEach(function (y) {
        var sv = r[y + '_Subject'], pv = r[y + '_Peer'], dv = r[y + '_Diff'];
        var usd = /\$/.test(String(sv) + String(pv) + String(dv)), z = tot || r === counted ? F.N0 : costs ? (usd ? F.M0 : F.P2) : F.P1;
        out.push(nc(sv, z), nc(pv, z), tot || r === counted ? null : nc(dv, costs ? (usd ? F.DD : F.D2) : F.D1));
        if (!costs || small[y]) out.push(mark(r, y));
      });
      return out;
    });
    var head = ['Metric'], cols = [{ wch: 46 }];
    years.forEach(function (y) {
      head.push(y + ' Lender', y + ' Peers', y + ' Difference' + (costs ? '' : ' (pp)')); cols.push({ wch: 13 }, { wch: 13 }, { wch: 16 });
      if (!costs || small[y]) { head.push(y + ' Note'); cols.push({ wch: 10 }); }
    });
    // The legend follows the rows, so only the marks that were used are explained.
    var legend = [[], [unitText('Blank cells have no value, for example when the peer group had no loans that year.')]];
    if (used['*']) legend.push(['* Statistically significant difference from peers, higher or lower (chi-squared test, alpha = 0.05).']);
    if (used[DAG]) legend.push([unitText(DAG + ' Too few loans to test whether the gap is statistically significant (fewer than 30 lender loans that year, or fewer than 5 expected loans in the group), so no claim is made.')]);
    if (used[DDAG]) legend.push([unitText(DDAG + ' The lender’s average rests on fewer than ' + COST_CAUTION_BASE + ' loans that year. A few large loans can move these averages a lot, so treat it and its gap with caution.')]);
    return { aoa: [head].concat(body, legend), cols: cols };
  }

  // Lender Background sheets follow the page tables (de_lender_background.js): same labels, columns and order; dollars in millions ($M); percents are numbers.
  function m000(k, z) { return function (f) { var v = num(f[k]); return v === null ? null : { t: 'n', v: v / 1000, z: z || F.M0 }; }; }
  function pcf(k, z) { return function (f) { return nc(f[k], z || F.PC); }; }
  var SCREEN = function (n) { return '[>=' + n + ']0.0"% ▲";0.0"%"'; };
  function across(dates, metrics) {
    return [['Measure'].concat(dates.map(function (f) { return dc(f.report_date); }))].concat(metrics.map(function (m) { return [m[0]].concat(dates.map(m[1])); }));
  }
  function bankFinancials(fin) {
    var g = fin.every(function (f) { return f.cre_definition === 'interagency_2006'; });
    var m = [['Total assets ($M)', m000('total_assets_000s')], ['Total deposits ($M)', m000('total_deposits_000s')], ['Gross loans ($M)', m000('gross_loans_000s')],
      ['Loans to deposits', pcf('loans_to_deposits_pct')], ['1-4 family residential share of loans', pcf('residential_share_of_loans_pct')]];
    if (g) m.push(['Commercial real estate to total risk-based capital', pcf('cre_to_capital_pct', SCREEN(300))], ['Commercial real estate growth, prior 36 months', pcf('cre_growth_36m_pct')],
      ['Construction and land loans to total risk-based capital', pcf('construction_to_capital_pct', SCREEN(100))]);
    else m.push(['Commercial real estate to capital', pcf('cre_to_capital_pct')]);
    return across(fin, m).concat([[], ['Source: FDIC Call Report data, year-end for each year analyzed plus the latest quarter. Dollar figures in millions.'], ['Note: ' + (g ? CRE_NOTE : CRE_OLD_NOTE)]]);
  }
  function markets(rows, unit, shareLabel) {
    return [['Market', unit, shareLabel, 'HMDA originations', 'Share of originations']].concat(rows.map(function (r) {
      return [tx(r.market), nc(r.branches === undefined ? r.offices : r.branches, F.N0), nc(r.deposit_share_pct === undefined ? r.office_share_pct : r.deposit_share_pct, F.PC), nc(r.originations, F.N0), nc(r.origination_share_pct, F.PC)];
    }));
  }
  function loanFeatures(bg, lf) {
    var out = [], o = lf.originations, row = function (l, c, p, md, pt) { return [tx(l), nc(c, F.N0), nc(p, F.PC), nc(md, F.PC), nc(pt, '0')]; };
    var n = function (v) { return Number(v).toLocaleString('en-US'); };
    if (o < lf.min_base_for_share) out.push(['This lender made ' + n(o) + ' originations in ' + lf.year + '. That is too few for origination percentages to be meaningful, so the table shows counts for them. Application outcome rates are shown only when they rest on at least ' + n(lf.min_base_for_share) + ' applications.']);
    else if (lf.small_lender) out.push(['This lender made ' + n(o) + ' originations in ' + lf.year + ', fewer than the ' + n(lf.peer_min_originations) + ' needed for a comparison with other lenders. Shares are shown without a median or percentile.']);
    if (out.length) out.push([]);
    out.push(['Measure', 'Count', 'Share', 'Median, ' + String(lf.lender_type || 'same-type').toLowerCase() + ' lenders', 'Percentile']);
    if (bg.purpose_mix && bg.purpose_mix.length) out.push(['Loan purpose (share of originations)']);
    (bg.purpose_mix || []).forEach(function (p) { out.push(row(p.label, p.originations, p.pct)); });
    var g = null;
    (lf.features || []).forEach(function (f) { if (f.group !== g) { g = f.group; out.push([g + ' (share of originations)']); } out.push(row(f.label, f.count, f.pct, f.peer_median_pct, f.percentile)); });
    out.push(['Application outcomes']);
    (lf.outcomes || []).forEach(function (x) { out.push(row(x.label, x.count, x.pct, x.peer_median_pct, x.percentile)); });
    out.push([], ['Source: HMDA ' + lf.year + ', all of this lender’s originations nationwide (' + n(o) + ' originations, ' + n(lf.applications) + ' applications), every loan purpose and property type, not limited to this report’s filters or geography. ' +
      'Median and percentile compare this lender with the ' + n(lf.peer_count) + ' other lenders of the same HMDA type that made at least ' + n(lf.peer_min_originations) + ' originations that year. A higher percentile means a larger share than most of those lenders. ' +
      'To avoid misleading figures from small numbers, shares are not shown when fewer than ' + n(lf.min_base_for_share) + ' loans are involved, and a percentile is not shown when this lender has fewer than ' + n(lf.min_count_for_percentile) + ' loans with that feature.' +
      (lf.exempt_originations ? ' ' + n(lf.exempt_originations) + ' of this lender’s originations were reported under a partial exemption.' : '')]);
    return out;
  }
  function cuSheet(name, bg, d) {   // d is the cuSheets data for this sheet
    var dol = function (v) { var x = num(v) / 1e6; return { t: 'n', v: x, z: Math.abs(x) < 100 ? F.M1 : F.M0 }; };
    if (name === 'BG-CU Profile') {
      return [['Field', 'Value']].concat(d.map(function (r) {
        var f = r.Field, v = r.Value, kind = { 'Total assets ($)': 1, 'Members': 2, 'Year opened': 3, 'Data as of': 4 }[f];
        return [f === 'Total assets ($)' ? 'Total assets ($M)' : f, kind === 1 ? (num(v) === null ? null : dol(v)) : kind === 2 ? nc(v, F.N0) : kind === 3 ? nc(v, '0') : kind === 4 ? dc(v) : tx(v)];
      }));
    }
    if (name === 'BG-CU Financials') {
      var keys = Object.keys(d[0]).filter(function (k) { return k !== 'Report date'; });
      return across(d.map(function (r) { return { report_date: r['Report date'] }; }), keys.map(function (k) {
        var isD = / \(\$\)$/.test(k);
        return [k.replace(/ \(\$\)$/, ' ($M)').replace(/ \(%\)$/, ''), function (f, i) { var v = d[i][k]; return num(v) === null ? null : (isD ? dol(v) : nc(v, F.PC)); }];
      })).concat([[], ['Source: NCUA call report data for the dates shown. NCUA reports whole dollars; dollar figures here are in millions. Junior-lien 1-4 family real estate loans are listed here and are not in the page table.']]);
    }
    if (name === 'BG-CU Offices') {
      var rows = bg.cu_offices || [], last = rows[rows.length - 1] || {};
      return [['Cycle date', 'US offices', 'Offices with no tract', 'In LMI tracts', 'Offices with known LMI status', 'Share in LMI tracts', 'In majority-minority tracts', 'Offices with known minority status', 'Share in majority-minority tracts']].concat(rows.map(function (o) {
        var h = o.tract_data_available;
        return [dc(o.cycle_date), nc(o.offices, F.N0), nc(o.offices_no_tract, F.N0), h ? nc(o.lmi_offices, F.N0) : null, h ? nc(o.lmi_known, F.N0) : null, h ? nc(o.lmi_pct, F.PC) : null,
          h ? nc(o.minority_offices, F.N0) : null, h ? nc(o.minority_known, F.N0) : null, h ? nc(o.minority_pct, F.PC) : null];
      })).concat(last.offices_outside_us ? [[], ['Offices outside the US are not counted (' + Number(last.offices_outside_us).toLocaleString('en-US') + ' at the latest cycle).']] : []);
    }
    if (name === 'BG-CU Offices vs Lending') return markets((bg.cu_markets || {}).rows || [], 'Offices', 'Share of offices');
    return [['Topic', 'Note']].concat(d.map(function (r) { return [tx(r.Topic), tx(r.Note)]; }));
  }
  function backgroundSheets(wb, bg) {
    if (!bg) return;
    var put = function (src, name, desc, aoa, cols) { if (src && src.length && aoa) add(wb, aoa, name, desc, aoa, cols || autoCols(aoa)); };
    var i = bg.institution, P = root.DELenderProfile, B = root.DELenderBackground;
    // Table A (Lender profile): the page's own rows for every lender type (de_lender_profile.js), tags stripped.
    var strip = function (h) { return String(h).replace(/<br>/g, ' ').replace(/<[^>]+>/g, '').replace(/&amp;/g, '&').replace(/&#39;/g, '\'').trim(); };
    if (P && B) {
      var pr = P.rows(bg, {}, { esc: function (v) { return String(v); }, fmt: B.fmt, DASH: DASH }).map(function (r) { return [r[0], strip(r[1])]; });
      put(pr, 'BG-Profile', 'Lender Background. Table A, Lender profile: shared rows, then FDIC (banks) or NCUA (credit unions) rows.', [['Field', 'Value']].concat(pr), [{ wch: 34 }, { wch: 80 }]);
    } else if (i) {
      var M = function (k) { return num(k) ? m000('k')({ k: k }) : null; };
      var prof = [['FDIC legal name', tx(i.name)], ['Headquarters', tx([i.city, i.state].filter(Boolean).join(', '))], ['Established', dc(i.established)], ['FDIC insured since', dc(i.insured_since)],
        ['Charter', tx(i.bank_class_label)], ['Primary federal regulator', tx(i.regulator_label)], ['Holding company', i.holding_company || 'None reported'],
        ['Total assets ($M)', M(i.total_assets_000s)], ['Total deposits ($M)', M(i.total_deposits_000s)], ['Domestic offices', nc(i.domestic_offices, F.N0)],
        ['FDIC certificate', tx(i.cert)], ['RSSD ID', tx(i.rssd)], ['Status', i.active ? 'Active' : 'Inactive'], ['Financial figures as of', dc(i.as_of)]];
      put(prof, 'BG-Institution', 'Lender Background. Institution facts from FDIC BankFind.', [['Field', 'Value']].concat(prof));
    }
    var hist = bg.history || [];
    put(hist, 'BG-History', 'Lender Background. Structural history: mergers, name changes and other events.', [['Date', 'Event', 'Detail']].concat(hist.map(function (e) {
      return [dc(e.date), tx(e.event), tx(e.other_institution ? e.other_institution + (e.other_cert ? ' (FDIC cert ' + e.other_cert + ')' : '') : e.detail)];
    })), [{ wch: 14 }, { wch: 52 }, { wch: 60 }]);
    put(bg.financials, 'BG-Financials', 'Lender Background. Financials from Call Reports.', bg.financials && bg.financials.length ? bankFinancials(bg.financials) : null, [{ wch: 56 }, { wch: 15 }, { wch: 15 }, { wch: 15 }, { wch: 15 }]);
    var br = bg.branches || [];
    put(br, 'BG-Branches', 'Lender Background. Branches, deposits and branch shares in LMI and majority-minority tracts, by year (FDIC Summary of Deposits).',
      [['Year (as of June 30)', 'Branches', 'Deposits ($M)', 'In LMI tracts', 'Share in LMI tracts', 'In majority-minority tracts', 'Share in majority-minority tracts']].concat(br.map(function (b) {
        return [nc(b.year, '0'), nc(b.branches, F.N0), m000('deposits_000s')(b), nc(b.lmi_tract_branches, F.N0), nc(b.lmi_tract_pct, F.PC), nc(b.minority_tract_branches, F.N0), nc(b.minority_tract_pct, F.PC)];
      })));
    var mk = (bg.markets && bg.markets.rows) || [];
    put(mk, 'BG-Markets', 'Lender Background. The lender’s markets with the most deposits, with branches, deposit share and loan share.', markets(mk, 'Branches', 'Share of deposits'));
    put(bg.cra_ratings, 'BG-CRA Ratings', 'Lender Background. Federal CRA exam ratings, one row per exam, with a link to each exam’s PDF performance evaluation.', craAoa(bg.cra_ratings), CRA_COLS);
    // Credit unions: NCUA tables, same labels as the page (names and gating come from de_lender_background.js).
    if (bg.lender_kind === 'credit_union' && root.DELenderBackground && root.DELenderBackground.cuSheets) {
      root.DELenderBackground.cuSheets(bg).forEach(function (s) { if (P && s.name === 'BG-CU Profile') return; put(s.data, s.name, s.desc, s.data && s.data.length ? cuSheet(s.name, bg, s.data) : null); });   // page labels
    }
    if (bg.kind_note) put([1], 'BG-Note', 'Lender Background. Why the institution tables are not shown for this lender.', [['Note'], [bg.kind_note]], [{ wch: 110 }]);
    var lf = bg.loan_features;
    if (lf && lf.available && lf.has_data) put([1], 'BG-Loan Features ' + lf.year, 'Lender Background. HMDA loan features and outcomes, ' + lf.year + '.', loanFeatures(bg, lf), [{ wch: 58 }, { wch: 12 }, { wch: 12 }, { wch: 24 }, { wch: 12 }]);
  }
  var CONTACT_EMAIL = 'research@ncrc.org';
  // "Generated" is the analysis time in ET when the report stored one, otherwise the download time in ET.
  function stamp(metadata) { return root.DETime ? root.DETime.etStamp((metadata || {}).generated_at) : ''; }
  // Notes & Methodology sheet: same facts as the page's methods section (partials/_lender_report_methodology.html); change both together.
  // Branch data behind the "branches" option, by lender type (the server records the kind; older runs fall back to the lender type).
  function branchInfo(metadata) {
    var l = metadata.lender || {}, t = String(l.type_name || l.type || '').toLowerCase();
    var kind = metadata.branch_data_kind || (t.indexOf('credit union') !== -1 ? 'credit_union' : t.indexOf('mortgage') !== -1 ? 'mortgage' : 'bank');
    if (kind === 'credit_union') {
      return { kind: kind, units: 'offices', source: metadata.branch_source || 'NCUA call report branch data (latest cycle)',
        data: 'NCUA call report branch data (the latest cycle) for office location information used in geographic selection methods.' };
    }
    if (kind === 'mortgage') {
      return { kind: kind, units: 'branches', source: '', data: 'Not used. Mortgage companies don’t report branch offices.',
        method: 'Not available for this lender. Mortgage companies don’t report branch offices.' };
    }
    return { kind: kind, units: 'branches', source: metadata.branch_source || 'FDIC Summary of Deposits, as of June 30 of the latest year',
      data: 'FDIC Summary of Deposits (SOD) data, as of June 30 of the latest year, for branch location information used in geographic selection methods.' };
  }
  // Section 1 scope, from the server's section1_scope flags. The workbook covers the selected geography only
  // (all three flags say "selected"); "nationwide" can only come from a stored payload that predates that.
  var NATIONWIDE_NOTE = 'Nationwide: this lender’s loans across the US under the report’s filters, not limited to the selected geography.';
  var SELECTED_NOTE = 'Selected geography: this sheet covers only the geography chosen for the report.';
  function section1Scope(reportData, metadata) {
    var sc = (reportData && reportData.section1_scope) || null;
    return { purpose: !!sc && sc.loan_purpose === 'nationwide', amounts: !!sc && sc.loan_amounts === 'nationwide', metros: !!sc && sc.all_metros === 'nationwide' };
  }
  function scopeLine(sc) {
    return sc.purpose ? 'Section 1 sheets marked nationwide cover this lender’s loans across the US under the report’s filters. Section 2 and peer sheets cover the selected geography only. BG sheets describe the lender as a whole.'
      : 'Section 1, Section 2 and peer sheets cover the selected geography only. BG sheets (Lender Background) describe the lender as a whole, not only the selected geography.';
  }
  // Which Lender Background sources apply: bank, credit_union, or mortgage (HMDA loan features only; also unmatched credit unions).
  function backgroundKind(metadata, reportData) {
    var k = ((reportData || {}).lender_background || {}).lender_kind;
    if (k === 'credit_union' || k === 'bank') return k;
    if (k === 'mortgage_company' || k === 'credit_union_no_match') return 'mortgage';
    var b = branchInfo(metadata).kind;
    return b === 'credit_union' ? 'credit_union' : b === 'mortgage' ? 'mortgage' : 'bank';
  }
  function bgSource(kind) {
    if (kind === 'credit_union') return 'NCUA call report data (year-end cycles for each year analyzed plus the latest quarter loaded) and HMDA loan features. Credit unions are not covered by the Community Reinvestment Act, so there is no CRA table.';
    if (kind === 'mortgage') return 'HMDA loan features only. No FDIC or NCUA institution records are used for this lender.';
    return 'FDIC BankFind (institution record for the profile, structural history for the corporate history), FDIC Call Reports (financial condition), FDIC Summary of Deposits (branch network and markets), federal CRA exam ratings (with links to each exam’s PDF) and HMDA loan features (loan features and outcomes).';
  }
  function notesRows(metadata, reportData, now) {
    var l = metadata.lender || {}, f = metadata.hmda_filters || {}, years = (reportData.years || []).slice().sort();
    APPS = U.isApplications(reportData, metadata);
    var units = APPS ? 'applications' : 'originations';
    var bgKind = backgroundKind(metadata, reportData);
    // The workbook can cover more years than the page (report_data.page_years, from the server).
    var span = function (ys) { return ys.length ? ys[0] + (ys.length > 1 ? ' to ' + ys[ys.length - 1] : '') : ''; };
    var pageYs = (reportData.page_years || years).slice().sort(), longer = pageYs.length < years.length;
    var rows = [
      ['LENDER ANALYSIS REPORT: NOTES AND METHODOLOGY'], [],
      ['LENDER INFORMATION'],
      ['Lender Name:', l.name || 'N/A'], ['Type:', l.type_name || l.type || 'N/A'],
      ['Location:', [l.city, l.state].filter(Boolean).join(', ')], ['LEI:', l.lei || 'N/A'], ['RSSD:', l.rssd ? String(l.rssd).replace(/^0+/, '') : 'N/A'],
      ['Years Analyzed:', years.join(', ')],
      ['Peer Selection Method:', metadata.peer_selection_method || 'N/A'],
      ['Lending Sheets Cover:', 'The selected geography only. BG sheets (Lender Background) describe the lender as a whole.'], ['Peer Count:', metadata.peer_count === undefined ? 'N/A' : metadata.peer_count],
      ['Geographic Selection Method:', metadata.geographic_selection_method || 'N/A'],
      ['Markets Analyzed:', (metadata.markets_analyzed || []).map(function (m) { return m.name; }).join('; ') || 'N/A'],
      ['Generated:', now || ''], [],
      ['HMDA FILTERS']
    ];
    ['action_taken', 'occupancy_type', 'total_units', 'construction_method', 'loan_purpose', 'loan_type'].forEach(function (k) {
      if (f[k]) rows.push([k.replace(/_/g, ' ') + ':', [].concat(f[k]).map(function (c) { return (FILTER_NAMES[k] || {})[c] || c; }).join(', ')]);
    });
    if (!f.loan_purpose) rows.push(['loan purpose:', 'Not recorded for this report']);
    if (f.reverse_mortgage) rows.push(['reverse mortgages:', f.reverse_mortgage], ['lien status:', f.lien_status === 'all' ? 'All liens' : 'First lien for home purchase and refinance. Home equity loans are not filtered by lien status.']);
    rows.push([], ['DATA SOURCES'],
      ['HMDA Data:', 'Home Mortgage Disclosure Act (HMDA) data, compiled and maintained in NCRC\u2019s curated databases. Data includes loan-level information on mortgage applications and originations.'],
      ['Census Data:', 'Census tract income and minority fields are the FFIEC census tract values that come with the HMDA records.'],
      ['Income Benchmarks:', 'FFIEC MSA/MD median family income, for borrower and neighborhood income classifications. No HUD data is used.'],
      ['Branch Data:', branchInfo(metadata).data],
      ['Lender Information:', 'HMDA Lenders18 table and CFPB API for lender metadata including ' + (bgKind === 'mortgage' ? '' : 'assets, ') + 'type and location. GLEIF records, matched by LEI, supply the legal name, the legal and headquarters addresses and the direct and ultimate parents and children.'],
      ['Lender Background:', bgSource(bgKind)],
      [], ['PEER SELECTION'],
      ['Volume-Based Peer Selection:', PE.VOLUME_RULE + ' The report states which rule it used for each purpose. When the comparison group is all lenders, banks, credit unions or mortgage companies, those lenders are the peers for every purpose.'],
      ['Comparison Group:', 'The analysis can be filtered by lender type (all lenders, banks, credit unions or mortgage companies). The type applies to the peers only. The subject lender is always kept in the analysis, whatever its own type.'],
      ['Geographic Scope:', 'Peer volume is calculated using the same geographic area selected for the subject lender analysis, in each loan purpose.'],
      [], ['GEOGRAPHIC SELECTION METHODS'],
      ['One metro:', 'The counties of one metro area (CBSA). All of its counties are included unless some were unchecked. The report lists each selected county.'],
      ['Nationwide:', 'Every county where the lender had loans in the selected years.'],
      ['Metros with more than 1% of the lender\u2019s branches:', branchInfo(metadata).method || ('Includes counties within metros where the lender has more than 1% of its total ' + branchInfo(metadata).units + ' (based on ' + branchInfo(metadata).source + '). All counties within those CBSAs are included.')],
      ['Metros with at least 1% of the lender\u2019s loans:', 'Includes every county in each metro area (CBSA) that holds at least 1% of the lender\u2019s loans nationwide, counting the selected years and filters. In applications mode the count is applications. Non-metro counties are grouped by state and treated the same way.'],
      [], ['DEFINITIONS'],
      ['Low Income Borrowers:', 'Income \u226450% of Area Median Family Income (AMFI)'], ['Moderate Income Borrowers:', 'Income >50% and \u226480% of AMFI'],
      ['Middle Income Borrowers:', 'Income >80% and \u2264120% of AMFI'], ['Upper Income Borrowers:', 'Income >120% of AMFI'],
      ['Low to Moderate Income (LMI):', 'Low and Moderate Income combined (\u226480% of AMFI)'],
      ['Neighborhood Income:', 'Low, Moderate, Middle and Upper Income Census Tracts use the same bands, applied to the tract median family income as a share of AMFI.'],
      ['Majority Minority Census Tracts (MMCT):', 'Census tracts where minority population \u226550%'],
      ['Minority Population:', 'Population that is not non-Hispanic White. Calculated as (total persons - total White) / total persons \u00d7 100, where total White is the non-Hispanic White population in the census tract.'],
      ['High / Middle / Moderate / Low Minority Tracts:', 'Each tract is compared with every populated tract in its own area that year: its FFIEC metropolitan area or division, or its state\u2019s nonmetropolitan area. Low is at or below the 25th percentile of minority share, moderate above that up to the 50th, middle above that up to the 75th, high above the 75th. The cutoffs differ by area, so a lender\u2019s loans in different metros are each measured against their own metro. Majority Minority overlaps these groups. Shares are of all loans. A loan is in no group when its tract is not in that year\u2019s FFIEC census file, or the file gives it no population, minority share or area.'],
      ['Hispanic:', 'Borrowers who indicated Hispanic or Latino ethnicity in any ethnicity field, regardless of race selection. NCRC methodology: Hispanic borrowers are counted in the Hispanic category regardless of race.'],
      ['Other race groups:', 'Non-Hispanic borrowers whose first valid race selection is Black, Asian, Native American, Hawaiian or Pacific Islander (HoPI) or White. Multi-Racial: non-Hispanic borrowers who selected 2 or more distinct main race categories.'],
      ['Home Purchase:', 'HMDA loan purpose code 1'], ['Refinance:', 'HMDA loan purpose codes 31 and 32'],
      ['Home Equity:', 'HMDA loan purposes 2 (home improvement) and 4 (other purpose). Many of these loans are home equity lines of credit or closed-end second liens, but not all of them.'],
      [], ['CALCULATIONS'],
      ['Subject Lender Percentages:', '(metric count / loans in the base) \u00d7 100 for each year. The base is total ' + units + ' for most rows; race and ethnicity shares use loans with race and ethnicity data; borrower income shares use loans that reported an income above zero and fall in an income group (the note under the borrower income sheet gives how many were left out). With a zero base the cell is blank and no comparison is made. Rows without the reported-income counts use total ' + units + '.'],
      ['Race and Ethnicity Data:', RD.METHODS],
      ['Peer Shares:', 'Pooled across all peer lenders. The peer share is all peer loans with the characteristic divided by all peer loans, so larger peers count for more. The peer Total Loans row is the combined count for every peer lender.'],
      ['No Peer Data:', 'When the peer group has no loans in a year, the peer and difference cells are blank. No comparison is made for that year.'],
      ['Difference:', 'Subject percentage - Peer average percentage, shown in percentage points (pp)'],
      ['Statistical Significance:', 'Chi-squared test of independence (SciPy chi2_contingency, default continuity correction for 2x2 tables), significance level \u03b1 = 0.05, applied to race and ethnicity, neighborhood income and borrower income comparisons. An asterisk (*) indicates a statistically significant difference, higher or lower than peers.'],
      ['When No Test Is Run:', 'The test runs only when the lender has at least 30 loans in the year and every expected cell in the table is at least 5. Otherwise the gap is shown with a dagger (\u2020, in the Note column of the Excel sheet) and no claim is made about it. In the Excel sheets the Note column also carries the asterisk, and for loan costs a double dagger (\u2021) where the lender average rests on fewer than 50 loans. No test is run when the peer group has no loans or the test cannot be computed.'],
      ['Loan Costs:', 'Averages weighted by the loans that report each cost. Averages count every loan that reports the value, including values of zero. Lenders that are exempt from reporting a cost leave it blank, and blank values are not counted. Downpayment/Equity is Property Value - Loan Amount. Peer values are weighted by the loans each peer reports for that cost. The difference is Subject - Peer, in dollars, or in percentage points (pp) for interest rates.'],
      ['Metros Sheet:', 'The S1-Metros sheet lists every metro (CBSA) and each state\u2019s non-metro area in the selected geography where the lender made loans, with the same years and filters as the rest of the workbook. It does not include lending outside the selected geography.'],
      [], ['DATA NOTES'],
      ['Data Aggregation:', 'Source data is aggregated at the census tract and loan purpose level (lender, year, county, tract and loan purpose).'],
      ['Connecticut:', 'This report uses Connecticut’s nine planning regions in place of its eight former counties. The Census Bureau has treated planning regions as the state’s county equivalents since 2022, and mortgage and branch data have reported them since 2024. Records from earlier years are placed in a planning region by census tract. About 0.1% of Connecticut loans from 2018 to 2023 have a census tract that cannot be placed in a planning region. Those loans are counted in nationwide totals only.'],
      ['Section 1 Scope:', (function () {
        var sc = section1Scope(reportData, metadata);
        var parts = [];
        if (sc.purpose) {
          parts.push('S1-Loan Purpose' + (sc.metros ? ' and S1-Metros' : '') + ' are nationwide: this lender’s loans across the US under the report’s filters, not limited to the selected geography.');
          parts.push('S1-Loan Amounts' + (sc.amounts ? ' is nationwide.' : ' covers the selected geography only.'));
        } else parts.push('The Section 1 sheets (S1-Loan Purpose, S1-Loan Amounts and S1-Metros) cover the selected geography only.');
        parts.push('Section 2 and peer sheets cover the selected geography only. BG sheets (Lender Background) describe the lender as a whole, not only the selected geography.');
        return parts.join(' ');
      })()],
      ['Years:', 'Section 1 tables show all selected years. Section 2 tables show the most recent 3 years of data.'],
      ['Loan Purpose Sheets:', 'Section 2 has one set of sheets for each loan purpose chosen (home purchase, refinance, home equity). There are no combined sheets, because rates and peer comparisons for different purposes should not be pooled.'],
      ['Rounding:', 'Dollar amounts are rounded to the nearest dollar. Percentages are rounded to one decimal place, except interest rates, which are shown to two decimal places.'],
      ['Suppressed Data:', 'Data may be suppressed (left blank in these sheets) when there are insufficient loans for reliable calculation or when data is not available.'],
      ['Metros Sheet:', 'Every metro (CBSA) and each state\u2019s non-metro area in the selected geography where the subject lender made loans'],
      ['Peer Sheet:', 'All peer lenders with loan counts by CBSA and year. LEIs are written as text. When peers are chosen by the volume rule, the Peers sheet has Loan Purpose and Year columns and lists a lender once for each purpose and year in which it is a peer.'],
      ['BG sheets:', 'Lender Background tables. Dollar amounts are in millions ($M). Small-number rules: shares hidden under 30 loans, no peer comparison under 100, no percentile under 10 loans with the feature'],
      ['BG-CU sheets:', 'Credit union tables from NCUA call reports. Dollar amounts are in millions, as on the page. LMI shares are among offices in tracts with a known income class and majority-minority shares are among offices with a known tract; both are shown only when 10 or more offices are in the base. Tracts come from the FFIEC census file for the cycle year. Offices versus lending compares offices, not deposits, because NCUA does not report deposits by office.'],
      [], ['CONTACT'], ['Questions:', 'NCRC Research, ' + CONTACT_EMAIL]);
    // Every label and note says applications when applications were chosen.
    rows = rows.map(function (r) { return r.map(function (c) { return typeof c === 'string' ? unitText(c) : c; }); });
    // Written after the unit wording is applied: the code 5 figure counts originations.
    var at = rows.map(function (r) { return r[0]; }).indexOf('Home Equity:') + 1;
    rows.splice(at, 0, ['Loan Purpose 5:', 'Loans with no applicable loan purpose (HMDA code 5) are not included. There were about 1,100 such originations nationwide in 2025, under 0.02% of the total.']);
    if (longer) {
      var put = function (after, row) { rows.splice(rows.map(function (r) { return r[0]; }).indexOf(after) + 1, 0, row); };
      put('Years Analyzed:', ['Web Page Years:', 'This workbook covers ' + span(years) + '. The web page shows the latest ' + pageYs.length + ' years, ' + span(pageYs) + '.']);
      put('Geographic Scope:', ['Peers in Earlier Years:', 'Peers and the geography are chosen on the ' + pageYs.length + ' years the web page shows (' + span(pageYs) +
        '), and the earlier years in this workbook add columns for that same peer group.']);
      rows[rows.map(function (r) { return r[0]; }).indexOf('Years:')] = ['Years:', 'The Section 1 lending sheets, the Section 2 sheets and the peer sheet cover ' + span(years) +
        '. The S1-Metros sheet adds up the web page years, ' + span(pageYs) + '.'];
    }
    return PE.applyNotes(rows, metadata);
  }
  function notes(metadata, reportData) {
    var ws = XLSX.utils.aoa_to_sheet(notesRows(metadata, reportData, stamp(metadata)));
    ws['!cols'] = [{ wch: 44 }, { wch: 90 }]; return ws;
  }
  function linkCell(text, target) { return { t: 's', v: text, l: { Target: "#'" + target.replace(/'/g, "''") + "'!A1", Tooltip: 'Go to ' + target } }; }
  // Rows of the Contents sheet: the Notes sheet first, then every data sheet in workbook order.
  // Entries are plain {text, target} link descriptors so the list can be checked without a workbook.
  function contentsRows(sheets, lenderName, now, scopeLine) {
    var rows = [['CONTENTS'], [lenderName || ''], ['Generated ' + (now || '')]].concat(scopeLine ? [[scopeLine]] : []).concat([[], ['Sheet', 'What it holds'],
      [{ text: 'Notes & Methodology', target: 'Notes & Methodology' }, 'Sources, filters, peer selection, definitions, calculations and contact.']]);
    sheets.forEach(function (s) { rows.push([{ text: s.name, target: s.name }, s.desc]); });
    rows.push([], ['Questions: ' + CONTACT_EMAIL]); return rows;
  }
  function contentsSheet(sheets, lenderName, metadata, scopeLine) {
    var ws = XLSX.utils.aoa_to_sheet(contentsRows(sheets, lenderName, stamp(metadata), scopeLine).map(function (r) { return r.map(function (c) { return (c && c.target) ? linkCell(c.text, c.target) : c; }); }));
    ws['!cols'] = [{ wch: 30 }, { wch: 100 }]; return ws;
  }

  // The Download Excel button is disabled while the workbook is prepared. busy() doubles as the "running" flag.
  var running = false;
  function busy(on) {
    running = on;
    var b = root.document && root.document.getElementById && root.document.getElementById('deExportXlsx');
    if (!b) return;
    if (on) { b._label = b.textContent; b.textContent = 'Preparing\u2026'; } else if (b._label) { b.textContent = b._label; }
    b.disabled = on; b.setAttribute && b.setAttribute('aria-busy', on ? 'true' : 'false');
  }

  function exportExcel(reportData, metadata, jobId) {
    if (!root.XLSX) { status('The Excel library did not load. Refresh the page and try again.', true); return; }
    if (!metadata || !metadata.lender || !metadata.lender.lei) { status('This report is missing its lender details. Run the analysis again to download it.', true); return; }
    if (running) return;   // a second click while the file is being prepared is ignored
    busy(true);
    status('Preparing the Excel file\u2026');
    var body = { job_id: jobId || null, lender: metadata.lender, wizard_data: { lender: metadata.lender, geography_scope: metadata.geography_scope || 'all_cbsas',
      comparison_group: metadata.comparison_group || 'all', custom_peers: metadata.custom_peers || undefined, years: metadata.years || reportData.years || [], filters: metadata.hmda_filters || {} } };
    fetch('/dataexplorer/api/export-lender-report-excel', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) { if (!r.ok || !d.success) throw new Error(d.error || 'The server could not prepare the export.'); return d; });
    }).then(function (d) {
      var full = d.report_data || reportData, wb = { sheets: [] };
      APPS = U.isApplications(full, metadata);
      var bp = (full.section2 && full.section2.by_purpose) || {};
      // Sheets follow the loan purposes chosen (DEUnits.purposeViews): no empty or repeated purpose sheets.
      var pv = U.purposeViews(APPS, (metadata.hmda_filters || {}).loan_purpose, Object.keys(bp)), viewOf = function (k) { return pv.views.filter(function (v) { return v.key === k; })[0] || {}; };
      var short = { purchase: 'Purchase', refinance: 'Refinance', equity: 'Equity' };
      var words = { purchase: 'home purchase', refinance: 'refinance', equity: 'home equity' };
      var viewLabel = function (k) { var u = viewOf(k).purpose; return u ? short[u] : 'Purpose'; };
      var viewWords = function (k) { var u = viewOf(k).purpose; return u ? words[u] : 'the loan purpose chosen'; };
      var keys = { purchase: 'Home Purchase', refinance: 'Refinance', equity: 'Home Equity' };
      var keep = function (rows) { return (rows || []).map(function (r) { var o = { year: r.year }; pv.chosen.forEach(function (c) { o[keys[c]] = r[keys[c]]; }); return o; }); };
      var s1 = section1Scope(full, metadata);
      var SCOPE_LINE = unitText(scopeLine(s1));
      add(wb, keep(full.loan_purpose_over_time), 'S1-Loan Purpose', 'Section 1. Loans by loan purpose and year. ' + (s1.purpose ? 'Nationwide, under the report’s filters.' : 'Selected geography only.'), null, null, s1.purpose ? NATIONWIDE_NOTE : SELECTED_NOTE);
      add(wb, keep(full.loan_amount_purpose_over_time), 'S1-Loan Amounts', 'Section 1. Loan dollars by loan purpose and year. ' + (s1.amounts ? 'Nationwide, under the report’s filters.' : 'Selected geography only.'), null, null, s1.amounts ? NATIONWIDE_NOTE : SELECTED_NOTE);
      add(wb, d.all_metros_data, 'S1-Metros', 'Every metro and each state’s non-metro area in the selected geography where the lender had loans.', null, null, s1.metros ? NATIONWIDE_NOTE : SELECTED_NOTE);
      // The cutoffs behind the neighborhood demographics groups (Jay, 2026-12-17): in a mostly White area "high minority" can mean 30%.
      add(wb, full.minority_cutoffs, 'S2-Minority Cutoffs', 'Section 2, neighborhood demographics: the minority share cutoffs of every area in the selected geography, by year. ' +
        'A tract at or below the 25th percentile of its area is low minority, above it up to the 50th moderate, above that up to the 75th middle, and above the 75th high. ' +
        'Areas are FFIEC metropolitan areas or divisions, or a state\u2019s nonmetropolitan area; the cutoffs use every populated tract in the area that year, from the FFIEC census file.');
      var tables = [['loans_by_race_ethnicity', 'Race', 'by borrower race and ethnicity'], ['loans_by_borrower_income', 'Borrower', 'by borrower income'],
        ['loans_by_neighborhood_income', 'Tract Inc', 'by neighborhood (tract) income'], ['loans_by_neighborhood_demographics', 'Tract Demo', 'by neighborhood demographics'],
        ['loans_by_loan_costs', 'Loan Costs', 'average loan costs']];
      pv.views.forEach(function (v) {
        var p = v.key; if (!bp[p]) return;
        tables.forEach(function (t) {
          var costs = t[0] === 'loans_by_loan_costs', rows = costs ? costRows(bp[p][t[0]], bp[p].loans_by_race_ethnicity) : bp[p][t[0]], b = rows && rows.length ? s2Aoa(rows, costs) : {};
          if (t[0] === 'loans_by_race_ethnicity' && b.aoa && (bp[p].race_disclosure || {}).text) b.aoa.push([], [unitText(bp[p].race_disclosure.text)]); if (t[0] === 'loans_by_borrower_income' && b.aoa && bp[p].income_exclusion_note) b.aoa.push([], [unitText(bp[p].income_exclusion_note)]);
          var nb = costs ? null : (root.DECounts || require('./de_counts.js')).s2Numbers(rows, unitText); if (nb && b.aoa) { b.aoa.push([], [unitText('Number of loans behind each share')]); nb.aoa.forEach(function (r) { b.aoa.push(r); }); } add(wb, rows, 'S2-' + viewLabel(p) + '-' + t[1], 'Section 2, ' + viewWords(p) + ': lender compared with peers, ' + t[2] + ', by year.', b.aoa, b.cols);
          var rd = bp[p].race_disclosure, block = t[0] === 'loans_by_race_ethnicity' && rd ? RD.block(rd, unitText, [['Lender', rd.rows], ['Peers', rd.peer_rows]]) : null; if (block) add(wb, block, 'S2-' + viewLabel(p) + '-No Race', 'Section 2, ' + viewWords(p) + ': loans without race and ethnicity data, by year, for the lender and its peers.', block, autoCols(block));
        });
      });
      var ps = PE.peersSheet(d.peer_list, metadata); add(wb, ps.data, 'Peers', 'Every peer lender in this report with its LEI, type, loans in scope and who chose it (the user or the default rule).', ps.aoa, ps.cols); add(wb, d.peer_data, 'Peers by CBSA & Year', 'Every peer lender with loan counts by metro and year. LEIs are text.');
      backgroundSheets(wb, full.lender_background || reportData.lender_background);
      var book = XLSX.utils.book_new();
      XLSX.utils.book_append_sheet(book, contentsSheet(wb.sheets, metadata.lender.name, metadata, SCOPE_LINE), 'Contents');
      XLSX.utils.book_append_sheet(book, notes(metadata, full), 'Notes & Methodology');
      wb.sheets.forEach(function (s) {
        var ws = s.aoa ? XLSX.utils.aoa_to_sheet(s.aoa) : sheet(s.data, s.note);
        if (s.cols) ws['!cols'] = s.cols;
        XLSX.utils.book_append_sheet(book, ws, s.name);
      }); wb = book;
      var name = (metadata.lender.name || 'Lender').replace(/[^a-z0-9]/gi, '_').replace(/_+/g, '_').replace(/^_|_$/g, '') || 'Lender';
      var ys = full.years || reportData.years || [];
      var range = ys.length ? Math.min.apply(null, ys) + '-' + Math.max.apply(null, ys) : 'Report';
      XLSX.writeFile(wb, 'Lender_Analysis_' + name + '_' + range + '_' + new Date().toISOString().split('T')[0] + '.xlsx');
      busy(false);
      status('The Excel file is ready. Check your downloads.');
    }).catch(function (e) { busy(false); status('The Excel file could not be created: ' + e.message, true); });
  }
  root.DELenderExport = { exportExcel: exportExcel, cell: cell, toNumber: toNumber, notesRows: notesRows, contentsRows: contentsRows, craAoa: craAoa, financialRows: financialRows, costRows: costRows,
    s2Aoa: s2Aoa, num: num, section1Scope: section1Scope, scopeLine: scopeLine, branchInfo: branchInfo, NATIONWIDE_NOTE: NATIONWIDE_NOTE, SELECTED_NOTE: SELECTED_NOTE, backgroundSheets: backgroundSheets, sheet: sheet };
  if (typeof module !== 'undefined' && module.exports) module.exports = root.DELenderExport;
})(typeof window !== 'undefined' ? window : this);
