from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from conftest import FakeGmail, gmail_msg
from fin import brief, cli, llm
from fin.categorize import categorize_ledger, load_categorizer
from fin.config import DEFAULT_GMAIL_LABEL as LABEL
from fin.db import connect
from fin.ingest.csv_import import import_path
from fin.ingest.gmail_sync import sync
from fin.ledger import build_ledger
from fin.parse import run_parse
from fin_mcp import server, tools

FIX = Path(__file__).parent / "fixtures" / "csv"
TODAY = date(2026, 11, 25)


@pytest.fixture
def seeded(tmp_path: Path) -> Path:
    db = tmp_path / "fin.db"
    conn = connect(db)
    import_path(conn, FIX, FIX)
    build_ledger(conn)
    categorize_ledger(conn, load_categorizer(tmp_path / "rules.yaml"))
    conn.execute("INSERT INTO budgets VALUES ('Dining', 10000, 'x')")
    conn.commit()
    conn.close()
    return db


@pytest.fixture
def ro(seeded: Path) -> sqlite3.Connection:
    c = connect(seeded, read_only=True)
    c.execute("PRAGMA query_only = ON")
    return c


# ---------- MCP ----------


def test_mcp_spend_summary_matches_hand_computed(ro: sqlite3.Connection) -> None:
    m = tools.spend_summary(ro, "month", "2026-11-15", None, TODAY)
    assert m["total_spend"] == "238.53" and m["by_category"]["Dining"] == "84.20"
    w = tools.spend_summary(ro, "week", "2026-11-25", None, TODAY)
    assert (w["total_spend"], w["prior_period_spend"]) == ("48.91", "189.62")
    c = tools.spend_summary(ro, "custom", "2026-11-20", "2026-11-20", TODAY)
    assert c["total_spend"] == "12.25"
    with pytest.raises(ValueError):
        tools.spend_summary(ro, "custom", "2026-11-20", None, TODAY)


def test_mcp_list_budget_trend_review(ro: sqlite3.Connection) -> None:
    rows = tools.list_transactions(ro, "2026-11-01", "2026-11-30", "Cash", None, None, None)
    assert [r["amount"] for r in rows] == ["20.00", "20.00"]
    big = tools.list_transactions(ro, "2026-11-01", "2026-11-30", None, None, 100.0, None)
    assert {r["amount"] for r in big} == {"150.00", "2500.00"}
    assert (
        tools.list_transactions(ro, "2026-11-01", "2026-11-30", None, "bistro", None, "posted")[0][
            "amount"
        ]
        == "84.20"
    )
    b = tools.budget_status(ro, "2026-11", TODAY)["budgets"][0]
    assert (b["spent"], b["pct_used"]) == ("84.20", "84.2")
    t = tools.category_trend(ro, "Dining", 3, TODAY)
    assert t["months"][-1] == {"month": "2026-11", "spend": "84.20"}
    assert len(t["months"]) == 3
    assert tools.review_queue(ro)["quarantined"] == 0
    assert tools.recurring_charges(ro, True) == []  # fixture has no repeating charges


