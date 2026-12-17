"""BizSight lender names from the CRA roster (2026-12-06)."""
import pytest

from justdata.apps.bizsight.report_builder import clean_lender_name


@pytest.mark.parametrize("raw,shown", [
    # "National Bank" is part of the name, not a suffix to drop
    ("OLD NATIONAL BANK", "Old National Bank"),
    ("CITY NATIONAL BANK", "City National Bank"),
    ("THE HUNTINGTON NATIONAL BANK", "The Huntington National Bank"),
    # charter suffixes in every spelling CRA uses
    ("FIFTH THIRD BANK, N A", "Fifth Third Bank"),
    ("SHORE UNITED BANK, N.A", "Shore United Bank"),
    ("STATE BANK OF THE LAKES, N. A", "State Bank of the Lakes"),
    ("JPMORGAN CHASE BANK NA", "JPMorgan Chase Bank"),
    ("LAKE FOREST BANK & TRUST CO.NA", "Lake Forest Bank & Trust Co."),
    ("HINSDALE BANK & TRUST CO., N.A", "Hinsdale Bank & Trust Co."),
    ("WELLS FARGO BANK, NATIONAL ASSOCIATION", "Wells Fargo Bank"),
    ("US BANK NA", "U.S. Bank"),
    ("AMERICAN EXPRESS NATIONAL BANK", "American Express"),
    # a name that only ends in the letters NA keeps them
    ("BANK OF CHINA", "Bank of China"),
])
def test_cra_names_are_cleaned_and_cased(raw, shown):
    assert clean_lender_name(raw) == shown
