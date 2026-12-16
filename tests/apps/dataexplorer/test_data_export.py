"""The R and Stata data download (justdata/apps/dataexplorer/data_export.py)."""
import io
import zipfile

import numpy as np
import pandas as pd
import pytest

from justdata.apps.dataexplorer import data_export as de
from justdata.apps.dataexplorer import lender_report_builder as lrb
from tests.apps.dataexplorer.test_excel_five_years import FIVE, PAGE, _area, _rows, area_offline  # noqa: F401
from tests.apps.dataexplorer.test_pushdown import fake_cbsa  # noqa: F401

LEI = '5493001KJTIIGC8Y1R12'


def _lender_result(purposes=('purchase', 'refinance', 'equity'), extra_md=None):
    subject, peers = _rows(1, 1500), _rows(2, 3000, lei='PEER', name='Peer Bank')
    rd = lrb.build_lender_report(
        subject_hmda_data=subject, peer_hmda_data=peers, lender_info={'name': 'Subject Bank', 'lei': LEI},
        years=FIVE, census_data={}, historical_census_data={}, hud_data={}, progress_tracker=None,
        action_taken=['1'], all_metros_data=subject, geography_scope=None, window=5, geography_tables=False,
        loan_purposes=list(purposes))
    md = {'lender': {'name': 'Subject Bank', 'lei': LEI, 'type': 'Bank or Affiliate'}, 'years': FIVE,
          'geography_scope': 'all_cbsas', 'geographic_selection_method': 'All CBSAs', 'geography': '3 counties',
          'peer_selection_method': '50% to 200% of subject lender volume', 'peer_count': 2, 'comparison_group': 'peers',
          'hmda_filters': {'action_taken': ['1'], 'lien_status': 'first', 'loan_purpose': list(purposes)}}
    md.update(extra_md or {})
    return {'success': True, 'report_data': rd, 'metadata': md,
            'peer_list': [{'name': 'Peer Bank', 'lei': 'PEERLEI000000000001', 'type': 'Bank', 'loans': 120,
                           'chosen_by': 'rule', 'purpose': None}]}


def _zip(result, report_type):
    data, name = de.build_zip(result, result['report_data'], report_type)
    return zipfile.ZipFile(io.BytesIO(data)), name


def _csv(z, name, **kw):
    return pd.read_csv(z.open(name), dtype={'lei': str, 'geography_id': str, 'chosen_by': str, 'purpose': str,
                                            'name': str, 'type': str}, keep_default_na=False, na_values=[''], **kw)


def _dta(z, name):
    return pd.read_stata(io.BytesIO(z.read(name)))


def _same_frame(csv, dta):
    assert list(csv.columns) == list(dta.columns) and len(csv) == len(dta)
    for c in csv.columns:
        if not pd.api.types.is_numeric_dtype(dta[c]):     # object in pandas 2, str in pandas 3
            assert (csv[c].fillna('').astype(str) == dta[c].fillna('').astype(str)).all(), c
        else:
            a, b = csv[c].astype('float64').to_numpy(), dta[c].astype('float64').to_numpy()
            assert np.array_equal(np.isnan(a), np.isnan(b)), c
            assert np.allclose(a[~np.isnan(a)], b[~np.isnan(b)], rtol=1e-6), c


# ---- Lender Report -------------------------------------------------------------------------

def test_lender_zip_has_every_file_and_dta_matches_csv(fake_cbsa):
    z, name = _zip(_lender_result(), 'lender')
    assert 'claude' not in name.lower() and name.endswith('.zip')
    assert set(z.namelist()) == {'data.csv', 'data.dta', 'comparisons.csv', 'comparisons.dta', 'peers.csv',
                                 'peers.dta', 'dictionary.csv', 'README.txt'}
    for stem in ('data', 'comparisons', 'peers'):
        _same_frame(_csv(z, stem + '.csv'), _dta(z, stem + '.dta'))
    assert list(_csv(z, 'data.csv').columns) == de.DATA_COLUMNS
    assert list(_csv(z, 'comparisons.csv').columns) == de.COMPARISON_COLUMNS
    assert list(_csv(z, 'peers.csv').columns) == de.PEER_COLUMNS
    dic = _csv(z, 'dictionary.csv')
    for stem, cols in (('data', de.DATA_COLUMNS), ('comparisons', de.COMPARISON_COLUMNS), ('peers', de.PEER_COLUMNS)):
        assert set(dic[dic['file'].str.startswith(stem)]['variable']) == set(cols)
    dta = _dta(z, 'data.dta')
    assert all(len(c) <= 32 and c == c.lower() for c in dta.columns)
    with pd.io.stata.StataReader(io.BytesIO(z.read('data.dta'))) as reader:
        assert all(len(v) <= 80 for v in reader.variable_labels().values())


