"""`fin report day|week|month`: compact text summary."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import Decimal

from fin import gold
from fin.money import fmt


def _delta(cur: Decimal, prev: Decimal) -> str:
    diff = cur - prev
    if prev == 0:
        return f"{'+' if diff >= 0 else ''}{fmt(diff)} vs prior"
    pct = (diff / prev * 100).quantize(Decimal("1"))
    return f"{'+' if diff >= 0 else ''}{fmt(diff)} ({'+' if pct >= 0 else ''}{pct}%) vs prior"


def render(conn: sqlite3.Connection, kind: gold.Period, ref: date, today: date) -> str:
    start, end = gold.period_bounds(kind, ref)
    p_start, p_end = gold.prior_bounds(kind, ref)
    total = gold.spend_total(conn, start, end)
    prior = gold.spend_total(conn, p_start, p_end)
    label = start.isoformat() if kind == "day" else f"{start} → {end - timedelta(days=1)}"
    out = [f"Spend {kind}: {label}", f"  Total: {fmt(total)}   {_delta(total, prior)}"]

    cats = gold.spend_by_category(conn, start, end)[:5]
    if cats:
        out.append("  Top categories:")
        out += [f"    {c:<16} {fmt(v):>11}" for c, v in cats]

    over = [b for b in gold.budget_status(conn, ref, today) if b.pace > 1]
    if over:
        out.append("  Budgets ahead of pace (MTD):")
        out += [
            f"    {b.category:<16} {fmt(b.spent)} of {fmt(b.limit)} ({b.pct_used}%), pace {b.pace}x"
            for b in over
        ]

    big = gold.largest_purchases(conn, start, end)
    if big:
        out.append("  Largest purchases:")
        out += [
            f"    {p.posted_date} {p.merchant[:24]:<24} {fmt(p.amount):>10}  {p.category}"
            + (" (provisional)" if p.status == "provisional" else "")
            for p in big
        ]

    h = gold.health(conn, start, end)
    notes = []
    if h.provisional:
        notes.append(f"{h.provisional} provisional/unreconciled (estimated)")
    if h.uncategorized:
        notes.append(f"{h.uncategorized} uncategorized")
    if h.stale:
        notes.append(f"{h.stale} stale email-only")
    if notes:
        out.append("  Note: " + "; ".join(notes) + ". Run `fin review`.")
    return "\n".join(out)
