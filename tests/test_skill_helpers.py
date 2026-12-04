"""Helpers behind the /budget-setup, /monthly-review, /subscriptions and /import-check skills,
plus the leak guard."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from fin import budget_suggest, cli, leak_guard
from fin.import_check import check_all
from fin.ingest.csv_import import import_path
from fin.ledger import build_ledger
from fin.month_review import review
from fin.recurring import decide, find_recurring
from fin.status import status

FIX = Path(__file__).parent / "fixtures" / "csv"
_n = 0


def add(conn: sqlite3.Connection, day: str, merchant: str, amount: str, category: str) -> None:
    global _n
    _n += 1
    conn.execute(
        "INSERT INTO transactions (source, source_ref, institution, posted_date, merchant_raw,"
        " merchant_normalized, amount_cents, direction, category, category_source, status,"
        " created_at, updated_at) VALUES ('csv', ?, 'amex', ?, ?, ?, ?, 'debit', ?, 'map',"
        " 'posted', 'x', 'x')",
        (f"t{_n}", day, merchant, merchant, int(Decimal(amount) * 100), category),
    )


# ---------- budget suggestions ----------


def test_full_months_and_nice_rounding() -> None:
    assert budget_suggest.full_months(date(2026, 12, 4), 3) == [
        date(2026, 9, 1),
        date(2026, 10, 1),
        date(2026, 11, 1),
    ]
    assert budget_suggest.nice(Decimal("61.2")) == Decimal("65")
    assert budget_suggest.nice(Decimal("612")) == Decimal("625")
    assert budget_suggest.nice(Decimal("1012")) == Decimal("1050")
    assert budget_suggest.nice(Decimal("612"), up=False) == Decimal("600")


def test_budget_suggestions(conn: sqlite3.Connection) -> None:
    for m, amt in [(9, "400"), (10, "500"), (11, "600")]:
        add(conn, f"2026-{m:02d}-10", "Example Bistro", amt, "Dining")
        add(conn, f"2026-{m:02d}-01", "Example Landlord", "2000", "Rent/Housing")
    add(conn, "2026-10-03", "Example Gift Shop", "90", "Gifts")
    conn.execute("INSERT INTO budgets VALUES ('Dining', 45000, 'x')")
    items = {i.category: i for i in budget_suggest.suggest(conn, date(2026, 12, 4))}
    d = items["Dining"]
    assert (d.average, d.median, d.low, d.high) == (
        Decimal("500.00"),
        Decimal("500.00"),
        Decimal("400"),
        Decimal("600"),
    )
    assert (d.suggested, d.lean, d.generous, d.current_budget) == (
        Decimal("550"),
        Decimal("500"),
        Decimal("600"),
        Decimal("450.00"),
    )
    rent = items["Rent/Housing"]
    assert rent.suggested == Decimal("2000") and "fixed" in rent.note
    assert "lumpy" in items["Gifts"].note
    assert d.as_json()["months"] == {"2026-09": "400.00", "2026-10": "500.00", "2026-11": "600.00"}


# ---------- status / month review ----------


def test_status_and_month_review(conn: sqlite3.Connection) -> None:
    import_path(conn, FIX, FIX)
    build_ledger(conn)
    st = status(conn, date(2027, 1, 15))
    assert st["csv"]["amex"]["stale"] is True and st["counts"]["budgets"] == 0
    add(conn, "2026-10-05", "Example Bistro", "50", "Dining")
    rv = review(conn, date(2026, 11, 1), date(2026, 12, 4))
    assert rv["month"] == "2026-11" and rv["complete"] is True
    assert {m["merchant"] for m in rv["new_merchants"]} >= {"Example Grocer"}
    assert "Example Bistro" not in {m["merchant"] for m in rv["new_merchants"]}  # seen in Oct
    cats = {c["category"]: c for c in rv["categories"]}
    assert cats["Dining"]["last_month"] == "50.00"


# ---------- subscriptions ----------


def test_decisions_price_increase_and_charge_after_cancel(conn: sqlite3.Connection) -> None:
    for i, amt in enumerate(["9.99", "9.99", "9.99", "12.99"]):
        add(
            conn,
            (date(2026, 7, 3) + timedelta(days=30 * i)).isoformat(),
            "Example Stream",
            amt,
            "Subscriptions",
        )
    (r,) = find_recurring(conn)
    assert r.price_increase and r.last_amount == Decimal("12.99")
    decide(conn, "example stream", "cancel", "too pricey")
    (r,) = find_recurring(conn)
    assert (r.decision, r.decision_note) == ("cancel", "too pricey")
    assert not r.charged_after_cancel
    conn.execute("UPDATE recurring_decisions SET decided_at = '2026-09-01T00:00:00+00:00'")
    (r,) = find_recurring(conn)
    assert r.charged_after_cancel
    with pytest.raises(ValueError, match="not in"):
        decide(conn, "Nope", "keep", None)
    with pytest.raises(ValueError, match="keep, cancel or unsure"):
        decide(conn, "Example Stream", "maybe", None)


def test_cli_recurring_json_and_decide(home: Path) -> None:
    conn = cli.open_db()
    for i in range(2):
        add(
            conn,
            (date(2026, 9, 5) + timedelta(days=30 * i)).isoformat(),
            "Example Stream",
            "9.99",
            "Subscriptions",
        )
    conn.commit()
    r = CliRunner()
    assert r.invoke(cli.app, ["recurring", "decide", "Example Stream", "keep"]).exit_code == 0
    data = json.loads(r.invoke(cli.app, ["recurring", "--json"]).output)
    assert data[0]["merchant"] == "Example Stream" and data[0]["decision"] == "keep"
    assert "keep" in r.invoke(cli.app, ["recurring"]).output


# ---------- import check ----------


def test_import_check(tmp_path: Path, conn: sqlite3.Connection) -> None:
    imports = tmp_path / "imports"
    import shutil

    shutil.copytree(FIX, imports)
    before = check_all(conn, imports)
    assert all(not f["imported"] and f["new_transactions"] > 0 for f in before["files"])
    import_path(conn, imports, imports)
    after = check_all(conn, imports)
    assert after["ok"] and all(f["matches_db"] for f in after["files"])
    (imports / "amex" / "weird.csv").write_text("Foo,Bar\n1,2\n")
    bad = check_all(conn, imports)
    assert not bad["ok"]
    assert any("no parser matches header" in p for f in bad["files"] for p in f["problems"])


# ---------- leak guard ----------


def test_leak_guard_terms_and_scan(tmp_path: Path) -> None:
    home = tmp_path
    (home / "data").mkdir()
    conn = sqlite3.connect(home / "data" / "fin.db")
    conn.executescript(
        "CREATE TABLE alert_transactions (account_hint TEXT);"
        "INSERT INTO alert_transactions VALUES ('4321');"
        "CREATE TABLE transactions (merchant_raw TEXT);"
        "INSERT INTO transactions VALUES ('ZELLE TO EXAMPLE PERSON'),"
        " ('EXAMPLE EMPLOYER PAYROLL ACH CREDIT');"
        "CREATE TABLE raw_emails (body_text TEXT);"
        "INSERT INTO raw_emails VALUES ('Dear JANE EXAMPLE,\nyour purchase');"
    )
    conn.commit()
    conn.close()
    (home / "data" / "rules.yaml").write_text(
        yaml.safe_dump(
            {
                "rules": [
                    {"match": {"merchant_regex": r"\bSECRET\s*SHOP"}, "category": "Dining"},
                    {
                        "match": {"merchant_regex": r"\bF\s*R"},
                        "category": "Dining",
                    },  # too short: ignored
                ]
            }
        )
    )
    (home / "data" / "leak_denylist.txt").write_text("# comment\nMy Street Name\n")
    terms = leak_guard.load_terms(home)
    diff = (
        "+++ b/src/x.py\n+card 4321 used\n+paid Example Person\n+EXAMPLE EMPLOYER payroll\n"
        "+Dear Jane Example\n+secretshop\n+my street name\n+FROM here\n+price 14321\n"
        "+++ b/data/ok.txt\n+4321 is fine in data/\n"
    )
    hits = leak_guard.scan(diff, terms)
    assert len(hits) == 6 and all(f == "src/x.py" for f, _ in hits)
    assert not leak_guard.scan("+++ b/src/y.py\n+nothing personal here\n", terms)
    assert all("4321" not in label for _, label in hits)  # labels are masked


def test_leak_guard_blocks_a_real_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data" / "leak_denylist.txt").write_text("Example Secret\n")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "a.txt").write_text("this mentions example secret\n")
    subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True)
    monkeypatch.chdir(repo)
    assert leak_guard.main([]) == 1
    msg = repo / "MSG"
    msg.write_text("Add feature\n\n# Example Secret in a comment is ignored\n")
    assert leak_guard.main(["--message", str(msg)]) == 0
    msg.write_text("Add Example Secret support\n")
    assert leak_guard.main(["--message", str(msg)]) == 1


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_unpushed_reminder(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from fin.gitinfo import unpushed

    origin, repo = tmp_path / "origin.git", tmp_path / "repo"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    _git(tmp_path, "init", "-q", "-b", "main", str(repo))
    for k, v in [
        ("user.email", "t@example.test"),
        ("user.name", "T"),
        ("core.hooksPath", "/dev/null"),
    ]:
        _git(repo, "config", k, v)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "one")
    assert unpushed(repo) is None  # no remote branch yet
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "main")
    u = unpushed(repo)
    assert u is not None and u.commits == 0
    _git(repo, "commit", "-q", "--allow-empty", "-m", "two")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "three")
    u = unpushed(repo)
    assert u is not None and u.commits == 2
    msg = u.message(datetime.now(UTC))
    assert msg.startswith("2 commit(s) on main not pushed") and "git push origin main" in msg
    assert "oldest: today" in msg


def test_brief_housekeeping(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC, datetime

    from fin import brief, gitinfo

    monkeypatch.setattr(gitinfo, "unpushed", lambda: None)
    assert brief.housekeeping() == []
    u = gitinfo.Unpushed("main", "origin/main", 3, datetime(2026, 12, 1, tzinfo=UTC))
    monkeypatch.setattr(gitinfo, "unpushed", lambda: u)
    lines = brief.housekeeping()
    assert lines[1] == "## Housekeeping" and "3 commit(s) on main" in lines[2]