def test_share_matches_count_over_denominator_and_has_five_years(fake_cbsa):
    z, _ = _zip(_lender_result(), 'lender')
    d = _csv(z, 'data.csv')
    assert sorted(d['year'].dropna().unique()) == FIVE
    shares = d[(d['measure'] == 'share') & d['count'].notna() & d['denominator'].notna() & (d['denominator'] > 0)]
    assert len(shares) > 50
    assert np.allclose(shares['share'], shares['count'] / shares['denominator'] * 100, atol=1e-4)
    assert set(d['role']) == {'subject', 'peers'}
    assert (d[d['role'] == 'subject']['lei'] == LEI).all()
    assert d['lei'].dropna().map(type).eq(str).all()


def test_missing_values_are_blank_never_zero(fake_cbsa):
    result = _lender_result()
    race = result['report_data']['section2']['by_purpose']['purchase']['loans_by_race_ethnicity']
    row = next(r for r in race if r['Metric'].startswith('White'))
    row['2025_Subject'], row['2025_Subject_n'], row['2025_Subject_base'] = '—', 0, 0   # no loans with race data
    row['2024_Peer'], row['2024_Peer_n'], row['2024_Peer_base'] = 'N/A', None, None
    z, _ = _zip(result, 'lender')
    raw = z.read('data.csv').decode('utf-8')
    d = _csv(z, 'data.csv')
    hit = d[(d['loan_purpose'] == 'purchase') & (d['category'] == 'white') & (d['role'] == 'subject') &
            (d['year'] == 2025) & (d['topic'] == 'race_ethnicity')].iloc[0]
    assert pd.isna(hit['share']) and hit['count'] == 0 and hit['denominator'] == 0
    assert d[(d['loan_purpose'] == 'purchase') & (d['category'] == 'white') & (d['role'] == 'peers') &
             (d['year'] == 2024)].empty
    import re
    assert not re.search(r'(^|,)(nan|none|null)(,|$)', raw.lower(), re.M) and '\u2014' not in raw
    dta = _dta(z, 'data.dta')
    assert dta['share'].isna().sum() == d['share'].isna().sum()


def test_untested_comparisons_have_missing_significance(fake_cbsa):
    result = _lender_result()
    race = result['report_data']['section2']['by_purpose']['purchase']['loans_by_race_ethnicity']
    row = next(r for r in race if r['Metric'].startswith('Black'))
    row['2023_Diff_Tested'], row['2023_Diff_Significant'] = False, None
    row['2024_Diff_Tested'], row['2024_Diff_Significant'] = True, True
    row['2025_Diff_Tested'], row['2025_Diff_Significant'] = True, False
    z, _ = _zip(result, 'lender')
    c = _csv(z, 'comparisons.csv')
    black = c[(c['loan_purpose'] == 'purchase') & (c['category'] == 'black') & (c['topic'] == 'race_ethnicity')].set_index('year')
    assert black.loc[2023, 'tested'] == 0 and pd.isna(black.loc[2023, 'significant'])
    assert black.loc[2024, 'tested'] == 1 and black.loc[2024, 'significant'] == 1
    assert black.loc[2025, 'tested'] == 1 and black.loc[2025, 'significant'] == 0
    costs = c[c['topic'] == 'loan_costs']
    assert len(costs) and (costs['tested'] == 0).all() and costs['significant'].isna().all()
    assert not c['significant'][c['tested'] != 1].notna().any()
    assert 'p_value' not in c.columns
    sh = c[(c['measure'] == 'share') & c['subject_value'].notna() & c['peer_value'].notna()]
    assert len(sh) and np.allclose(sh['difference'], sh['subject_value'] - sh['peer_value'], atol=1e-4)


def test_all_key_is_skipped_when_purpose_keys_exist_and_labels_a_single_purpose_report(fake_cbsa):
    result = _lender_result()
    by_p = result['report_data']['section2']['by_purpose']
    by_p['all'] = by_p['purchase']
    z, _ = _zip(result, 'lender')
    assert 'all' not in set(_csv(z, 'data.csv')['loan_purpose'])
    # An older report where one purpose was chosen holds only 'all'
    old = _lender_result(purposes=('refinance',))
    old_by = old['report_data']['section2']['by_purpose']
    old['report_data']['section2']['by_purpose'] = {'all': next(iter(old_by.values()))}
    z, _ = _zip(old, 'lender')
    assert set(_csv(z, 'data.csv')['loan_purpose']) == {'refinance'}
    old['metadata']['hmda_filters'].pop('loan_purpose')
    z, _ = _zip(old, 'lender')
    assert set(_csv(z, 'data.csv')['loan_purpose']) == {'all'}


