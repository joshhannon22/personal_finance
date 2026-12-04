"""Gold-layer queries over the v_spend / daily_spend views."""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from fin.money import from_cents

Period = Literal["day", "week", "month"]


def period_bounds(kind: Period, ref: date) -> tuple[date, date]:
    """[start, end) for the period containing `ref`. Weeks start Monday."""
    if kind == "day":
        return ref, ref + timedelta(days=1)
    if kind == "week":
        start = ref - timedelta(days=ref.weekday())
        return start, start + timedelta(days=7)
    start = ref.replace(day=1)
    days = calendar.monthrange(ref.year, ref.month)[1]
    return start, start + timedelta(days=days)


def prior_bounds(kind: Period, ref: date) -> tuple[date, date]:
    start, _ = period_bounds(kind, ref)
    return period_bounds(kind, start - timedelta(days=1))


def _range(start: date, end: date) -> tuple[str, str]:
    return start.isoformat(), end.isoformat()


def spend_total(conn: sqlite3.Connection, start: date, end: date) -> Decimal:
    cents = conn.execute(
        "SELECT COALESCE(SUM(spend_cents), 0) FROM v_spend WHERE posted_date >= ? AND"
        " posted_date < ?",
        _range(start, end),
    ).fetchone()[0]
    return from_cents(cents)


def spend_by_category(
    conn: sqlite3.Connection, start: date, end: date
) -> list[tuple[str, Decimal]]:
    rows = conn.execute(
        "SELECT category, SUM(spend_cents) AS c FROM v_spend WHERE posted_date >= ? AND"
        " posted_date < ? GROUP BY category ORDER BY c DESC, category",
        _range(start, end),
    ).fetchall()
    return [(r["category"], from_cents(r["c"])) for r in rows]


def daily_spend(conn: sqlite3.Connection, start: date, end: date) -> list[tuple[date, Decimal]]:
    rows = conn.execute(
        "SELECT day, spend_cents FROM daily_spend WHERE day >= ? AND day < ? ORDER BY day",
        _range(start, end),
    ).fetchall()
    return [(date.fromisoformat(r["day"]), from_cents(r["spend_cents"])) for r in rows]


def top_merchants(
    conn: sqlite3.Connection, start: date, end: date, n: int = 5
) -> list[tuple[str, Decimal, int]]:
    rows = conn.execute(
        "SELECT COALESCE(merchant_normalized, merchant_raw, '(unknown)') AS m,"
        " SUM(spend_cents) AS c, COUNT(*) AS k FROM v_spend WHERE posted_date >= ? AND"
        " posted_date < ? GROUP BY m ORDER BY c DESC LIMIT ?",
        (*_range(start, end), n),
    ).fetchall()
    return [(r["m"], from_cents(r["c"]), r["k"]) for r in rows]


@dataclass
class Purchase:
    posted_date: date
    merchant: str
    category: str
    amount: Decimal
    status: str


def largest_purchases(
    conn: sqlite3.Connection, start: date, end: date, n: int = 5
) -> list[Purchase]:
    rows = conn.execute(
        "SELECT paid_date AS posted_date,"
        " COALESCE(merchant_normalized, merchant_raw, '(unknown)') AS m,"
        " category, amount_cents, status FROM v_spend WHERE direction = 'debit' AND"
        " posted_date >= ? AND posted_date < ? ORDER BY amount_cents DESC LIMIT ?",
        (*_range(start, end), n),
    ).fetchall()
    return [
        Purchase(
            date.fromisoformat(r["posted_date"]),
            r["m"],
            r["category"],
            from_cents(r["amount_cents"]),
            r["status"],
        )
        for r in rows
    ]


# Bills paid once a month: their pace is paid/limit, so the 1st-of-month rent isn't "7x ahead".
FIXED_BILLS = frozenset({"Rent/Housing", "Loan Payments"})


@dataclass
class BudgetLine:
    category: str
    limit: Decimal
    spent: Decimal
    pct_used: Decimal
    pace: Decimal  # spent / (limit * elapsed fraction of month); > 1 means ahead of budget


def budget_status(conn: sqlite3.Connection, month: date, today: date) -> list[BudgetLine]:
    start, end = period_bounds("month", month)
    days_in_month = (end - start).days
    if today < start:
        elapsed = 0
    elif today >= end:
        elapsed = days_in_month
    else:
        elapsed = today.day
    spent = dict(spend_by_category(conn, start, end))
    lines = []
    for r in conn.execute("SELECT category, monthly_limit_cents FROM budgets ORDER BY category"):
        limit = from_cents(r["monthly_limit_cents"])
        s = spent.get(r["category"], Decimal("0.00"))
        pct = (s / limit * 100).quantize(Decimal("0.1")) if limit else Decimal("0")
        if r["category"] in FIXED_BILLS:
            # Paid once a month: compare to the full amount, not the elapsed share.
            pace = (s / limit).quantize(Decimal("0.01")) if limit else Decimal("0")
        else:
            expected = limit * Decimal(elapsed) / Decimal(days_in_month)
            pace = (s / expected).quantize(Decimal("0.01")) if expected else Decimal("0")
        lines.append(BudgetLine(r["category"], limit, s, pct, pace))
    return lines


@dataclass
class Health:
    provisional: int
    stale: int
    uncategorized: int
    needs_review: int
    quarantined: int


def health(conn: sqlite3.Connection, start: date | None = None, end: date | None = None) -> Health:
    lo, hi = (start or date.min).isoformat(), (end or date.max).isoformat()
    q = conn.execute(
        "SELECT"
        " SUM(status = 'provisional' AND matched_txn_id IS NULL),"
        " SUM(status = 'email_only_stale'),"
        " SUM(category = 'Uncategorized' AND matched_txn_id IS NULL),"
        " SUM(needs_review = 1)"
        " FROM transactions WHERE posted_date >= ? AND posted_date < ?",
        (lo, hi),
    ).fetchone()
    quarantined = conn.execute("SELECT COUNT(*) FROM parse_quarantine").fetchone()[0]
    return Health(q[0] or 0, q[1] or 0, q[2] or 0, q[3] or 0, quarantined)
