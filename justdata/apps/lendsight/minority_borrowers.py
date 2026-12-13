"""Share of loans to minority borrowers (Jay, 2026-12-13): the fourth top-line card
and a Key Findings bullet. Kept out of analysis.py, which is at the file size limit."""
from typing import Any, Dict, List

import pandas as pd

from justdata.shared.analysis.narrative.facts import (
    MIN_EXPECTED, Fact, FactSet, compare_to_population, fmt_pct, parse_number)

MINORITY_KEY = 'minority_borrowers'


def minority_borrower_shares(report_data: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    """Share of loans to minority borrowers by year (Jay, 2026-12-13): a borrower who
    reported a race or ethnicity and is not a non-Hispanic White borrower. Loans with
    no race and ethnicity data are out of the base, the same base as the race table,
    so the share is (loans with race data minus White loans) over loans with race data.
    Hispanic is assigned before race, so the White group is non-Hispanic White.
    Read from the stored race disclosure rows, which carry every group."""
    out: Dict[int, Dict[str, Any]] = {}
    for r in (report_data.get('race_disclosure') or {}).get('rows') or []:
        base, white = r.get('loans_with_race_data'), r.get('white')
        if not r.get('available') or not base or white is None or white > base:
            continue
        out[int(r['year'])] = {'share': (base - white) / base * 100, 'base': int(base)}
    return out


def _overview_rows(value) -> List[Dict[str, Any]]:
    if isinstance(value, pd.DataFrame):
        return value.to_dict('records') if not value.empty else []
    return list(value or [])


def minority_facts(fs: FactSet, report_data: Dict[str, Any], years: List[int]) -> None:
    shares = minority_borrower_shares(report_data)
    pop = None
    white_row = next((r for r in _overview_rows(report_data.get('demographic_overview'))
                      if str(r.get('Metric', '')).rstrip('*').strip() == 'White'), None)
    white_pop = parse_number(white_row.get('Population Share (%)')) if white_row else None
    if white_pop is not None:
        pop = 100 - white_pop
        fs.add(Fact(f'{MINORITY_KEY}.population', 'People of color, population share', pop, fmt_pct(pop), 'pct',
                    compare=None))
    for y in years:
        d = shares.get(int(y))
        if not d:
            continue
        f = Fact(f'{MINORITY_KEY}.{y}', f'Minority borrowers, share of loans with race and ethnicity data, {y}',
                 d['share'], fmt_pct(d['share']), 'pct', (y,), n=d['base'])
        if pop is not None and d['base'] * pop / 100 >= MIN_EXPECTED and y == years[-1]:
            f.compare = compare_to_population(d['share'], pop)
        fs.add(f)
