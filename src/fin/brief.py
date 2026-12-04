"""Scheduled briefs: daily (yesterday + MTD vs budget + unusual) and weekly recap.

Written to data/reports/<date>-<kind>.md and printed. Scheduled by `fin schedule install`.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from fin import gold
from fin.money import fmt, from_cents
from fin.report import render

LARGE = Decimal("200")
NEW_MERCHANT_MIN_CENTS = 5000


def unusual(conn: sqlite3.Connection, day: date) -> list[str]:
    notes = []
    for p in gold.largest_purchases(conn, day, day + timedelta(days=1), 10):
        if p.amount >= LARGE:
            notes.append(f"Large purchase: {p.merchant} {fmt(p.amount)} ({p.category})")
    rows = conn.execute(
        "SELECT merchant_normalized, amount_cents FROM v_spend t WHERE posted_date = ? AND"
        " direction = 'debit' AND amount_cents >= ? AND merchant_normalized IS NOT NULL AND"
        " NOT EXISTS (SELECT 1 FROM transactions p WHERE p.merchant_normalized ="
        " t.merchant_normalized AND p.posted_date < ?)",
        (day.isoformat(), NEW_MERCHANT_MIN_CENTS, day.isoformat()),
    ).fetchall()
    notes += [f"New merchant: {r[0]} {fmt(from_cents(r[1]))}" for r in rows]
    start, _ = gold.period_bounds("month", day)
    for cat, spent in gold.spend_by_category(conn, start, day + timedelta(days=1)):
        prior = []
        ref = start
        for _ in range(3):
            ref = (ref - timedelta(days=1)).replace(day=1)
            lo = ref
            hi = min(ref + timedelta(days=day.day), gold.period_bounds("month", ref)[1])
            prior.append(dict(gold.spend_by_category(conn, lo, hi)).get(cat, Decimal(0)))
        avg = sum(prior, Decimal(0)) / 3
        if avg > 0 and spent > 2 * avg and spent - avg > 50:
            notes.append(f"{cat} spike: {fmt(spent)} MTD vs ~{fmt(avg)} usual by this day")
    return notes


def daily(conn: sqlite3.Connection, today: date) -> str:
    y = today - timedelta(days=1)
    lines = [
        f"# Daily brief — {today.isoformat()}",
        "",
        "```",
        render(conn, "day", y, today),
        "```",
        "",
        "## Month to date",
        "```",
        render(conn, "month", today, today),
        "```",
    ]
    notes = unusual(conn, y)
    lines += ["", "## Unusual", *(f"- {n}" for n in notes or ["Nothing unusual."])]
    lines += housekeeping()
    return "\n".join(lines) + "\n"


def housekeeping() -> list[str]:
    """Reminders that aren't about money, e.g. unpushed code. Empty when nothing to do."""
    from datetime import UTC, datetime

    from fin.gitinfo import unpushed

    u = unpushed()
    if u is None or u.commits == 0:
        return []
    return ["", "## Housekeeping", f"- {u.message(datetime.now(UTC))}"]


def weekly(conn: sqlite3.Connection, today: date) -> str:
    last_week = today - timedelta(days=today.weekday() + 1) if today.weekday() != 6 else today
    lines = [
        f"# Weekly recap — week of {gold.period_bounds('week', last_week)[0]}",
        "",
        "```",
        render(conn, "week", last_week, today),
        "```",
    ]
    return "\n".join(lines) + "\n"


def write(reports_dir: Path, today: date, kind: str, text: str) -> Path:
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / f"{today.isoformat()}-{kind}.md"
    path.write_text(text)
    return path
