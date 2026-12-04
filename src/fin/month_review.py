"""`fin month-review`: one month's facts as JSON for the /monthly-review skill."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fin import gold
from fin.budget_suggest import full_months
from fin.money import from_cents
from fin.recurring import find_recurring
from fin.status import status

NEW_MERCHANT_MIN_CENTS = 2000


def _money(d: Decimal) -> str:
    return f"{d:.2f}"


def review(conn: sqlite3.Connection, month: date, today: date) -> dict[str, Any]:
    start, end = gold.period_bounds("month", month)
    prior = full_months(start + timedelta(days=1), 3)  # the three months before `month`
    by_cat = dict(gold.spend_by_category(conn, start, end))
    prev_start, prev_end = gold.prior_bounds("month", month)
    prev_cat = dict(gold.spend_by_category(conn, prev_start, prev_end))
    hist: dict[str, list[Decimal]] = {}
    for p in prior:
        ps, pe = gold.period_bounds("month", p)
        for cat, amt in gold.spend_by_category(conn, ps, pe):
            hist.setdefault(cat, []).append(amt)
    budgets = {b.category: b for b in gold.budget_status(conn, month, min(today, end))}
    categories = []
    for cat in sorted(set(by_cat) | set(prev_cat) | set(budgets), key=lambda c: -by_cat.get(c, 0)):
        cur = by_cat.get(cat, Decimal("0"))
        avg3 = sum(hist.get(cat, []), Decimal(0)) / 3
        b = budgets.get(cat)
        categories.append(
            {
                "category": cat,
                "spend": _money(cur),
                "last_month": _money(prev_cat.get(cat, Decimal("0"))),
                "avg_prior_3_months": _money(avg3),
                "budget": _money(b.limit) if b else None,
                "pct_of_budget": str(b.pct_used) if b else None,
            }
        )
    new_merchants = conn.execute(
        "SELECT merchant_normalized AS m, SUM(spend_cents) AS c, COUNT(*) AS n FROM v_spend t"
        " WHERE posted_date >= ? AND posted_date < ? AND merchant_normalized IS NOT NULL"
        " AND NOT EXISTS (SELECT 1 FROM transactions p WHERE p.merchant_normalized ="
        " t.merchant_normalized AND p.posted_date < ?) GROUP BY m HAVING c >= ? ORDER BY c DESC",
        (start.isoformat(), end.isoformat(), start.isoformat(), NEW_MERCHANT_MIN_CENTS),
    ).fetchall()
    recurring = [
        {
            "merchant": r.merchant,
            "typical": _money(r.typical_amount),
            "last": _money(r.last_amount),
            "last_date": r.last_date.isoformat(),
        }
        for r in find_recurring(conn)
        if r.price_increase and start <= r.last_date < end
    ]
    health = gold.health(conn, start, end)
    total = gold.spend_total(conn, start, end)
    return {
        "month": start.strftime("%Y-%m"),
        "complete": today >= end,
        "total_spend": _money(total),
        "last_month_total": _money(gold.spend_total(conn, prev_start, prev_end)),
        "categories": categories,
        "largest": [
            {
                "date": p.posted_date.isoformat(),
                "merchant": p.merchant,
                "amount": _money(p.amount),
                "category": p.category,
            }
            for p in gold.largest_purchases(conn, start, end, 5)
        ],
        "new_merchants": [
            {"merchant": r["m"], "spend": _money(from_cents(r["c"])), "count": r["n"]}
            for r in new_merchants
        ],
        "recurring_price_increases": recurring,
        "open_items": {
            "provisional_unreconciled": health.provisional,
            "uncategorized": health.uncategorized,
            "stale_email_only": health.stale,
        },
        "data": status(conn, today),
    }