def test_peers_file_and_readme(fake_cbsa):
    result = _lender_result(extra_md={'peers_by_purpose': {
        'purchase': {'count': 2, 'strategy': 'standard', 'method': '50% to 200% of subject lender volume',
                     'subject_loans': 400, 'status': 'ok'},
        'equity': {'count': 0, 'strategy': 'none', 'method': 'No peers', 'subject_loans': 12, 'status': 'no_peers'}}})
    result['peer_list'].append({'name': 'Purchase Peer', 'lei': 'ABC', 'type': 'Credit Union', 'loans': 5,
                                'chosen_by': 'user', 'purpose': 'purchase'})
    z, _ = _zip(result, 'lender')
    p = _csv(z, 'peers.csv')
    assert list(p['purpose']) == ['all', 'purchase'] and list(p['lei']) == ['PEERLEI000000000001', 'ABC']
    readme = z.read('README.txt').decode('utf-8')
    for text in ('Subject Bank', LEI, 'Home purchase: 50% to 200%', 'no valid peers', 'at least 30', 'at least 5',
                 'not loan-level', 'First lien', 'read_dta', 'import delimited', 'readr', 'left out of the race shares',
                 'Years: 2021, 2022, 2023, 2024, 2025', 'first lien only', 'Generated:'):
        assert text.lower() in readme.lower(), text
    assert '—' not in readme


def test_applications_say_applications(fake_cbsa):
    result = _lender_result()
    result['report_data']['data_type'] = 'applications'
    z, _ = _zip(result, 'lender')
    d = _csv(z, 'data.csv')
    assert 'total_applications' in set(d['measure']) and 'total_loans' not in set(d['measure'])
    assert 'This report counts applications, not originations' in z.read('README.txt').decode('utf-8')


def test_a_share_that_disagrees_with_its_counts_keeps_the_shown_share_and_blanks_the_denominator():
    assert de.reconcile_share('25.0%', 25, 100) == (25.0, 100)
    share, den = de.reconcile_share('40.0%', 25, 100)
    assert share == 40.0 and den is None
    assert de.reconcile_share('12.3%', None, None) == (12.3, None)
    assert de.reconcile_share('N/A', None, None) == (None, None)
    assert de.reconcile_share('—', 0, 0) == (None, 0)
    assert de.parse_number('$-1,200') == -1200 and de.parse_number('-$59,929') == -59929 and de.parse_number('+1.4pp*') == 1.4


def test_no_nationwide_rows_and_empty_comparisons_write(fake_cbsa):
    result = _lender_result()
    result['report_data']['top_metros'] = [{'name': 'Nationwide metro', 'x': 1}]
    result['report_data']['loan_purpose_over_time'] = [{'year': 2025, 'Home Purchase': 1}]
    z, _ = _zip(result, 'lender')
    assert b'Nationwide metro' not in z.read('data.csv')
    result['report_data']['section2']['by_purpose'] = {}
    result['peer_list'] = []
    z, _ = _zip(result, 'lender')
    assert len(_csv(z, 'comparisons.csv')) == 0 and len(_dta(z, 'peers.dta')) == 0


# ---- Area Report ---------------------------------------------------------------------------

def _area_result(area_rows):
    rd = _area(area_rows, PAGE, export_years=FIVE)
    md = {'counties': ['01001'], 'county_names': ['A County, AL'], 'years': PAGE, 'cbsa': None, 'cbsa_name': None,
          'filters': {'actionTaken': 'origination', 'loanPurpose': ['home-purchase', 'refinance', 'home-equity']}}
    return {'success': True, 'report_data': rd, 'metadata': md}


def _excel_view(result):
    from justdata.apps.dataexplorer.blueprint import _excel_report_data
    return _excel_report_data(result)


