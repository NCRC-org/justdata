"""Small business years default to 2024 and 2025 everywhere (Jay, 2026-12-17)."""
import re
from pathlib import Path

from justdata.apps.mergermeter.config import SB_DEFAULT_YEARS

APP = Path(__file__).resolve().parents[3] / 'justdata/apps/mergermeter'


def test_the_default_is_the_latest_two_years():
    assert SB_DEFAULT_YEARS == (2024, 2025)


def test_no_fallback_names_its_own_year():
    for name in ('blueprint.py', 'mergermeter_ops.py'):
        text = (APP / name).read_text(encoding='utf-8')
        assert not re.search(r"sb_(start_year|end_year|years_start|years_end|years)'[,)]+ *(or )?'?20\d\d", text), name
        assert 'SB_DEFAULT_YEARS[0]' in text and 'SB_DEFAULT_YEARS[1]' in text


def test_the_page_selects_the_default_years():
    from jinja2 import Environment
    page = APP / 'templates/mergermeter_analysis.html'
    controls = APP / 'templates/partials/mergermeter_controls.html'
    text = (controls if controls.exists() else page).read_text(encoding='utf-8')
    for field, year in (('sb_start_year', 2024), ('baseline_sb_start_year', 2024),
                        ('sb_end_year', 2025), ('baseline_sb_end_year', 2025)):
        select = re.search(rf'<select id="{field}".*?</select>', text, re.S).group(0)
        html = Environment().from_string(select).render(
            sb_default_years=SB_DEFAULT_YEARS, sb_years=range(2018, 2026), sb_default_start=2024, sb_default_end=2025)
        assert re.findall(r'value="(\d+)" selected', html) == [str(year)]
        assert 'value="2018"' in html and 'value="2025"' in html