def test_mcp_server_exposes_only_read_tools_and_cannot_write(
    seeded: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert names == set(server.READ_ONLY_TOOLS)
    write_words = ("set", "add", "update", "delete", "insert", "create", "remove", "write")
    assert not any(w in n for n in names for w in write_words)
    monkeypatch.setenv("FIN_DB_PATH", str(seeded))
    conn = server.open_ro()
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM transactions")
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("INSERT INTO budgets VALUES ('Coffee', 1, 'x')")
    assert server.spend_summary("month", "2026-11-15")["total_spend"] == "238.53"


# ---------- LLM fallbacks (mocked) ----------


@dataclass
class FakeResp:
    parsed_output: Any
    stop_reason: str = "end_turn"


class FakeMessages:
    def __init__(self, outputs: list[Any]) -> None:
        self.outputs = outputs
        self.calls: list[dict[str, Any]] = []

    def parse(self, **kw: Any) -> FakeResp:
        self.calls.append(kw)
        out = self.outputs.pop(0)
        return out if isinstance(out, FakeResp) else FakeResp(out)


class FakeClient:
    def __init__(self, outputs: list[Any]) -> None:
        self.messages = FakeMessages(outputs)


def test_llm_categorize_stores_suggestions_for_review(seeded: Path) -> None:
    conn = connect(seeded)
    conn.execute(
        "UPDATE transactions SET category='Uncategorized', category_source=NULL"
        " WHERE merchant_raw LIKE 'EXAMPLE GROCER%' OR merchant_raw LIKE 'UBER%'"
    )
    client = FakeClient(
        [
            llm.CategorySuggestion(category="Rideshare", confidence="high", reason="Uber trip"),
            llm.CategorySuggestion(category="Not A Category", confidence="low", reason="?"),
        ]
    )
    r = llm.categorize_uncategorized(conn, client, model="claude-haiku-5-5")
    assert (r.attempted, r.categorized, r.rejected) == (2, 1, 1)
    call = client.messages.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    assert call["output_format"] is llm.CategorySuggestion
    prompt = call["messages"][0]["content"]
    assert "similar_past_transactions" in prompt and "categories" in prompt
    row = conn.execute(
        "SELECT category, category_source, needs_review FROM transactions"
        " WHERE category_source='llm'"
    ).fetchone()
    assert tuple(row) == ("Rideshare", "llm", 1)
    sug = conn.execute(
        "SELECT category, confidence, reason, source, model FROM category_suggestions"
    ).fetchone()
    assert tuple(sug) == ("Rideshare", "high", "Uber trip", "api", "claude-haiku-5-5")
    # The Uber row (waiting for review) is not re-asked; the unusable answer is retried.
    retry = FakeClient(
        [llm.CategorySuggestion(category="Groceries", confidence="high", reason="grocer")]
    )
    assert llm.categorize_uncategorized(conn, retry).attempted == 1
    # Deterministic categorization does not clobber an LLM answer when nothing matches...
    conn.execute(
        "UPDATE transactions SET merchant_raw='ZZZ', merchant_normalized='Zzz',"
        " csv_category=NULL WHERE category_source='llm'"
    )
    categorize_ledger(conn, load_categorizer(Path("/nonexistent")))
    assert (
        conn.execute("SELECT COUNT(*) FROM transactions WHERE category_source='llm'").fetchone()[0]
        == 2
    )


def test_llm_refusal_is_skipped(seeded: Path) -> None:
    conn = connect(seeded)
    conn.execute(
        "UPDATE transactions SET category='Uncategorized', category_source=NULL"
        " WHERE merchant_raw LIKE 'UBER%'"
    )
    r = llm.categorize_uncategorized(conn, FakeClient([FakeResp(None, "refusal")]))
    assert r.rejected == 1


def test_llm_parse_fallback(conn: sqlite3.Connection) -> None:
    now = datetime(2026, 11, 20, 15, tzinfo=UTC)
    sync(
        conn,
        FakeGmail(
            [
                gmail_msg(
                    "p1",
                    sender="PNC <alerts@pnc.com>",
                    when=now,
                    text="A withdrawal of $40.00 from account 1234567890 was made.",
                ),
                gmail_msg(
                    "p2", sender="PNC <alerts@pnc.com>", when=now, text="Your statement is ready."
                ),
                gmail_msg("u1", sender="x@unknown.test", when=now, text="hi"),
            ]
        ),
        LABEL,
        since=date(2026, 11, 1),
        now=now,
    )
    run_parse(conn)
    client = FakeClient(
        [
            llm.AlertExtraction(
                is_transaction_alert=True,
                amount="40.00",
                direction="debit",
                merchant=None,
                account_last4="7890",
                alert_type="other",
            ),
            llm.AlertExtraction(is_transaction_alert=False),
        ]
    )
    r = llm.parse_quarantined(conn, client)
    assert (r.attempted, r.extracted, r.not_transactions) == (2, 1, 1)  # unknown sender skipped
    sent = " ".join(c["messages"][0]["content"] for c in client.messages.calls)
    assert "1234567890" not in sent and "######7890" in sent  # long digit runs masked
    row = conn.execute(
        "SELECT parser_name, needs_review, account_hint, amount_cents FROM alert_transactions"
    ).fetchone()
    assert tuple(row) == ("llm", 1, "7890", 4000)
    assert conn.execute("SELECT COUNT(*) FROM parse_quarantine").fetchone()[0] == 2
    again = run_parse(conn)  # LLM row is kept, not re-quarantined
    assert again.up_to_date == 1
    build_ledger(conn)
    assert (
        conn.execute("SELECT needs_review FROM transactions WHERE source='email'").fetchone()[0]
        == 1
    )


def test_cli_llm_flags(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "llm_client_factory", lambda: FakeClient([]))
    r = CliRunner()
    r.invoke(cli.app, ["import", "csv"])
    out = r.invoke(cli.app, ["categorize", "--llm"]).output
    assert "LLM: 0 categorized" in out
    assert "LLM fallback: 0 extracted" in r.invoke(cli.app, ["parse", "--llm-fallback"]).output


# ---------- briefs ----------


def test_daily_and_weekly_brief(seeded: Path, tmp_path: Path) -> None:
    conn = connect(seeded)
    d = brief.daily(conn, date(2026, 11, 22))  # yesterday = 11/21: bistro 84.20
    assert "Total: $84.20" in d and "Month to date" in d
    assert "New merchant: Example Bistro $84.20" in d
    w = brief.weekly(conn, date(2026, 11, 29))  # Sunday -> this week
    assert "Total: $48.91" in w
    p = brief.write(tmp_path / "reports", date(2026, 11, 29), "weekly", w)
    assert p.read_text() == w


def test_cli_brief(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_today", lambda: date(2026, 11, 22))
    r = CliRunner()
    r.invoke(cli.app, ["import", "csv"])
    r.invoke(cli.app, ["categorize"])
    out = r.invoke(cli.app, ["brief", "daily"]).output
    assert "Daily brief" in out and (home / "data" / "reports" / "2026-11-22-daily.md").exists()
