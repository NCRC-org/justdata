"""Method sentences LendSight's downloads share with its web Methods.

The web Methods (lendsight_methods.html) carries the same words. The Excel
Methods sheet and the PDF methods page add them from here, and the Connecticut
note only for a report that has a Connecticut area.
"""
from typing import Any, Dict, Optional

LOAN_PURPOSE_RULE = ('The analysis covers the loan purposes selected for the report. The default is home purchase only. '
                     'Home purchase is loan purpose 1, refinance and cash-out refinance are 31 and 32, and home '
                     'equity lending is 2 and 4.')

LIEN_RULE = ('Home purchase and refinance loans are first lien only (lien status = 1). Home equity loans are not '
             'filtered by lien status, because many are second liens.')

POPULATION_WHO = 'The population figures in this report count all persons of all ages who live in the area.'

CENSUS_FILES = ('Population Demographics use the 2010 Census (Summary File 1), the 2020 Census (redistricting data '
                'file, PL 94-171, tables P1 and P2) and American Community Survey (ACS) 5-year estimates.')

CONNECTICUT_LOANS = ('About 0.1% of Connecticut loans from 2018 to 2021 sit in a tract that cannot be placed in a '
                     'planning region.')

CONNECTICUT_NOTE = ('Connecticut can be analyzed by old county or by planning region. ' + CONNECTICUT_LOANS +
                    ' Old county reports include those loans. Planning region reports leave them out.')


def is_connecticut(metadata: Optional[Dict[str, Any]]) -> bool:
    """True when any area in the report is in Connecticut (names read "Hartford County, Connecticut")."""
    from justdata.shared.reporting.pptx.places import describe
    md = metadata or {}
    return bool(describe(md.get('counties') or md.get('county_name')).connecticut)
