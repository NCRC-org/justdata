/**
 * DataExplorer Lender Report, Lender Background (Tier 1). Federal records only:
 * FDIC institution, history and Call Reports; Summary of Deposits; CRA ratings;
 * HMDA loan features. Credit unions get NCUA call report tables instead of the FDIC,
 * Summary of Deposits and CRA tables (lender_background/ncua.py). Small-number suppression is decided on the server
 * (lender_background/records.py); a null value here renders as a dash.
 */
(function (root) {
  'use strict';

  var esc = (root.AppReport && root.AppReport.esc) || function (v) {
    return String(v === null || v === undefined ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  };
  var DASH = '—';

  var fmt = {
    num: function (v) { return (v === null || v === undefined) ? DASH : Number(v).toLocaleString('en-US'); },
    pct: function (v) { return (v === null || v === undefined) ? DASH : Number(v).toFixed(1) + '%'; },
    millions: function (k) { return (k === null || k === undefined) ? DASH : '$' + Math.round(Number(k) / 1000).toLocaleString('en-US'); },
    // NCUA reports whole dollars (FDIC reports thousands). Small credit unions keep one decimal so they do not show as $0.
    dollarsM: function (d) {
      if (d === null || d === undefined) return DASH;
      var m = Number(d) / 1e6;
      return '$' + (Math.abs(m) < 100 ? m.toFixed(1) : Math.round(m).toLocaleString('en-US'));
    },
    yesNo: function (v) { return v === true ? 'Yes' : (v === false ? 'No' : null); },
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
    },
    // Credit union offices: the base is offices with a known tract, so it is always shown.
    shareOfKnown: function (count, base, pct) {
      if (base === null || base === undefined) return DASH;
      return fmt.num(count) + ' of ' + fmt.num(base) + (pct === null || pct === undefined ? '' : ' (' + fmt.pct(pct) + ')');
    }
  };

  // Credit union tables. One definition drives both the page and the Excel sheets, so the labels match.
  // kind 'd' is dollars (page in $M, Excel in whole dollars), 'p' is a percent.
  var CU_FIN_METRICS = [
    { label: 'Total assets', key: 'total_assets_dollars', kind: 'd' },
    { label: 'Shares and deposits', key: 'total_shares_deposits_dollars', kind: 'd' },
    { label: 'Total loans and leases', key: 'total_loans_dollars', kind: 'd' },
    { label: 'First-lien 1-4 family real estate loans', key: 'first_lien_1_4_family_dollars', kind: 'd' },
    { label: 'Loans to shares and deposits', key: 'loans_to_shares_pct', kind: 'p' },
    { label: 'First-lien 1-4 family share of loans', key: 'residential_share_of_loans_pct', kind: 'p' },
    { label: 'Net worth ratio', key: 'net_worth_ratio_pct', kind: 'p' }
  ];
  var CU_FIN_EXTRA = { label: 'Junior-lien 1-4 family real estate loans', key: 'junior_lien_1_4_family_dollars', kind: 'd' };
  var NO_TABLE_KINDS = { mortgage_company: true, credit_union_no_match: true };

  function cuProfileRows(bg) {
    var cu = bg.credit_union || {};
    var mdi = fmt.yesNo(cu.minority_depository_institution);
    return [
      ['Credit union name', cu.name],
      ['Main office', [cu.city, cu.state].filter(Boolean).join(', ')],
      ['Charter type', cu.charter_label],
      ['Chartering and insurance', cu.regulation_text],
      ['Year opened', cu.year_opened],
      ['Low-income designation', fmt.yesNo(cu.low_income_designation) || 'Not reported'],
      ['Minority depository institution', mdi || 'Not reported by NCUA for this record'],
      ['Members', cu.members],
      ['Total assets ($)', cu.total_assets_dollars],
      ['Data as of', cu.as_of],
      ['NCUA charter number', cu.cu_number],
      ['RSSD ID', cu.rssd]
    ];
  }

  // Sheets for the Excel download. Labels match the page; dollars are whole dollars.
  function cuSheets(bg) {
    var sheets = [], cu = bg.credit_union;
    if (!cu) return sheets;
    sheets.push({ name: 'BG-CU Profile', desc: 'Lender Background. Credit union profile from NCUA call report data.',
      data: cuProfileRows(bg).map(function (r) { return { Field: r[0], Value: (r[1] === null || r[1] === undefined) ? '' : r[1] }; }) });
    var metrics = CU_FIN_METRICS.slice(0, 4).concat([CU_FIN_EXTRA], CU_FIN_METRICS.slice(4));
    sheets.push({ name: 'BG-CU Financials', desc: 'Lender Background. Credit union financials from NCUA call reports, year-end for each year analyzed plus the latest cycle. Dollars are whole dollars. First-lien share excludes junior liens.',
      data: (bg.cu_financials || []).map(function (f) {
        var row = { 'Report date': f.report_date };
        metrics.forEach(function (m) { row[m.label + (m.kind === 'd' ? ' ($)' : ' (%)')] = f[m.key]; });
        return row;
      }) });
    sheets.push({ name: 'BG-CU Offices', desc: 'Lender Background. US offices by NCUA cycle, with the share in LMI and majority-minority tracts among offices with a known tract.',
      data: (bg.cu_offices || []).map(function (o) {
        return { 'Cycle date': o.cycle_date, 'US offices': o.offices, 'Offices with no tract': o.offices_no_tract,
          'Offices outside the US (not counted)': o.offices_outside_us,
          'Offices in LMI tracts': o.lmi_offices, 'Offices with known LMI status': o.lmi_known, 'Share in LMI tracts (%)': o.lmi_pct,
          'Offices in majority-minority tracts': o.minority_offices, 'Offices with known minority status': o.minority_known,
          'Share in majority-minority tracts (%)': o.minority_pct };
      }) });
    var m = bg.cu_markets;
    sheets.push({ name: 'BG-CU Offices vs Lending', desc: 'Lender Background. The credit union’s markets with the most offices (not deposits), with office share and loan share.',
      data: ((m && m.rows) || []).map(function (r) {
        return { 'Market': r.market, 'Offices': r.offices, 'Share of offices (%)': r.office_share_pct,
          'HMDA originations': r.originations, 'Share of originations (%)': r.origination_share_pct };
      }) });
    sheets.push({ name: 'BG-Not Available', desc: 'Lender Background. Tables that cannot be shown for a credit union, and why.',
      data: (bg.not_available || []).map(function (n) { return { Topic: n.topic, Note: n.text }; }) });
    return sheets;
  }


  function $(id) { return document.getElementById(id); }
  function tbody(id) { return document.querySelector('#' + id + ' tbody'); }
  function emptyRow(body, cols, text) { body.innerHTML = '<tr><td colspan="' + cols + '" class="app-empty">' + esc(text) + '</td></tr>'; }
  function note(text, caution) { return '<div class="app-note' + (caution ? ' app-note--caution' : '') + '">' + text + '</div>'; }

  function notices(bg) {
    var out = [];
    if (bg.error) out.push(note(esc(bg.error), true));
    if (bg.kind_note) out.push(note(esc(bg.kind_note)));
    if (bg.not_fdic_insured) {
      out.push(note('No FDIC institution record was found for this lender, so the FDIC tables (A through F) cannot be shown. The loan features below come from HMDA.'));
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
    $('bgCuUnavailable').innerHTML = (bg.not_available && bg.not_available.length)
      ? note('<strong>Not available for credit unions.</strong> ' + bg.not_available.map(function (n) { return '<strong>' + esc(n.topic) + '.</strong> ' + esc(n.text); }).join(' '))
      : '';
  }

  // Keep the bank wording from the template so the credit union view can swap it and a rerender can restore it.
  function setText(id, text, html) {
    var el = $(id);
    if (!el) return;
    if (el.dataset.bank === undefined) el.dataset.bank = el.innerHTML;
    if (text === null) { el.innerHTML = el.dataset.bank; return; }
    if (html) el.innerHTML = text; else el.textContent = text;
  }
  function show(id, on) { var el = $(id); if (el) el.hidden = !on; }
  function setHead(id, cols) {
    var el = $(id);
    if (!el) return;
    if (el.dataset.bank === undefined) el.dataset.bank = el.innerHTML;
    el.innerHTML = cols === null ? el.dataset.bank
      : '<tr>' + cols.map(function (c, i) { return '<th scope="col"' + (i ? ' class="num"' : '') + '>' + esc(c) + '</th>'; }).join('') + '</tr>';
  }

  // Which blocks and wording apply to this lender: bank (default), credit union, or no tables.
  function layout(bg) {
    var kind = bg.lender_kind || 'bank', cu = kind === 'credit_union', none = !!NO_TABLE_KINDS[kind];
    show('bgBlockProfile', !none);
    show('bgBlockHistory', !cu && !none);
    show('bgBlockFinancials', !none);
    show('bgBlockBranches', !none);
    show('bgBlockMarkets', !none);
    show('bgBlockCra', !cu && !none);
    setText('bgIntro', cu ? 'These tables describe the whole credit union, not only the geography selected for this report. Facts drawn from federal records: NCUA call report data and HMDA. Credit unions are not covered by the Community Reinvestment Act, so there is no CRA table. The source for each table is listed beneath it.'
      : (none ? 'This section describes the whole institution, not only the geography selected for this report. Facts are drawn from federal records. The source for each table is listed beneath it.' : null));
    setText('bgTitleProfile', cu ? 'Table A: Credit union profile' : null);
    setText('bgTitleFinancials', cu ? 'Table B: Financial condition' : null);
    setText('bgTitleBranches', cu ? 'Table C: Offices' : null);
    setText('bgTitleMarkets', cu ? 'Table D: Offices and lending by market' : null);
    setHead('bgBranchesHead', cu ? ['Cycle date', 'US offices', 'Offices with no tract', 'In LMI tracts', 'In majority-minority tracts'] : null);
    setHead('bgMarketsHead', cu ? ['Market', 'Offices', 'Share of offices', 'HMDA originations', 'Share of originations'] : null);
    return { cu: cu, none: none, featuresLetter: cu ? 'E' : (none ? 'A' : 'G') };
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

  function features(bg, letter) {
    letter = letter || 'G';
    $('bgFeaturesHeader').textContent = 'Table ' + letter + ': Loan features and application outcomes';
    var lf = bg.loan_features, body = $('bgFeaturesBody'), cap = $('bgFeaturesCaption');
    if (!lf || !lf.available) { body.innerHTML = '<p class="app-empty">Loan feature data is not yet available. It will appear here once the HMDA loan features table is built.</p>'; cap.innerHTML = ''; return; }
    if (!lf.has_data) { body.innerHTML = '<p class="app-empty">This lender reported no originations in ' + esc(lf.year) + '.</p>'; cap.innerHTML = ''; return; }
    $('bgFeaturesHeader').textContent = 'Table ' + letter + ': Loan features and application outcomes, ' + lf.year;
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
      ? note('This lender made ' + fmt.num(lf.originations) + ' originations in ' + esc(lf.year) + '. That is too few for origination percentages to be meaningful, so the table shows counts for them. Application outcome rates are shown only when they rest on at least ' + fmt.num(lf.min_base_for_share) + ' applications.')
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
      'To avoid misleading figures from small numbers, a share is shown only when it is a share of at least ' + fmt.num(lf.min_base_for_share) + ' of this lender\'s loans (all its originations, or for an exemptable field the originations that reported it), so a feature with only a few loans can still show a small share. A percentile is not shown when this lender has fewer than ' +
      fmt.num(lf.min_count_for_percentile) + ' loans with that feature.' + (lf.exempt_originations ? ' ' + fmt.num(lf.exempt_originations) + ' of this lender\'s originations were reported under a partial exemption.' : '');
  }

  function cuProfile(bg) {
    var body = tbody('bgProfileTable'), cu = bg.credit_union || {};
    var fmtValue = { 'Members': fmt.num, 'Year opened': function (v) { return v ? esc(v) : DASH; },
      'Total assets ($)': function (v) { return v === null || v === undefined ? DASH : fmt.dollarsM(v) + ' million'; },
      'Data as of': fmt.date };
    body.innerHTML = cuProfileRows(bg).map(function (r) {
      var f = fmtValue[r[0]];
      var value = f ? f(r[1]) : (r[1] === null || r[1] === undefined || r[1] === '' ? DASH : esc(r[1]));
      return '<tr><th scope="row">' + esc(r[0] === 'Total assets ($)' ? 'Total assets' : r[0]) + '</th><td>' + value + '</td></tr>';
    }).join('');
    setText('bgProfileCaption', '<strong>Source:</strong> NCUA call report data, most recent cycle loaded for this credit union (' + fmt.date(cu.as_of) +
      '). Members and total assets are as of that date. Minority depository institution status appears in NCUA records from 2022.', true);
  }

  function cuFinancials(bg) {
    var fin = bg.cu_financials || [], table = $('bgFinancialsTable');
    if (!fin.length) { table.tHead.innerHTML = ''; emptyRow(table.tBodies[0], 2, 'No NCUA call report financials are available for this credit union.'); return; }
    table.tHead.innerHTML = '<tr><th scope="col">Measure</th>' + fin.map(function (f) { return '<th scope="col" class="num">' + fmt.date(f.report_date) + '</th>'; }).join('') + '</tr>';
    table.tBodies[0].innerHTML = CU_FIN_METRICS.map(function (m) {
      var label = m.label + (m.kind === 'd' ? ' ($M)' : '');
      return '<tr><th scope="row">' + esc(label) + '</th>' + fin.map(function (f) {
        return '<td class="num">' + (m.kind === 'd' ? fmt.dollarsM(f[m.key]) : fmt.pct(f[m.key])) + '</td>'; }).join('') + '</tr>';
    }).join('');
    var dates = fin.map(function (f) { return fmt.date(f.report_date); });
    setText('bgFinancialsCaption', '<strong>Source:</strong> NCUA call report data for the dates shown (' + dates.join('; ') + '): year-end for each year analyzed plus the latest cycle loaded. ' +
      'NCUA reports whole dollars; dollar figures here are in millions. Shares and deposits are NCUA’s total shares and deposits (member share accounts and certificates). ' +
      'Loans to shares and deposits is total loans and leases divided by shares and deposits. First-lien 1-4 family share of loans counts first-lien 1-4 family real estate loans only. ' +
      'Junior liens (second mortgages and home equity loans) are not included, and the Excel download lists them separately. ' +
      'Net worth ratio is NCUA’s net worth as a share of total assets.', true);
  }

  function cuOffices(bg) {
    var body = tbody('bgBranchesTable'), rows = bg.cu_offices || [];
    if (!rows.length) { emptyRow(body, 5, 'No offices are reported for this credit union in NCUA call report data.'); return; }
    body.innerHTML = rows.map(function (o) {
      var has = o.tract_data_available;
      return '<tr><th scope="row">' + fmt.date(o.cycle_date) + '</th><td class="num">' + fmt.num(o.offices) + '</td><td class="num">' + fmt.num(o.offices_no_tract) +
        '</td><td class="num">' + (has ? fmt.shareOfKnown(o.lmi_offices, o.lmi_known, o.lmi_pct) : DASH) +
        '</td><td class="num">' + (has ? fmt.shareOfKnown(o.minority_offices, o.minority_known, o.minority_pct) : DASH) + '</td></tr>';
    }).join('');
    var last = rows[rows.length - 1], abroad = last.offices_outside_us;
    setText('bgBranchesCaption', '<strong>Source:</strong> NCUA call report office data for the dates shown, with census tracts from NCRC’s geocoding of each office address. ' +
      'Offices are all US offices NCUA lists for this credit union: the main office, branch offices and other corporate offices.' +
      (abroad ? ' Offices outside the US are not counted (' + fmt.num(abroad) + ' at the latest cycle).' : '') +
      ' LMI shares are among offices in tracts with a known income class; majority-minority shares are among offices with a known tract. Each cell reads offices in that kind of tract, then the offices in its base. Offices with no tract are shown and left out of both. ' +
      'LMI tracts are census tracts with median family income below 80% of the area median. Majority-minority tracts are census tracts where minority residents make up a majority of the population. ' +
      'Tracts are classified with the FFIEC census tract file for the cycle year. The bank table uses the same definitions, but its shares come from tract flags stored on NCRC\u2019s Summary of Deposits table, so the two tables may not classify every tract identically. Percentages are shown only when 10 or more offices are in the base.' +
      (rows.some(function (o) { return !o.tract_data_available; }) ? ' A dash means tract income data is not available for that year.' : ''), true);
  }

  function cuMarkets(bg) {
    var m = bg.cu_markets, body = tbody('bgMarketsTable');
    if (!m || !m.rows || !m.rows.length) { emptyRow(body, 5, 'Market-level office and lending data is not available for this credit union.'); return; }
    var dl = window.DE_LENDER || {}, dmd = dl.metadata || {};
    var picked = dmd.geography_scope === 'custom' ? (dmd.markets_analyzed || []).map(function (x) { return x.name; }) : [];
    var hit = false;
    body.innerHTML = m.rows.map(function (r) {
      var sel = picked.indexOf(r.market) !== -1;
      if (sel) hit = true;
      return '<tr' + (sel ? ' class="de-selected"' : '') + '><th scope="row">' + esc(r.market) + (sel ? ' <span class="de-muted">(selected for this report)</span>' : '') + '</th><td class="num">' + fmt.num(r.offices) + '</td><td class="num">' + fmt.pct(r.office_share_pct) +
        '</td><td class="num">' + fmt.num(r.originations) + '</td><td class="num">' + fmt.pct(r.origination_share_pct) + '</td></tr>';
    }).join('');
    var orig = m.rows.every(function (r) { return r.origination_share_pct === null || r.origination_share_pct === undefined; });
    var offs = m.rows.every(function (r) { return r.office_share_pct === null || r.office_share_pct === undefined; });
    $('bgMarketsCaption').innerHTML = '<strong>Source:</strong> NCUA call report office data (' + fmt.date(m.cycle_date) + ') and HMDA (' + esc(m.hmda_year) + '). ' +
      'NCUA does not report deposits by office, so this table compares offices, not deposits, with lending. ' +
      'Up to 15 markets with the most offices. Shares are of the credit union’s US offices and of all its HMDA originations nationwide (every loan purpose, no other filters). ' +
      'Non-metro counties are grouped by state. This table covers the whole credit union, not only the geography selected for this report.' +
      (picked.length === 1 ? (hit ? ' The selected market is highlighted.' : ' ' + esc(picked[0]) + ' is not among the credit union’s 15 largest office markets.') : '') +
      (offs ? ' Office shares are not shown because the credit union has fewer than 10 US offices.' : '') +
      (orig ? ' Origination shares are not shown because the credit union made fewer than 30 HMDA originations that year.' : '');
  }

  function render(bg, lender) {
    if (!bg) return;            // reports built before this section existed
    $('bgSection').hidden = false;
    var mode = layout(bg);
    notices(bg);
    if (mode.cu) {
      cuProfile(bg);
      cuFinancials(bg);
      cuOffices(bg);
      cuMarkets(bg);
    } else if (!mode.none) {
      profile(bg, lender || {});
      history(bg);
      financials(bg);
      branches(bg);
      markets(bg);
      cra(bg);
    }
    features(bg, mode.featuresLetter);
  }

  root.DELenderBackground = { render: render, fmt: fmt, screenCell: screenCell, financialsCaption: financialsCaption, financials: financials, cuSheets: cuSheets };
  if (typeof module !== 'undefined' && module.exports) module.exports = root.DELenderBackground;
})(typeof window !== 'undefined' ? window : this);