def test_area_zip(area_offline):
    rows = _rows(3, 2500) + _rows(4, 2500, lei='OTHER', name='Other Lender')
    result = _area_result(rows)
    data, name = de.build_zip(result, _excel_view(result), 'area')
    z = zipfile.ZipFile(io.BytesIO(data))
    assert set(z.namelist()) == {'data.csv', 'data.dta', 'dictionary.csv', 'README.txt'}
    d = _csv(z, 'data.csv')
    _same_frame(d, _dta(z, 'data.dta'))
    assert set(d['role']) >= {'market', 'population', 'lender'}
    assert set(d['loan_purpose']) == {'purchase', 'refinance', 'equity'}
    market = d[(d['role'] == 'market') & (d['measure'] == 'share') & d['denominator'].notna() & (d['denominator'] > 0)]
    assert len(market) > 20 and sorted(market['year'].unique()) == FIVE
    assert np.allclose(market['share'], market['count'] / market['denominator'] * 100, atol=1e-4)
    assert set(d['geography_id']) == {'01001'} and set(d['geography_type']) == {'county'}
    lenders = d[d['role'] == 'lender']
    assert set(lenders['lender_name']) >= {'Other Lender'} and lenders['lei'].isna().all() and lenders['year'].isna().sum() > 0
    assert 'market_concentration' in set(d['topic']) and 'loan_dollars' in set(d['topic'])
    assert d[d['topic'] == 'loan_costs']['value'].notna().all()


# ---- Endpoint -------------------------------------------------------------------------------

@pytest.fixture
def app():
    from justdata.main.app import create_app
    a = create_app()
    a.config['TESTING'] = True
    return a


def _store_report(monkeypatch, result, owner='owner-1', report_type='lender'):
    from justdata.apps.dataexplorer import job_service, job_store
    store = job_store.InMemoryJobStore()
    service = job_service.JobService(store)
    rec = service.new_record(owner, 'staff', report_type, {}, job_id='abc')
    chunks, meta = job_service.pack_result(result)
    expires = service.now() + job_service.timedelta(days=90)
    store.put_result('abc', rec['run_token'], chunks, expires)
    rec.update({'status': job_store.DONE, 'result': dict(meta, expires_at=expires, stored_at=service.now(),
                                                         token=rec['run_token'])})
    store.create(rec)
    job_store.set_job_store(store)
    monkeypatch.setattr(job_service, '_service', service)


def _post(app, uid, utype, body):
    client = app.test_client()
    with client.session_transaction() as s:
        s['firebase_user'] = {'uid': uid, 'email': uid + '@example.org', 'email_verified': True}
        s['user_type'] = utype
    return client.post('/dataexplorer/api/export-report-data', json=body)


def test_endpoint_owner_downloads_and_others_are_refused(app, monkeypatch, fake_cbsa):
    from justdata.apps.dataexplorer import job_store
    try:
        _store_report(monkeypatch, _lender_result())
        ok = _post(app, 'owner-1', 'staff', {'report_type': 'lender', 'job_id': 'abc'})
        assert ok.status_code == 200 and ok.mimetype == 'application/zip'
        assert 'attachment' in ok.headers['Content-Disposition'] and 'claude' not in ok.headers['Content-Disposition'].lower()
        assert 'data.dta' in zipfile.ZipFile(io.BytesIO(ok.data)).namelist()
        other = _post(app, 'someone-else', 'staff', {'report_type': 'lender', 'job_id': 'abc'})
        assert other.status_code == 404 and other.mimetype == 'application/json'
        assert 'run it again' in other.get_json()['error'].lower()
        admin = _post(app, 'admin-1', 'admin', {'report_type': 'lender', 'job_id': 'abc'})
        assert admin.status_code == 200
        assert _post(app, 'owner-1', 'staff', {'report_type': 'area', 'job_id': 'abc'}).status_code == 400
        assert _post(app, 'owner-1', 'staff', {'report_type': 'lender', 'job_id': 'missing'}).status_code == 404
        assert _post(app, 'owner-1', 'staff', {'report_type': 'bad', 'job_id': 'abc'}).status_code == 400
    finally:
        job_store.set_job_store(None)


def test_peers_file_has_a_year_for_each_peer_row():
    from justdata.apps.dataexplorer import data_export as de
    df = de.peers_frame({'peer_list': [
        {'lei': 'L1', 'name': 'A', 'type': 'Bank', 'loans': 10, 'purpose': 'purchase', 'year': 2023, 'chosen_by': 'rule'},
        {'lei': 'L1', 'name': 'A', 'type': 'Bank', 'loans': 12, 'purpose': 'purchase', 'year': 2024, 'chosen_by': 'rule'},
        {'lei': 'L2', 'name': 'B', 'type': 'Bank', 'loans': 5, 'purpose': None, 'chosen_by': 'user'}]})
    assert list(df.columns) == ['lei', 'name', 'type', 'loans', 'purpose', 'year', 'chosen_by']
    assert df['year'].tolist()[:2] == [2023, 2024] and df['year'].isna().tolist() == [False, False, True]
    assert any(r['variable'] == 'year' and r['file'].startswith('peers.csv') for r in de.dictionary_rows('loans', 'lender'))
