"""The shared PowerPoint module (justdata/shared/reporting/pptx), the export
permission and the Download PowerPoint button (Jay, 2026-12-10)."""

import re

import pytest

pytest.importorskip('pptx')

from justdata.main.auth import FEATURE_PERMISSIONS
from justdata.main.auth.export_gate import export_refusal, formats_needed
from justdata.shared.reporting.pptx import theme as T
from justdata.shared.reporting.pptx.charts import nice_axis
from justdata.shared.reporting.pptx.deck import build, methods_bullets
from justdata.shared.reporting.pptx.places import describe
from justdata.shared.reporting.pptx.shared_slides import Context, hhi, short_name
from justdata.shared.reporting.pptx.spec import (Chart, DeckSpec, Series, SlideSpec, SpecError, mid,
                                                 pct, subtitle)
from justdata.shared.web.app_page import report_exports
from tests.shared.pptx_checks import check_deck


def _slide(**kw):
    base = dict(key='k', title='Home loans by year', subtitle='Place | 2021 to 2025', source='Source: HMDA.',
                chart=Chart('column', ['2024'], [Series('Loans', [1])]), alt='alt', notes=[('Source', ['x'])])
    base.update(kw)
    return SlideSpec(**base)


def test_powerpoint_permission_and_pptx_alias():
    assert formats_needed('pptx') == ('powerpoint',)
    member, tester = FEATURE_PERMISSIONS['member'], FEATURE_PERMISSIONS['tester']
    assert export_refusal(member, 'powerpoint') is None and export_refusal(member, 'pptx') is None
    assert export_refusal(tester, 'powerpoint') is None and export_refusal(tester, 'pptx') is None
    assert export_refusal(FEATURE_PERMISSIONS['public_registered'], 'pptx')


def test_button_shows_only_for_roles_that_may_take_it():
    assert report_exports(FEATURE_PERMISSIONS['member']) == ('xlsx', 'pdf', 'pptx')
    assert report_exports(FEATURE_PERMISSIONS['staff']) == ('xlsx', 'pdf', 'pptx')
    assert report_exports(FEATURE_PERMISSIONS['tester']) == ('xlsx', 'pdf', 'pptx')
    assert report_exports(FEATURE_PERMISSIONS['public_registered']) == ()
    assert report_exports(FEATURE_PERMISSIONS['staff'], public_base='/s/abc') == ()


def test_toolbar_renders_the_powerpoint_button():
    from flask import render_template
    from justdata.main.app import create_app
    app = create_app()
    with app.test_request_context():
        html = render_template('partials/app_results_toolbar.html', exports=('xlsx', 'pdf', 'pptx'))
        none = render_template('partials/app_results_toolbar.html', exports=('xlsx', 'pdf'))
    assert 'data-export="pptx">Download PowerPoint' in html
    assert html.index('data-export="xlsx"') < html.index('data-export="pdf"') < html.index('data-export="pptx"')
    assert 'data-export="pptx"' not in none
    assert 'style=' not in html


def test_page_scripts_send_powerpoint_without_waiting_for_narratives():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2] / 'justdata' / 'shared' / 'web' / 'static' / 'js'
    for path in ('lendsight/ls_page.js', 'bizsight/bs_page.js', 'branchsight/br_page.js'):
        assert "pptx: 'powerpoint'" in (root / path).read_text(encoding='utf-8')
    assert "format !== 'powerpoint'" in (root / 'app_run.js').read_text(encoding='utf-8')


def test_spec_limits():
    _slide().validate()
    with pytest.raises(SpecError):
        _slide(title='x' * (T.TITLE_MAX + 1)).validate()
    with pytest.raises(SpecError):
        _slide(subtitle='x' * (T.SUBTITLE_MAX + 1)).validate()
    with pytest.raises(SpecError):
        _slide(source='x' * (T.SOURCE_MAX + 1)).validate()
    with pytest.raises(SpecError):
        _slide(alt='').validate()
    with pytest.raises(SpecError):
        _slide(chart=Chart('column', ['2024', '2025'], [Series('Loans', [1])])).validate()


def test_subtitle_falls_back_to_the_short_place_then_drops_the_series():
    assert subtitle('Montgomery County, MD', [2021, 2025], 'Home purchase loans') == \
        ('Montgomery County, MD | 2021 to 2025 | Home purchase loans', False)
    long = 'Hinds County, MS, Madison County, MS and Rankin County, MS'
    assert subtitle(long, [2021, 2025], 'Home purchase loans', '3 counties in MS') == \
        ('3 counties in MS | 2021 to 2025 | Home purchase loans', True)
    text, moved = subtitle('Lower Connecticut River Valley Planning Region, CT', [2021, 2025], 'Home purchase loans')
    assert text == 'Lower Connecticut River Valley Planning Region, CT | 2021 to 2025' and moved


def test_places():
    dc = describe(['District of Columbia, District of Columbia'])
    assert (dc.label, dc.text, dc.state, dc.dc) == ('Washington, DC', 'DC', '', True)
    biz = describe([{'name': 'Holmes County, Mississippi', 'geoid5': '28051'}])
    assert (biz.label, biz.state, biz.single) == ('Holmes County, MS', 'Mississippi', True)
    three = describe(['Hinds County, Mississippi', 'Madison County, Mississippi', 'Rankin County, Mississippi'])
    assert three.short == '3 counties in MS' and not three.single


