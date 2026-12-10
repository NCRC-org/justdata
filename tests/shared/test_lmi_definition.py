"""The plain-dollar LMI definition and the comparison metro's counties
(shared/reporting/lmi_definition.py), shared by BizSight, LendSight and
BranchSight (Jay, 2026-12-10). Rows below are shaped like the live query's
(values checked live on 2026-12-10)."""

import re

import pytest

from justdata.shared.reporting import lmi_definition as L

WASHINGTON = {'cbsa_code': '47900', 'cbsa_name': 'Washington-Arlington-Alexandria, DC-VA-MD-WV',
              'metro_micro': '1', 'other_counties': 24}
DC_MSA_COUNTIES = [
    {'geoid5': '11001', 'county': 'District of Columbia', 'state': 'District of Columbia'},
    {'geoid5': '24009', 'county': 'Calvert County', 'state': 'Maryland'},
    {'geoid5': '24031', 'county': 'Montgomery County', 'state': 'Maryland'},
    {'geoid5': '24033', 'county': "Prince George's County", 'state': 'Maryland'},
    {'geoid5': '51683', 'county': 'Manassas city', 'state': 'Virginia'},
    {'geoid5': '51685', 'county': 'Manassas Park city', 'state': 'Virginia'},
    {'geoid5': '51013', 'county': 'Arlington County', 'state': 'Virginia'},
    {'geoid5': '54037', 'county': 'Jefferson County', 'state': 'West Virginia'},
]


def montgomery(year=2025, mfi=165100):
    return L.build_info({'msamd': '23224', 'mfi': mfi, 'msa_name': None, 'county': 'Montgomery County',
                         'state': 'Maryland', 'counties': DC_MSA_COUNTIES, **WASHINGTON}, '24031', year)


def dc():
    return L.build_info({'msamd': '47764', 'mfi': 135300, 'msa_name': None, 'county': 'District of Columbia',
                         'state': 'District of Columbia', 'counties': DC_MSA_COUNTIES, **WASHINGTON},
                        '11001', 2025)


def newton():
    return L.build_info({'msamd': '99999', 'mfi': 83700, 'msa_name': None, 'county': 'Newton County',
                         'state': 'Texas', 'cbsa_code': None, 'cbsa_name': None, 'metro_micro': None,
                         'other_counties': 0, 'counties': []}, '48351', 2026)


def capitol():
    return L.build_info({'msamd': '25540', 'mfi': 126600, 'msa_name': 'Hartford-West Hartford-East Hartford, CT',
                         'county': 'Capitol Planning Region', 'state': 'Connecticut',
                         'cbsa_code': '25540', 'cbsa_name': 'Hartford-West Hartford-East Hartford, CT',
                         'metro_micro': '1', 'other_counties': 1,
                         'counties': [{'geoid5': '09110', 'county': 'Capitol Planning Region', 'state': 'Connecticut'},
                                      {'geoid5': '09130', 'county': 'Lower Connecticut River Valley Planning Region',
                                       'state': 'Connecticut'}]}, '09110', 2025)


def test_tract_sentence_has_exact_dollars_and_cutoffs():
    s = L.lmi_tract_sentence(montgomery())
    assert s.startswith("Tract income levels compare each census tract's median family income with the FFIEC "
                        "median family income for the Frederick-Gaithersburg-Bethesda, MD metropolitan division, "
                        "$165,100 in 2025. A tract is low income below 50% of that figure (under $82,550) and "
                        "moderate income from 50% to under 80% (under $132,080).")
    assert '.00' not in s and 'cents' not in s


def test_cutoffs_are_exact():
    info = montgomery(2026, 177400)
    assert (info['low_max'], info['moderate_max'], info['middle_max']) == (88700, 141920, 212880)
    assert L.cutoff(83700, 50) == 41850 and L.cutoff(83700, 80) == 66960
    assert L.cutoff(100001, 50) == 50001  # half up, never cents


def test_borrower_sentence_uses_the_same_figure():
    s = L.lmi_borrower_sentence(montgomery(), several_years=False)
    assert "each borrower's reported income" in s and '$165,100 in 2025' in s
    assert 'A borrower is low income below 50% of that figure (under $82,550)' in s
    assert 'Earlier years' not in s


def test_division_msa_and_non_metro_naming():
    assert L.area_phrase(montgomery()) == 'Frederick-Gaithersburg-Bethesda, MD metropolitan division'
    assert L.area_phrase(capitol()) == 'Hartford-West Hartford-East Hartford, CT metro area'
    assert L.area_phrase(newton()) == 'non-metropolitan part of Texas'
    assert '$83,700 in 2026' in L.lmi_tract_sentence(newton())


def test_division_names_follow_the_data_year():
    assert L.division('23224', 2025)['name'] == 'Frederick-Gaithersburg-Bethesda, MD'
    assert L.division('23224', 2021)['name'] == 'Frederick-Gaithersburg-Rockville, MD'
    assert L.division('47894', 2023)['name'] == 'Washington-Arlington-Alexandria, DC-VA-MD-WV'
    assert L.division('47764', 2024)['name'] == 'Washington, DC-MD'
    assert L.division('43524', 2018)['name'] == 'Silver Spring-Frederick-Rockville, MD'
    assert L.division('47900', 2025) is None  # an MSA, not a division


def test_msa_missing_from_cbsa_table_is_named_from_the_static_table():
    info = L.build_info({'msamd': '17410', 'mfi': 98000, 'msa_name': None, 'county': 'Cuyahoga County',
                         'state': 'Ohio', 'counties': []}, '39035', 2025)
    assert info['area_kind'] == 'metro' and info['area_name'] == 'Cleveland, OH'


