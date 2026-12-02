"""Top metros rule for the Lender Report: 1% share cutoff, up to 10, then grouped rows."""
import pandas as pd

from justdata.apps.dataexplorer.top_metros import build_top_metros


def _df(rows):
    return pd.DataFrame([{'cbsa_code': c, 'cbsa_name': n, 'loan_purpose': p, 'total_originations': t}
                         for c, n, p, t in rows])


def test_focused_lender_shows_only_meaningful_metros():
    # 999 loans in Los Angeles, 1 in Buffalo: Buffalo is under 1%, so it is grouped.
    rows = build_top_metros(_df([('31080', 'Los Angeles', '1', 999), ('15380', 'Buffalo', '1', 1)]))
    assert [r['row_type'] for r in rows] == ['metro', 'other']
    assert rows[0]['cbsa_name'] == 'Los Angeles' and rows[0]['share_pct'] == 99.9
    assert rows[1]['cbsa_name'] == 'All other metros (1)' and rows[1]['all_loans'] == 1


def test_caps_at_ten_and_totals_add_up():
    data = [(str(10000 + i), f'Metro {i}', '1', 100) for i in range(15)]
    rows = build_top_metros(_df(data))
    metros = [r for r in rows if r['row_type'] == 'metro']
    assert len(metros) == 10
    assert sum(r['all_loans'] for r in rows) == 1500
    assert rows[-1]['row_type'] == 'other' and rows[-1]['metro_count'] == 5


def test_non_metro_row_and_purpose_split():
    rows = build_top_metros(_df([('33340', 'Milwaukee', '1', 60), ('33340', 'Milwaukee', '31', 20),
                                 ('99999', 'Rural Wisconsin', '2', 20)]))
    assert [r['row_type'] for r in rows] == ['metro', 'nonmetro']
    mke = rows[0]
    assert (mke['home_purchase'], mke['refinance'], mke['home_equity']) == (60, 20, 0)
    assert rows[1]['cbsa_name'] == 'Non-metro areas' and rows[1]['home_equity'] == 20


def test_dispersed_lender_falls_back_to_largest_metros():
    # 200 metros at 0.5% each: none reach 1%, so the 10 largest are shown.
    rows = build_top_metros(_df([(str(20000 + i), f'M{i}', '1', 5) for i in range(200)]))
    assert len([r for r in rows if r['row_type'] == 'metro']) == 10
