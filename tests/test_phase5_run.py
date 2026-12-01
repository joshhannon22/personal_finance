from __future__ import annotations

import plistlib
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import FakeGmail, gmail_msg
from fin import cli, scheduler
from fin.config import DEFAULT_GMAIL_LABEL as LABEL
from fin.config import Settings
from fin.ingest import gmail_auth, gmail_sync
from fin.pipeline import run_all


def test_wake_after_12h_sleep_catches_up_without_gaps_or_dupes(conn: sqlite3.Connection) -> None:
    t0 = datetime(2026, 11, 20, 22, 0, tzinfo=UTC)
    fake = FakeGmail([gmail_msg(f"a{i}", when=t0 - timedelta(hours=i)) for i in range(3)])
    gmail_sync.sync(conn, fake, LABEL, now=t0)
    # Laptop sleeps 14h. Mail arrives during the gap, including one delivered late with an
    # internalDate *before* the last run (the 2-day overlap must catch it).
    fake.messages.update(
        {
            m["id"]: m
            for m in [
                gmail_msg("late", when=t0 - timedelta(hours=6)),
                *[gmail_msg(f"gap{i}", when=t0 + timedelta(hours=i)) for i in range(1, 14)],
            ]
        }
    )
    wake = t0 + timedelta(hours=14)
    res = gmail_sync.sync(conn, fake, LABEL, now=wake)
    assert res.inserted == 14  # 13 during the gap + the late one
    ids = {r[0] for r in conn.execute("SELECT message_id FROM raw_emails")}
    assert ids == set(fake.messages)
    again = gmail_sync.sync(conn, fake, LABEL, now=wake + timedelta(minutes=30))
    assert again.inserted == 0


def test_run_all_isolates_auth_failure(settings: Settings, conn: sqlite3.Connection) -> None:
    def no_auth(s: Settings) -> gmail_sync.GmailClient:
        raise gmail_auth.AuthRequired("no stored token")

    report = run_all(conn, settings, no_auth)
    assert report.status == "partial"
    steps = {s.name: s for s in report.steps}
    assert steps["import csv"].ok and "14 new" in steps["import csv"].detail
    assert not steps["sync gmail"].ok and "fin auth gmail" in steps["sync gmail"].detail
    assert steps["ledger/categorize/reconcile"].ok
    log = conn.execute("SELECT status, error FROM run_log").fetchone()
    assert log[0] == "partial" and "fin auth gmail" in log[1]
    state = conn.execute("SELECT last_status FROM sync_state WHERE source='fin_run'").fetchone()
    assert state[0] == "partial"


def test_run_all_twice_is_idempotent(settings: Settings, conn: sqlite3.Connection) -> None:
    fake = FakeGmail([gmail_msg("x1", sender="a@pnc.com", when=datetime.now(UTC))])
    r1 = run_all(conn, settings, lambda s: fake)
    counts = [
        conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in ("raw_emails", "raw_csv_rows", "transactions", "parse_quarantine")
    ]
    r2 = run_all(conn, settings, lambda s: fake)
    assert r1.status == r2.status == "ok"
    assert counts == [
        conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in ("raw_emails", "raw_csv_rows", "transactions", "parse_quarantine")
    ]
    assert conn.execute("SELECT COUNT(*) FROM run_log").fetchone()[0] == 2


def test_cli_run(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "gmail_client_factory", lambda s: FakeGmail([]))
    out = CliRunner().invoke(cli.app, ["run"])
    assert out.exit_code == 0 and "run #1: ok" in out.output


def test_launchd_plists(tmp_path: Path) -> None:
    paths = scheduler.write_plists(tmp_path / "home", tmp_path / "agents", 30)
    assert [p.name for p in paths] == [
        "com.fin.run.plist",
        "com.fin.brief-daily.plist",
        "com.fin.brief-weekly.plist",
    ]
    run = plistlib.loads(paths[0].read_bytes())
    assert run["StartInterval"] == 1800 and run["RunAtLoad"] is True
    assert run["ProgramArguments"][-1] == "run"
    assert run["EnvironmentVariables"]["FIN_HOME"] == str(tmp_path / "home")
    daily = plistlib.loads(paths[1].read_bytes())
    assert daily["StartCalendarInterval"] == {"Hour": 7, "Minute": 30}


def test_schedule_install_without_loading(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler, "launch_agents_dir", lambda: tmp_path / "LaunchAgents")
    called: list[object] = []
    monkeypatch.setattr(scheduler, "load", lambda paths: called.append(paths) or [])
    r = CliRunner().invoke(cli.app, ["schedule", "install", "--no-load", "--interval", "45"])
    assert r.exit_code == 0 and not called
    assert len(list((tmp_path / "LaunchAgents").glob("*.plist"))) == 3
    assert CliRunner().invoke(cli.app, ["schedule", "install", "--interval", "5"]).exit_code == 2
