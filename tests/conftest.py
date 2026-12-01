from __future__ import annotations

import base64
import shutil
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from fin.config import Settings
from fin.db import connect

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    c = connect(":memory:")
    yield c
    c.close()


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An isolated FIN_HOME with the synthetic CSVs copied into data/imports/."""
    imports = tmp_path / "data" / "imports"
    shutil.copytree(FIXTURES / "csv", imports)
    monkeypatch.setenv("FIN_HOME", str(tmp_path))
    monkeypatch.delenv("FIN_DB_PATH", raising=False)
    return tmp_path


@pytest.fixture
def settings(home: Path) -> Settings:
    return Settings(home=home)


def b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def gmail_msg(
    mid: str,
    *,
    sender: str = "Alerts <alerts@example-bank.test>",
    subject: str = "Alert",
    text: str | None = "body",
    html: str | None = None,
    when: datetime | None = None,
) -> dict[str, Any]:
    when = when or datetime(2026, 11, 20, 15, 0, tzinfo=UTC)
    parts = []
    if text is not None:
        parts.append({"mimeType": "text/plain", "body": {"data": b64(text)}})
    if html is not None:
        parts.append({"mimeType": "text/html", "body": {"data": b64(html)}})
    return {
        "id": mid,
        "threadId": f"t-{mid}",
        "internalDate": str(int(when.timestamp() * 1000)),
        "payload": {
            "mimeType": "multipart/alternative",
            "headers": [{"name": "From", "value": sender}, {"name": "Subject", "value": subject}],
            "parts": parts,
        },
    }


class FakeGmail:
    """In-memory Gmail: honours `after:` (epoch seconds or YYYY/MM/DD) in the query."""

    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self.messages = {m["id"]: m for m in messages}
        self.queries: list[str] = []
        self.fetched: list[str] = []

    def _after(self, query: str) -> float:
        for tok in query.split():
            if tok.startswith("after:"):
                v = tok[len("after:") :]
                if v.isdigit():
                    return float(v)
                return datetime.strptime(v, "%Y/%m/%d").replace(tzinfo=UTC).timestamp()
        return 0.0

    def list_message_ids(self, query: str) -> Iterator[str]:
        self.queries.append(query)
        after = self._after(query)
        for m in self.messages.values():
            if int(m["internalDate"]) / 1000 > after:
                yield m["id"]

    def get_message(self, message_id: str) -> dict[str, Any]:
        self.fetched.append(message_id)
        return self.messages[message_id]
