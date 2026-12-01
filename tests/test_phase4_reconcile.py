"""Reconcile tests. Synthetic email alerts are inserted next to CSV-derived ledger rows."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from fin.categorize import categorize_ledger, load_categorizer
from fin.config import REPORT_TZ, load_settings
from fin.db import connect
from fin.ingest.csv_import import import_path
from fin.ingest.gmail_sync import insert_raw_email
from fin.ledger import build_ledger
from fin.models import AlertTransaction, RawEmail
from fin.money import from_cents
from fin.parse import upsert_alert
from fin.reconcile import reconcile
from fin.review import set_category

FIX = Path(__file__).parent / "fixtures" / "csv"
_n = 0


def add_alert(
    conn: sqlite3.Connection,
    institution: str,
    day: date,
    amount: str,
    merchant: str | None,
    direction: str = "debit",
    hint: str | None = None,
) -> str:
    global _n
    _n += 1
    mid = f"syn{_n}"
    at = datetime.combine(day, time(12), tzinfo=REPORT_TZ).astimezone(UTC)
    with conn:
        insert_raw_email(
            conn,
            RawEmail(
                message_id=mid, received_at=at, content_sha256="x", from_addr="syn@example.test"
            ),
        )
        upsert_alert(
            conn,
            AlertTransaction(
                source_message_id=mid,
                institution=institution,
                account_hint=hint,
                merchant_raw=merchant,
                amount=Decimal(amount),
                direction=direction,  # type: ignore[arg-type]
                alert_type="purchase",
                occurred_at=at,
                parser_name="synthetic",
                parser_version=1,
                parsed_at=at,
            ),
        )
    return mid


def refresh(conn: sqlite3.Connection, rules: Path) -> None:
    build_ledger(conn)
    categorize_ledger(conn, load_categorizer(rules))


def ledger_net(conn: sqlite3.Connection, inst: str, start: str, end: str) -> Decimal:
    """Net (credits - debits) of every row that counts: excludes superseded and stale email."""
    cents = conn.execute(
        "SELECT COALESCE(SUM(CASE direction WHEN 'credit' THEN amount_cents ELSE -amount_cents"
        " END), 0) FROM transactions WHERE institution = ? AND matched_txn_id IS NULL AND"
        " status != 'email_only_stale' AND posted_date BETWEEN ? AND ?",
        (inst, start, end),
    ).fetchone()[0]
    return from_cents(cents)


def csv_net(conn: sqlite3.Connection, inst: str, start: str, end: str) -> Decimal:
    cents = conn.execute(
        "SELECT COALESCE(SUM(CASE direction WHEN 'credit' THEN amount_cents ELSE -amount_cents"
        " END), 0) FROM csv_transactions WHERE institution = ? AND posted_date BETWEEN ? AND ?",
        (inst, start, end),
    ).fetchone()[0]
    return from_cents(cents)


def status_of(conn: sqlite3.Connection, mid: str) -> tuple[str, int | None]:
    r = conn.execute(
        "SELECT status, matched_txn_id FROM transactions WHERE source='email' AND source_ref = ?",
        (mid,),
    ).fetchone()
    return r[0], r[1]


@pytest.fixture
def db(conn: sqlite3.Connection, tmp_path: Path) -> sqlite3.Connection:
    import_path(conn, FIX, FIX)
    return conn


def test_match_rules_and_idempotency(db: sqlite3.Connection, tmp_path: Path) -> None:
    rules = tmp_path / "rules.yaml"
    exact = add_alert(db, "amex", date(2026, 11, 22), "53.17", "EXAMPLE GROCER")
    tip = add_alert(db, "amex", date(2026, 11, 20), "70.00", "TST* EXAMPLE BISTRO")  # 84.20 posted
    nomerchant = add_alert(db, "amex", date(2026, 11, 26), "18.40", None)  # Uber, date +1
    too_far = add_alert(db, "amex", date(2026, 11, 15), "6.45", "STARBUCKS")  # 5 days off
    wrong_merch = add_alert(db, "amex", date(2026, 11, 25), "18.40", "TOTALLY DIFFERENT CO")
    refresh(db, rules)
    first = reconcile(db)
    assert status_of(db, exact)[0] == "posted" and status_of(db, exact)[1] is not None
    assert status_of(db, tip)[1] is not None  # +20.3% tip on Dining
    assert status_of(db, nomerchant)[1] is not None  # NULL merchant matches on amount/date
    assert status_of(db, too_far) == ("provisional", None)
    assert status_of(db, wrong_merch) == ("provisional", None)
    assert first.matched == 3

    before = db.execute("SELECT * FROM transactions ORDER BY txn_id").fetchall()
    second = reconcile(db)
    assert second.matched == 0 and second.marked_stale == 0
    after = db.execute("SELECT * FROM transactions ORDER BY txn_id").fetchall()
    assert [tuple(r) for r in before] == [tuple(r) for r in after]


def test_tip_over_25_pct_does_not_match(db: sqlite3.Connection, tmp_path: Path) -> None:
    mid = add_alert(db, "amex", date(2026, 11, 21), "60.00", "EXAMPLE BISTRO")  # +40%
    refresh(db, tmp_path / "r.yaml")
    reconcile(db)
    assert status_of(db, mid)[1] is None


def test_each_csv_row_matches_at_most_once(db: sqlite3.Connection, tmp_path: Path) -> None:
    a = add_alert(db, "amex", date(2026, 11, 20), "2.90", "MTA NYCT")
    b = add_alert(db, "amex", date(2026, 11, 20), "2.90", "MTA NYCT")
    c = add_alert(db, "amex", date(2026, 11, 20), "2.90", "MTA NYCT")  # only 2 posted rows
    refresh(db, tmp_path / "r.yaml")
    assert reconcile(db).matched == 2
    targets = {status_of(db, m)[1] for m in (a, b)}
    assert len(targets) == 2 and status_of(db, c)[1] is None


def test_totals_after_reconcile_equal_csv_net(db: sqlite3.Connection, tmp_path: Path) -> None:
    add_alert(db, "amex", date(2026, 11, 22), "53.17", "EXAMPLE GROCER")
    add_alert(db, "amex", date(2026, 11, 21), "70.00", "EXAMPLE BISTRO")
    add_alert(db, "pnc", date(2026, 11, 27), "150.00", "AMEX EPAYMENT")
    stale = add_alert(db, "amex", date(2026, 11, 1), "99.00", "DECLINED SHOP")
    refresh(db, tmp_path / "r.yaml")
    reconcile(db)
    assert status_of(db, stale)[0] == "email_only_stale"  # >10 days before CSV coverage end
    for inst in ("amex", "pnc"):
        assert ledger_net(db, inst, "2026-11-01", "2026-11-30") == csv_net(
            db, inst, "2026-11-01", "2026-11-30"
        )


def test_manual_category_carries_over(db: sqlite3.Connection, tmp_path: Path) -> None:
    mid = add_alert(db, "amex", date(2026, 11, 22), "53.17", "EXAMPLE GROCER")
    refresh(db, tmp_path / "r.yaml")
    tid = db.execute("SELECT txn_id FROM transactions WHERE source_ref=?", (mid,)).fetchone()[0]
    set_category(db, tid, "Gifts")
    reconcile(db)
    csv_id = status_of(db, mid)[1]
    row = db.execute(
        "SELECT category, category_source FROM transactions WHERE txn_id=?", (csv_id,)
    ).fetchone()
    assert tuple(row) == ("Gifts", "manual")


def test_account_hint_mismatch_blocks_but_null_is_wildcard(
    db: sqlite3.Connection, tmp_path: Path
) -> None:
    db.execute("UPDATE csv_transactions SET account_hint = '1111' WHERE institution='amex'")
    ok = add_alert(db, "amex", date(2026, 11, 22), "53.17", "EXAMPLE GROCER", hint="1111")
    bad = add_alert(db, "amex", date(2026, 11, 25), "18.40", "UBER", hint="2222")
    refresh(db, tmp_path / "r.yaml")
    reconcile(db)
    assert status_of(db, ok)[1] is not None and status_of(db, bad)[1] is None


def test_gas_preauth_tolerance(conn: sqlite3.Connection, tmp_path: Path) -> None:
    imports = tmp_path / "imports" / "amex"
    imports.mkdir(parents=True)
    header = (FIX / "amex" / "activity.csv").read_text().splitlines()[0]
    (imports / "gas.csv").write_text(
        header + "\n11/10/2026,EXAMPLE FUEL 123,46.20,X,EXAMPLE FUEL 123,,,,,'9001',"
        "Transportation-Fuel\n"
    )
    import_path(conn, imports.parent, imports.parent)
    mid = add_alert(conn, "amex", date(2026, 11, 10), "50.00", "EXAMPLE FUEL")
    refresh(conn, tmp_path / "r.yaml")
    reconcile(conn)
    assert status_of(conn, mid)[1] is not None


REAL = load_settings().imports_dir


@pytest.mark.skipif(not any(REAL.glob("*/*.csv")), reason="no real CSVs in data/imports/")
def test_reconcile_against_real_csvs(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """Uses Josh's real exports at runtime (never committed). Simulated alerts are derived from a
    sample of real posted rows (dining alerts pre-tip, dates shifted), plus one phantom alert."""
    import_path(conn, REAL, REAL)
    refresh(conn, tmp_path / "r.yaml")
    rows = conn.execute(
        "SELECT institution, posted_date, amount_cents, merchant_raw, category, direction"
        " FROM transactions WHERE source='csv' AND direction='debit' ORDER BY txn_id"
    ).fetchall()[::4]
    assert rows
    for i, r in enumerate(rows):
        cents = r["amount_cents"]
        if r["category"] in ("Dining", "Bars/Nightlife") and cents > 1000:
            cents = cents * 100 // 118  # authorization before an ~18% tip
        shift = (i % 3) - 1  # -1, 0, +1 days
        add_alert(
            conn,
            r["institution"],
            date.fromisoformat(r["posted_date"]) + timedelta(days=shift),
            str(from_cents(cents)),
            r["merchant_raw"],
        )
    latest = conn.execute("SELECT MAX(posted_date) FROM csv_transactions").fetchone()[0]
    first = conn.execute("SELECT MIN(posted_date) FROM csv_transactions").fetchone()[0]
    phantom = add_alert(conn, "amex", date.fromisoformat(first), "1234.56", "PHANTOM AUTH")
    refresh(conn, tmp_path / "r.yaml")
    res = reconcile(conn)
    assert res.matched == len(rows), f"{res.matched}/{len(rows)} matched"
    assert status_of(conn, phantom)[0] == "email_only_stale"
    assert reconcile(conn).matched == 0
    for inst in ("amex", "pnc"):
        assert ledger_net(conn, inst, first, latest) == csv_net(conn, inst, first, latest)


def test_cli_reconcile_twice(home: Path) -> None:
    from typer.testing import CliRunner

    from fin import cli

    r = CliRunner()
    r.invoke(cli.app, ["import", "csv"])
    db = connect(home / "data" / "fin.db")
    add_alert(db, "amex", date(2026, 11, 22), "53.17", "EXAMPLE GROCER")
    out1 = r.invoke(cli.app, ["reconcile"]).output
    out2 = r.invoke(cli.app, ["reconcile"]).output
    assert "reconciled 1" in out1 and "reconciled 0" in out2
