"""AI-assisted categorization: context, apply/reject, review yes/no, API mode switch."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from fin import cli, suggest
from fin.categorize import categorize_ledger, load_categorizer
from fin.config import Settings
from fin.ingest.csv_import import import_path
from fin.ledger import build_ledger
from fin.review import interactive_review

FIX = Path(__file__).parent / "fixtures" / "csv"


@pytest.fixture
def db(conn: sqlite3.Connection, tmp_path: Path) -> sqlite3.Connection:
    import_path(conn, FIX, FIX)
    build_ledger(conn)
    categorize_ledger(conn, load_categorizer(tmp_path / "rules.yaml"))
    # Make the Bistro charge "unknown" so it needs a suggestion.
    conn.execute(
        "UPDATE transactions SET category='Uncategorized', category_source=NULL"
        " WHERE merchant_raw LIKE 'TST* EXAMPLE BISTRO%'"
    )
    return conn


def _bistro_id(conn: sqlite3.Connection) -> int:
    return int(
        conn.execute(
            "SELECT txn_id FROM transactions WHERE merchant_raw LIKE 'TST* EXAMPLE BISTRO%'"
        ).fetchone()[0]
    )


def test_context_has_bank_fields_similar_and_categories(db: sqlite3.Connection) -> None:
    db.execute(
        "UPDATE transactions SET category='Uncategorized', category_source=NULL"
        " WHERE txn_id = (SELECT MIN(txn_id) FROM transactions WHERE merchant_raw"
        " LIKE 'MTA%')"
    )
    ctx = suggest.build_context(db)
    names = {c["name"] for c in ctx["categories"]}
    assert "Dining" in names and "Uncategorized" not in names
    items = {i["txn_id"]: i for i in ctx["items"]}
    bistro = items[_bistro_id(db)]
    assert bistro["bank_fields"]["Address"] == "2 EXAMPLE AVE"
    assert bistro["bank_fields"]["City/State"] == "NEW YORK NY"
    assert bistro["bank_fields"]["Category"] == "Restaurant-Restaurant"
    assert "Reference" not in bistro["bank_fields"]
    mta = next(i for i in items.values() if i["description"].startswith("MTA"))
    assert mta["similar_past_transactions"][0]["category"] == "Transport"  # the other MTA ride


def test_mask_long_digits() -> None:
    assert suggest.mask("REF 1234567890 X") == "REF ######7890 X"


def test_apply_with_rule_and_new_category(db: sqlite3.Connection, tmp_path: Path) -> None:
    rules = tmp_path / "rules.yaml"
    tid = _bistro_id(db)
    r = suggest.apply(
        db, rules, tid, "date nights", save_rule=True, create=True, spend=True, suggested="Dining"
    )
    assert (r.category, r.created) == ("date nights", True)
    assert r.rule_pattern and yaml.safe_load(rules.read_text())["rules"][0]["category"] == (
        "date nights"
    )
    row = db.execute(
        "SELECT category, category_source FROM transactions WHERE txn_id=?", (tid,)
    ).fetchone()
    assert tuple(row) == ("date nights", "manual")
    dec = db.execute("SELECT category, decision FROM category_suggestions").fetchone()
    assert tuple(dec) == ("Dining", "changed")
    with pytest.raises(ValueError, match="unknown category"):
        suggest.apply(db, rules, tid, "Nope")


def test_reject_is_not_suggested_again(db: sqlite3.Connection) -> None:
    tid = _bistro_id(db)
    db.execute(
        "UPDATE transactions SET category='Dining', category_source='llm', needs_review=1"
        " WHERE txn_id=?",
        (tid,),
    )
    suggest.record(db, tid, "Dining", "low", "guess", "api", "m")
    suggest.reject(db, tid)
    row = db.execute(
        "SELECT category, category_source FROM transactions WHERE txn_id=?", (tid,)
    ).fetchone()
    assert tuple(row) == ("Uncategorized", None)
    assert tid not in {r["txn_id"] for r in suggest.pending(db)}


def test_review_yes_no_on_suggestions(db: sqlite3.Connection, tmp_path: Path) -> None:
    tid = _bistro_id(db)
    db.execute(
        "UPDATE transactions SET category='Dining', category_source='llm', needs_review=1"
        " WHERE txn_id=?",
        (tid,),
    )
    suggest.record(db, tid, "Dining", "high", "Amex says Restaurant", "api", "m")
    out: list[str] = []
    answers = iter(["y"])
    changed = interactive_review(
        db,
        tmp_path / "r.yaml",
        ask=lambda t, d: next(answers, "s"),
        confirm=lambda t: False,
        echo=out.append,
    )
    assert changed == 1
    assert any("Suggested: Dining (high) - Amex says Restaurant" in line for line in out)
    row = db.execute(
        "SELECT category, category_source, needs_review FROM transactions WHERE txn_id=?", (tid,)
    ).fetchone()
    assert tuple(row) == ("Dining", "manual", 0)
    assert db.execute("SELECT decision FROM category_suggestions").fetchone()[0] == "accepted"


def test_cli_suggest_context_and_apply(home: Path) -> None:
    r = CliRunner()
    r.invoke(cli.app, ["import", "csv"])
    r.invoke(cli.app, ["categorize"])
    db = cli.open_db()
    db.execute(
        "UPDATE transactions SET category='Uncategorized', category_source=NULL"
        " WHERE merchant_raw LIKE 'TST* EXAMPLE BISTRO%'"
    )
    db.commit()
    ctx = json.loads(r.invoke(cli.app, ["suggest", "context"]).output)
    (item,) = ctx["items"]
    out = r.invoke(
        cli.app,
        ["suggest", "apply", str(item["txn_id"]), "dining", "--rule", "--suggested", "Dining"],
    ).output
    assert "-> Dining; rule saved" in out
    assert r.invoke(cli.app, ["suggest", "apply", "999999", "Dining"]).exit_code == 2
    assert json.loads(r.invoke(cli.app, ["suggest", "context"]).output)["items"] == []


def test_api_mode_is_off_by_default_and_runs_when_enabled(
    settings: Settings, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from conftest import FakeGmail
    from fin import llm
    from fin.pipeline import run_all

    assert settings.llm_autocategorize is False
    assert [s.name for s in run_all(conn, settings, lambda s: FakeGmail([])).steps][-1] == (
        "ledger/categorize/reconcile"
    )
    calls: list[Any] = []

    def fake(conn: sqlite3.Connection, client: Any, limit: int, model: str) -> Any:
        calls.append((limit, model))
        return llm.LLMCategorizeResult(attempted=1, categorized=1)

    monkeypatch.setattr(llm, "categorize_uncategorized", fake)
    monkeypatch.setattr(llm, "default_client", lambda: object())
    on = settings.model_copy(update={"llm_autocategorize": True})
    rep = run_all(conn, on, lambda s: FakeGmail([]))
    assert rep.steps[-1].name == "ai suggestions (api)" and rep.steps[-1].ok
    assert calls == [(25, "claude-haiku-5-5")]


def test_similar_by_payment_style(conn: sqlite3.Connection, tmp_path: Path) -> None:
    imports = tmp_path / "imports" / "pnc"
    imports.mkdir(parents=True)
    (imports / "x.csv").write_text(
        "Transaction Date,Transaction Description,Amount,Category\n"
        "2026-11-02,EXAMPLE SHOP ONE PURCHASE ACH WEB ABC123XYZ,- $40.00,Other Expenses\n"
        "2026-11-09,ANOTHER STORE PURCHASE ACH WEB QQQ999ZZZ,- $25.00,Other Expenses\n"
        "2026-11-03,EXAMPLE BILLER ACH DEBIT XYZ,- $10.00,Other Expenses\n"
    )
    import_path(conn, imports.parent, imports.parent)
    build_ledger(conn)
    conn.execute(
        "UPDATE transactions SET category='Cannabis', category_source='manual'"
        " WHERE merchant_raw LIKE 'EXAMPLE SHOP ONE%'"
    )
    conn.execute(
        "UPDATE transactions SET category='Utilities', category_source='manual'"
        " WHERE merchant_raw LIKE 'EXAMPLE BILLER%'"
    )
    row = conn.execute(
        "SELECT * FROM transactions WHERE merchant_raw LIKE 'ANOTHER STORE%'"
    ).fetchone()
    sim = suggest.similar(conn, row)
    assert [(s["category"], s["match"]) for s in sim] == [("Cannabis", "same payment style")]
