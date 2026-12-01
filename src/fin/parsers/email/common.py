"""Helpers shared by email parsers (label/value extraction, dates)."""

from __future__ import annotations

import re
from datetime import date, datetime, time
from decimal import Decimal

from fin.config import REPORT_TZ
from fin.money import parse_amount


def field(text: str, label: str) -> str | None:
    """Value for 'Label:' either on the same line or on the next non-empty line."""
    pat = re.escape(label).replace(r"\ ", r"\s+")
    m = re.search(rf"^\s*{pat}\s*:?[ \t]*(\S[^\n]*)?$", text, re.MULTILINE | re.IGNORECASE)
    if not m:
        return None
    if m.group(1) and m.group(1).strip():
        return m.group(1).strip()
    rest = text[m.end() :]
    # Next non-empty line, skipping a lone ":" (Amex renders "Account Ending" / ":" / "00000").
    nxt = re.search(r"^\s*(?!:\s*$)(\S[^\n]*)$", rest, re.MULTILINE)
    return nxt.group(1).strip() if nxt else None


def money(value: str | None) -> Decimal | None:
    if not value:
        return None
    m = re.search(r"\$?\s*[\d,]+(?:\.\d{2})?", value)
    return abs(parse_amount(m.group())) if m else None


def last_digits(value: str | None, n: int = 4) -> str | None:
    digits = re.sub(r"\D", "", value or "")
    return digits[-n:] if digits else None


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    for fmt in ("%m/%d/%y", "%m/%d/%Y", "%b %d, %Y", "%B %d, %Y", "%a, %b %d, %Y"):
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


def occurred_at(stated: date | None, received: datetime) -> datetime:
    """The email states only a date. Keep that local date, but use the email's time of day
    so distinct alerts never collapse onto the same timestamp."""
    if stated is None:
        return received
    local = received.astimezone(REPORT_TZ)
    if local.date() == stated:
        return received
    return datetime.combine(stated, time(local.hour, local.minute, local.second), tzinfo=REPORT_TZ)
