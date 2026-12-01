"""PNC/Amex parsers (built from real samples; fixtures are redacted copies)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from fin.categorize import categorize_ledger, load_categorizer
from fin.ingest.csv_import import import_path
from fin.ingest.eml import load_eml
from fin.ingest.gmail_sync import insert_raw_email
from fin.ledger import build_ledger
from fin.parse import run_parse
from fin.parsers.email import find_parser, ignore_reason
from fin.reconcile import reconcile

EMAILS = Path(__file__).parent / "fixtures" / "emails"


@pytest.mark.parametrize("eml", sorted(EMAILS.glob("*/ignored_*.eml")), ids=lambda p: p.name)
def test_non_transaction_emails_are_ignored(eml: Path) -> None:
    email = load_eml(eml)
    assert find_parser(email) is None
    reason = ignore_reason(email)
    assert reason and reason.startswith(eml.parent.name + ":")


def test_unknown_pnc_alert_type_still_quarantines(conn: sqlite3.Connection) -> None:
    email = load_eml(EMAILS / "pnc" / "zelle_sent.eml").model_copy(
        update={"subject": "A withdrawal was made from your account", "message_id": "w1"}
    )
    insert_raw_email(conn, email)
    r = run_parse(conn)
    assert r.quarantined == 1
    assert conn.execute("SELECT reason FROM parse_quarantine").fetchone()[0] == "no_parser:pnc"


def _load_all(conn: sqlite3.Connection) -> None:
    with conn:
        for eml in sorted(EMAILS.glob("*/*.eml")):
            if eml.parent.name != "testbank":
                insert_raw_email(conn, load_eml(eml, f"{eml.parent.name}/{eml.stem}"))


def test_parse_counts_and_idempotency(conn: sqlite3.Connection) -> None:
    _load_all(conn)
    r = run_parse(conn)
    assert (r.parsed, r.ignored, r.quarantined, r.errors) == (6, 4, 0, 0)
    assert conn.execute("SELECT COUNT(*) FROM ignored_emails").fetchone()[0] == 4
    again = run_parse(conn)
    assert (again.parsed, again.up_to_date, again.ignored) == (0, 6, 4)
    assert conn.execute("SELECT COUNT(*) FROM ignored_emails").fetchone()[0] == 4


def test_categories_before_reconcile(conn: sqlite3.Connection, tmp_path: Path) -> None:
    _load_all(conn)
    run_parse(conn)
    build_ledger(conn)
    categorize_ledger(conn, load_categorizer(tmp_path / "rules.yaml"))
    cats = dict(conn.execute("SELECT source_ref, category FROM transactions WHERE source='email'"))
    assert cats["amex/payment_received"] == "Transfers"  # card payment never counts as spend
    assert cats["pnc/deposit_payroll"] == "Income"
    assert cats["pnc/deposit_venmo"] == "Shared Expenses"  # friend paying back reduces spend
    assert cats["pnc/preauthorized_payment"] == "Transfers"  # PNC -> Amex autopay is not spend


def test_email_alerts_reconcile_with_csv(conn: sqlite3.Connection, tmp_path: Path) -> None:
    imports = tmp_path / "imports"
    (imports / "pnc").mkdir(parents=True)
    (imports / "amex").mkdir()
    (imports / "pnc" / "x.csv").write_text(
        "Transaction Date,Transaction Description,Amount,Category\n"
        "2026-11-19,EXAMPLE EMPLOYER PAYROLL ACH CREDIT,+ $1234.56,Paychecks\n"
        "2026-11-23,VENMO CASHOUT ACH CREDIT XXXXX,+ $42.10,Transfers\n"
        "2026-11-30,ZELLE TO EXAMPLE PAYEE LLC,- $987.00,Transfers\n"
        "2026-12-01,AMEX EPAYMENT ACH PMT ACH WEB XXXXXXX,- $321.00,Credit Card Payments\n"
    )
    header = (
        "Date,Description,Amount,Extended Details,Appears On Your Statement As,Address,"
        "City/State,Zip Code,Country,Reference,Category"
    )
    (imports / "amex" / "x.csv").write_text(
        header + "\n11/12/2026,MOBILE PAYMENT - THANK YOU,-55.55,X,MOBILE PAYMENT - THANK YOU"
        ",,,,,'000000000000000099',\n"
        "12/02/2026,EXAMPLE MERCHANT,12.34,X,EXAMPLE MERCHANT,,,,,'000000000000000100',"
        "Merchandise & Supplies-General Retail\n"
    )
    import_path(conn, imports, imports)
    _load_all(conn)
    run_parse(conn)
    build_ledger(conn)
    categorize_ledger(conn, load_categorizer(tmp_path / "rules.yaml"))
    r = reconcile(conn)
    assert (r.matched, r.unmatched) == (6, 0)
    assert reconcile(conn).matched == 0
    left = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE source='email' AND matched_txn_id IS NULL"
    ).fetchone()[0]
    assert left == 0


def test_unknown_pnc_alert_type_still_quarantines_after_v2(conn: sqlite3.Connection) -> None:
    email = load_eml(EMAILS / "pnc" / "zelle_sent.eml").model_copy(
        update={"subject": "A transfer was made from your account", "message_id": "t1"}
    )
    insert_raw_email(conn, email)
    assert run_parse(conn).quarantined == 1


def test_fin_emails_list_and_show(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from fin import cli

    db = cli.open_db()
    _load_all(db)
    run_parse(db)
    r = CliRunner()
    out = r.invoke(cli.app, ["emails", "list", "--sender", "americanexpress"]).output
    assert "Large Purchase Approved" in out and "parsed:amex_email" in out
    assert "ignored:amex:statement_ready" in out
    shown = r.invoke(cli.app, ["emails", "show", "amex/large_purchase"]).output
    assert "EXAMPLE MERCHANT" in shown and "$12.34*" in shown
    assert r.invoke(cli.app, ["emails", "show", "nope"]).exit_code == 2
