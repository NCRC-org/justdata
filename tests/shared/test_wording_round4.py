"""Round 4 wording: the HUD borrower income note and the HHI band names in AI narrative text."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APPS = ROOT / 'justdata' / 'apps'
HUD_NOTE = ('HUD sets its own income limits by household size, so these shares are not measured against '
            'the FFIEC area median used for the lending shares. Compare them with care in high-income areas.')


def _flat(rel: str) -> str:
    import html
    text = (ROOT / rel).read_text(encoding='utf-8')
    if rel.endswith('.html'):
        text = re.sub(r'<[^>]+>', ' ', text)
    return ' '.join(html.unescape(text).split())


@pytest.mark.parametrize('rel', [
    'justdata/apps/lendsight/templates/partials/lendsight_methods.html',
    'justdata/apps/lendsight/templates/partials/lendsight_report_template.html',
    'justdata/apps/lendsight/pdf_report.py',
    'justdata/apps/lendsight/report_builder/excel_export/writer.py',
    'justdata/apps/dataexplorer/templates/partials/_de_area_methods.html',
    'justdata/apps/dataexplorer/static/js/de_area_export.js',
    'justdata/apps/dataexplorer/static/js/de_area_tables.js',
])
def test_hud_income_note_is_in_every_place_the_population_share_is_defined(rel):
    text = _flat(rel)
    # Python sources split long strings across lines; join the literals before matching.
    text = re.sub(r"'\s*'", '', text) if rel.endswith('.py') else text
    assert 'HUD sets its own income limits by household size' in text
    assert 'not measured against the FFIEC area median' in text
    assert 'Compare them with care in high-income areas' in text
    assert 'HUD does not cap' not in text and 'caps its' not in text


def test_hud_note_wording_is_plain():
    assert '—' not in HUD_NOTE and ';' not in HUD_NOTE


# ---- HHI band words in AI narrative text -------------------------------------------------------

from justdata.shared.analysis.narrative import glossary  # noqa: E402
from justdata.shared.analysis.narrative.claims import hhi_claims  # noqa: E402
from justdata.shared.analysis.narrative.explain import ExplainItem  # noqa: E402
from justdata.shared.analysis.narrative.facts import Fact, FactSet  # noqa: E402
from justdata.shared.analysis.narrative.explain import check_explanation  # noqa: E402


def sentence(text, item):
    return check_explanation(text, item, (), sentence_only=True)


@pytest.mark.parametrize('value,name', [(1499, 'low concentration'), (1500, 'moderate concentration'),
                                        (2500, 'moderate concentration'), (2501, 'high concentration')])
def test_band_names_and_boundaries(value, name):
    assert glossary.hhi_band_name(value) == name
    # The older return values stay for callers.
    assert glossary.hhi_band(2500) == 'moderately concentrated'


def test_glossary_tells_the_model_the_new_names():
    text = glossary.glossary_lines(['HHI'])
    for name in ('low concentration', 'moderate concentration', 'high concentration'):
        assert name in text


def test_facts_and_claims_use_the_new_names():
    fs = FactSet('lendsight', 'Yuma County', [2025])
    fs.add(Fact('hhi.2025', 'HHI, 2025', 2500, '2,500', 'hhi', (2025,)))
    claims = {c.id: c for c in hhi_claims(fs, 'mortgage lending')}
    assert 'moderate concentration band' in claims['hhi.level'].text()
    assert 'moderately concentrated' not in claims['hhi.level'].text()


@pytest.mark.parametrize('said', ['moderate concentration', 'moderately concentrated'])
def test_the_claim_check_accepts_new_and_old_wording_for_the_right_band(said):
    item = ExplainItem('market_concentration_discussion', 'HHI', 'x', [], concentration=True,
                       band=glossary.hhi_band(2500))
    assert sentence(f'The market for home loans in the county has {said} by this measure.', item) == []


@pytest.mark.parametrize('said', ['high concentration', 'highly concentrated', 'low concentration',
                                  'unconcentrated'])
def test_the_claim_check_still_catches_the_wrong_band(said):
    item = ExplainItem('market_concentration_discussion', 'HHI', 'x', [], concentration=True,
                       band=glossary.hhi_band(2500))
    assert sentence(f'The market for home loans in the county has {said} by this measure.', item)


def test_a_high_concentration_of_something_is_not_a_band_claim():
    item = ExplainItem('market_concentration_discussion', 'HHI', 'x', [], concentration=True,
                       band=glossary.hhi_band(2500))
    assert sentence('Lending shows a high concentration of loans in a few tracts.', item) == []
