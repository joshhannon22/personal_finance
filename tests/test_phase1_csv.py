from __future__ import annotations

import csv
import shutil
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fin.cli import app
from fin.db import connect
from fin.ingest.csv_import import import_path
from fin.money import from_cents, parse_amount, to_cents

FIX = Path(__file__).parent / "fixtures" / "csv"


def _source_net(path: Path, amount_col: str, credit_positive: bool, skip_pending: bool) -> Decimal:
    total = Decimal("0")
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            if skip_pending and row["Category"] == "PENDING":
                continue
            v = parse_amount(row[amount_col])
            total += v if credit_positive else -v
    return total


def _db_net(conn: sqlite3.Connection, source_file: str) -> Decimal:
    cents = conn.execute(
        "SELECT COALESCE(SUM(CASE direction WHEN 'credit' THEN amount_cents"
        " ELSE -amount_cents END), 0) FROM csv_transactions WHERE source_file = ?",
        (source_file,),
    ).fetchone()[0]
    return from_cents(cents)


def test_money_roundtrip() -> None:
    assert parse_amount("+ $1,234.56") == Decimal("1234.56")
    assert parse_amount("- $9") == Decimal("-9")
    assert parse_amount("(5.00)") == Decimal("-5.00")
    assert to_cents(Decimal("12.345")) == 1235
    assert from_cents(1235) == Decimal("12.35")
    with pytest.raises(TypeError):
        to_cents(1.5)  # type: ignore[arg-type]


def test_import_counts_totals_and_idempotency(conn: sqlite3.Connection) -> None:
    results = {r.institution: r for r in import_path(conn, FIX, FIX)}
    amex, pnc = results["amex"], results["pnc"]

    assert (amex.rows_in_file, amex.bronze_inserted, amex.silver_inserted) == (8, 8, 8)
    # PNC: 7 rows, 1 pending skipped in silver; the two identical ATM rows both survive.
    assert (pnc.rows_in_file, pnc.bronze_inserted, pnc.silver_inserted) == (7, 7, 6)
    assert pnc.skipped_rows == 1

    amex_src = _source_net(FIX / "amex/activity.csv", "Amount", False, False)
    pnc_src = _source_net(FIX / "pnc/activity.csv", "Amount", True, True)
    # charges 6.45+2.90*2+84.20+53.17+18.40 = 168.02; credits 150+12.99 = 162.99
    assert amex_src == Decimal("-5.03")
    assert _db_net(conn, "amex/activity.csv") == amex_src
    assert _db_net(conn, "pnc/activity.csv") == pnc_src

    again = import_path(conn, FIX, FIX)
    assert all(r.unchanged for r in again)
    forced = import_path(conn, FIX, FIX, force=True)
    assert sum(r.bronze_inserted + r.silver_inserted for r in forced) == 0


def test_amex_sign_and_fields(conn: sqlite3.Connection) -> None:
    import_path(conn, FIX / "amex", FIX)
    rows = conn.execute(
        "SELECT description_raw, amount_cents, direction, csv_category, source_ref"
        " FROM csv_transactions ORDER BY id"
    ).fetchall()
    assert rows[0]["direction"] == "debit" and rows[0]["amount_cents"] == 645
    assert rows[0]["source_ref"] == "ref:000000000000000001"
    payment = next(r for r in rows if r["description_raw"].startswith("MOBILE PAYMENT"))
    assert payment["direction"] == "credit" and payment["csv_category"] is None


def test_overlapping_exports_do_not_duplicate(tmp_path: Path, conn: sqlite3.Connection) -> None:
    imports = tmp_path / "imports"
    shutil.copytree(FIX, imports)
    import_path(conn, imports, imports)
    # A later export with a different file name that overlaps the first one.
    for inst in ("amex", "pnc"):
        shutil.copy(imports / inst / "activity.csv", imports / inst / "activity_later.csv")
    results = import_path(conn, imports, imports)
    later = [r for r in results if r.source_file.endswith("_later.csv")]
    assert all(r.bronze_inserted > 0 for r in later)  # new file -> new bronze rows
    assert sum(r.silver_inserted for r in later) == 0  # but no new transactions
    assert conn.execute("SELECT COUNT(*) FROM csv_transactions").fetchone()[0] == 14


def test_bronze_is_immutable(conn: sqlite3.Connection) -> None:
    import_path(conn, FIX / "pnc", FIX)
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        conn.execute("UPDATE raw_csv_rows SET row_json = 'x'")
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        conn.execute("DELETE FROM raw_csv_rows")


def test_cli_import_twice(home: Path) -> None:
    runner = CliRunner()
    first = runner.invoke(app, ["import", "csv"])
    assert first.exit_code == 0, first.output
    assert "8 new transactions" in first.output and "6 new transactions" in first.output
    second = runner.invoke(app, ["import", "csv"])
    assert second.exit_code == 0 and second.output.count("unchanged") == 2
    db = connect(home / "data" / "fin.db")
    assert db.execute("SELECT COUNT(*) FROM csv_transactions").fetchone()[0] == 14
