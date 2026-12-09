/**
 * DataExplorer Lender Report, Lender Background (Tier 1). Federal records only:
 * FDIC institution, history and Call Reports; Summary of Deposits; CRA ratings;
 * HMDA loan features. Small-number suppression is decided on the server
 * (lender_background/records.py); a null value here renders as a dash.
 */
(function (root) {
  'use strict';

  var esc = root.AppReport.esc;
  var DASH = '—';

  var fmt = {
    num: function (v) { return (v === null || v === undefined) ? DASH : Number(v).toLocaleString('en-US'); },
    pct: function (v) { return (v === null || v === undefined) ? DASH : Number(v).toFixed(1) + '%'; },
    millions: function (k) { return (k === null || k === undefined) ? DASH : '$' + Math.round(Number(k) / 1000).toLocaleString('en-US'); },
    date: function (iso) {
      if (!iso) return DASH;
      var p = String(iso).split('-').map(Number);
      if (!p[0] || !p[1] || !p[2]) return esc(iso);
      var m = ['Jan.', 'Feb.', 'March', 'April', 'May', 'June', 'July', 'Aug.', 'Sept.', 'Oct.', 'Nov.', 'Dec.'];
      return m[p[1] - 1] + ' ' + p[2] + ', ' + p[0];
    },
    ordinal: function (n) {
      if (n === null || n === undefined) return DASH;
      var s = ['th', 'st', 'nd', 'rd'], v = n % 100;
      return n + (s[(v - 20) % 10] || s[v] || s[0]);
    },
    shareOf: function (count, total, pct) {
      return (pct === null || pct === undefined)
        ? fmt.num(count) + ' of ' + fmt.num(total)
        : fmt.num(count) + ' (' + fmt.pct(pct) + ')';
    }
  };

  function $(id) { return document.getElementById(id); }
  function tbody(id) { return document.querySelector('#' + id + ' tbody'); }
  function emptyRow(body, cols, text) { body.innerHTML = '<tr><td colspan="' + cols + '" class="app-empty">' + esc(text) + '</td></tr>'; }
  function note(text, caution) { return '<div class="app-note' + (caution ? ' app-note--caution' : '') + '">' + text + '</div>'; }

  function notices(bg) {
    var out = [];
    if (bg.error) out.push(note(esc(bg.error), true));
    if (bg.not_fdic_insured) {
      out.push(note('This lender does not appear in FDIC institution records, which cover insured banks and savings institutions. Tables A through F apply only to FDIC-insured institutions. Mortgage companies and credit unions show HMDA loan features only.'));
    }
    var acq = bg.acquisitions_in_window || [];
    if (acq.length) {
      var items = acq.map(function (e) {
        return fmt.date(e.date) + ': ' + esc(e.event.replace(/^Merger: |^FDIC-assisted merger: /, '')) +
          (e.other_institution ? ' (' + esc(e.other_institution) + ')' : '');
      }).join('; ');
      out.push(note('<strong>Footprint change during the years analyzed (' + esc(bg.years_label) + ').</strong> FDIC records show ' +
        (acq.length === 1 ? 'this event' : 'these events') + ': ' + items + '. Lending before and after ' +
        (acq.length === 1 ? 'that date' : 'those dates') + ' may cover different branch networks and markets, so year-to-year changes in this report can reflect the combination.'));
    }
    (bg.notes || []).forEach(function (n) { out.push(note(esc(n), true)); });
    $('bgNotices').innerHTML = out.join('');
  }

  function profile(bg, lender) {
    var inst = bg.institution, body = tbody('bgProfileTable');
    if (!inst) {
      emptyRow(body, 2, lender.rssd ? 'No FDIC institution record was found for this lender\'s RSSD ID.'
        : 'No RSSD ID is on file for this lender, so FDIC records could not be matched.');
      return;
    }
    var rows = [
      ['FDIC legal name', esc(inst.name)],
      ['Headquarters', esc([inst.city, inst.state].filter(Boolean).join(', '))],
      ['Established', fmt.date(inst.established)],
      ['FDIC insured since', fmt.date(inst.insured_since)],
      ['Charter', esc(inst.bank_class_label)],
      ['Primary federal regulator', esc(inst.regulator_label)],
      ['Holding company', esc(inst.holding_company || 'None reported')],
      ['Total assets', inst.total_assets_000s ? fmt.millions(inst.total_assets_000s) + ' million' : DASH],
      ['Total deposits', inst.total_deposits_000s ? fmt.millions(inst.total_deposits_000s) + ' million' : DASH],
      ['Domestic offices', fmt.num(inst.domestic_offices)],
      ['FDIC certificate', esc(inst.cert)],
      ['RSSD ID', esc(inst.rssd)],
      ['Status', inst.active ? 'Active' : 'Inactive']
    ];
    body.innerHTML = rows.map(function (r) { return '<tr><th scope="row">' + esc(r[0]) + '</th><td>' + r[1] + '</td></tr>'; }).join('');
    $('bgProfileAsOf').textContent = inst.as_of ? 'Financial figures as of ' + fmt.date(inst.as_of) + '.' : '';
  }

  // Newest first. Collapsed view: three most recent events, any merger inside
  // the analysis years, and the founding record (the last row).
  function history(bg) {
    var body = tbody('bgHistoryTable'), list = bg.history || [];
    if (!list.length) { emptyRow(body, 3, 'No FDIC structural history is available for this lender.'); return; }
    var inWindow = {};
    (bg.acquisitions_in_window || []).forEach(function (e) { inWindow[e.date + '|' + e.other_cert] = true; });
    var last = list.length - 1;
    var shown = function (e, i) { return i < 3 || i === last || inWindow[e.date + '|' + e.other_cert]; };
    var hidden = list.filter(function (e, i) { return !shown(e, i); }).length;
    var html = '', toggled = false;
    list.forEach(function (e, i) {
      var vis = shown(e, i);
      if (!vis && !toggled && hidden) {
        html += '<tr class="de-hist-toggle"><td colspan="3"><button type="button" class="btn btn-ghost btn-sm" id="bgHistToggle" aria-expanded="false" data-count="' +
          hidden + '">Show ' + hidden + ' earlier event' + (hidden === 1 ? '' : 's') + '</button></td></tr>';
        toggled = true;
      }
      var detail = e.other_institution
        ? esc(e.other_institution) + (e.other_cert ? ' (FDIC cert ' + esc(e.other_cert) + ')' : '')
        : esc(e.detail || '');
      html += '<tr' + (vis ? '' : ' class="de-hist-hidden" hidden') + '><td class="de-nowrap">' + fmt.date(e.date) +
        '</td><td>' + esc(e.event) + '</td><td>' + detail + '</td></tr>';
    });
    body.innerHTML = html;
    var btn = $('bgHistToggle');
    if (btn) {
      btn.addEventListener('click', function () {
        var open = btn.getAttribute('aria-expanded') !== 'true';
        body.querySelectorAll('tr.de-hist-hidden').forEach(function (r) { r.hidden = !open; });
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        var n = Number(btn.dataset.count);
        btn.textContent = open ? 'Show fewer events' : 'Show ' + n + ' earlier event' + (n === 1 ? '' : 's');
      });
    }
  }

  // 2006 interagency guidance on commercial real estate concentrations: a screen for
  // closer supervisory review, not a limit. fdic.py computes the measure on the
  // guidance's definition (cre_definition 'interagency_2006'). Reports stored before
  // that used a broader measure and keep their old label and caption.
  var CRE_GUIDANCE_URL = 'https://www.fdic.gov/bank-examinations/managing-commercial-real-estate-concentrations';
  var CRE_SCREEN = 300, CONSTRUCTION_SCREEN = 100;
  var FLAG = '&#9650;';

  /** A percentage cell, with the marker when the value is at or above the screen. */
  function screenCell(v, screen) {
    var text = fmt.pct(v);
    if (v === null || v === undefined || Number(v) < screen) return text;
    return text + '<span class="de-flag" title="At or above the ' + screen + '% supervisory screen">' + FLAG + '</span>';
  }

  function financialsCaption(fin, guidance) {
    var base = '<strong>Source:</strong> FDIC Call Report data, year-end for each year analyzed plus the latest quarter. Dollar figures in millions. ';
    if (!guidance) {
      return base + 'Commercial real estate concentration is construction, multifamily and nonfarm nonresidential loans divided by Tier 1 capital plus the allowance for loan losses. ' +
        'It includes owner-occupied nonfarm nonresidential loans, so it runs higher than the measure in the 2006 interagency guidance and is not directly comparable with its 300% screen.';
    }
    var proxy = fin.some(function (f) { return f.cre_capital_basis === 'tier1_plus_allowance'; });
    var met = fin.filter(function (f) { return f.cre_screen_met; }).map(function (f) { return fmt.date(f.report_date); });
    return base + 'Commercial real estate follows the <a href="' + CRE_GUIDANCE_URL + '" target="_blank" rel="noopener">2006 interagency guidance on concentrations</a>: ' +
      'construction and land, multifamily and non-owner-occupied nonfarm nonresidential loans, plus commercial real estate loans not secured by real estate, divided by total risk-based capital. ' +
      FLAG + ' marks 300% or more of capital for commercial real estate, or 100% or more for construction and land loans. ' +
      'Under that guidance, regulators look more closely when commercial real estate is 300% or more of capital and grew 50% or more over the prior 36 months, or when construction and land loans are 100% or more of capital. ' +
      'It is a screen for closer supervisory review, not a limit, and a bank above it has not broken any rule. ' +
      (met.length ? 'Both parts of the commercial real estate screen were met on ' + met.join(', ') + '. ' : '') +
      'Growth compares each date with the same quarter three years earlier and includes loans gained through mergers.' +
      (proxy ? ' For dates when the bank did not report total risk-based capital (banks using the community bank leverage ratio), Tier 1 capital plus the allowance for loan losses stands in.' : '');
  }

  function financials(bg) {
    var fin = bg.financials || [], table = $('bgFinancialsTable'), cap = $('bgFinancialsCaption');
    if (!fin.length) { emptyRow(table.tBodies[0], 2, 'No FDIC Call Report data is available for this lender.'); return; }
    var guidance = fin.every(function (f) { return f.cre_definition === 'interagency_2006'; });
    table.tHead.innerHTML = '<tr><th scope="col">Measure</th>' + fin.map(function (f) { return '<th scope="col" class="num">' + fmt.date(f.report_date) + '</th>'; }).join('') + '</tr>';
    var metrics = [
      ['Total assets ($M)', function (f) { return fmt.millions(f.total_assets_000s); }],
      ['Total deposits ($M)', function (f) { return fmt.millions(f.total_deposits_000s); }],
      ['Gross loans ($M)', function (f) { return fmt.millions(f.gross_loans_000s); }],
      ['Loans to deposits', function (f) { return fmt.pct(f.loans_to_deposits_pct); }],
      ['1-4 family residential share of loans', function (f) { return fmt.pct(f.residential_share_of_loans_pct); }]
    ];
    if (guidance) {
      metrics.push(['Commercial real estate to total risk-based capital', function (f) { return screenCell(f.cre_to_capital_pct, CRE_SCREEN); }]);
      metrics.push(['Commercial real estate growth, prior 36 months', function (f) { return fmt.pct(f.cre_growth_36m_pct); }]);
      metrics.push(['Construction and land loans to total risk-based capital', function (f) { return screenCell(f.construction_to_capital_pct, CONSTRUCTION_SCREEN); }]);
    } else {
      metrics.push(['Commercial real estate to capital', function (f) { return fmt.pct(f.cre_to_capital_pct); }]);
    }
    table.tBodies[0].innerHTML = metrics.map(function (m) {
      return '<tr><th scope="row">' + m[0] + '</th>' + fin.map(function (f) { return '<td class="num">' + m[1](f) + '</td>'; }).join('') + '</tr>';
    }).join('');
    if (cap) cap.innerHTML = financialsCaption(fin, guidance);
  }

  function branches(bg) {
    var body = tbody('bgBranchesTable'), rows = bg.branches || [];
    if (!rows.length) { emptyRow(body, 5, 'No branches are reported for this lender in the FDIC Summary of Deposits.'); return; }
    body.innerHTML = rows.map(function (b) {
      return '<tr><th scope="row">' + esc(b.year) + '</th><td class="num">' + fmt.num(b.branches) + '</td><td class="num">' + fmt.millions(b.deposits_000s) +
        '</td><td class="num">' + fmt.shareOf(b.lmi_tract_branches, b.branches, b.lmi_tract_pct) +
        '</td><td class="num">' + fmt.shareOf(b.minority_tract_branches, b.branches, b.minority_tract_pct) + '</td></tr>';
    }).join('');
  }

  function markets(bg) {
    var m = bg.markets, body = tbody('bgMarketsTable');
    if (!m || !m.rows || !m.rows.length) { emptyRow(body, 5, 'Market-level deposit and lending data is not available for this lender.'); return; }
    // Highlight the market chosen for this report (single-metro reports) so the
    // nationwide table reads as context for it.
    var dl = window.DE_LENDER || {}, dmd = dl.metadata || {};
    var picked = dmd.geography_scope === 'custom' ? (dmd.markets_analyzed || []).map(function (x) { return x.name; }) : [];
    var hit = false;
    body.innerHTML = m.rows.map(function (r) {
      var sel = picked.indexOf(r.market) !== -1;
      if (sel) hit = true;
      return '<tr' + (sel ? ' class="de-selected"' : '') + '><th scope="row">' + esc(r.market) + (sel ? ' <span class="de-muted">(selected for this report)</span>' : '') + '</th><td class="num">' + fmt.num(r.branches) + '</td><td class="num">' + fmt.pct(r.deposit_share_pct) +
        '</td><td class="num">' + fmt.num(r.originations) + '</td><td class="num">' + fmt.pct(r.origination_share_pct) + '</td></tr>';
    }).join('');
    var suppressed = m.rows.every(function (r) { return r.origination_share_pct === null || r.origination_share_pct === undefined; });
    $('bgMarketsCaption').innerHTML = '<strong>Source:</strong> FDIC Summary of Deposits (' + esc(m.sod_year) + ') and HMDA (' + esc(m.hmda_year) + '). ' +
      'Up to 15 markets with the most deposits. Shares are of the bank\'s total deposits and of all its HMDA originations nationwide (every loan purpose, no other filters). ' +
      'Non-metro counties are grouped by state. This table covers the whole bank, not only the geography selected for this report.' +
      (picked.length === 1 ? (hit ? ' The selected market is highlighted.' : ' ' + esc(picked[0]) + ' is not among the bank’s 15 largest deposit markets.') : '') +
      (suppressed ? ' Origination shares are not shown because the bank made fewer than 30 HMDA originations that year.' : '');
  }

  function cra(bg) {
    var body = tbody('bgCraTable'), rows = bg.cra_ratings || [];
    if (!rows.length) {
      emptyRow(body, 5, bg.institution ? 'No CRA exam ratings from 2020 onward were found for this institution.' : 'CRA ratings apply to FDIC-insured banks and savings institutions.');
      return;
    }
    body.innerHTML = rows.map(function (r) {
      var link = r.pdf_url && /^https:\/\//.test(r.pdf_url) ? '<a href="' + esc(r.pdf_url) + '" target="_blank" rel="noopener">Open PDF</a>' : DASH;
      return '<tr><td class="de-nowrap">' + fmt.date(r.exam_date) + '</td><td>' + esc(r.agency_name) + '</td><td>' + esc(r.rating_name) +
        '</td><td>' + esc(r.exam_method_name) + '</td><td>' + link + '</td></tr>';
    }).join('');
  }

  function features(bg) {
    var lf = bg.loan_features, body = $('bgFeaturesBody'), cap = $('bgFeaturesCaption');
    if (!lf || !lf.available) { body.innerHTML = '<p class="app-empty">Loan feature data is not yet available. It will appear here once the HMDA loan features table is built.</p>'; cap.innerHTML = ''; return; }
    if (!lf.has_data) { body.innerHTML = '<p class="app-empty">This lender reported no originations in ' + esc(lf.year) + '.</p>'; cap.innerHTML = ''; return; }
    $('bgFeaturesHeader').textContent = 'Table G: Loan features and application outcomes, ' + lf.year;
    var row = function (label, count, pct, med, pctl) {
      return '<tr><th scope="row">' + esc(label) + '</th><td class="num">' + fmt.num(count) + '</td><td class="num">' + fmt.pct(pct) +
        '</td><td class="num">' + fmt.pct(med) + '</td><td class="num">' + fmt.ordinal(pctl) + '</td></tr>';
    };
    var group = function (label) { return '<tr class="de-group"><th scope="rowgroup" colspan="5">' + esc(label) + '</th></tr>'; };
    var html = '';
    if (bg.purpose_mix && bg.purpose_mix.length) {
      html += group('Loan purpose (share of originations)');
      bg.purpose_mix.forEach(function (p) { html += row(p.label, p.originations, p.pct, null, null); });
    }
    var g = null;
    (lf.features || []).forEach(function (f) {
      if (f.group !== g) { g = f.group; html += group(g + ' (share of originations)'); }
      html += row(f.label, f.count, f.pct, f.peer_median_pct, f.percentile);
    });
    html += group('Application outcomes');
    (lf.outcomes || []).forEach(function (o) { html += row(o.label, o.count, o.pct, o.peer_median_pct, o.percentile); });
    var small = lf.originations < lf.min_base_for_share
      ? note('This lender made ' + fmt.num(lf.originations) + ' originations in ' + esc(lf.year) + '. That is too few for percentages to be meaningful, so the table shows counts only.')
      : (lf.small_lender ? note('This lender made ' + fmt.num(lf.originations) + ' originations in ' + esc(lf.year) + ', fewer than the ' + fmt.num(lf.peer_min_originations) + ' needed for a comparison with other lenders. Shares are shown without a median or percentile.') : '');
    body.innerHTML = small + '<div class="app-table-wrap"><table class="app-table"><colgroup><col style="width:46%"><col style="width:12%"><col style="width:12%"><col style="width:18%"><col style="width:12%"></colgroup>' +
      '<thead><tr><th scope="col">Measure</th><th scope="col" class="num">Count</th><th scope="col" class="num">Share</th><th scope="col" class="num">Median, ' +
      esc((lf.lender_type || 'same-type').toLowerCase()) + ' lenders</th><th scope="col" class="num">Percentile</th></tr></thead><tbody>' + html + '</tbody></table></div>';
    cap.innerHTML = '<strong>Source:</strong> HMDA ' + esc(lf.year) + ', all of this lender\'s originations nationwide (' + fmt.num(lf.originations) + ' originations, ' + fmt.num(lf.applications) +
      ' applications), every loan purpose and property type, not limited to this report\'s filters or geography. Median and percentile compare this lender with the ' + fmt.num(lf.peer_count) +
      ' other lenders of the same HMDA type that made at least ' + fmt.num(lf.peer_min_originations) + ' originations that year' +
      (lf.peer_count_reporting !== undefined ? ', or for fields a partial exemption can cover, the ' + fmt.num(lf.peer_count_reporting) + ' of them with at least ' + fmt.num(lf.peer_min_originations) + ' originations reporting the field' : '') +
      '. A higher percentile means a larger share than most of those lenders. Adjustable rate means an introductory rate period was reported. High rate spread uses the 1.5-point first lien and 3.5-point subordinate lien thresholds. ' +
      'Loan features that lenders under a HMDA partial exemption may report as exempt are shares of originations that reported the field. Lenders below HMDA\'s open-end reporting threshold do not report lines of credit, which is why the median for open-end lending is often zero. ' +
      'To avoid misleading figures from small numbers, shares are not shown when fewer than ' + fmt.num(lf.min_base_for_share) + ' loans are involved, and a percentile is not shown when this lender has fewer than ' +
      fmt.num(lf.min_count_for_percentile) + ' loans with that feature.' + (lf.exempt_originations ? ' ' + fmt.num(lf.exempt_originations) + ' of this lender\'s originations were reported under a partial exemption.' : '');
  }

  function render(bg, lender) {
    if (!bg) return;            // reports built before this section existed
    $('bgSection').hidden = false;
    notices(bg);
    profile(bg, lender || {});
    history(bg);
    financials(bg);
    branches(bg);
    markets(bg);
    cra(bg);
    features(bg);
  }

  root.DELenderBackground = { render: render, fmt: fmt, screenCell: screenCell, financialsCaption: financialsCaption, financials: financials };
})(window);
