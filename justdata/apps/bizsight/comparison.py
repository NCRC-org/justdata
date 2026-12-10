"""Section 3 comparison helpers: the rest-of-metro benchmark, its column
keys and the section wording (Jay, 2026-12-10)."""
from typing import Dict, Optional


def comparison_wording(dc: bool, metro: Optional[Dict], place_text: str = 'the county') -> Dict[str, str]:
    """Section 3 title, the areas it compares with, the metro column label and
    the note naming the metro (Jay, 2026-12-10). The page script mirrors this."""
    kind = (metro or {}).get('kind')
    label = 'Micro area' if kind == 'micro' else 'Metro'
    parts = ['DC' if dc else 'County'] + (['Micro Area' if kind == 'micro' else 'Metro'] if metro else []) + \
            ([] if dc else ['State']) + ['National']
    # NCRC style: no Oxford comma.
    title = 'Section 3: ' + ', '.join(parts[:-1]) + ' and ' + parts[-1] + ' Comparison'
    areas = ([f"the rest of its {'micropolitan' if kind == 'micro' else 'metro'} area"] if metro else []) + \
            ([] if dc else ['the state']) + ['the nation']
    areas_text = areas[0] if len(areas) == 1 else ', '.join(areas[:-1]) + ' and ' + areas[-1]
    note = ''
    if metro:
        n = metro.get('other_counties') or 0
        others = 'the one other county' if n == 1 else f'the other {n} counties'
        area = 'micropolitan area' if kind == 'micro' else 'metro area'
        note = f"{label}: {others} of the {metro.get('name')} {area}, not counting {place_text}."
    return {'title': title, 'areas': areas_text, 'metro_label': label, 'metro_note': note}


# Comparison metric -> benchmark dict key, for the metro column.
METRO_BENCHMARK_KEYS = {
    'Total Loans': 'total_loans',
    'Loans Under $100K (% of Total)': 'pct_loans_under_100k',
    'Loans $100K-$250K (% of Total)': 'pct_loans_100k_250k',
    'Loans $250K-$1M (% of Total)': 'pct_loans_250k_1m',
    'Loans to Businesses Under $1M Revenue (% of Total)': 'pct_loans_sb_under_1m',
    'Loans to Low Income Tracts (% of Classified Loans)': 'pct_loans_low_income',
    'Loans to Moderate Income Tracts (% of Classified Loans)': 'pct_loans_moderate_income',
    'Loans to Middle- or Upper-Income Tracts (% of Classified Loans)': 'pct_loans_upper_income',
    'Total loan amount': 'total_amount',
    'Amount Under $100K (% of Total)': 'pct_amount_under_100k',
    'Amount $100K-$250K (% of Total)': 'pct_amount_100k_250k',
    'Amount $250K-$1M (% of Total)': 'pct_amount_250k_1m',
    'Amount to Businesses Under $1M Revenue (% of Total)': 'pct_amount_sb_under_1m',
    'Amount to Low Income Tracts (% of Classified Amount)': 'pct_amount_low_income',
    'Amount to Moderate Income Tracts (% of Classified Amount)': 'pct_amount_moderate_income',
    'Amount to Middle- or Upper-Income Tracts (% of Classified Amount)': 'pct_amount_upper_income',
}


def benchmarks_from_row(row) -> Dict:
    """Benchmark shares from one row of BigQuery sums, with the state
    benchmark's denominators: sizes over all loans, tract income shares over
    loans with a tract income classification."""
    g = lambda k: float(row.get(k) or 0)
    tot, amt = g('total_loans'), g('total_amount')
    cls = g('low_income_loans') + g('moderate_income_loans') + g('upper_income_loans')
    cls_amt = g('low_income_amount') + g('moderate_income_amount') + g('upper_income_amount')
    pct = lambda a, b: (a / b * 100) if b > 0 else None
    return {
        'total_loans': int(tot), 'total_amount': amt,
        'pct_loans_under_100k': pct(g('num_under_100k'), tot), 'pct_loans_100k_250k': pct(g('num_100k_250k'), tot),
        'pct_loans_250k_1m': pct(g('num_250k_1m'), tot), 'pct_loans_sb_under_1m': pct(g('numsb_under_1m'), tot),
        'pct_loans_low_income': pct(g('low_income_loans'), cls), 'pct_loans_moderate_income': pct(g('moderate_income_loans'), cls),
        'pct_loans_upper_income': pct(g('upper_income_loans'), cls),
        'pct_amount_under_100k': pct(g('amt_under_100k'), amt), 'pct_amount_100k_250k': pct(g('amt_100k_250k'), amt),
        'pct_amount_250k_1m': pct(g('amt_250k_1m'), amt), 'pct_amount_sb_under_1m': pct(g('amtsb_under_1m'), amt),
        'pct_amount_low_income': pct(g('low_income_amount'), cls_amt), 'pct_amount_moderate_income': pct(g('moderate_income_amount'), cls_amt),
        'pct_amount_upper_income': pct(g('upper_income_amount'), cls_amt),
    }
