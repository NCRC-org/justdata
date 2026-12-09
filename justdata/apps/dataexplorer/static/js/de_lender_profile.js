/**
 * Table A of the Lender Background: one "Lender profile" layout for every lender type.
 *
 * Shared rows first, from records that exist for every HMDA lender (server: lender_background/profile.py):
 *   legal name and headquarters (GLEIF), parent company, HMDA originations and applications with the
 *   national rank, LEI.
 * Then only the rows a real source reports for this type:
 *   bank: the FDIC institution record; credit union: the NCUA record; mortgage company: nothing more.
 * No stand-ins are made up for a type that has no such record (NCRC, 2026-12-09).
 *
 * Loaded before de_lender_background.js, which calls DELenderProfile.render(bg, lender, helpers).
 */
(function (root) {
  'use strict';

  var TYPE_LABELS = { 'bank or affiliate': 'Bank', 'credit union': 'Credit union', 'mortgage company': 'Mortgage company' };

  function typeLabel(t) {
    var s = String(t || '').trim();
    return TYPE_LABELS[s.toLowerCase()] || s || null;
  }

  function place(city, state) {
    return [city, state].filter(Boolean).join(', ') || null;
  }

  function ordinal(n) {
    var s = ['th', 'st', 'nd', 'rd'], v = n % 100;
    return Number(n).toLocaleString('en-US') + (s[(v - 20) % 10] || s[v] || s[0]);
  }

  /**
   * Rows as [label, html]. h: { esc, fmt, DASH } from de_lender_background.js.
   * kind: 'bank' | 'credit_union' | 'mortgage_company' | 'credit_union_no_match'.
   */
  function rows(bg, lender, h) {
    var p = bg.profile || {}, esc = h.esc, fmt = h.fmt, DASH = h.DASH;
    var kind = bg.lender_kind || 'bank', inst = bg.institution, cu = bg.credit_union;
    var out = [];
    var text = function (v) { return v === null || v === undefined || v === '' ? DASH : esc(v); };

    // Legal name. When the LEI reported to HMDA is registered in GLEIF to another entity,
    // the HMDA name is shown and the mismatch is stated, never the other entity's facts.
    // GLEIF legal name; without one, the regulator's record (FDIC or NCUA), then the HMDA filer name.
    var name = p.legal_name || (kind === 'bank' && inst && inst.name) || (kind === 'credit_union' && cu && cu.name) || p.hmda_name || lender.name;
    var nameHtml = text(name);
    if (p.gleif_mismatch) {
      nameHtml += '<br><span class="app-caption">The LEI this lender reported to HMDA is registered in GLEIF to a different entity' +
        (p.gleif_other_name ? ' (' + esc(p.gleif_other_name) + ')' : '') + ', so GLEIF facts are not shown.</span>';
    }
    out.push(['Legal name', nameHtml]);
    out.push(['Lender type', text(typeLabel(p.type_name || lender.type_name || lender.type))]);

    // Headquarters: the institution's own regulator record when there is one, else GLEIF, else HMDA.
    var hq = kind === 'bank' && inst ? place(inst.city, inst.state)
      : kind === 'credit_union' && cu ? place(cu.city, cu.state)
      : place(p.hq_city, p.hq_state) || place(p.hmda_city, p.hmda_state);
    out.push([kind === 'credit_union' ? 'Main office' : 'Headquarters', text(hq)]);

    // Parent: FDIC holding company for banks (the regulator's record); GLEIF otherwise.
    var parent = kind === 'bank' && inst && inst.holding_company ? inst.holding_company : p.parent_name;
    out.push(['Parent company', parent ? esc(parent) : 'None reported']);
    if (p.ultimate_parent_name) out.push(['Top-tier parent', esc(p.ultimate_parent_name)]);

    var a = p.hmda;
    if (a) {
      out.push(['HMDA originations, ' + a.year, fmt.num(a.originations) +
        (a.national_rank ? ' <span class="de-muted">(' + ordinal(a.national_rank) + ' of ' + fmt.num(a.lenders_ranked) + ' lenders nationally)</span>' : '')]);
      out.push(['HMDA applications, ' + a.year, fmt.num(a.applications)]);
    }
    out.push(['LEI', text(p.lei || lender.lei)]);

    if (kind === 'bank' && inst) {
      out.push(['Established', fmt.date(inst.established)]);
      out.push(['FDIC insured since', fmt.date(inst.insured_since)]);
      out.push(['Charter', text(inst.bank_class_label)]);
      out.push(['Primary federal regulator', text(inst.regulator_label)]);
      out.push(['Total assets', inst.total_assets_000s ? fmt.millions(inst.total_assets_000s) + ' million' : DASH]);
      out.push(['Total deposits', inst.total_deposits_000s ? fmt.millions(inst.total_deposits_000s) + ' million' : DASH]);
      out.push(['Domestic offices', fmt.num(inst.domestic_offices)]);
      out.push(['FDIC certificate', text(inst.cert)]);
      out.push(['RSSD ID', text(inst.rssd)]);
      out.push(['Status', inst.active ? 'Active' : 'Inactive']);
    } else if (kind === 'credit_union' && cu) {
      out.push(['Charter type', text(cu.charter_label)]);
      out.push(['Chartering and insurance', text(cu.regulation_text)]);
      out.push(['Year opened', text(cu.year_opened)]);
      out.push(['Low-income designation', esc(fmt.yesNo(cu.low_income_designation) || 'Not reported')]);
      out.push(['Minority depository institution', esc(fmt.yesNo(cu.minority_depository_institution) || 'Not reported by NCUA for this record')]);
      out.push(['Members', fmt.num(cu.members)]);
      out.push(['Total assets', cu.total_assets_dollars === null || cu.total_assets_dollars === undefined ? DASH : fmt.dollarsM(cu.total_assets_dollars) + ' million']);
      out.push(['NCUA data as of', fmt.date(cu.as_of)]);
      out.push(['NCUA charter number', text(cu.cu_number)]);
      out.push(['RSSD ID', text(cu.rssd)]);
    } else if (p.rssd) {
      out.push(['RSSD ID', esc(p.rssd)]);
    }
    return out;
  }

  function caption(bg, h) {
    var p = bg.profile || {}, kind = bg.lender_kind || 'bank', a = p.hmda, fmt = h.fmt;
    var parts = [];
    if (p.gleif_matched) {
      parts.push('GLEIF legal entity record (legal name' + (kind === 'bank' || kind === 'credit_union' ? '' : ', headquarters') +
        (kind === 'bank' && bg.institution && bg.institution.holding_company ? '' : ', parent company') + ')');
    }
    if (a) parts.push('HMDA ' + a.year + ' (originations, applications, and rank among the ' + fmt.num(a.lenders_ranked) + ' lenders that made at least one origination)');
    if (kind === 'bank' && bg.institution) {
      parts.push('FDIC BankFind Suite institution record (headquarters, holding company and the rows from Established down' +
        (bg.institution.as_of ? '; financial figures as of ' + fmt.date(bg.institution.as_of) : '') + ')');
    } else if (kind === 'credit_union' && bg.credit_union) {
      parts.push('NCUA call report data, most recent cycle loaded for this credit union (main office and the rows from Charter type down; members and assets as of ' +
        fmt.date(bg.credit_union.as_of) + '). Minority depository institution status appears in NCUA records from 2022');
    }
    return '<strong>Source:</strong> ' + parts.join('; ') + '.';
  }

  /** Fill #bgProfileTable and #bgProfileCaption. h: { esc, fmt, DASH, $, tbody } from de_lender_background.js. */
  function render(bg, lender, h) {
    var body = h.tbody('bgProfileTable');
    if (!body) return;
    body.innerHTML = rows(bg, lender || {}, h).map(function (r) {
      return '<tr><th scope="row">' + h.esc(r[0]) + '</th><td>' + r[1] + '</td></tr>';
    }).join('');
    var cap = h.$('bgProfileCaption');
    if (cap) cap.innerHTML = caption(bg, h);
  }

  root.DELenderProfile = { render: render, rows: rows, caption: caption, typeLabel: typeLabel, ordinal: ordinal };
  if (typeof module !== 'undefined' && module.exports) module.exports = root.DELenderProfile;
})(typeof window !== 'undefined' ? window : this);
