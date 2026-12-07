"""Lender names in proper case (Jay, 2026-12-06).

HMDA and CRA report lender names in capitals ("MANUFACTURERS AND TRADERS
TRUST COMPANY"); FDIC branch data already has proper case. Reports show
"Manufacturers and Traders Trust Company". Only a name in one case (all
capitals or all lowercase) is changed; a mixed-case name is taken as cased.

Rules: acronyms and short letter groups stay in capitals (PNC, TD, FSB, LLC,
N.A., HSBC, USAA); small joining words are lowercase inside a name (of, and,
the); a few brands keep their own spelling (JPMorgan, loanDepot); two-letter
state codes after a comma stay in capitals ("(Seattle, WA)"); an apostrophe
does not start a new word ("People's").
"""

import re

# Kept in capitals even though they contain a vowel or are longer than three
# letters. Short groups with no vowel (PNC, FSB, LLC, HSBC) are kept by rule.
ACRONYMS = {
    "USA", "US", "USAA", "BMO", "UMB", "UBS", "BOK", "CIT", "CIBC", "BBVA", "MUFG", "TIAA", "ESL", "NA",
    "AMG", "AOD", "BNC", "CRA", "ID", "LEI", "RSSD", "FCU", "SB", "FSB", "SSB", "BB&T", "TCF", "UICCU",
    "MIDFIRST", "NBKC", "NEXA", "ACNB", "CNB", "FNB", "NBT", "PSECU", "DCU", "BECU", "SECU", "GECU",
    "LGE", "VA", "FHA", "HUD", "II", "III", "IV", "DHI", "AIG", "TIB", "UWM",
    # Verified online for the 500 largest 2025 HMDA lenders (2026-12-06)
    "DBA", "EQ", "OCMBC", "EMM", "BOKF", "JMAC", "ACA", "DFCU", "NMSI", "TPO", "OZK", "AAA", "GTE", "HMAC", "DAS",
    # Verified online for the remaining 2025 HMDA and CRA lenders (2026-12-06)
    "APCI", "ARC", "BNY", "CIS", "CME", "CU", "CUSB", "ESSA", "GFA", "IAA", "IBC", "INB", "NESC", "OSB",
    "PFCU", "UFCW", "UIF", "USC", "USF", "USX", "WEX",
}
BRANDS = {
    "JPMORGAN": "JPMorgan", "LOANDEPOT": "loanDepot", "LOANDEPOT.COM": "loanDepot.com",
    "PENNYMAC": "PennyMac", "AMERIHOME": "AmeriHome", "AMERISAVE": "AmeriSave", "NEWREZ": "NewRez",
    "CROSSCOUNTRY": "CrossCountry", "SUNTRUST": "SunTrust", "MIDFIRST": "MidFirst", "FIRSTBANK": "FirstBank",
    "MCLEAN": "McLean", "MCDONALD": "McDonald", "IBERIABANK": "IberiaBank", "TOWNEBANK": "TowneBank",
    "WEBBANK": "WebBank", "SOUTHSTATE": "SouthState", "NAVY": "Navy", "CO.NA": "Co. N.A.",
    # Verified online for the 500 largest 2025 HMDA lenders (2026-12-06): how each
    # company writes the word in its own name. AP style: an all-caps brand that is
    # not read letter by letter is written in normal case (MIDFLORIDA -> MidFlorida).
    "SOFI": "SoFi", "SCHOOLSFIRST": "SchoolsFirst", "GREENSTATE": "GreenState", "AMWEST": "AmWest",
    "PRIMELENDING": "PrimeLending", "PLAINSCAPITAL": "PlainsCapital", "GOODLEAP": "GoodLeap",
    "KEYBANK": "KeyBank", "HOMEXPRESS": "HomeXpress", "COMMUNITYAMERICA": "CommunityAmerica",
    "WESBANCO": "WesBanco", "ORIGINPOINT": "OriginPoint", "SECURITYNATIONAL": "SecurityNational",
    "NEXBANK": "NexBank", "LEADERONE": "LeaderOne", "RESICENTRAL": "ResiCentral",
    "HOMEAMERICAN": "HomeAmerican", "CALCON": "CalCon", "LOANUNITED.COM": "LoanUnited.com",
    "ADVANTAGEFIRST": "AdvantageFirst", "BANCFIRST": "BancFirst", "MIDFLORIDA": "MidFlorida",
    "LENDSURE": "LendSure", "FIRSTTRUST": "FirstTrust", "BOXCAR": "BoxCar", "CLEAREDGE": "ClearEdge",
    "BANKPLUS": "BankPlus", "OCEANFIRST": "OceanFirst", "LENDINGONE": "LendingOne",
    "INTERLINC": "InterLinc", "AMERICU": "AmeriCU", "BANKSOUTH": "BankSouth", "ONEAZ": "OneAZ",
    "HOMETRUST": "HomeTrust", "FLEXPOINT": "FlexPoint", "ST.": "St.", "DR.": "Dr.",
    # Verified online for the remaining 2025 HMDA and CRA lenders (2026-12-06)
    "ABBYBANK": "AbbyBank", "BANKCENTRE": "BankCentre", "BANKFINANCIAL": "BankFinancial",
    "BANKUNITED": "BankUnited", "BANKWEST": "BankWest", "BAYFIRST": "BayFirst", "CALPRIVATE": "CalPrivate",
    "COREFIRST": "CoreFirst", "EVERBANK": "EverBank", "FIRSTLIGHT": "FirstLight", "FVCBANK": "FVCbank",
    "HOMEKEY": "HomeKey", "INCREDIBLEBANK": "IncredibleBank", "LASALLE": "LaSalle", "LENDINGCLUB": "LendingClub",
    "MASSMUTUAL": "MassMutual", "METROWEST": "MetroWest", "MIDWESTONE": "MidWestOne",
    "MORTGAGECOUNTRY": "MortgageCountry", "MORTGAGEONE": "MortgageOne", "NEXTIER": "NexTier",
    "NEXTMORTGAGE": "NextMortgage", "PENNCREST": "PennCrest", "PEOPLESCHOICE": "PeoplesChoice",
    "PEOPLESSOUTH": "PeoplesSouth", "PRIORITYONE": "PriorityOne", "ROUNDPOINT": "RoundPoint",
    "SERVISFIRST": "ServisFirst", "SKYPOINT": "SkyPoint", "SOUTHPOINT": "SouthPoint", "STATEBANK": "StateBank",
    "TRISTATE": "TriState", "TRUHOME": "TruHome", "TRUSTTEXAS": "TrustTexas", "UNIBANK": "UniBank",
    "VALLEYSTAR": "ValleyStar", "VERABANK": "VeraBank", "VISIONBANK": "VisionBank", "WESTSTAR": "WestStar",
    "WYHY": "WyHy",
}
# Exact names, checked first: how the lender writes its own name, verified
# online for the 500 largest 2025 HMDA lenders (2026-12-06). Keyed by the name
# in capitals.
NAME_OVERRIDES = {
    "M/I FINANCIAL": "M/I Financial",
    "CLICK N' CLOSE": "Click n' Close",
    "ARK-LA-TEX FINANCIAL SERVICES": "Ark-La-Tex Financial Services",
    "JET HOMELOANS": "Jet HomeLoans",
    "TOWNE BANK": "TowneBank",
    "US BANK": "U.S. Bank",
    # Remaining 2025 HMDA and CRA lenders (2026-12-06): words that are common
    # elsewhere ("Case", "Main", "My"), so they are fixed for this name only.
    "CASE CREDIT UNION": "CASE Credit Union",
    "FIRST IC": "First IC",
    "COMMERCIAL BANK & TRUST OF PA": "Commercial Bank & Trust of PA",
    "CORTRUST BANK": "CorTrust Bank",
    "HEALTHCARE ASSOCIATES CREDIT UNION": "HealthCare Associates Credit Union",
    "KNOXVILLE TVA EMPLOYEES CREDIT UNION": "Knoxville TVA Employees Credit Union",
    "MAINSTREET BANK": "MainStreet Bank",
    "MY CREDIT UNION": "MY Credit Union",
    "STATE BANK OF DE KALB": "State Bank of De Kalb",
    "SUNWEST FEDERAL CREDIT UNION": "SunWest Federal Credit Union",
    "TVA COMMUNITY CREDIT UNION": "TVA Community Credit Union",
}

