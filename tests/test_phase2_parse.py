from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import FakeGmail, gmail_msg
from fin import cli
from fin.config import DEFAULT_GMAIL_LABEL as LABEL
from fin.ingest.eml import load_eml
from fin.ingest.gmail_sync import insert_raw_email, sync
from fin.parse import run_parse
from fin.parsers import email as email_parsers
from testbank_parser import TestBankParser

EMAIL_FIX = Path(__file__).parent / "fixtures" / "emails"
T0 = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)


@pytest.fixture
def testbank() -> Iterator[TestBankParser]:
    p = TestBankParser()
    email_parsers.register(p)
    yield p
    email_parsers.unregister(p.name)


def _body(amount: str, merchant: str = "EXAMPLE CAFE") -> str:
    return f"Card ending 0000 was used for ${amount} at {merchant} on 11/20/2026 10:14 AM."


def _seed(conn: sqlite3.Connection, msgs: list[dict[str, object]]) -> None:
    sync(conn, FakeGmail(msgs), LABEL, since=(T0 - timedelta(days=5)).date(), now=T0)


def _fixture_cases() -> list[Path]:
    return sorted(p for p in EMAIL_FIX.glob("*/*.eml") if not p.name.startswith("ignored_"))


@pytest.mark.parametrize("eml", _fixture_cases(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_golden_fixture(eml: Path, testbank: TestBankParser) -> None:
    """Every fixture parses to its expected AlertTransaction (golden JSON beside it)."""
    expected = json.loads(eml.with_suffix(".json").read_text())
    email = load_eml(eml)
    parser = email_parsers.find_parser(email)
    assert parser is not None, f"no parser matches {eml}"
    txn = parser.parse(email)
    assert txn is not None
    got = txn.model_dump(mode="json", include=set(expected))
    got["amount"] = str(Decimal(got["amount"]))
    got["occurred_at"] = datetime.fromisoformat(got["occurred_at"]).isoformat()
    assert got == expected


def test_unknown_and_known_senders_quarantine_exit_zero(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGmail(
        [
            gmail_msg("u1", sender="Someone <hello@random.test>", when=datetime.now(UTC)),
            gmail_msg("p1", sender="PNC Alerts <pncalerts@pnc.com>", when=datetime.now(UTC)),
            gmail_msg(
                "a1",
                sender="American Express <AmericanExpress@welcome.americanexpress.com>",
                when=datetime.now(UTC),
            ),
        ]
    )
    monkeypatch.setattr(cli, "gmail_client_factory", lambda s: fake)
    runner = CliRunner()
    assert runner.invoke(cli.app, ["sync", "gmail"]).exit_code == 0
    result = runner.invoke(cli.app, ["parse"])
    assert result.exit_code == 0, result.output
    assert "quarantined 3" in result.output
    db = cli.open_db()
    reasons = dict(db.execute("SELECT message_id, reason FROM parse_quarantine").fetchall())
    assert reasons == {
        "u1": "no_parser:unknown_sender",
        "p1": "no_parser:pnc",
        "a1": "no_parser:amex",
    }
    # Re-running is idempotent.
    runner.invoke(cli.app, ["parse"])
    assert db.execute("SELECT COUNT(*) FROM parse_quarantine").fetchone()[0] == 3


def test_parser_exception_quarantines(
    conn: sqlite3.Connection, testbank: TestBankParser, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(conn, [gmail_msg("e1", sender="a@testbank.test", text=_body("1.00"))])

    def boom(email: object) -> None:
        raise RuntimeError("layout changed")

    monkeypatch.setattr(testbank, "parse", boom)
    r = run_parse(conn)
    assert r.errors == 1
    reason = conn.execute("SELECT reason FROM parse_quarantine").fetchone()[0]
    assert reason.startswith("parser_error:testbank_email:RuntimeError")


def test_version_bump_reprocesses_without_duplicates(
    conn: sqlite3.Connection, testbank: TestBankParser, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(
        conn,
        [
            gmail_msg(
                f"e{i}",
                sender="a@testbank.test",
                text=_body(f"{i}.00"),
                when=T0 + timedelta(hours=i),
            )
            for i in range(1, 4)
        ],
    )
    first = run_parse(conn)
    assert first.parsed == 3
    assert run_parse(conn).up_to_date == 3
    monkeypatch.setattr(TestBankParser, "PARSER_VERSION", 2)
    bumped = run_parse(conn)
    assert bumped.parsed == 3
    rows = conn.execute("SELECT parser_version FROM alert_transactions").fetchall()
    assert [r[0] for r in rows] == [2, 2, 2]


def test_previously_quarantined_email_parses_once_parser_exists(
    conn: sqlite3.Connection, testbank: TestBankParser
) -> None:
    email_parsers.unregister(testbank.name)
    _seed(conn, [gmail_msg("e1", sender="a@testbank.test", text=_body("5.00"))])
    run_parse(conn)
    assert conn.execute("SELECT COUNT(*) FROM parse_quarantine").fetchone()[0] == 1
    email_parsers.register(testbank)
    assert run_parse(conn).parsed == 1
    assert conn.execute("SELECT COUNT(*) FROM parse_quarantine").fetchone()[0] == 0


def test_dedupe_15_minute_window(conn: sqlite3.Connection, testbank: TestBankParser) -> None:
    msgs = [
        gmail_msg("d1", sender="a@testbank.test", text=_body("9.99"), when=T0),
        gmail_msg("d2", sender="a@testbank.test", text=_body("9.99"), when=T0),
        gmail_msg("d3", sender="a@testbank.test", text=_body("9.99", "OTHER SHOP"), when=T0),
    ]
    _seed(conn, msgs)
    r = run_parse(conn)
    # All three share occurred_at from the body; d2 duplicates d1, d3 is a different merchant.
    assert r.duplicates == 1
    dup = dict(conn.execute("SELECT source_message_id, duplicate_of FROM alert_transactions"))
    assert dup == {"d1": None, "d2": "d1", "d3": None}


def test_eml_loader_html_fallback(tmp_path: Path) -> None:
    eml = tmp_path / "x.eml"
    eml.write_text(
        "From: X <x@y.test>\nSubject: s\nDate: Fri, 20 Nov 2026 10:15:00 -0500\n"
        "MIME-Version: 1.0\nContent-Type: text/html\n\n<p>Hi <b>there</b></p>\n"
    )
    e = load_eml(eml)
    assert e.body_text == "Hi\nthere" and e.received_at == datetime(
        2026, 11, 20, 15, 15, tzinfo=UTC
    )


def test_insert_raw_email_is_idempotent(conn: sqlite3.Connection) -> None:
    e = load_eml(EMAIL_FIX / "testbank" / "purchase.eml")
    assert insert_raw_email(conn, e) == 1
    assert insert_raw_email(conn, e) == 0
