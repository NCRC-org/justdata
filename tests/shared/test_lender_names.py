"""Lender names in proper case (Jay, 2026-12-06): HMDA and CRA names arrive
in capitals; reports show proper case, with acronyms, brands, state codes and
small words handled. Mixed-case names (FDIC branch data) are left alone."""

import pytest

from justdata.shared.utils.lender_names import proper_case

CASES = [
    ("ROCKET MORTGAGE", "Rocket Mortgage"),
    ("MANUFACTURERS AND TRADERS TRUST COMPANY", "Manufacturers and Traders Trust Company"),
    ("JPMORGAN CHASE BANK, N.A.", "JPMorgan Chase Bank, N.A."),
    ("BANK OF AMERICA", "Bank of America"),
    ("PNC BANK", "PNC Bank"),
    ("TD BANK, N.A.", "TD Bank, N.A."),
    ("U.S. BANK", "U.S. Bank"),
    ("USAA FEDERAL SAVINGS BANK", "USAA Federal Savings Bank"),
    ("HSBC BANK USA", "HSBC Bank USA"),
    ("BMO HARRIS BANK", "BMO Harris Bank"),
    ("CROSSCOUNTRY MORTGAGE", "CrossCountry Mortgage"),
    ("LOANDEPOT.COM, LLC", "loanDepot.com, LLC"),
    ("PEOPLE'S UNITED BANK", "People's United Bank"),
    ("BANK-FUND STAFF FEDERAL CREDIT UNION", "Bank-Fund Staff Federal Credit Union"),
    ("LAKE FOREST BANK & TRUST CO.NA", "Lake Forest Bank & Trust Co. N.A."),
    ("WASHINGTON FEDERAL (SEATTLE, WA; CRA ID 3-0000028088)", "Washington Federal (Seattle, WA; CRA ID 3-0000028088)"),
    ("FIRST FINANCIAL BANK (CINCINNATI, OH)", "First Financial Bank (Cincinnati, OH)"),
    ("1ST SOURCE BANK", "1st Source Bank"),
    ("DHI MORTGAGE COMPANY, LTD.", "DHI Mortgage Company, Ltd."),
    ("MCLEAN MORTGAGE CORPORATION", "McLean Mortgage Corporation"),
    ("THE HUNTINGTON", "The Huntington"),
    ("manufacturers and traders trust company", "Manufacturers and Traders Trust Company"),
    # Verified online for the 500 largest 2025 HMDA lenders (2026-12-06)
    ("SOFI BANK", "SoFi Bank"), ("KEYBANK", "KeyBank"), ("SCHOOLSFIRST", "SchoolsFirst"),
    ("BANCFIRST", "BancFirst"), ("OCEANFIRST BANK", "OceanFirst Bank"), ("BANK OZK", "Bank OZK"),
    ("M/I FINANCIAL", "M/I Financial"), ("CLICK N' CLOSE", "Click n' Close"),
    ("ARK-LA-TEX FINANCIAL SERVICES", "Ark-La-Tex Financial Services"), ("JET HOMELOANS", "Jet HomeLoans"),
    ("PRIMELENDING, A PLAINSCAPITAL COMPANY", "PrimeLending, a PlainsCapital Company"),
    ("MIDFLORIDA CREDIT UNION", "MidFlorida Credit Union"), ("DAS ACQUISITION COMPANY", "DAS Acquisition Company"),
    # Remaining 2025 HMDA and CRA lenders, verified online (2026-12-06)
    ("SERVISFIRST BANK", "ServisFirst Bank"), ("BNY MELLON, N.A.", "BNY Mellon, N.A."),
    ("VERABANK,N.A.", "VeraBank, N.A."), ("WEX BANK", "WEX Bank"), ("CASE CREDIT UNION", "CASE Credit Union"),
    ("CASE STUDY BANK", "Case Study Bank"), ("MAINSTREET BANK", "MainStreet Bank"),
    ("STATE BANK OF DE KALB", "State Bank of De Kalb"), ("FOND DU LAC CREDIT UNION", "Fond du Lac Credit Union"),
    ("COOPERATIVA DE AHORRO Y CREDITO DR. MANUEL ZENO GANDIA",
     "Cooperativa de Ahorro y Credito Dr. Manuel Zeno Gandia"),
    ("JONES LANG LASALLE MULTIFAMILY", "Jones Lang LaSalle Multifamily"), ("METRO CU", "Metro CU"),
    ("FIRST STATE BANK OF ST. CHARLES, MISSOURI", "First State Bank of St. Charles, Missouri"),
]


def test_source_casing_is_rebuilt_for_hmda_and_cra_names():
    """de_hmda carries mechanical casing ("Loandepot.Com"); force rebuilds it."""
    assert proper_case("Loandepot.Com", force=True) == "loanDepot.com"
    assert proper_case("Sofi Bank", force=True) == "SoFi Bank"


@pytest.mark.parametrize("raw,shown", CASES)
def test_proper_case(raw, shown):
    assert proper_case(raw) == shown


def test_mixed_case_and_empty_values_are_left_alone():
    assert proper_case("Wells Fargo Bank") == "Wells Fargo Bank"       # FDIC names, BranchSight
    assert proper_case("Lender without a roster name (agency 1, OCC; respondent ID 0000003878)").startswith("Lender without")
    assert proper_case("") == "" and proper_case(None) is None and proper_case("123") == "123"
