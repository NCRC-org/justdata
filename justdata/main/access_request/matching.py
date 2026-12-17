"""Match a visitor to an organization in the nightly BigQuery copy of HubSpot.

Read only. Never calls the HubSpot API and never writes to BigQuery.

Data: ``justdata-ncrc.hubspot.companies`` (id, name, domain, city, state) is loaded
once into memory, kept for a few hours and searched there. ``hubspot.contacts`` is
only touched by ``staff_facts``.

Every public function returns an empty result (or None) and never raises when the
data cannot be read. A failed load is retried after a short wait. If an older copy
is already in memory it keeps serving until a reload works.

Privacy: no log line holds an email address, a domain taken from an email or a
typed company name. Logs carry counts and exception class names only.
"""
from __future__ import annotations

import difflib
import logging
import math
import os
import re
import threading
import time
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 4 * 3600
RETRY_AFTER_SECONDS = 60
MAX_QUERY_CHARS = 200

# Seconds a BigQuery read may take inside a visitor's request (the company list load, the staff facts).
BQ_TIMEOUT = 15

# Name search score needed to return a result (0 to 1). Chosen from measurement
# against the real table, see the build notes in the pull request.
NAME_SCORE_THRESHOLD = 0.75
# Results further than this below the best score are dropped.
NAME_SCORE_WINDOW = 0.20

# Same list the retired HubSpot daily sync used to hold, plus a few more.
PERSONAL_EMAIL_DOMAINS = frozenset(
    {
        "gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "rocketmail.com",
        "hotmail.com", "outlook.com", "live.com", "msn.com", "aol.com",
        "icloud.com", "me.com", "mac.com", "protonmail.com", "proton.me", "pm.me",
        "mail.com", "zoho.com", "fastmail.com", "tutanota.com", "tuta.com",
        "hey.com", "gmx.com", "gmx.net", "duck.com", "comcast.net", "verizon.net",
        "att.net", "sbcglobal.net", "bellsouth.net", "earthlink.net", "cox.net",
        "charter.net", "optonline.net", "frontier.com", "windstream.net",
        "juno.com", "netzero.net", "mindspring.com", "roadrunner.com", "rr.com",
    }
)
_PERSONAL_PREFIXES = ("yahoo.", "hotmail.", "outlook.", "live.", "gmx.")


@dataclass(frozen=True)
class Company:
    id: str
    name: str
    city: str
    state: str


# ---------------------------------------------------------------------------
# Domains
# ---------------------------------------------------------------------------

_SECOND_LEVEL_LABELS = frozenset(
    {"co", "com", "org", "net", "gov", "edu", "ac", "or", "ne", "go", "gob", "mil", "nom", "sch"}
)
# Labels that sit under a US state's ".us" space and are shared by many unrelated bodies.
_US_SHARED_LABELS = frozenset(
    {"k12", "state", "cc", "lib", "tec", "pvt", "gen", "dst", "isa", "nsn", "fed", "ci", "co", "city", "town", "tn"}
)
_US_STATE_CODES = frozenset(
    "al ak az ar ca co ct de dc fl ga hi id il in ia ks ky la me md ma mi mn ms mo mt ne nv "
    "nh nj nm ny nc nd oh ok or pa ri sc sd tn tx ut vt va wa wv wi wy pr gu vi as mp".split()
)
_HOST_SUFFIXES = frozenset(
    {"github.io", "herokuapp.com", "appspot.com", "web.app", "firebaseapp.com", "blogspot.com",
     "wordpress.com", "squarespace.com", "wixsite.com", "weebly.com", "azurewebsites.net",
     "cloudfront.net", "netlify.app", "vercel.app", "pages.dev",
     # multi-tenant hosts: every customer gets a subdomain, so a parent match proves nothing
     "sharepoint.com", "sharepoint.us", "sharepoint.cn", "sharepoint.de",
     "onmicrosoft.com", "onmicrosoft.us", "sites.google.com", "googleusercontent.com",
     "googlesites.com", "myshopify.com", "godaddysites.com", "notion.site", "webflow.io",
     "carrd.co", "canva.site", "wixstudio.io", "mailchimpsites.com", "hubspotpagebuilder.com",
     "hs-sites.com", "azurestaticapps.net", "windows.net", "cloudapp.azure.com",
     "azureedge.net", "amazonaws.com", "elasticbeanstalk.com", "onrender.com", "fly.dev",
     "workers.dev", "glitch.me", "surge.sh", "repl.co", "replit.app", "ngrok.io",
     "typepad.com", "tumblr.com", "livejournal.com",
     "000webhostapp.com", "bubbleapps.io", "framer.website", "strikingly.com", "jimdofree.com",
     "business.site", "square.site", "ucoz.com", "blogspot.ca", "my.salesforce.com",
     "force.com", "atlassian.net"}
)
_LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")


