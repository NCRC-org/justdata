"""LendSight's PowerPoint export (Jay, 2026-12-10): which slides a report gets,
the size rules, place labels, no AI text, the same notes every time, and the
/download route."""

import copy

import pytest

pytest.importorskip('pptx')

from justdata.apps.lendsight.pptx_slides import deck_spec
from justdata.shared.reporting.pptx import build_deck
from justdata.shared.reporting.pptx import theme as T
from tests.shared.pptx_checks import SENTINEL, check_deck, notes_of, open_deck, xml_text
from tests.shared.test_narrative_apps import LS_YEARS, _ls_table, lendsight_report, ls_comparison

CENSUS = {'time_periods': {'acs': {'data_year': '2024 (ACS 5-year estimates)', 'demographics': {
    'white_percentage': 50.0, 'black_percentage': 17.0, 'hispanic_percentage': 26.0, 'asian_percentage': 4.5,
    'multi_racial_percentage': 2.0, 'native_american_percentage': 0.3, 'hopi_percentage': 0.1}}}}


def result(county='Hillsborough County, Florida', counties=None, report=None):
    counties = counties or [county]
    return {
        'report_data': report if report is not None else lendsight_report(),
        'metadata': {'counties': counties, 'years': LS_YEARS, 'loan_purpose': ['purchase'],
                     'generated_at': '2026-12-10T14:00:00+00:00',
                     'census_data': {counties[0]: CENSUS} if len(counties) == 1 else {}},
        'ai_insights': {k: SENTINEL for k in ('overview', 'key_findings', 'demographic_overview_discussion',
                                              'income_borrowers_discussion', 'comparison_discussion',
                                              'top_lenders_detailed_discussion', 'market_concentration_discussion')},
    }


def build_pptx(r):
    return build_deck(deck_spec(r))


def keys(spec):
    return [s.key for s in spec.slides]


ALL = ['race', 'loans_by_year', 'lmi_borrowers', 'lmi_tracts', 'mmct', 'comparison', 'top_lenders', 'hhi']


def test_metro_county_gets_every_slide_within_the_limits():
    spec = deck_spec(result())
    assert keys(spec) == ALL and spec.left_out == []
    for s in spec.slides:
        assert len(s.title) <= T.TITLE_MAX and len(s.subtitle) <= T.SUBTITLE_MAX and len(s.source) <= T.SOURCE_MAX
        assert s.subtitle.startswith('Hillsborough County, FL | ')
        assert 'Florida' not in s.title and 'Hillsborough' not in s.title
    cmp = next(s for s in spec.slides if s.key == 'comparison')
    assert [x.name for x in cmp.chart.series] == ['County', 'Metro', 'Florida', 'National']
    assert spec.slides[0].subtitle == 'Hillsborough County, FL | 2024 | Home purchase loans'
    assert spec.slides[1].subtitle == 'Hillsborough County, FL | 2020 to 2024 | Home purchase loans'


def test_dc_has_no_state_and_reads_washington_dc():
    report = lendsight_report()
    report.update(ls_comparison())
    for row in report['comparison']:
        row.pop('State (2024)', None)
    report['comparison_info'] = dict(report['comparison_info'], dc=True)
    spec = deck_spec(result('District of Columbia, District of Columbia', report=report))
    assert all(s.subtitle.startswith('Washington, DC | ') for s in spec.slides)
    assert spec.cover_title == 'Home lending in Washington, DC'
    cmp = next(s for s in spec.slides if s.key == 'comparison')
    assert [x.name for x in cmp.chart.series] == ['DC', 'Metro', 'National']
    hhi = next(s for s in spec.slides if s.key == 'hhi')
    assert [x.name for x in hhi.chart.series if not x.reference] == ['Washington, DC']


def test_county_outside_any_metro_has_no_metro_series():
    report = lendsight_report()
    report.update(ls_comparison(metro=False))
    spec = deck_spec(result(report=report))
    cmp = next(s for s in spec.slides if s.key == 'comparison')
    assert [x.name for x in cmp.chart.series] == ['County', 'Florida', 'National']