def test_methods_paragraph_rule_years_and_division_inside_the_metro():
    p = L.lmi_methods_paragraph(montgomery(), borrower=True)
    assert 'the metropolitan division where a metro area is split into divisions, otherwise the metro area, ' \
           'otherwise the non-metropolitan part of the state' in p
    assert "Each year uses that year's FFIEC figure and area" in p
    assert 'redrew some metropolitan divisions for 2024 data' in p
    assert "or a borrower's reported income" in p
    assert 'In 2025, Montgomery County, MD, was in the Frederick-Gaithersburg-Bethesda, MD metropolitan ' \
           'division, with a figure of $165,100' in p
    assert 'one part of the Washington-Arlington-Alexandria, DC-VA-MD-WV metro area' in p
    assert 'borrower' not in L.lmi_methods_paragraph(montgomery())


def test_methods_paragraph_non_metro_and_same_metro_say_no_more():
    assert 'not the same' not in L.lmi_methods_paragraph(newton())
    assert 'part of the' not in L.lmi_methods_paragraph(capitol()).split('In 2025')[1]


def test_micro_area_county_explains_the_state_figure():
    info = L.build_info({'msamd': '99999', 'mfi': 90000, 'msa_name': None, 'county': 'Litchfield County',
                         'state': 'Connecticut', 'cbsa_code': '45860', 'cbsa_name': 'Torrington, CT',
                         'metro_micro': '2', 'other_counties': 0, 'counties': []}, '09005', 2025)
    assert L.lmi_methods_paragraph(info).count('Torrington') == 0  # alone in it: no comparison metro
    info['metro']['other_counties'] = 1
    assert 'is not a metro area, so FFIEC uses the state' in L.lmi_methods_paragraph(info)


def test_dc_first_mention_then_dc():
    info = dc()
    assert info['county'] == 'Washington, DC'
    p = L.lmi_methods_paragraph(info)
    assert 'In 2025, Washington, DC, was in the Washington, DC-MD metropolitan division' in p
    assert 'District of Columbia' not in p
    s = L.metro_counties_sentence(info)
    assert s.startswith('The Washington-Arlington-Alexandria, DC-VA-MD-WV metro area includes Washington, DC, '
                        'the area in this report, along with three counties in Maryland')


def test_metro_county_list_subject_first_then_state_and_county_order():
    s = L.metro_counties_sentence(montgomery())
    assert s == ('The Washington-Arlington-Alexandria, DC-VA-MD-WV metro area includes Montgomery County, MD, '
                 'the county in this report, along with Washington, DC, two other counties in Maryland '
                 "(Calvert County and Prince George's County), three counties in Virginia (Arlington County, "
                 'Manassas city and Manassas Park city) and one county in West Virginia (Jefferson County).')


def test_metro_county_list_connecticut_and_none():
    assert L.metro_counties_sentence(capitol()) == (
        'The Hartford-West Hartford-East Hartford, CT metro area includes Capitol Planning Region, CT, the '
        'county in this report, along with one other planning region in Connecticut (Lower Connecticut River '
        'Valley Planning Region).')
    assert L.metro_counties_sentence(newton()) == ''
    assert L.metro_counties_sentence(None) == '' and L.lmi_tract_sentence(None) == ''


def test_no_oxford_comma_anywhere():
    texts = [L.lmi_tract_sentence(montgomery()), L.lmi_methods_paragraph(montgomery(), borrower=True),
             L.metro_counties_sentence(montgomery()), L.metro_counties_sentence(dc())]
    for t in texts:
        assert not re.search(r', and ', t), t


def test_sql_is_parameter_safe_and_picks_the_table():
    sql = L.lmi_sql('p', '24031', 2025)
    assert '`p.shared.census_legacy`' in sql and "year = '2025'" in sql
    assert "CONCAT(state_code, county_code) = '24031'" in sql
    assert '`p.shared.census`' in L.lmi_sql('p', '24031', 2026)
    with pytest.raises(ValueError):
        L.lmi_sql('p', "24031' OR 1=1 --", 2025)


def test_sql_lists_connecticut_tracts_in_both_codings():
    old = L.lmi_sql('p', '09003', 2025)
    assert 'geoid IN (' in old and "'09110" in old and "'09003" in old
    region = L.lmi_sql('p', '09110', 2021)
    assert 'geoid IN (' in region and "'09003" in region


def test_failed_query_leaves_the_text_out():
    class Boom:
        def result(self, timeout=None):
            raise RuntimeError('no')
    assert L.finish_lmi_info(Boom()) is None
    assert L.finish_lmi_info(None) is None
    assert L.start_lmi_info(lambda: None, 'p', None, 2025) is None


def test_narrative_fact_is_in_dollars():
    from justdata.shared.analysis.narrative.facts import FactSet
    fs = FactSet('lendsight', 'Montgomery County, MD', [2021, 2025])
    L.add_lmi_fact(fs, montgomery())
    f = fs.get('lmi.area_mfi')
    assert f.unit == 'dollars' and f.display == '$165,100' and f.value == 165100
    assert '$82,550' in fs.reference['dollars'] and '$132,080' in fs.reference['dollars']


def test_inclusive_wording_for_hmda_flags():
    t = L.lmi_texts(montgomery(), borrower=True, inclusive=True)
    assert 'A tract is low income at or below 50% of that figure ($82,550 or less) and moderate income above ' \
           '50% up to 80% ($132,080 or less).' in t['tract']
    assert 'A borrower is low income at or below 50%' in t['borrower']
    assert 'exactly at a cutoff in the lower group' in t['methods'] and 'under' not in t['methods']
    assert L.lmi_texts(montgomery())['borrower'] == ''
