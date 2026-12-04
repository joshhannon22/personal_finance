"""Budget suggestions from recent history (`fin budget suggest`, used by /budget-setup)."""

from __future__ import annotations

import math
import sqlite3
import statistics
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any

from fin import gold

FIXED = {"Rent/Housing", "Loan Payments"}  # suggest the typical amount, not a cushion
MIN_AVERAGE = Decimal("10")


def full_months(today: date, n: int) -> list[date]:
    """First days of the last `n` complete months before `today`, oldest first."""
    first = today.replace(day=1)
    out = []
    for _ in range(n):
        first = (first - timedelta(days=1)).replace(day=1)
        out.append(first)
    return list(reversed(out))


def nice(amount: Decimal, up: bool = True) -> Decimal:
    """Round to a friendly budget figure: $5 under $100, $25 under $1,000, else $50."""
    if amount <= 0:
        return Decimal("0")
    step = Decimal(5) if amount < 100 else Decimal(25) if amount < 1000 else Decimal(50)
    q = (amount / step).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR)
    return (q * step).quantize(Decimal("1"))


@dataclass
class BudgetSuggestion:
    category: str
    months: dict[str, str]
    average: Decimal
    median: Decimal
    low: Decimal
    high: Decimal
    current_budget: Decimal | None
    suggested: Decimal
    lean: Decimal
    generous: Decimal
    note: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("average", "median", "low", "high", "suggested", "lean", "generous"):
            d[k] = str(d[k])
        d["current_budget"] = str(self.current_budget) if self.current_budget is not None else None
        d.pop("extra")
        return d


def suggest(conn: sqlite3.Connection, today: date, months: int = 3) -> list[BudgetSuggestion]:
    window = full_months(today, months)
    per_cat: dict[str, list[Decimal]] = {}
    for i, start in enumerate(window):
        _, end = gold.period_bounds("month", start)
        for cat, amt in gold.spend_by_category(conn, start, end):
            per_cat.setdefault(cat, [Decimal(0)] * len(window))[i] = amt
    current = {
        r[0]: (Decimal(r[1]) / 100).quantize(Decimal("0.01"))
        for r in conn.execute("SELECT category, monthly_limit_cents FROM budgets")
    }
    out = []
    for cat, values in sorted(per_cat.items(), key=lambda kv: -sum(kv[1])):
        avg = (sum(values, Decimal(0)) / len(values)).quantize(Decimal("0.01"))
        med = Decimal(statistics.median(values)).quantize(Decimal("0.01"))
        low, high = min(values), max(values)
        if avg < MIN_AVERAGE and cat not in current:
            continue
        note = ""
        if cat in FIXED:
            suggested = nice(med)
            note = "fixed obligation: budget the usual amount"
        elif cat == "Uncategorized":
            suggested = nice(avg)
            note = "categorize these first; the budget here is a placeholder"
        else:
            # Typical month plus a small cushion, never below the average.
            suggested = nice(max(med * Decimal("1.1"), avg))
        if sum(1 for v in values if v > 0) <= math.ceil(len(values) / 3):
            note = note or "only in some months (lumpy): consider skipping or a yearly view"
        out.append(
            BudgetSuggestion(
                category=cat,
                months={m.strftime("%Y-%m"): str(v) for m, v in zip(window, values, strict=True)},
                average=avg,
                median=med,
                low=low,
                high=high,
                current_budget=current.get(cat),
                suggested=suggested,
                lean=nice(min(med, avg), up=False),
                generous=nice(high),
                note=note,
            )
        )
    return out
