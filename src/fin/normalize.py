"""Merchant normalization: strip processor prefixes, store numbers and location suffixes."""

from __future__ import annotations

import re

_PREFIXES = re.compile(
    r"^(?:SQ\s*\*|TST\s*\*|PAYPAL\s*\*|PP\s*\*|SP\s*\*|DD\s*\*|PY\s*\*|APLPAY\s+|"
    r"GOOGLE\s*\*|AMZN\s+MKTP\s+US\s*\*?|BT\s*\*|CKE\s*\*|IC\s*\*|LS\s*\*|FS\s*\*)\s*",
    re.IGNORECASE,
)
_STATES = [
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
]
# A trailing "CITY ST". Two-word cities only with a known prefix (NEW YORK, SAN JOSE...), since
# "EXAMPLE COFFEE BROOKLYN NY" is otherwise ambiguous.
_CITY_PREFIX = r"(?:NEW|SAN|SANTA|LOS|LAS|LONG|SAINT|ST\.?|EAST|WEST|NORTH|SOUTH|FORT|FT\.?|EL|LA)"
_CITY_STATE = re.compile(
    r"\s+(?:" + _CITY_PREFIX + r"\s+)?[A-Z.'-]+\s+(?:" + "|".join(_STATES) + r")$"
)
# Amex sometimes glues the city onto the merchant: 'TACO BELL 739NEW YORK NY'.
_GLUED_CITY = re.compile(
    r"(?<=[A-Z0-9'&])(?:NEW YORK|BROOKLYN|QUEENS|BRONX|STATEN ISLAND|LONG ISLAND CITY|"
    r"JERSEY CITY|HOBOKEN|PHILADELPHIA|BOSTON|CHICAGO|WASHINGTON|SEATTLE|SAN FRANCISCO|"
    r"LOS ANGELES)\s+[A-Z]{2}$"
)
_DASH_STATE = re.compile(r"\s*-{1,}\s*[A-Z]{2}$")
_STORE_NO = re.compile(r"\s*(?:#\s*\d+|\b(?:STORE|STR|NO\.?)\s*\d+|\b\d{3,}\b)")
_TRAILING_STAR = re.compile(r"\s*\*.*$")


def normalize_merchant(raw: str | None) -> str | None:
    """'TST* EXAMPLE BISTRO       NEW YORK NY' -> 'Example Bistro'."""
    if not raw:
        return None
    s = raw.strip().upper()
    # Amex pads the merchant to a fixed width; everything after a run of spaces is location.
    s = re.split(r"\s{3,}", s, maxsplit=1)[0]
    s = _PREFIXES.sub("", s)
    s = _DASH_STATE.sub("", s)
    s = _GLUED_CITY.sub("", s)
    s = _CITY_STATE.sub("", s) if len(s.split()) > 2 else s
    s = _STORE_NO.sub("", s)
    if not s.startswith("UBER"):
        s = _TRAILING_STAR.sub("", s)
    s = re.sub(r"\s+", " ", s).strip(" -*.,")
    return s.title() if s else None


def merchant_key(raw: str | None) -> str | None:
    """Comparison key: lowercase alphanumerics only."""
    norm = normalize_merchant(raw)
    return re.sub(r"[^a-z0-9]", "", norm.lower()) if norm else None