SUFFIXES = {"INC": "Inc.", "CORP": "Corp.", "LTD": "Ltd.", "CO": "Co.", "INC.": "Inc.", "CORP.": "Corp.",
            "LTD.": "Ltd.", "CO.": "Co."}
SMALL = {"of", "and", "the", "for", "at", "in", "on", "by", "to", "a", "an", "or", "de", "la", "del", "du", "y"}
_VOWELS = set("AEIOUY")


def _word(token: str, first: bool, after_comma: bool) -> str:
    """One space-separated token, keeping its punctuation."""
    m = re.match(r"^([(\"']*)(.*?)([)\"',;:]*)$", token)
    lead, core, trail = m.group(1), m.group(2), m.group(3)
    if not core:
        return token
    upper = core.upper()
    if upper in BRANDS:
        out = BRANDS[upper]
    elif upper in SUFFIXES and not first:
        out = SUFFIXES[upper]
    elif "." in core.strip(".") and all(p.isalpha() and len(p) == 1 for p in core.strip(".").split(".")):
        out = upper                                   # N.A., U.S.
    elif "." in core and not core.endswith("."):      # CO.NA, LOANDEPOT.COM: case each part
        out = ".".join(_word(p, first and i == 0, False) for i, p in enumerate(core.split(".")))
    elif "-" in core:
        out = "-".join(_word(p, first and i == 0, False) for i, p in enumerate(core.split("-")))
    elif re.fullmatch(r"\d+(ST|ND|RD|TH)", upper):
        out = upper[:-2] + upper[-2:].lower()         # 1st, 2nd
    elif any(ch.isdigit() for ch in core):
        out = upper                                   # IDs stay
    elif upper in ACRONYMS:
        out = upper
    elif len(core) == 2 and after_comma:
        out = upper                                   # a state code: (Seattle, WA)
    elif len(core) <= 4 and not (_VOWELS & set(upper)):
        out = upper                                   # PNC, TD, FSB, LLC, HSBC
    elif core.lower() in SMALL and not first:
        out = core.lower()
    elif upper.startswith("MC") and len(core) > 3:
        out = "Mc" + core[2:].capitalize()
    else:
        out = core.capitalize()
        out = re.sub(r"'([A-Z])\b", lambda x: "'" + x.group(1).lower(), out)   # People's
        out = re.sub(r"&([a-z])", lambda x: "&" + x.group(1).upper(), out)       # A&m -> A&M
    return lead + out + trail


def proper_case(name, force=False):
    """A one-case lender name in proper case; a mixed-case name unchanged
    unless force is set. HMDA and CRA names pass force=True: their source
    casing is mechanical ("Loandepot.Com"), so it is rebuilt from capitals."""
    if not isinstance(name, str) or not name.strip():
        return name
    override = NAME_OVERRIDES.get(" ".join(name.upper().split()))
    if override:
        return override
    if force:
        name = name.upper()
    letters = [c for c in name if c.isalpha()]
    if not letters or (any(c.islower() for c in letters) and any(c.isupper() for c in letters)):
        return name                                   # already mixed case
    # "VERABANK,N.A." -> "VeraBank, N.A.": a comma always takes a space after it.
    tokens = re.sub(r",(?=[^\s,])", ", ", name.upper()).split(" ")
    out, after_comma, depth = [], False, 0
    for i, token in enumerate(tokens):
        depth += token.count("(")
        # A two-letter word after a comma is a state code only inside parentheses:
        # "(Seattle, WA)", not "Company, Of Westerly" (2026-12-06).
        out.append(_word(token, first=(i == 0), after_comma=after_comma and depth > 0) if token else token)
        depth -= token.count(")")
        after_comma = token.endswith(",")
    return " ".join(out)
