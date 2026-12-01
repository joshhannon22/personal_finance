"""Merchant normalization: strip wallet/processor prefixes, store numbers, phone numbers and
location suffixes.

Amex CSV descriptions are fixed width: a 20-char merchant field (which includes any "AplPay "
prefix), a 20-char city field, then the 2-letter state. When the description has that layout we
slice the merchant field instead of guessing where the city starts; long names are truncated by
Amex itself ("MORTON WILLIA"), and a small table of well-known chains restores those.
"""

from __future__ import annotations

import re

NORMALIZER_VERSION = 2

_PREFIX = re.compile(
    r"^(?:APLPAY|APPLE ?PAY|GPAY|SQ\s*\*|TST\s*\*|PAYPAL\s*\*|PP\s*\*|SP\s*\*|SP(?=\s)|DD\s*\*|"
    r"PY\s*\*|BT\s*\*|CKE\s*\*|IC\s*\*|LS\s*\*|FS\s*\*|AMZN\s+MKTP\s+US\s*\*?)\s*",
    re.IGNORECASE,
)
_STATES = (
    "AL",
    "AK",
    "AZ",
    "AR",
    "CA",
    "CO",
    "CT",
    "DE",
    "DC",
    "FL",
    "GA",
    "HI",
    "ID",
    "IL",
    "IN",
    "IA",
    "KS",
    "KY",
    "LA",
    "ME",
    "MD",
    "MA",
    "MI",
    "MN",
    "MS",
    "MO",
    "MT",
    "NE",
    "NV",
    "NH",
    "NJ",
    "NM",
    "NY",
    "NC",
    "ND",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VT",
    "VA",
    "WA",
    "WV",
    "WI",
    "WY",
)
_STATE_ALT = "|".join(_STATES)
# Two-word cities only with a known prefix, since "EXAMPLE COFFEE BROOKLYN NY" is ambiguous.
_CITY_PREFIX = r"(?:NEW|SAN|SANTA|LOS|LAS|LONG|SAINT|ST\.?|EAST|WEST|NORTH|SOUTH|FORT|FT\.?|EL|LA)"
_CITY_STATE = re.compile(rf"\s+(?:{_CITY_PREFIX}\s+)?[A-Z.'-]+\s+(?:{_STATE_ALT})$")
# A city glued onto the merchant: 'TACO BELL 739NEW YORK NY'.
_GLUED_CITY = re.compile(
    r"(?<=[A-Z0-9'&.])(?:NEW YORK|BROOKLYN|QUEENS|BRONX|MANHATTAN|ASTORIA|STATEN ISLAND|"
    r"LONG ISLAND CITY|JERSEY CITY|HOBOKEN|NEWARK|PHILADELPHIA|BOSTON|CHICAGO|WASHINGTON|"
    r"SEATTLE|SAN FRANCISCO|LOS ANGELES)\s+(?:" + _STATE_ALT + r")$"
)
_PHONE = re.compile(r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b")
_WEB_SUFFIX = re.compile(r"\s+\S*(?:\.COM|\.CO|\.NET)\S*.*$")
_MASKED_ACCT = re.compile(r"\s+X{2,}\d*\b|\s+X\d{3,}\b")
_STORE_NO = re.compile(r"\s*#\s*\d+|\s+(?:STORE|STR|NO\.?)\s*\d+|\s+\d+[A-Z]?$|\s+\d{3,}\b")
_TRAILING_STAR = re.compile(r"\s*\*.*$")
_STAR_PREFIX = re.compile(r"^[A-Z0-9]{1,5}\s?\*\s?(?=\S)")

# Well-known chains (also recovers names Amex truncated at 20 chars).
_CHAINS: list[tuple[str, str]] = [
    (r"WHOLE ?F(?:OO)?DS|WFM\b", "Whole Foods"),
    (r"MORTON WILLI", "Morton Williams"),
    (r"TRADER JOE", "Trader Joe's"),
    (r"WEGMANS", "Wegmans"),
    (r"CHIPOTLE", "Chipotle"),
    (r"STARBUCKS", "Starbucks"),
    (r"DUNKIN", "Dunkin'"),
    (r"TACO BELL", "Taco Bell"),
    (r"SHAKE SHACK", "Shake Shack"),
    (r"SWEETGREEN", "Sweetgreen"),
    (r"JOE & THE JUI", "Joe & The Juice"),
    (r"RAISING CANE", "Raising Cane's"),
    (r"URBAN ?OUTFITT", "Urban Outfitters"),
    (r"ABERCROMBIE", "Abercrombie & Fitch"),
    (r"OLD NAVY", "Old Navy"),
    (r"UBER ?EATS", "Uber Eats"),
    (r"UBER ONE", "Uber One"),
    (r"UBER\b", "Uber"),
    (r"LYFT", "Lyft"),
    (r"AMAZON PRIME", "Amazon Prime"),
    (r"AMAZON|AMZN", "Amazon"),
    (r"APPLE\.COM/BILL", "Apple.com"),
    (r"GOOGLE ?\*? ?CLOUD", "Google Cloud"),
    (r"HULU", "Hulu"),
    (r"DISNEY ?PLUS", "Disney+"),
    (r"SPOTIFY", "Spotify"),
    (r"PLAYSTATION", "PlayStation"),
    (r"SPECTRUM", "Spectrum"),
    (r"CON ?ED", "Con Edison"),
    (r"CVS", "CVS"),
    (r"TARGET", "Target"),
    (r"REGAL", "Regal"),
    (r"WAWA", "Wawa"),
    (r"NYCT|OMNY|MTA\b", "MTA"),
]
_CHAIN_RES = [(re.compile(rf"^(?:{p})", re.IGNORECASE), name) for p, name in _CHAINS]


def amex_merchant_field(raw: str) -> str | None:
    """The 20-char merchant field if `raw` has Amex's fixed-width 20/20/2 layout."""
    if len(raw) == 42 and raw[40:42].isalpha() and raw[40:42].isupper():
        return raw[:20].strip()
    return None


def _strip_prefixes(s: str) -> str:
    prev = None
    while prev != s:
        prev = s
        s = _PREFIX.sub("", s).strip()
    return s


def _title(s: str) -> str:
    out = re.sub(r"'S\b", "'s", s.title())
    return re.sub(r"(\d)(St|Nd|Rd|Th)\b", lambda m: m.group(1) + m.group(2).lower(), out)


def normalize_merchant(raw: str | None) -> str | None:
    """'AplPay EX CLEANER 74NEW YORK NY' -> 'Ex Cleaner'."""
    if not raw or not raw.strip():
        return None
    field = amex_merchant_field(raw.rstrip())
    s = field if field is not None else re.split(r"\s{3,}", raw.strip(), maxsplit=1)[0]
    s = " ".join(s.upper().split())
    s = _strip_prefixes(s)
    if not s.startswith(("AMAZON", "GOOGLE")):
        s = _STAR_PREFIX.sub("", s)
    for pattern, name in _CHAIN_RES:
        if pattern.search(s):
            return name
    if field is None:  # free-text descriptions: strip location suffixes
        s = _GLUED_CITY.sub("", s)
        s = _CITY_STATE.sub("", s) if len(s.split()) > 2 else s
    s = _PHONE.sub("", s)
    s = _WEB_SUFFIX.sub("", s)
    s = _MASKED_ACCT.sub("", s)
    s = re.sub(r"\s*-{2,}.*$", "", s)
    prev = None
    while prev != s:  # store numbers can stack: 'JACKDAW - 213 2'
        prev = s
        s = _STORE_NO.sub("", s).strip(" -*.,&")
    s = _TRAILING_STAR.sub("", s)
    s = re.sub(r"\s+", " ", s).strip(" -*.,&@")
    return _title(s) if s else None


def merchant_key(raw: str | None) -> str | None:
    """Comparison key: lowercase alphanumerics only."""
    norm = normalize_merchant(raw)
    return re.sub(r"[^a-z0-9]", "", norm.lower()) if norm else None