def clean_domain(raw) -> Optional[str]:
    """Reduce a typed or stored domain to a bare lowercase host, or None.

    Drops the scheme, credentials, port, path, query, ``www.`` and a trailing dot.
    """
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text:
        return None
    text = re.split(r"[\s,;]+", text)[0]
    text = text.lstrip("@")
    if "://" in text:
        text = text.split("://", 1)[1]
    text = text.lstrip("/")
    text = re.split(r"[/?#]", text, maxsplit=1)[0]
    if "@" in text:
        text = text.rsplit("@", 1)[1]
    text = re.sub(r":\d+$", "", text)
    text = text.strip(".")
    while text.startswith("www."):
        text = text[4:]
    if "." not in text:
        return None
    labels = text.split(".")
    if not all(_LABEL_RE.match(label) for label in labels):
        return None
    return text


def is_public_suffix(domain: str) -> bool:
    """True when the domain is a shared suffix such as com, co.uk or k12.fl.us."""
    if domain in _HOST_SUFFIXES:
        return True
    labels = domain.split(".")
    if len(labels) == 1:
        return True
    tld = labels[-1]
    if len(labels) == 2:
        if len(tld) == 2 and labels[0] in _SECOND_LEVEL_LABELS:
            return True
        if tld == "us" and labels[0] in _US_STATE_CODES:
            return True
        return False
    if len(labels) == 3 and tld == "us" and labels[1] in _US_STATE_CODES and labels[0] in _US_SHARED_LABELS:
        return True
    return False


def _domain_candidates(domain: str) -> list[str]:
    """The domain and its parents, most specific first, never a public suffix."""
    labels = domain.split(".")
    out = []
    for i in range(len(labels) - 1):
        candidate = ".".join(labels[i:])
        if is_public_suffix(candidate):
            break
        out.append(candidate)
    return out


def _email_domain(email: str) -> Optional[str]:
    if not email or not isinstance(email, str):
        return None
    text = email.strip().lower()
    if text.count("@") != 1:
        return None
    local, host = text.split("@")
    if not local:
        return None
    return clean_domain(host)


def is_personal_email(email: str) -> bool:
    """True for a free personal mailbox provider such as Gmail. These never match by domain."""
    domain = _email_domain(email)
    if not domain:
        return False
    if domain in PERSONAL_EMAIL_DOMAINS:
        return True
    return domain.startswith(_PERSONAL_PREFIXES)


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

_DROP_TOKENS = frozenset({"the", "of", "and", "for", "a", "an", "at", "in"})
_SUFFIX_TOKENS = frozenset(
    {"inc", "incorporated", "llc", "llp", "lp", "ltd", "limited", "na", "corp", "corporation",
     "co", "company", "pllc", "pc", "plc", "nfp"}
)
# Short forms, expanded in both the table and the query so either side can use them.
_EXPANSIONS = {
    "cdc": ("community", "development", "corporation"),
    "cdfi": ("community", "development", "financial", "institution"),
    "cu": ("credit", "union"),
    "fcu": ("federal", "credit", "union"),
    "ha": ("housing", "authority"),
    "pha": ("public", "housing", "authority"),
    "nhs": ("neighborhood", "housing", "services"),
    "st": ("saint",),
    "mt": ("mount",),
    "ft": ("fort",),
    "assn": ("association",),
    "assoc": ("association",),
    "dept": ("department",),
    "natl": ("national",),
    "intl": ("international",),
    "univ": ("university",),
    "cmty": ("community",),
    "comm": ("community",),
    "dev": ("development",),
    "hsg": ("housing",),
    "fin": ("financial",),
    "svcs": ("services",),
    "svc": ("service",),
}
_ALIASES = {"neighbourhood": "neighborhood", "centre": "center", "corp": "corporation"}
# "City of Tampa" is filler when other words remain: "Housing Authority of the City of Tampa".
_FILLER_PHRASES = frozenset({("city", "of"), ("county", "of"), ("town", "of"), ("village", "of")})
# Whole-query short names for large banks. Only where the short name is safe.
_QUERY_ALIASES = {
    "bofa": ("bank of america",),
    "chase": ("jpmorgan chase", "jp morgan chase"),
    "citi": ("citi", "citigroup", "citibank"),
}
MAX_QUERY_WORDS = 12
# Words that describe the kind of organization more than which one it is. They count for less.
_GENERIC = frozenset({"bank", "financial", "group", "holdings", "holding", "bancorp", "bancshares", "services", "service", "national", "federal", "savings", "trust"})
_ALIAS_EXTRA = _GENERIC | {"na", "bank", "co"}
_GEO_FILLER = frozenset({"county", "counties", "greater", "area", "metro", "metropolitan", "region", "regional", "valley"})


