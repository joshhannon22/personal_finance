"""Seeded from the synthetic CSV fixtures. Hand-computed expectations:

Amex debits : Starbucks 6.45 (Coffee), MTA 2.90 x2 (Transport), Bistro 84.20 (Dining),
              Grocer 53.17 (Groceries), Uber 18.40 (Rideshare)
Amex credits: MOBILE PAYMENT 150.00 (Transfers), Amazon refund 12.99 (Shopping, reduces spend)
PNC debits  : AMEX EPAYMENT 150.00 (Transfers), ATM 20 x2 (Cash), ATM fee 3.50 (Fees),
              Venmo 40.00 (Shared Expenses)
PNC credits : Payroll 2500.00 (Income); 1 pending row skipped
November spend = 6.45+5.80+84.20+53.17+18.40-12.99+40.00+3.50+40.00 = 238.53
Week Mon 11/23-Sun 11/29 = -12.99+18.40+3.50+40.00 = 48.91
Prior week = 6.45+5.80+84.20+53.17 + Venmo 40.00 (11/22) = 189.62
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from fin import cli, gold
from fin.categorize import categorize_ledger, load_categorizer
from fin.ingest.csv_import import import_path
from fin.ledger import build_ledger
from fin.review import interactive_review, set_category

FIX = Path(__file__).parent / "fixtures" / "csv"
NOV = date(2026, 11, 15)


@pytest.fixture
def seeded(conn: sqlite3.Connection, tmp_path: Path) -> sqlite3.Connection:
    import_path(conn, FIX, FIX)
    build_ledger(conn)
    categorize_ledger(conn, load_categorizer(tmp_path / "rules.yaml"))
    return conn


def test_card_payment_never_double_counted(seeded: sqlite3.Connection) -> None:
    rows = seeded.execute(
        "SELECT institution, direction, category FROM transactions WHERE amount_cents = 15000"
    ).fetchall()
    assert sorted(tuple(r) for r in rows) == [
        ("amex", "credit", "Transfers"),
        ("pnc", "debit", "Transfers"),
    ]
    in_spend = seeded.execute("SELECT COUNT(*) FROM v_spend WHERE amount_cents = 15000")
    assert in_spend.fetchone()[0] == 0


def test_totals_match_hand_computed(seeded: sqlite3.Connection) -> None:
    start, end = gold.period_bounds("month", NOV)
    assert gold.spend_total(seeded, start, end) == Decimal("238.53")
    assert dict(gold.spend_by_category(seeded, start, end)) == {
        "Dining": Decimal("84.20"),
        "Groceries": Decimal("53.17"),
        "Cash": Decimal("40.00"),
        "Shared Expenses": Decimal("40.00"),
        "Rideshare": Decimal("18.40"),
        "Coffee": Decimal("6.45"),
        "Transport": Decimal("5.80"),
        "Fees": Decimal("3.50"),
        "Shopping": Decimal("-12.99"),
    }
    w0, w1 = gold.period_bounds("week", date(2026, 11, 25))
    assert (w0, w1) == (date(2026, 11, 23), date(2026, 11, 30))
    assert gold.spend_total(seeded, w0, w1) == Decimal("48.91")
    p0, p1 = gold.prior_bounds("week", date(2026, 11, 25))
    assert gold.spend_total(seeded, p0, p1) == Decimal("189.62")
    assert gold.daily_spend(seeded, date(2026, 11, 20), date(2026, 11, 21)) == [
        (date(2026, 11, 20), Decimal("12.25"))
    ]
    top = gold.top_merchants(seeded, start, end, 1)
    assert top[0][1] == Decimal("84.20")


def test_ledger_build_is_idempotent(seeded: sqlite3.Connection) -> None:
    before = seeded.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    again = build_ledger(seeded)
    assert (again.csv_added, again.email_added) == (0, 0)
    assert seeded.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == before == 14


def test_budget_pace(seeded: sqlite3.Connection) -> None:
    seeded.execute("INSERT INTO budgets VALUES ('Dining', 10000, 'x')")
    (line,) = gold.budget_status(seeded, NOV, today=NOV)
    # spent 84.20 of 100; 15/30 days elapsed -> expected 50 -> pace 1.68
    assert (line.spent, line.pct_used, line.pace) == (
        Decimal("84.20"),
        Decimal("84.2"),
        Decimal("1.68"),
    )


def test_user_rules_win_and_manual_is_preserved(seeded: sqlite3.Connection, tmp_path: Path) -> None:
    rules = tmp_path / "rules.yaml"
    rules.write_text(
        yaml.safe_dump(
            {
                "rules": [
                    {"match": {"merchant_regex": "VENMO"}, "category": "Gifts"},
                    {
                        "match": {"institution": "amex", "amount_range": [2, 3]},
                        "category": "Travel",
                    },
                ]
            }
        )
    )
    categorize_ledger(seeded, load_categorizer(rules))
    cats = dict(
        seeded.execute(
            "SELECT merchant_raw, category FROM transactions WHERE category_source = 'rule'"
        ).fetchall()
    )
    assert cats["VENMO PAYMENT ACH WEB XXXXXXX"] == "Gifts"
    assert cats["MTA*NYCT PAYGO NEW YORK NY"] == "Travel"

    txn = seeded.execute("SELECT txn_id FROM transactions WHERE merchant_raw LIKE 'STARBUCKS%'")
    tid = txn.fetchone()[0]
    set_category(seeded, tid, "Dining")
    categorize_ledger(seeded, load_categorizer(rules))
    row = seeded.execute(
        "SELECT category, category_source FROM transactions WHERE txn_id=?", (tid,)
    ).fetchone()
    assert tuple(row) == ("Dining", "manual")


def test_unknown_rule_category_rejected(seeded: sqlite3.Connection, tmp_path: Path) -> None:
    rules = tmp_path / "rules.yaml"
    rules.write_text(
        yaml.safe_dump({"rules": [{"match": {"merchant_regex": "X"}, "category": "Nope"}]})
    )
    with pytest.raises(ValueError, match="not a known category"):
        categorize_ledger(seeded, load_categorizer(rules))


def test_review_fix_saves_rule(seeded: sqlite3.Connection, tmp_path: Path) -> None:
    seeded.execute(
        "UPDATE transactions SET category='Uncategorized', category_source=NULL"
        " WHERE merchant_raw LIKE 'EXAMPLE GROCER%'"
    )
    rules = tmp_path / "rules.yaml"
    answers = iter(["groc"])
    changed = interactive_review(
        seeded,
        rules,
        ask=lambda t, d: next(answers, "s"),
        confirm=lambda t: True,
        echo=lambda s: None,
    )
    assert changed == 1
    saved = yaml.safe_load(rules.read_text())["rules"][0]
    assert saved["category"] == "Groceries" and saved["match"]["institution"] == "amex"
    # The saved rule now categorizes the row on the next pass as a rule.
    seeded.execute("UPDATE transactions SET category_source=NULL WHERE category_source='manual'")
    categorize_ledger(seeded, load_categorizer(rules))
    src = seeded.execute(
        "SELECT category_source FROM transactions WHERE merchant_raw LIKE 'EXAMPLE GROCER%'"
    ).fetchone()[0]
    assert src == "rule"


def test_cli_report_and_budget(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_today", lambda: date(2026, 11, 25))
    r = CliRunner()
    assert r.invoke(cli.app, ["import", "csv"]).exit_code == 0
    assert r.invoke(cli.app, ["categorize"]).exit_code == 0
    assert r.invoke(cli.app, ["budget", "set", "Dining", "$80"]).exit_code == 0
    assert r.invoke(cli.app, ["budget", "set", "Nope", "1"]).exit_code == 2
    out = r.invoke(cli.app, ["report", "week", "--date", "2026-11-25"]).output
    assert "Total: $48.91" in out and "-$140.71 (-74%) vs prior" in out
    month = r.invoke(cli.app, ["report", "month"]).output
    assert "Total: $238.53" in month
    assert "Dining" in month and "pace" in month  # 84.20 of 80 -> over pace
    listed = r.invoke(cli.app, ["budget", "list"]).output
    assert "Dining" in listed and "$84.20" in listed


def test_rent_loans_p2p_and_apple_cash(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """Josh's money flows: Zelle rent (personal rule), other Zelle left Uncategorized, loans as
    their own spend category, Venmo as Shared Expenses (reimbursements reduce it), Apple Cash ->
    checking excluded."""
    imports = tmp_path / "imports" / "pnc"
    imports.mkdir(parents=True)
    (imports / "flows.csv").write_text(
        "Transaction Date,Transaction Description,Amount,Category\n"
        "2026-11-01,ZEL TO 123 EXAMPLE ST ASSOCIATES,- $2000.00,Transfers\n"
        "2026-11-02,EXAMPLE LENDER PAYMENTS ACH WEB-RECUR,- $300.00,Loans\n"
        "2026-11-03,ZELLE TO EXAMPLE FRIEND,- $45.00,Transfers\n"
        "2026-11-04,VENMO CASHOUT ACH CREDIT XXXXX,+ $30.00,Transfers\n"
        "2026-11-05,APPLE CASH BANK XFER ACH WEB PAYMENT,+ $12.00,Transfers\n"
    )
    rules = tmp_path / "rules.yaml"
    rules.write_text(
        yaml.safe_dump(
            {
                "rules": [
                    {
                        "match": {
                            "merchant_regex": r"\b123\s+EXAMPLE\s+ST\b.*ASSOC",
                            "institution": "pnc",
                        },
                        "category": "Rent/Housing",
                    }
                ]
            }
        )
    )
    import_path(conn, imports.parent, imports.parent)
    build_ledger(conn)
    categorize_ledger(conn, load_categorizer(rules))
    start, end = gold.period_bounds("month", NOV)
    assert dict(gold.spend_by_category(conn, start, end)) == {
        "Rent/Housing": Decimal("2000.00"),
        "Loan Payments": Decimal("300.00"),
        "Uncategorized": Decimal("45.00"),  # Zelle to a person: never guessed, left for review
        "Shared Expenses": Decimal("-30.00"),  # Venmo cashout: a friend paying back
    }
    assert gold.spend_total(conn, start, end) == Decimal("2315.00")  # Apple Cash excluded
    apple = conn.execute("SELECT category FROM transactions WHERE merchant_raw LIKE 'APPLE CASH%'")
    assert apple.fetchone()[0] == "Transfers"
    conn.execute("INSERT INTO budgets VALUES ('Loan Payments', 30000, 'x')")
    (line,) = gold.budget_status(conn, NOV, today=NOV)
    assert (line.category, line.spent) == ("Loan Payments", Decimal("300.00"))


def test_review_reasks_lists_and_applies_saved_rule(
    seeded: sqlite3.Connection, tmp_path: Path
) -> None:
    # Two uncategorized rows from the same merchant (the identical ATM withdrawals).
    seeded.execute(
        "UPDATE transactions SET category='Uncategorized', category_source=NULL"
        " WHERE merchant_raw LIKE 'ATM WITHDRAWAL%'"
    )
    answers = iter(["?", "zzz", "c", "cash"])  # list, unknown, ambiguous, then valid
    out: list[str] = []
    changed = interactive_review(
        seeded,
        tmp_path / "rules.yaml",
        ask=lambda t, d: next(answers, "s"),
        confirm=lambda t: True,
        echo=out.append,
    )
    text = "\n".join(out)
    assert "Income (not spend)" in text  # category list shown
    assert "no category starts with that" in text
    assert "Cash, Clothing, Coffee" in text  # ambiguous prefix lists the candidates
    assert changed == 1  # second ATM row was handled by the saved rule, not asked again
    cats = {
        r[0]
        for r in seeded.execute(
            "SELECT category FROM transactions WHERE merchant_raw LIKE 'ATM WITHDRAWAL%'"
        )
    }
    assert cats == {"Cash"}


def test_cli_categories(home: Path) -> None:
    out = CliRunner().invoke(cli.app, ["categories"]).output
    assert "Groceries" in out and "Transfers (not spend)" in out


def test_create_category_during_review(seeded: sqlite3.Connection, tmp_path: Path) -> None:
    seeded.execute(
        "UPDATE transactions SET category='Uncategorized', category_source=NULL"
        " WHERE merchant_raw LIKE 'VENMO%'"
    )
    answers = iter(["+groceries", "+Example Investing"])  # duplicate name rejected, then new
    confirms = iter([False, False, False])  # not spend; don't save a rule
    out: list[str] = []
    changed = interactive_review(
        seeded,
        tmp_path / "rules.yaml",
        ask=lambda t, d: next(answers, "s"),
        confirm=lambda t: next(confirms),
        echo=out.append,
    )
    assert changed == 1
    assert any("already exists" in line for line in out)
    assert (
        seeded.execute("SELECT is_spend FROM categories WHERE name='Example Investing'").fetchone()[
            0
        ]
        == 0
    )
    row = seeded.execute("SELECT category FROM transactions WHERE merchant_raw LIKE 'VENMO%'")
    assert row.fetchone()[0] == "Example Investing"
    # Not spend: the $40 Venmo row no longer counts.
    start, end = gold.period_bounds("month", NOV)
    assert gold.spend_total(seeded, start, end) == Decimal("198.53")


def test_cli_categories_add(home: Path) -> None:
    r = CliRunner()
    out = r.invoke(cli.app, ["categories", "--add", "Example Investing", "--not-spend"]).output
    assert "Created category Example Investing (not spend)" in out
    assert "Example Investing (not spend)" in out
    assert r.invoke(cli.app, ["categories", "--add", "example investing"]).exit_code == 2


def test_cli_transactions(home: Path) -> None:
    r = CliRunner()
    r.invoke(cli.app, ["import", "csv"])
    r.invoke(cli.app, ["categorize"])
    out = r.invoke(cli.app, ["transactions", "-n", "3"]).output.strip().splitlines()
    assert len(out) == 3
    assert "2026-11-27" in out[0] and "Transfers" in out[0]  # newest first (PNC AMEX EPAYMENT)
    cash = r.invoke(cli.app, ["transactions", "--category", "cash"]).output
    assert cash.count("$20.00") == 2
    paid = r.invoke(cli.app, ["transactions", "--merchant", "payroll"]).output
    assert "+$2,500.00" in paid and "Income" in paid
    assert (
        "No transactions match" in r.invoke(cli.app, ["transactions", "--merchant", "zzz"]).output
    )


def test_fixed_bill_pace_is_paid_vs_limit(seeded: sqlite3.Connection) -> None:
    seeded.execute(
        "INSERT INTO transactions (source, source_ref, institution, posted_date, merchant_raw,"
        " amount_cents, direction, category, status, created_at, updated_at) VALUES"
        " ('csv','rent1','pnc','2026-11-01','EXAMPLE LANDLORD',200000,'debit','Rent/Housing',"
        " 'posted','x','x')"
    )
    seeded.execute("INSERT INTO budgets VALUES ('Rent/Housing', 200000, 'x')")
    seeded.execute("INSERT INTO budgets VALUES ('Groceries', 10000, 'x')")
    lines = {b.category: b for b in gold.budget_status(seeded, NOV, today=date(2026, 11, 4))}
    assert lines["Rent/Housing"].pace == Decimal("1.00")  # paid in full, not "7.5x ahead"
    assert lines["Groceries"].pace > Decimal("1")  # day-prorated as before
