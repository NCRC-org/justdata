"""MergerMeter bank search finds a bank by legal name, HMDA filing name, LEI or RSSD (Jay, 2026-12-18:
Umpqua Bank is "COLUMBIA BANK" in GLEIF, so a search for "umpqua" found nothing)."""
from types import SimpleNamespace
from google.cloud import bigquery

from justdata.apps.mergermeter import blueprint as bp


def test_both_search_queries_match_hmda_name_lei_and_rssd_and_put_exact_ids_first():
    where = bp.BANK_SEARCH_WHERE
    for part in ('LOWER(g.display_name) LIKE', 'LOWER(l.respondent_name) LIKE', 'UPPER(l.lei) = @id',
                 'CAST(l.respondent_rssd AS STRING) = @id', 'ORDER BY id_match DESC'):
        assert part in where
    import inspect
    src = inspect.getsource(bp)
    assert src.count('BANK_SEARCH_WHERE + ') == 2 and src.count('BANK_SEARCH_MATCH + ') == 2


def test_parameters_trim_and_upper_case_the_id():
    params = {p.name: p.value for p in bp.bank_search_params(bigquery, '  ifqsiuc9agqv2ne8cn25 ', 15)}
    assert params == {'search_pattern': '%ifqsiuc9agqv2ne8cn25%', 'id': 'IFQSIUC9AGQV2NE8CN25', 'limit': 15}


def test_hmda_name_shown_only_when_it_differs():
    row = lambda name, hmda: SimpleNamespace(name=name, hmda_name=hmda)
    assert bp.hmda_name_if_different(row('COLUMBIA BANK', 'Umpqua Bank')) == 'Umpqua Bank'
    assert bp.hmda_name_if_different(row('UMPQUA BANK', 'Umpqua Bank')) == ''
    assert bp.hmda_name_if_different(row('X BANK', None)) == ''
