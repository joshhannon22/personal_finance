"""Read-only query functions behind the MCP tools. Pure functions of a connection."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from fin import gold
from fin.money import from_cents


def _money(d: Any) -> str:
    return f"{d:.2f}"


def _bounds(period: str, start: str | None, end: str | None, today: date) -> tuple[date, date]:
    if period == "custom":
        if not start or not end:
            raise ValueError("custom period needs start and end (YYYY-MM-DD, end inclusive)")
        return date.fromisoformat(start), date.fromisoformat(end) + timedelta(days=1)
    if period not in ("day", "week", "month"):
        raise ValueError("period must be day, week, month or custom")
    ref = date.fromisoformat(start) if start else today
    return gold.period_bounds(period, ref)  # type: ignore[arg-type]


def spend_summary(
    conn: sqlite3.Connection, period: str, start: str | None, end: str | None, today: date
) -> dict[str, Any]:
    lo, hi = _bounds(period, start, end, today)
    span = hi - lo
    prior = gold.spend_total(conn, lo - span, lo)
    total = gold.spend_total(conn, lo, hi)
    h = gold.health(conn, lo, hi)
    return {
        "start": lo.isoformat(),
        "end_inclusive": (hi - timedelta(days=1)).isoformat(),
        "total_spend": _money(total),
        "prior_period_spend": _money(prior),
        "by_category": {c: _money(v) for c, v in gold.spend_by_category(conn, lo, hi)},
        "top_merchants": [
            {"merchant": m, "spend": _money(v), "count": n}
            for m, v, n in gold.top_merchants(conn, lo, hi, 5)
        ],
        "provisional_unreconciled": h.provisional,
        "uncategorized": h.uncategorized,
        "note": "Spend excludes Transfers, Income and Loan Payments; refunds reduce spend.",
    }


def list_transactions(
    conn: sqlite3.Connection,
    start: str,
    end: str,
    category: str | None,
    merchant: str | None,
    min_amount: float | None,
    status: str | None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    sql = (
        "SELECT txn_id, posted_date, institution, merchant_raw, merchant_normalized, amount_cents,"
        " direction, category, category_source, status, needs_review FROM transactions"
        " WHERE matched_txn_id IS NULL AND posted_date BETWEEN ? AND ?"
    )
    params: list[Any] = [start, end]
    if category:
        sql += " AND category = ?"
        params.append(category)
    if merchant:
        sql += " AND (merchant_raw LIKE ? OR merchant_normalized LIKE ?)"
        params += [f"%{merchant}%"] * 2
    if min_amount is not None:
        sql += " AND amount_cents >= ?"
        params.append(round(min_amount * 100))
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY posted_date DESC, txn_id DESC LIMIT ?"
    params.append(max(1, min(limit, 1000)))
    return [
        {
            "id": r["txn_id"],
            "date": r["posted_date"],
            "institution": r["institution"],
            "merchant": r["merchant_normalized"] or r["merchant_raw"],
            "description": r["merchant_raw"],
            "amount": _money(from_cents(r["amount_cents"])),
            "direction": r["direction"],
            "category": r["category"],
            "category_source": r["category_source"],
            "status": r["status"],
            "needs_review": bool(r["needs_review"]),
        }
        for r in conn.execute(sql, params)
    ]


def budget_status(conn: sqlite3.Connection, month: str | None, today: date) -> dict[str, Any]:
    ref = date.fromisoformat(month + "-01") if month else today
    lines = gold.budget_status(conn, ref, today)
    return {
        "month": ref.strftime("%Y-%m"),
        "budgets": [
            {
                "category": b.category,
                "limit": _money(b.limit),
                "spent": _money(b.spent),
                "pct_used": str(b.pct_used),
                "pace": str(b.pace),
                "over_pace": b.pace > 1,
            }
            for b in lines
        ],
    }


def category_trend(
    conn: sqlite3.Connection, category: str, months: int, today: date
) -> dict[str, Any]:
    months = max(1, min(months, 36))
    out = []
    ref = today.replace(day=1)
    for _ in range(months):
        lo, hi = gold.period_bounds("month", ref)
        spent = dict(gold.spend_by_category(conn, lo, hi)).get(category)
        out.append({"month": ref.strftime("%Y-%m"), "spend": _money(spent or 0)})
        ref = (ref - timedelta(days=1)).replace(day=1)
    return {"category": category, "months": list(reversed(out))}


def review_queue(conn: sqlite3.Connection, sample: int = 10) -> dict[str, Any]:
    h = gold.health(conn)
    reasons = conn.execute(
        "SELECT reason, COUNT(*) FROM parse_quarantine GROUP BY reason ORDER BY 2 DESC"
    ).fetchall()
    items = conn.execute(
        "SELECT txn_id, posted_date, merchant_raw, amount_cents, category, status, needs_review"
        " FROM transactions WHERE matched_txn_id IS NULL AND (category = 'Uncategorized' OR"
        " needs_review = 1 OR status = 'email_only_stale') ORDER BY posted_date DESC LIMIT ?",
        (sample,),
    ).fetchall()
    return {
        "quarantined": h.quarantined,
        "quarantine_reasons": {r[0]: r[1] for r in reasons},
        "uncategorized": h.uncategorized,
        "needs_review": h.needs_review,
        "stale_email_only": h.stale,
        "sample": [
            {
                "id": r[0],
                "date": r[1],
                "description": r[2],
                "amount": _money(from_cents(r[3])),
                "category": r[4],
                "status": r[5],
                "needs_review": bool(r[6]),
            }
            for r in items
        ],
    }


def recurring_charges(conn: sqlite3.Connection, include_obligations: bool) -> list[dict[str, Any]]:
    from fin.recurring import find_recurring

    return [
        {
            "merchant": r.merchant,
            "category": r.category,
            "cadence": r.cadence,
            "occurrences": r.count,
            "typical_amount": _money(r.typical_amount),
            "fixed_amount": r.fixed_amount,
            "yearly_cost": _money(r.yearly_cost),
            "monthly_cost": _money(r.monthly_cost),
            "last_date": r.last_date.isoformat(),
            "next_expected": r.next_expected.isoformat(),
            "obligation": r.obligation,
        }
        for r in find_recurring(conn)
        if include_obligations or not r.obligation
    ]
