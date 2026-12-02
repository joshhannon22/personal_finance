from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import Decimal

from fin import gold
from fin.recurring import find_recurring

_n = 0


def add(
    conn: sqlite3.Connection,
    day: str,
    merchant: str,
    amount: str,
    category: str,
    direction: str = "debit",
) -> None:
    global _n
    _n += 1
    cents = int(Decimal(amount) * 100)
    conn.execute(
        "INSERT INTO transactions (source, source_ref, institution, posted_date, merchant_raw,"
        " merchant_normalized, amount_cents, direction, category, category_source, status,"
        " created_at, updated_at) VALUES ('csv', ?, 'amex', ?, ?, ?, ?, ?, ?, 'map', 'posted',"
        " 'x', 'x')",
        (str(_n), day, merchant, merchant, cents, direction, category),
    )


# ---------- rent belongs to the month after it's paid ----------


def test_rent_counts_toward_the_month_it_covers(conn: sqlite3.Connection) -> None:
    add(conn, "2026-10-30", "Example Landlord", "2000.00", "Rent/Housing")  # Nov rent
    add(conn, "2026-11-02", "Example Landlord", "2000.00", "Rent/Housing")  # posted late: Nov
    add(conn, "2026-11-30", "Example Landlord", "2000.00", "Rent/Housing")  # Dec rent
    add(conn, "2026-11-30", "Example Cafe", "5.00", "Coffee")  # other categories unchanged
    total = {
        m: gold.spend_total(conn, *gold.period_bounds("month", date(2026, m, 15)))
        for m in (10, 11, 12)
    }
    assert total == {10: Decimal("0.00"), 11: Decimal("4005.00"), 12: Decimal("2000.00")}
    # Reported on the 1st of the covered month; largest purchases still show the paid date.
    days = dict(gold.daily_spend(conn, date(2026, 11, 1), date(2026, 12, 2)))
    assert days[date(2026, 11, 1)] == Decimal("4000.00")
    assert days[date(2026, 12, 1)] == Decimal("2000.00")
    big = gold.largest_purchases(conn, date(2026, 12, 1), date(2027, 1, 1), 1)
    assert big[0].posted_date == date(2026, 11, 30)
    conn.execute("INSERT INTO budgets VALUES ('Rent/Housing', 200000, 'x')")
    (line,) = gold.budget_status(conn, date(2026, 12, 15), date(2026, 12, 15))
    assert line.spent == Decimal("2000.00")


# ---------- recurring charges ----------


def _monthly(
    conn: sqlite3.Connection,
    merchant: str,
    amounts: list[str],
    category: str,
    start: date = date(2026, 8, 5),
) -> None:
    for i, amt in enumerate(amounts):
        add(conn, (start + timedelta(days=30 * i)).isoformat(), merchant, amt, category)


def test_detects_subscriptions_and_obligations(conn: sqlite3.Connection) -> None:
    _monthly(conn, "Example Stream", ["12.99", "12.99", "12.99"], "Subscriptions")
    _monthly(conn, "Example Power", ["80.00", "104.50"], "Utilities")  # variable bill
    _monthly(conn, "Example Gym", ["70.00", "70.00"], "Health/Fitness")
    items = {r.merchant: r for r in find_recurring(conn)}
    s = items["Example Stream"]
    assert (s.cadence, s.count, s.typical_amount, s.fixed_amount) == (
        "monthly",
        3,
        Decimal("12.99"),
        True,
    )
    assert s.yearly_cost == Decimal("155.88") and not s.obligation
    assert s.next_expected == s.last_date + timedelta(days=30)
    assert items["Example Power"].obligation and not items["Example Power"].fixed_amount
    # Cancellable first, then obligations.
    assert [r.merchant for r in find_recurring(conn)][-1] == "Example Power"


def test_ignores_casual_repeat_visits(conn: sqlite3.Connection) -> None:
    _monthly(conn, "Example Bistro", ["41.20", "67.85"], "Dining")  # two dinners a month apart
    for d in ("2026-10-01", "2026-10-08", "2026-10-20"):  # shopping, too few for weekly
        add(conn, d, "Example Shop", "15.00", "Shopping")
    add(conn, "2026-10-05", "Example Refund", "9.99", "Subscriptions", direction="credit")
    add(conn, "2026-11-05", "Example Refund", "9.99", "Subscriptions", direction="credit")
    assert find_recurring(conn) == []


def test_extra_charge_does_not_hide_a_subscription(conn: sqlite3.Connection) -> None:
    for d, amt in [("2026-10-01", "0.04"), ("2026-10-15", "5.00"), ("2026-11-01", "0.04")]:
        add(conn, d, "Example Cloud", amt, "Subscriptions")
    (r,) = find_recurring(conn)
    assert (r.merchant, r.cadence, r.count, r.typical_amount) == (
        "Example Cloud",
        "monthly",
        2,
        Decimal("0.04"),
    )


def test_one_merchant_several_subscriptions(conn: sqlite3.Connection) -> None:
    _monthly(conn, "Example Store", ["2.99", "2.99"], "Subscriptions", date(2026, 9, 3))
    _monthly(conn, "Example Store", ["9.99", "9.99"], "Subscriptions", date(2026, 9, 17))
    add(conn, "2026-09-25", "Example Store", "1.29", "Subscriptions")
    names = sorted(r.merchant for r in find_recurring(conn))
    assert names == ["Example Store (2.99)", "Example Store (9.99)"]


def test_strict_weekly(conn: sqlite3.Connection) -> None:
    for i in range(5):
        add(
            conn,
            (date(2026, 10, 2) + timedelta(days=7 * i)).isoformat(),
            "Example Wash",
            "30.00",
            "Laundry",
        )
    (r,) = find_recurring(conn)
    assert (r.cadence, r.count, r.yearly_cost) == ("weekly", 5, Decimal("1560.00"))


def test_cli_recurring(home: object, monkeypatch: object) -> None:
    from typer.testing import CliRunner

    from fin import cli

    conn = cli.open_db()
    _monthly(conn, "Example Stream", ["12.99", "12.99"], "Subscriptions")
    conn.commit()
    out = CliRunner().invoke(cli.app, ["recurring"]).output
    assert "Example Stream" in out and "$155.88" in out and "Cancellable recurring total" in out