def test_small_county_leaves_out_share_slides_and_lists_them():
    report = lendsight_report()
    small = ('Total Loans', ['12', '13', '18', '21', '14'], '', '+16.7%')
    report['demographic_overview'] = _ls_table([small, ('Black', ['8.0%'] * 5, '17.0%', '0.0pp')])
    report['income_borrowers'] = _ls_table([small, ('Low to Moderate Income Borrowers', ['30.0%'] * 5, '40.0%', '')])
    report['income_tracts'] = _ls_table([small, ('Low to Moderate Income Census Tracts', ['20.0%'] * 5, '25.0%', '')])
    report['minority_tracts'] = _ls_table([small, ('Majority Minority Census Tracts', ['30.0%'] * 5, '45.0%', '')])
    for k in ('comparison', 'comparison_info'):
        report.pop(k, None)
    spec = deck_spec(result('McDowell County, West Virginia', report=report))
    assert keys(spec) == ['loans_by_year']
    left = dict(spec.left_out)
    assert left['Home loans to LMI borrowers'] == 'fewer than 30 loans in 2024'
    assert 'Top mortgage lenders' in left and 'Market concentration (HHI)' in left
    prs, _ = open_deck(build_pptx(result('McDowell County, West Virginia', report=report)))
    methods = list(prs.slides)[-1]
    assert 'left out' in methods.shapes[-1].text_frame.text or 'left out' in notes_of(prs)[-1]


def test_three_counties_skip_the_comparison_and_shorten_the_subtitle():
    counties = ['Hinds County, Mississippi', 'Madison County, Mississippi', 'Rankin County, Mississippi']
    spec = deck_spec(result(counties=counties))
    assert 'comparison' not in keys(spec)
    assert all(s.subtitle.startswith('3 counties in MS | ') for s in spec.slides)
    assert 'Hinds County, MS, Madison County, MS and Rankin County, MS' in ' '.join(
        ' '.join(lines) for _, lines in spec.cover_notes)


def test_read_back_matches_the_spec_and_the_size_rules():
    r = result()
    check_deck(build_pptx(r), deck_spec(r))


def test_dc_read_back():
    report = lendsight_report()
    for row in report['comparison']:
        row.pop('State (2024)', None)
    r = result('District of Columbia, District of Columbia', report=report)
    prs = check_deck(build_pptx(r), deck_spec(r))
    names = [sr.name for sl in prs.slides for sh in sl.shapes if sh.has_chart for sr in sh.chart.plots[0].series]
    assert 'Florida' not in names and 'State' not in names


def test_no_ai_text_anywhere_and_the_same_notes_every_time():
    r = result()
    _, data = open_deck(build_pptx(r))
    assert SENTINEL not in xml_text(data)
    first = notes_of(open_deck(build_pptx(copy.deepcopy(r)))[0])
    second = notes_of(open_deck(build_pptx(copy.deepcopy(r)))[0])
    assert first == second and all(first)
    assert any('What this shows' in n for n in first) and all('Source' in n for n in first[1:-1])


# ---- the route ---------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    from justdata.main.app import create_app
    import justdata.apps.lendsight.blueprint as bp
    stored = result()
    stored['narratives_pending'] = True          # PowerPoint does not wait for them
    monkeypatch.setattr(bp, 'get_analysis_result_by_job_id', lambda job_id: stored)
    app = create_app()
    app.config['TESTING'] = True
    c = app.test_client()

    def login(user_type):
        with c.session_transaction() as s:
            s['user_type'] = user_type
            s['firebase_user'] = {'uid': 't', 'email': 't@example.org', 'email_verified': True}
    c.login = login
    return c


@pytest.mark.parametrize('fmt', ['powerpoint', 'pptx'])
def test_download_powerpoint(client, fmt):
    client.login('staff')
    resp = client.get(f'/lendsight/download?format={fmt}&job_id=x')
    assert resp.status_code == 200
    assert resp.mimetype == T.PPTX_MIME
    disposition = resp.headers['Content-Disposition']
    assert 'LendSight_Hillsborough_County_FL_' in disposition and disposition.endswith('.pptx')
    assert resp.data[:2] == b'PK'


