"""Laundry category, Zelle never guessed, and the Amex v2 re-parse upgrading rows in place."""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import yaml

from fin.categorize import TxnFacts, categorize_ledger, load_categorizer
from fin.ingest.csv_import import import_path
from fin.ledger import build_ledger

AMEX_HEADER = (
    "Date,Description,Amount,Extended Details,Appears On Your Statement As,Address,"
    "City/State,Zip Code,Country,Reference,Category"
)


def _facts(raw: str, csv_category: str | None = None) -> TxnFacts:
    return TxnFacts("pnc", raw, None, Decimal("50"), "debit", csv_category)


def test_zelle_is_never_guessed(tmp_path: Path) -> None:
    cat = load_categorizer(tmp_path / "none.yaml")
    # Even with the bank saying "Transfers", Zelle stops the chain -> left for review.
    assert cat.categorize(_facts("ZELLE TO EXAMPLE PERSON", "Transfers")) is None
    assert cat.categorize(_facts("ZEL TO EXAMPLE LLC", "Transfers")) is None
    assert cat.categorize(_facts("VENMO PAYMENT ACH WEB", "Transfers")) == (
        "Shared Expenses",
        "map",
    )


def test_user_rule_beats_zelle_stop_and_laundry_category(
    tmp_path: Path, conn: sqlite3.Connection
) -> None:
    rules = tmp_path / "rules.yaml"
    rules.write_text(
        yaml.safe_dump(
            {
                "rules": [
                    {"match": {"merchant_regex": "EXAMPLE LLC"}, "category": "Rent/Housing"},
                    {"match": {"merchant_regex": "EX CLEANER"}, "category": "Laundry"},
                ]
            }
        )
    )
    cat = load_categorizer(rules)
    assert cat.categorize(_facts("ZEL TO EXAMPLE LLC")) == ("Rent/Housing", "rule")
    assert cat.categorize(_facts("AplPay EX CLEANER 74NEW YORK NY")) == ("Laundry", "rule")
    assert conn.execute("SELECT is_spend FROM categories WHERE name='Laundry'").fetchone()[0] == 1


def test_amex_v1_rows_are_reparsed_in_place(tmp_path: Path, conn: sqlite3.Connection) -> None:
    imports = tmp_path / "imports" / "amex"
    imports.mkdir(parents=True)
    desc = "AplPay EX CLEANER 74NEW YORK            NY"
    (imports / "a.csv").write_text(
        AMEX_HEADER + f"\n11/24/2026,{desc},47.52,X,{desc},,,,,'000000000000000777',\n"
    )
    import_path(conn, imports.parent, imports.parent)
    build_ledger(conn)
    # Simulate rows written by parser v1 (whitespace collapsed).
    conn.execute(
        "UPDATE csv_transactions SET parser_version = 1, description_raw = ?",
        (" ".join(desc.split()),),
    )
    build_ledger(conn)
    assert (
        conn.execute("SELECT merchant_raw FROM transactions").fetchone()[0]
        == "AplPay EX CLEANER 74NEW YORK NY"
    )
    results = import_path(conn, imports.parent, imports.parent)  # same file, outdated version
    assert (results[0].silver_inserted, results[0].silver_updated) == (0, 1)
    led = build_ledger(conn)
    assert led.csv_added == 0
    rows = conn.execute("SELECT merchant_raw, merchant_normalized FROM transactions").fetchall()
    assert [tuple(r) for r in rows] == [(desc, "Ex Cleaner")]
    assert import_path(conn, imports.parent, imports.parent)[0].unchanged
    categorize_ledger(conn, load_categorizer(tmp_path / "none.yaml"))


def test_cannabis_category_is_spend(conn: sqlite3.Connection) -> None:
    row = conn.execute("SELECT is_spend FROM categories WHERE name='Cannabis'").fetchone()
    assert row is not None and row[0] == 1


def test_broken_rules_file_gives_clear_error(tmp_path: Path, home: Path) -> None:
    import pytest
    from typer.testing import CliRunner

    from fin import cli
    from fin.categorize import load_rules

    bad = tmp_path / "rules.yaml"
    bad.write_text(
        "rules:\n- match:\n    merchant_regex: A\n  category: Dining\n"
        "  - match: {merchant_regex: B}\n    category: Cash\n"
    )
    with pytest.raises(ValueError, match="not valid YAML near line"):
        load_rules(bad)
    (home / "data" / "rules.yaml").write_text(bad.read_text())
    out = CliRunner().invoke(cli.app, ["categorize"])
    assert out.exit_code == 2 and "not valid YAML" in out.output
    assert "Traceback" not in out.output
