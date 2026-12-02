"""Recurring-charge detection (`fin recurring`): find subscriptions and other repeating charges.

A merchant is recurring when it has at least `min_count` debits whose gaps match a cadence
(weekly / monthly / quarterly / yearly). Amounts may vary (usage-billed services); each item
says whether the amount is fixed. Rent/loans are flagged as obligations rather than
"could cancel". Works with 2 occurrences, so it is useful even on ~60 days of data.
"""

from __future__ import annotations

import sqlite3
import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from fin.money import from_cents

# Longest first, so a monthly bill isn't mistaken for "every other week".
CADENCES: list[tuple[str, int, int, int]] = [  # name, min gap, max gap, nominal days
    ("yearly", 350, 380, 365),
    ("quarterly", 85, 97, 91),
    ("monthly", 26, 35, 30),
    ("weekly", 6, 8, 7),
]
WEEKLY_MIN = 4  # frequent shopping easily looks weekly; demand a strict, long run
WEEKLY_COVERAGE = 0.8
PER_YEAR = {"weekly": 52, "monthly": 12, "quarterly": 4, "yearly": 1}
OBLIGATIONS = {"Rent/Housing", "Loan Payments", "Utilities"}
FIXED_TOLERANCE = Decimal("0.10")


@dataclass
class Recurring:
    merchant: str
    category: str
    cadence: str
    count: int
    typical_amount: Decimal
    fixed_amount: bool
    last_date: date
    next_expected: date
    yearly_cost: Decimal
    obligation: bool

    @property
    def monthly_cost(self) -> Decimal:
        return (self.yearly_cost / 12).quantize(Decimal("0.01"))


Charge = tuple[date, int, str]  # (date, cents, category)

BILL_LIKE = {"Subscriptions", "Utilities", "Loan Payments", "Rent/Housing", "Health/Fitness"}
MIN_COVERAGE = 0.6  # the regular series must explain most of the merchant's charges


def _fits(gap: int, lo: int, hi: int, allow_skip: bool) -> bool:
    # Optionally allow one skipped period (e.g. a month with no charge).
    return lo <= gap <= hi or (allow_skip and 2 * lo <= gap <= 2 * hi)


def _best_chain(charges: list[Charge], lo: int, hi: int, allow_skip: bool) -> list[Charge]:
    """Longest series of charges whose consecutive gaps fit the cadence; extras are skipped."""
    best: list[Charge] = []
    for i in range(len(charges)):
        chain = [charges[i]]
        for c in charges[i + 1 :]:
            if _fits((c[0] - chain[-1][0]).days, lo, hi, allow_skip):
                chain.append(c)
        if len(chain) > len(best):
            best = chain
    return best


def _is_fixed(amounts: list[Decimal], typical: Decimal) -> bool:
    return bool(typical) and (max(amounts) - min(amounts)) / typical <= FIXED_TOLERANCE


def _charges(conn: sqlite3.Connection) -> dict[str, list[Charge]]:
    rows = conn.execute(
        "SELECT COALESCE(t.merchant_normalized, t.merchant_raw) AS m, t.posted_date,"
        " t.amount_cents, t.category FROM transactions t JOIN categories c"
        " ON c.name = t.category WHERE c.is_spend = 1 AND t.direction = 'debit'"
        " AND t.matched_txn_id IS NULL AND t.status IN ('provisional', 'posted')"
        " AND COALESCE(t.merchant_normalized, t.merchant_raw) IS NOT NULL"
        " ORDER BY t.posted_date"
    ).fetchall()
    out: dict[str, list[Charge]] = {}
    for r in rows:
        out.setdefault(r["m"], []).append(
            (date.fromisoformat(r["posted_date"]), r["amount_cents"], r["category"])
        )
    return out


def _dedupe_same_day(charges: list[Charge]) -> list[Charge]:
    """Several charges on one day (e.g. two transit taps) count as one occurrence."""
    by_day: dict[date, Charge] = {}
    for d, cents, cat in charges:
        prev = by_day.get(d)
        by_day[d] = (d, cents + (prev[1] if prev else 0), cat)
    return sorted(by_day.values())


def _detect(merchant: str, charges: list[Charge], min_count: int) -> Recurring | None:
    for name, lo, hi, nominal in CADENCES:
        weekly = name == "weekly"
        chain = _best_chain(charges, lo, hi, allow_skip=not weekly)
        needed = max(min_count, WEEKLY_MIN if weekly else 2)
        coverage = WEEKLY_COVERAGE if weekly else MIN_COVERAGE
        if len(chain) < needed or len(chain) / len(charges) < coverage:
            continue
        amounts = [from_cents(c[1]) for c in chain]
        typical = Decimal(statistics.median(amounts)).quantize(Decimal("0.01"))
        fixed = _is_fixed(amounts, typical)
        category = statistics.mode(c[2] for c in chain)
        # Two look-alike visits (e.g. a restaurant twice) are not a subscription.
        if len(chain) == 2 and not fixed and category not in BILL_LIKE:
            continue
        last = chain[-1][0]
        return Recurring(
            merchant=merchant,
            category=category,
            cadence=name,
            count=len(chain),
            typical_amount=typical,
            fixed_amount=fixed,
            last_date=last,
            next_expected=last + timedelta(days=nominal),
            yearly_cost=(typical * PER_YEAR[name]).quantize(Decimal("0.01")),
            obligation=category in OBLIGATIONS,
        )
    return None


def find_recurring(conn: sqlite3.Connection, min_count: int = 2) -> list[Recurring]:
    found = []
    for merchant, raw in _charges(conn).items():
        charges = _dedupe_same_day(raw)
        if len(charges) < min_count:
            continue
        item = _detect(merchant, charges, min_count)
        if item is None:
            # One merchant can bill several subscriptions (e.g. Apple.com): try each price.
            by_price: dict[int, list[Charge]] = {}
            for c in charges:
                by_price.setdefault(c[1], []).append(c)
            for cents, group in by_price.items():
                if len(group) >= min_count and len(group) < len(charges):
                    label = f"{merchant} ({from_cents(cents)})"
                    if sub := _detect(label, group, min_count):
                        found.append(sub)
            continue
        found.append(item)
    return sorted(found, key=lambda r: (r.obligation, -r.yearly_cost))