def _strip_accents(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))


def _strip_suffix(tokens: list[str]) -> list[str]:
    tokens = list(tokens)
    while len(tokens) > 1 and tokens[-1] in _SUFFIX_TOKENS:
        tokens.pop()
    return tokens


def _drop_filler_phrases(tokens: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(tokens):
        if i + 1 < len(tokens) and (tokens[i], tokens[i + 1]) in _FILLER_PHRASES and len(tokens) > 2:
            i += 2
            continue
        out.append(tokens[i])
        i += 1
    return out


def _initials(text) -> set[str]:
    """Initials of a multi-word name, for matching 'CFPB' to 'Consumer Financial Protection Bureau'.
    Two forms: with and without a legal ending. Names under 3 words give nothing."""
    text = _strip_accents(str(text or "")).lower().replace("&", " and ").replace("'", "")
    words = [w for w in re.findall(r"[a-z0-9]+", text) if w not in _DROP_TOKENS]
    out = set()
    for ws in (words, _strip_suffix(words)):
        if len(ws) >= 3:
            ini = "".join(w[0] for w in ws)
            if 3 <= len(ini) <= 6:
                out.add(ini)
    return out


def _domain_fit(name: str, domain: str) -> float:
    """How well a company name fits a domain, 0 to 1. Used to order companies sharing a domain."""
    label = domain.split(".")[0]
    compact = "".join(normalize_name(name))
    if not label or not compact:
        return 0.0
    if compact == label:
        return 1.0
    if label in _initials(name):
        return 0.95
    if len(label) >= 3 and (label in compact or compact in label):
        return 0.8
    return difflib.SequenceMatcher(None, label, compact).ratio() * 0.7


def normalize_name(text) -> tuple[str, ...]:
    """Name tokens: lowercase, no accents or punctuation, no 'the' or legal endings,
    short forms expanded. 'CDC of Tampa' and 'Community Development Corporation of
    Tampa' give the same tokens."""
    if not text:
        return ()
    text = _strip_accents(str(text)).lower().replace("&", " and ")
    text = text.replace("'", "").replace("\u2019", "")
    # N.A., U.S. style initials: join single letters separated by dots before splitting
    text = re.sub(r"\b([a-z])\.(?=[a-z]\.)", r"\1", text)
    tokens = re.findall(r"[a-z0-9]+", text)
    # "n a" left over from "N.A."
    if len(tokens) > 2 and tokens[-2:] == ["n", "a"]:
        tokens = tokens[:-2] + ["na"]
    tokens = _drop_filler_phrases([t for t in tokens if t not in _DROP_TOKENS or t == "of"])
    tokens = [_ALIASES.get(t, t) for t in tokens if t not in _DROP_TOKENS]
    tokens = _strip_suffix(tokens)
    expanded: list[str] = []
    for t in tokens:
        expanded.extend(_EXPANSIONS.get(t, (t,)))
    expanded = _strip_suffix(expanded)
    kept = [t for t in expanded if t not in _DROP_TOKENS]
    return tuple(kept)


# ---------------------------------------------------------------------------
# In-memory index
# ---------------------------------------------------------------------------


class _Index:
    def __init__(self, rows: list[dict]):
        self.companies: list[Company] = []
        self.tokens: list[tuple[str, ...]] = []
        self.city_tokens: list[frozenset] = []
        self.by_id: dict[str, int] = {}
        self.by_domain: dict[str, list[int]] = defaultdict(list)
        self.domains_of: dict[int, set[str]] = defaultdict(set)
        self.postings: dict[str, list[int]] = defaultdict(list)
        self.place_tokens: set[str] = set()
        self.compact: dict[str, list[int]] = defaultdict(list)
        self.initials: dict[str, list[int]] = defaultdict(list)
        self.single: dict[str, list[int]] = defaultdict(list)

        for row in rows:
            cid = row.get("id")
            name = (row.get("name") or "").strip()
            if cid is None or not name:
                continue
            cid = str(cid)
            if cid in self.by_id:
                continue
            company = Company(
                id=cid,
                name=name,
                city=(row.get("city") or "").strip(),
                state=(row.get("state") or "").strip(),
            )
            idx = len(self.companies)
            self.companies.append(company)
            self.by_id[cid] = idx
            toks = normalize_name(name)
            self.tokens.append(toks)
            ctoks = frozenset(normalize_name(company.city)) | frozenset(
                [company.state.lower()] if company.state else []
            )
            self.city_tokens.append(ctoks)
            self.place_tokens.update(normalize_name(company.city))
            for t in set(toks):
                self.postings[t].append(idx)
            if toks:
                self.compact["".join(toks)].append(idx)
            for ini in _initials(name):
                self.initials[ini].append(idx)
            if len(toks) == 1 and 3 <= len(toks[0]) <= 6 and toks[0].isalpha():
                self.single[toks[0]].append(idx)
            dom = clean_domain(row.get("domain"))
            if dom and not is_public_suffix(dom):
                self.by_domain[dom].append(idx)
                self.domains_of[idx].add(dom)

        n = max(len(self.companies), 1)
        self.idf = {t: math.log((n + 1) / (len(p) + 1)) + 1.0 for t, p in self.postings.items()}
        self.common_cutoff = max(300, n // 25)
        self.trigrams: dict[str, set[str]] = defaultdict(set)
        for t in self.postings:
            for g in _grams(t):
                self.trigrams[g].add(t)
        stable = sorted(range(len(self.companies)), key=self._sort_key)
        rank = {i: r for r, i in enumerate(stable)}
        self.rank = rank
        for dom, lst in self.by_domain.items():
            lst.sort(key=lambda i, d=dom: (-_domain_fit(self.companies[i].name, d), rank[i]))

    def _sort_key(self, i: int):
        c = self.companies[i]
        return (c.name.casefold(), c.id)

    # -- domain --
    def by_email_domain(self, domain: str, limit: int) -> list[Company]:
        for cand in _domain_candidates(domain):
            hits = self.by_domain.get(cand)
            if hits:
                return [self.companies[i] for i in hits[:limit]]
        return []

    # -- name --
    def _token_matches(self, q: str) -> dict[str, float]:
        """Table tokens that match one query token, with a similarity from 0 to 1."""
        out: dict[str, float] = {}
        if q in self.postings:
            out[q] = 1.0
            return out  # an exact word is never also matched to look-alikes
        if len(q) < 5:
            return out  # no fuzzy matching of words of 4 letters or fewer
        counts: dict[str, int] = defaultdict(int)
        grams = _grams(q)
        for g in grams:
            for t in self.trigrams.get(g, ()):
                counts[t] += 1
        need = max(1, len(grams) // 3)
        floor = 0.84 if len(q) >= 6 else 0.8
        for t, c in counts.items():
            if t == q or c < need or abs(len(t) - len(q)) > 3:
                continue
            r = difflib.SequenceMatcher(None, q, t).ratio()
            if r >= floor:
                out[t] = r
        return out

    def _join_and_split(self, qtoks: list[str]) -> list[str]:
        """Words typed split or joined differently from the table: 'Pay Pal' / 'Paypal'."""
        out: list[str] = []
        i = 0
        while i < len(qtoks):
            t = qtoks[i]
            if i + 1 < len(qtoks) and t + qtoks[i + 1] in self.postings:
                out.append(t + qtoks[i + 1])
                i += 2
                continue
            if t not in self.postings and len(t) >= 6:
                best = None
                for k in range(3, len(t) - 2):
                    left, right = t[:k], t[k:]
                    if left in self.postings and right in self.postings:
                        w = self.idf[left] + self.idf[right]
                        if best is None or w > best[0]:
                            best = (w, left, right)
                if best:
                    out.extend([best[1], best[2]])
                    i += 1
                    continue
            out.append(t)
            i += 1
        return out

    def search_name(self, query: str, limit: int) -> list[Company]:
        query = " ".join(query.split()[:MAX_QUERY_WORDS])
        qtoks = list(dict.fromkeys(normalize_name(query)))
        if not qtoks:
            return []
        # A reserved short name means one organization and nothing else: if it is not in
        # the table, there is no suggestion. Never fall through to a look-alike.
        if len(qtoks) == 1 and qtoks[0] in _QUERY_ALIASES:
            return [self.companies[i] for i in self._alias_matches(qtoks[0])[:limit]]
        found: list[int] = []

        def add(ids):
            for i in ids:
                if i not in found:
                    found.append(i)

        # same letters, different spacing
        compact = "".join(qtoks)
        add(sorted(self.compact.get(compact, ()), key=self._sort_key))
        # scored token match
        add(self._score(qtoks))
        respaced = list(dict.fromkeys(self._join_and_split(qtoks)))
        if respaced != qtoks:
            add(self._score(respaced))
        # initials, always ranked below name matches
        raw = re.findall(r"[a-z0-9]+", _strip_accents(query).lower())
        if len(raw) == 1 and 3 <= len(raw[0]) <= 6 and raw[0].isalpha():
            hits = self.initials.get(raw[0], ())
            if 0 < len({self.tokens[i] for i in hits}) <= 4:  # a handful of distinct names, not a crowd
                add(sorted(hits, key=self._sort_key))
        return [self.companies[i] for i in found[:limit]]

    def _alias_matches(self, alias_key: str) -> list[int]:
        """Companies whose name is one of the alias's full names, give or take 'N.A.' or 'Bank'."""
        hits: set[int] = set()
        for full in _QUERY_ALIASES[alias_key]:
            want = frozenset(normalize_name(full))
            if not want:
                continue
            for i in self.postings.get(min(want, key=lambda t: len(self.postings.get(t, ()))), ()):
                toks = set(self.tokens[i])
                if want <= toks and toks - want <= _ALIAS_EXTRA:
                    hits.add(i)
        return sorted(hits, key=lambda i: (len(self.tokens[i]), self._sort_key(i)))

    def _score(self, qtoks: list[str]) -> list[int]:
        if not qtoks:
            return []
        matches = {q: self._token_matches(q) for q in qtoks}
        weights = {q: self.idf.get(q, max(self.idf.values(), default=1.0)) * (0.4 if q in _GENERIC else 1.0) for q in qtoks}
        total_w = sum(weights.values())
        if total_w <= 0:
            return []
        # a distinctive typed word that is nowhere in the table, not even misspelled, points to another organization
        unknown = sum(1 for q in qtoks if not matches[q] and len(q) >= 5 and q not in self.place_tokens)

        pre: dict[int, float] = defaultdict(float)
        for q, m in matches.items():
            for t, sim in m.items():
                posting = self.postings[t]
                if len(posting) > self.common_cutoff:
                    continue
                for i in posting:
                    pre[i] = max(pre[i], 0.0) + weights[q] * sim / len(m)
        if not pre:
            return []
        cands = sorted(pre, key=lambda i: (-pre[i], i))[:400]

        scored: list[tuple[float, int]] = []
        for i in cands:
            ctoks = set(self.tokens[i])
            ctoks_w = {t: self.idf.get(t, 1.0) * (0.4 if t in _GENERIC else 1.0) for t in ctoks}
            q_hit = 0.0
            c_hit: dict[str, float] = {}
            place_miss = 0
            city_credit: list[str] = []
            for q in qtoks:
                m = matches[q]
                best = 0.0
                for t in ctoks:
                    s = m.get(t, 0.0)
                    if s > best:
                        best = s
                    if s > c_hit.get(t, 0.0):
                        c_hit[t] = s
                if best < 0.8 and q in self.place_tokens:
                    if q in self.city_tokens[i]:
                        city_credit.append(q)
                    else:
                        place_miss += 1
                q_hit += weights[q] * best
            # A place word that is only in the company's city field counts more when
            # everything the company's name has beyond the query is itself a place word
            # (an affiliate named for its county, for example).
            if city_credit:
                unmatched = [t for t in ctoks if c_hit.get(t, 0.0) < 0.8]
                geo_only = all(
                    t in self.place_tokens or t in _GEO_FILLER or t in _US_STATE_CODES or len(t) <= 2
                    for t in unmatched
                )
                credit = 0.9 if geo_only else 0.5
                for q in city_credit:
                    q_hit += weights[q] * credit
                if geo_only:
                    for t in unmatched:
                        ctoks_w[t] *= 0.3
            c_total = sum(ctoks_w.values()) or 1.0
            qcov = q_hit / total_w
            ccov = sum(ctoks_w[t] * s for t, s in c_hit.items()) / c_total
            score = 0.7 * qcov + 0.3 * ccov
            score *= 0.6 ** place_miss
            score *= 0.8 ** unknown
            scored.append((score, i))
        scored.sort(key=lambda p: (-p[0], self._sort_key(p[1])))
        if not scored or scored[0][0] < NAME_SCORE_THRESHOLD:
            return []
        best = scored[0][0]
        return [i for s, i in scored if s >= NAME_SCORE_THRESHOLD and s >= best - NAME_SCORE_WINDOW]


def _grams(token: str) -> set[str]:
    padded = f"^{token}$"
    return {padded[i:i + 3] for i in range(len(padded) - 2)}


# ---------------------------------------------------------------------------
# Loading and cache
# ---------------------------------------------------------------------------

_lock = threading.Lock()
_index: Optional[_Index] = None
_loaded_at = 0.0
_failed_at = 0.0


def _project() -> str:
    return os.getenv("JUSTDATA_PROJECT_ID", "justdata-ncrc")


def _bq_client():
    from justdata.shared.utils.bigquery_client import get_bigquery_client

    return get_bigquery_client(project_id=_project(), app_name="hubspot")


def _fetch_rows() -> list[dict]:
    """Read id, name, domain, city and state of every company from the nightly copy."""
    sql = f"""
    SELECT hubspot_company_id AS id, name, domain, city, state
    FROM `{_project()}.hubspot.companies`
    WHERE name IS NOT NULL
    """
    return [dict(r) for r in _bq_client().query(sql).result(timeout=BQ_TIMEOUT)]


MIN_REFRESH_FRACTION = 0.5


def _get_index() -> Optional[_Index]:
    """The loaded copy. Only the very first load makes callers wait.

    After the copy expires one thread reloads while the others keep using the old
    copy. A reload that returns nothing, or under half the companies already held,
    is thrown away and tried again later.
    """
    global _index, _loaded_at, _failed_at
    now = time.monotonic()
    held = _index
    if held is not None and now - _loaded_at < CACHE_TTL_SECONDS:
        return held
    if _failed_at and now - _failed_at < RETRY_AFTER_SECONDS:
        return held
    if held is None:
        _lock.acquire()  # first load: everyone waits for the one loader
    elif not _lock.acquire(blocking=False):
        return held  # someone else is refreshing; serve the old copy
    try:
        now = time.monotonic()
        held = _index
        if held is not None and now - _loaded_at < CACHE_TTL_SECONDS:
            return held
        if _failed_at and now - _failed_at < RETRY_AFTER_SECONDS:
            return held
        try:
            built = _Index(_fetch_rows())
            have = len(held.companies) if held is not None else 0
            if not built.companies or len(built.companies) < MIN_REFRESH_FRACTION * have:
                _failed_at = time.monotonic()
                logger.warning(
                    "access matching: refresh rejected (%d companies, %d held)", len(built.companies), have
                )
            else:
                _index, _loaded_at, _failed_at = built, time.monotonic(), 0.0
                logger.info("access matching: loaded %d companies", len(built.companies))
        except Exception as exc:  # never raise to the caller
            _failed_at = time.monotonic()
            logger.warning("access matching: load failed (%s)", type(exc).__name__)
        return _index
    finally:
        _lock.release()


def reset_cache() -> None:
    """Forget the loaded copy. For tests."""
    global _index, _loaded_at, _failed_at
    with _lock:
        _index, _loaded_at, _failed_at = None, 0.0, 0.0


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------


def _clamp(limit) -> int:
    try:
        return max(1, min(int(limit), 20))
    except (TypeError, ValueError):
        return 5


def suggest_by_email(email: str, limit: int = 5) -> list[Company]:
    """Companies whose website domain matches the email's domain or a parent of it.

    Personal providers never match. Several companies can share a domain: all are
    returned up to ``limit``, ordered by name then id.
    """
    try:
        if not email or is_personal_email(email):
            return []
        domain = _email_domain(email)
        if not domain or is_public_suffix(domain):
            return []
        index = _get_index()
        if index is None:
            return []
        return index.by_email_domain(domain, _clamp(limit))
    except Exception as exc:
        logger.warning("access matching: email suggest failed (%s)", type(exc).__name__)
        return []


def suggest_by_name(query: str, limit: int = 5) -> list[Company]:
    """Companies whose name matches the typed text. Returns nothing rather than a poor match."""
    try:
        if not query or not isinstance(query, str):
            return []
        query = query.strip()[:MAX_QUERY_CHARS]
        if len(query) < 3:
            return []
        index = _get_index()
        if index is None:
            return []
        return index.search_name(query, _clamp(limit))
    except Exception as exc:
        logger.warning("access matching: name suggest failed (%s)", type(exc).__name__)
        return []


def get_company(company_id: str) -> Optional[Company]:
    """The company with this HubSpot id, or None."""
    try:
        if company_id is None or not str(company_id).strip():
            return None
        index = _get_index()
        if index is None:
            return None
        i = index.by_id.get(str(company_id).strip())
        return index.companies[i] if i is not None else None
    except Exception as exc:
        logger.warning("access matching: get_company failed (%s)", type(exc).__name__)
        return None


def email_matches_company(email: str, company_id: str) -> Optional[bool]:
    """Staff only, never shown to the visitor: does the email's domain (or a parent of it) match the company's
    own website domain? True or False, or None when it cannot be said (personal address, no company, no
    domain on file, data not readable)."""
    try:
        if not email or not company_id or is_personal_email(email):
            return None
        domain = _email_domain(email)
        index = _get_index()
        if not domain or index is None:
            return None
        i = index.by_id.get(str(company_id).strip())
        domains = index.domains_of.get(i) if i is not None else None
        if not domains:
            return None
        return any(c in domains for c in _domain_candidates(domain))
    except Exception as exc:
        logger.warning("access matching: domain check failed (%s)", type(exc).__name__)
        return None


def staff_facts(email: str, company_id: Optional[str]) -> dict:
    """Facts for the staff Slack post. Never shown to the visitor.

    Returns ``{"contact_exists": bool | None, "membership_status": str | None}``.

    ``contact_exists`` is True when the exact lowercase email is in the nightly
    copy of HubSpot contacts. The copy holds only a contact's main email, so False
    means "not found in the nightly copy" and is not proof the person is unknown
    to HubSpot (they may be on a secondary address, or added since last night).
    None means the lookup could not run. ``membership_status`` is the matched
    company's status as stored (for example CURRENT), or None.
    """
    result: dict = {"contact_exists": None, "membership_status": None}
    try:
        from google.cloud.bigquery import QueryJobConfig, ScalarQueryParameter

        client = _bq_client()
        project = _project()
        if email and isinstance(email, str) and email.strip():
            sql = f"""
            SELECT 1 FROM `{project}.hubspot.contacts`
            WHERE email = @email
            LIMIT 1
            """
            cfg = QueryJobConfig(query_parameters=[ScalarQueryParameter("email", "STRING", email.strip().lower())])
            result["contact_exists"] = len(list(client.query(sql, job_config=cfg).result(timeout=BQ_TIMEOUT))) > 0
        if company_id is not None and str(company_id).strip():
            sql = f"""
            SELECT membership_status FROM `{project}.hubspot.companies`
            WHERE hubspot_company_id = @cid
            LIMIT 1
            """
            cfg = QueryJobConfig(query_parameters=[ScalarQueryParameter("cid", "STRING", str(company_id).strip())])
            rows = list(client.query(sql, job_config=cfg).result(timeout=BQ_TIMEOUT))
            if rows:
                status = rows[0]["membership_status"]
                result["membership_status"] = str(status).strip() if status else None
    except Exception as exc:
        logger.warning("access matching: staff facts failed (%s)", type(exc).__name__)
    return result