@pytest.mark.parametrize('fmt', ['powerpoint', 'pptx'])
def test_a_role_without_powerpoint_is_refused(client, monkeypatch, fmt):
    """Testers export Excel and PDF only (FEATURE_PERMISSIONS); the app gate
    passes and export_gate refuses the PowerPoint."""
    import justdata.apps.lendsight.blueprint as bp
    from justdata.main.auth import FEATURE_PERMISSIONS
    monkeypatch.setattr(bp, 'get_user_permissions', lambda: FEATURE_PERMISSIONS['public_registered'])
    client.login('staff')
    resp = client.get(f'/lendsight/download?format={fmt}&job_id=x')
    assert resp.status_code == 403 and 'not available' in resp.get_json()['error']


# ---- the race and ethnicity disclosure is on the slide face (Jay, 2026-12-12) -------------------

DISCLOSURE = ('Shares are of loans with race and ethnicity data. 8.8% of loans (721) in 2024 have none and are '
              'excluded.')


def _with_race_rows():
    r = result()
    r['report_data']['race_disclosure'] = {'rows': [
        {'year': 2023, 'total_loans': 8000, 'loans_with_race_data': 7300, 'available': True},
        {'year': 2024, 'total_loans': 8210, 'loans_with_race_data': 7489, 'available': True}], 'text': ''}
    return r


def _face_text(slide):
    """Every piece of text drawn on the slide (not the notes), by shape name."""
    return {sh.name: sh.text_frame.text for sh in slide.shapes if sh.has_text_frame}


def test_race_and_top_lender_slides_print_the_disclosure_on_the_slide_with_the_latest_year_figures():
    r = _with_race_rows()
    spec = deck_spec(r)
    prs = check_deck(build_pptx(r), spec)
    slides = list(prs.slides)
    by_key = dict(zip(keys(spec), slides[1:-1]))
    for key in ('race', 'top_lenders'):
        face = _face_text(by_key[key])
        assert face.get('Disclosure') == DISCLOSURE, (key, face)
        assert face['Source'] == next(s for s in spec.slides if s.key == key).source   # Source line unchanged
    # The other slides carry none.
    for key in set(keys(spec)) - {'race', 'top_lenders'}:
        assert 'Disclosure' not in _face_text(by_key[key])
    # The slide covers the latest year only: the 2023 figure is not used.
    assert '700' not in _face_text(by_key['race'])['Disclosure']


def test_disclosure_is_readable_inside_the_slide_and_the_chart_keeps_its_size():
    from pptx.util import Emu, Pt
    r = _with_race_rows()
    prs, _ = open_deck(build_pptx(r))
    spec = deck_spec(r)
    base_chart = None
    for slide, s in zip(list(prs.slides)[1:-1], spec.slides):
        chart = next(sh for sh in slide.shapes if sh.has_chart)
        box = (chart.left, chart.top, chart.width, chart.height)
        base_chart = base_chart or box
        assert box == base_chart, f'{s.key}: the chart was moved or resized'
        if s.key in ('race', 'top_lenders'):
            d = next(sh for sh in slide.shapes if sh.name == 'Disclosure')
            assert all(run.font.size >= Pt(T.SOURCE_PT) for p in d.text_frame.paragraphs for run in p.runs)
            assert Emu(d.top + d.height).inches <= T.SLIDE_H + 1e-6      # inside the slide
            mark = next(sh for sh in slide.shapes if sh.name == T.MARK_NAME)
            assert d.left + d.width <= mark.left                         # clear of the NCRC mark


def test_a_report_without_a_stored_count_prints_the_rule_with_no_invented_figure():
    spec = deck_spec(result())
    for s in spec.slides:
        if s.key in ('race', 'top_lenders'):
            assert s.disclosure == 'Shares are of loans with race and ethnicity data. Loans with none are excluded.'
        else:
            assert s.disclosure == ''


def test_the_disclosure_stays_in_the_notes_too():
    r = _with_race_rows()
    prs, _ = open_deck(build_pptx(r))
    notes = notes_of(prs)
    spec = deck_spec(r)
    for key in ('race', 'top_lenders'):
        assert DISCLOSURE in notes[1 + keys(spec).index(key)]
