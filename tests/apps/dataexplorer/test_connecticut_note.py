"""The standard Connecticut note appears with the same wording in the Area Report methods, the Area
Report Excel notes, the Lender Report methods and the Lender Report Excel Notes. The old note about
repeated Connecticut loans is gone."""
import html
import re
from pathlib import Path

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'

NOTE = (
    'This report uses Connecticut’s nine planning regions in place of its eight former counties. '
    'The Census Bureau has treated planning regions as the state’s county equivalents since 2022, '
    'and mortgage and branch data have reported them since 2024. Records from earlier years are placed '
    'in a planning region by census tract. About 0.1% of Connecticut loans from 2018 to 2023 have a '
    'census tract that cannot be placed in a planning region. Those loans are counted in nationwide '
    'totals only.'
)

AREA_HTML = DE / 'templates' / 'partials' / '_de_area_methods.html'
LENDER_HTML = DE / 'templates' / 'partials' / '_lender_report_methodology.html'
AREA_JS = DE / 'static' / 'js' / 'de_area_export.js'
LENDER_JS = DE / 'static' / 'js' / 'de_lender_export.js'


def _read(p):
    return p.read_text(encoding='utf-8')


def _html_note(p):
    m = re.search(r'<h[3-6][^>]*>Connecticut</h[3-6]>\s*<p>(.*?)</p>', _read(p), re.S)
    assert m, p
    return html.unescape(m.group(1))


def _js_note(p, label):
    pattern = r"\['" + re.escape(label) + r"', '((?:[^'\\]|\\.)*)'\]"
    m = re.search(pattern, _read(p))
    assert m, p
    return m.group(1)


def test_area_methods_note():
    assert _html_note(AREA_HTML) == NOTE


def test_lender_methods_note():
    assert _html_note(LENDER_HTML) == NOTE


def test_area_excel_note():
    assert _js_note(AREA_JS, 'Connecticut') == NOTE


def test_lender_excel_note():
    assert _js_note(LENDER_JS, 'Connecticut:') == NOTE


def test_old_wording_is_gone():
    for p in DE.rglob('*'):
        if p.suffix in ('.html', '.js', '.py') and p.is_file():
            text = _read(p)
            assert 'repeats some Connecticut loans' not in text, p
            assert 'Known data issue' not in text, p
            assert 'known issue in NCRC' not in text, p
            assert 'can run high in some counties' not in text, p


def test_note_style():
    assert '—' not in NOTE and ';' not in NOTE


def test_area_report_explains_missing_2010_census_for_regions():
    text = _read(DE / 'static' / 'js' / 'de_area_report.js')
    assert 'not published for Connecticut planning regions' in text
    assert "p.key === 'census2010'" in text