def test_wording_helpers():
    assert pct(0.0595) == '0.06%' and pct(35.69) == '35.7%'
    assert mid('Montgomery County, MD') == 'Montgomery County, MD,' and mid('DC') == 'DC'
    assert short_name('Manufacturers and Traders Trust Company') == 'Manufacturers and Traders'
    assert len(short_name('The Huntington National Bank of Something Very Long')) <= 30
    assert nice_axis(36.6, 1.3) == (60, 20) and nice_axis(1025, 1.2) == (1500, 500)


def test_methods_slide_folds_left_out_slides_when_they_do_not_fit():
    bullets = ['a' * 40] * 5
    assert methods_bullets(bullets, [('One slide', 'why')]) == bullets + ['Left out: One slide (why)']
    short = [(f'Slide {i}', 'fewer than 30 loans in 2025') for i in range(6)]
    assert methods_bullets(bullets, short)[-1] == ('Slides left out (see notes): Slide 0, Slide 1, Slide 2, '
                                                   'Slide 3, Slide 4, Slide 5')
    many = [(f'Home loans vs. population, by race {i}', 'fewer than 30 loans in 2025') for i in range(6)]
    assert methods_bullets(bullets, many)[-1].startswith('6 slides left out: fewer than 30 loans in 2025')


def _ctx(dc=False):
    return Context('LendSight', 'Washington, DC' if dc else 'Cook County, IL', 'DC' if dc else 'Cook County, IL',
                   [2021, 2022, 2023, 2024, 2025], 'Home purchase loans', 'HMDA', 'Source sentence.',
                   'Cook County, IL | 2025 | Home purchase loans', 'Cook County, IL | 2021 to 2025 | Home purchase loans',
                   dc=dc, state='' if dc else 'Illinois')


def test_hhi_draws_threshold_lines_only_when_they_fit():
    low = hhi(_ctx(), 'hhi', 'Market concentration (HHI)', {y: 200 for y in range(2021, 2026)},
              {y: 150 for y in range(2021, 2026)}, [], 'mortgage lending')
    assert [s.name for s in low.chart.series] == ['Cook County, IL', 'Illinois']
    assert any('leaves out' in line for _, lines in low.notes for line in lines)
    high = hhi(_ctx(), 'hhi', 'Market concentration (HHI)', {y: 1000 for y in range(2021, 2026)}, None, [],
               'deposits')
    assert [s.name for s in high.chart.series] == ['Cook County, IL', '1,500 threshold']
    assert not high.chart.series[1].in_legend


def test_a_small_deck_reads_back():
    spec = DeckSpec('LendSight', 'Home lending in Cook County, IL', '2021 to 2025 | Home purchase loans',
                    'Dec. 10, 2026', [('What this deck covers', ['x'])],
                    [_slide(subtitle='Cook County, IL | 2024 | Home purchase loans', source='Source: HMDA 2024.')],
                    ['HMDA home purchase loans'], [('Sources', ['x'])])
    check_deck(build(spec), spec)


# ---- one builder for every app (Jay, 2026-12-10) --------------------------------

_DRAWING = re.compile(
    r'^\s*(?:import\s+pptx|from\s+pptx\b)|python-pptx|RGBColor|\bPt\(|\bInches\(|\bEmu\(|add_chart|add_picture'
    r'|\bChart\(|\bSeries\(|_FORMAT\b|axis_max|gap_width|legend|MARK_|LOGO_|FONT|_PT\b|SLIDE_[WH]|MARGIN'
    r'|T\.(?:BLUE|PURPLE|DKCYAN|MAGENTA|GRAY|LTGRAY|CYAN|BLACK|INK|MUTED|GRID|WHITE|CATEGORICAL|AREA_COLORS)'
    r'|#[0-9A-Fa-f]{6}\b|\b[0-9A-F]{6}\b|pptx\.(?:deck|charts|theme)\s+import\s+(?!SMALL)|import\s+build\b',
    re.MULTILINE)


def _slide_lists():
    import pathlib
    apps = pathlib.Path(__file__).resolve().parents[2] / 'justdata' / 'apps'
    return sorted(apps.glob('*/pptx_slides.py'))


def test_each_app_only_maps_its_data_into_the_shared_specs():
    """An app's pptx_slides.py picks slides and maps its stored result; no
    python-pptx, colors, type, sizes, formats, layout, legend or mark."""
    files = _slide_lists()
    assert {f.parent.name for f in files} == {'bizsight', 'branchsight', 'lendsight'}
    for f in files:
        text = f.read_text(encoding='utf-8')
        found = sorted({m.group(0).strip() for m in _DRAWING.finditer(text)})
        assert not found, f'{f.parent.name}/pptx_slides.py draws or styles: {found}'
        assert 'def deck_spec(' in text and 'def build_pptx(' not in text


def test_every_download_route_calls_the_one_shared_builder():
    import pathlib
    apps = pathlib.Path(__file__).resolve().parents[2] / 'justdata' / 'apps'
    for app in ('bizsight', 'branchsight', 'lendsight'):
        text = (apps / app / 'blueprint.py').read_text(encoding='utf-8')
        assert 'from justdata.shared.reporting.pptx import pptx_download' in text
        assert f'from justdata.apps.{app}.pptx_slides import deck_spec' in text
