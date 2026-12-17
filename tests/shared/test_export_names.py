"""One download file-name pattern for every Sight app and format (Jay,
2026-12-10): {App}_{Place}_{stamp}.{ext}."""

from justdata.shared.reporting.export_names import export_filename, place_slug

S = '20261210_094640_ET'


def test_same_pattern_and_capitalization_in_all_three_apps():
    for app, name in (('bizsight', 'BizSight'), ('branchsight', 'BranchSight'), ('lendsight', 'LendSight')):
        for ext in ('pdf', 'xlsx', 'pptx', 'zip'):
            assert export_filename(app, 'Montgomery County, Maryland', ext, stamp=S) == \
                f'{name}_Montgomery_County_MD_{S}.{ext}'


def test_places():
    assert place_slug('District of Columbia, District of Columbia') == 'Washington_DC'
    assert place_slug('Doña Ana County, New Mexico') == 'Dona_Ana_County_NM'
    assert place_slug("Prince George's County, Maryland") == 'Prince_Georges_County_MD'
    assert place_slug(['Hinds County, Mississippi', 'Rankin County, Mississippi', 'Madison County, Mississippi']) \
        == '3_Counties_MS'
    assert place_slug(['Cook County, Illinois', 'Lake County, Indiana']) == '2_Counties'
    assert place_slug([]) == 'Report'


def test_every_download_uses_the_shared_names():
    """No app builds its own download names any more."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / 'justdata' / 'apps'
    for app in ('bizsight', 'branchsight', 'lendsight'):
        for f in (root / app).glob('*.py'):
            text = f.read_text(encoding='utf-8')
            for old in ('BizSight_{', 'BranchSight_{', 'branchsight_{', 'LendSight_MortgageMarket'):
                assert old not in text, f'{f.name} still builds its own file name ({old})'
