from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from conftest import FakeGmail, gmail_msg
from fin import cli
from fin.config import DEFAULT_GMAIL_LABEL as LABEL
from fin.ingest import gmail_auth
from fin.ingest.gmail_sync import extract_email, sync

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def _msgs(n: int, start: datetime) -> list[dict[str, Any]]:
    return [gmail_msg(f"m{i}", when=start + timedelta(hours=i)) for i in range(n)]


def test_sync_twice_adds_zero(conn: sqlite3.Connection) -> None:
    fake = FakeGmail(_msgs(5, NOW - timedelta(days=3)))
    first = sync(conn, fake, LABEL, now=NOW)
    second = sync(conn, fake, LABEL, now=NOW)
    assert first.inserted == 5
    assert second.inserted == 0
    assert conn.execute("SELECT COUNT(*) FROM raw_emails").fetchone()[0] == 5
    assert len(fake.fetched) == 5  # already-present ids are not re-fetched


def test_since_backfills_90_days(conn: sqlite3.Connection) -> None:
    old = [gmail_msg(f"old{i}", when=NOW - timedelta(days=80 + i)) for i in range(5)]
    fake = FakeGmail(old + _msgs(2, NOW - timedelta(days=1)))
    # A normal run only sees recent mail once a watermark exists.
    sync(conn, fake, LABEL, now=NOW, lookback_days=7)
    assert conn.execute("SELECT COUNT(*) FROM raw_emails").fetchone()[0] == 2
    since = (NOW - timedelta(days=90)).date()
    res = sync(conn, fake, LABEL, since=since, now=NOW)
    assert res.query == f"label:{LABEL} after:{since:%Y/%m/%d}"
    assert res.inserted == 5
    assert conn.execute("SELECT COUNT(*) FROM raw_emails").fetchone()[0] == 7


def test_watermark_overlap_and_never_backwards(conn: sqlite3.Connection) -> None:
    fake = FakeGmail(_msgs(3, NOW - timedelta(days=1)))
    res = sync(conn, fake, LABEL, now=NOW)
    newest = NOW - timedelta(days=1) + timedelta(hours=2)
    assert res.watermark == (newest - timedelta(days=2)).isoformat(timespec="seconds")
    sync(conn, fake, LABEL, since=(NOW - timedelta(days=60)).date(), now=NOW)
    wm = conn.execute("SELECT watermark FROM sync_state").fetchone()[0]
    assert wm == res.watermark


def test_html_only_email_is_converted_and_from_parsed() -> None:
    msg = gmail_msg("h1", text=None, html="<p>You spent <b>$1.00</b></p>", sender="X <A@B.test>")
    email = extract_email(msg, LABEL)
    assert email.body_text == "You spent\n$1.00"
    assert email.body_html is not None and email.from_addr == "a@b.test"
    assert email.received_at.tzinfo is not None


def test_scope_is_readonly_only() -> None:
    assert gmail_auth.SCOPES == ["https://www.googleapis.com/auth/gmail.readonly"]


def test_missing_token_raises_auth_required(tmp_path: Path) -> None:
    with pytest.raises(gmail_auth.AuthRequired, match="fin auth gmail"):
        gmail_auth.load_credentials(gmail_auth.FileTokenStore(tmp_path / "t.json"))


def test_revoked_token_raises_auth_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials

    store = gmail_auth.FileTokenStore(tmp_path / "t.json")
    store.save(
        json.dumps(
            {
                "token": "x",
                "refresh_token": "r",
                "client_id": "c",
                "client_secret": "s",
                "token_uri": "https://oauth2.googleapis.com/token",
                "scopes": gmail_auth.SCOPES,
                "expiry": "2020-01-01T00:00:00Z",
            }
        )
    )
    assert oct(os.stat(store.path).st_mode & 0o777) == "0o600"

    def boom(self: Credentials, request: object) -> None:
        raise RefreshError("invalid_grant: Token has been expired or revoked.")

    monkeypatch.setattr(Credentials, "refresh", boom)
    with pytest.raises(gmail_auth.AuthRequired, match="expired or was revoked"):
        gmail_auth.load_credentials(store)


def test_token_with_wider_scope_is_rejected(tmp_path: Path) -> None:
    store = gmail_auth.FileTokenStore(tmp_path / "t.json")
    store.save(
        json.dumps(
            {
                "refresh_token": "r",
                "client_id": "c",
                "client_secret": "s",
                "scopes": ["https://mail.google.com/"],
            }
        )
    )
    with pytest.raises(gmail_auth.AuthRequired, match="non-readonly"):
        gmail_auth.load_credentials(store)


def test_cli_sync_without_token_is_clear_message(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gmail_auth, "keyring_usable", lambda: False)
    result = CliRunner().invoke(cli.app, ["sync", "gmail"])
    assert result.exit_code == 2
    assert "Run `fin auth gmail`" in result.output
    assert "Traceback" not in result.output


def test_cli_sync_with_fake_client(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGmail(_msgs(3, datetime.now(UTC) - timedelta(days=1)))
    monkeypatch.setattr(cli, "gmail_client_factory", lambda s: fake)
    runner = CliRunner()
    assert "new 3" in runner.invoke(cli.app, ["sync", "gmail"]).output
    assert "new 0" in runner.invoke(cli.app, ["sync", "gmail"]).output
    out = runner.invoke(cli.app, ["sync", "gmail", "--since", "2026-09-01"]).output
    assert "after:2026/09/01" in out


def test_oauth_flow_requests_readonly(tmp_path: Path) -> None:
    client = tmp_path / "client.json"
    client.write_text("{}")
    seen: dict[str, Any] = {}

    class FakeCreds:
        scopes = gmail_auth.SCOPES

        def to_json(self) -> str:
            return '{"refresh_token": "r"}'

    class FakeFlow:
        def run_local_server(self, **kw: Any) -> FakeCreds:
            return FakeCreds()

    def factory(path: str, scopes: list[str]) -> FakeFlow:
        seen["scopes"] = scopes
        return FakeFlow()

    store = gmail_auth.FileTokenStore(tmp_path / "tok.json")
    gmail_auth.run_oauth_flow(client, store, factory)
    assert seen["scopes"] == gmail_auth.SCOPES
    assert store.load() == '{"refresh_token": "r"}'


def test_gmail_label_default_and_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fin.config import load_settings

    monkeypatch.delenv("FIN_GMAIL_LABEL", raising=False)
    assert load_settings(tmp_path).gmail_label == "personal_finance/alerts"
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "config.yaml").write_text("gmail_label: from-config\n")
    assert load_settings(tmp_path).gmail_label == "from-config"
    monkeypatch.setenv("FIN_GMAIL_LABEL", "from-env")
    assert load_settings(tmp_path).gmail_label == "from-env"
