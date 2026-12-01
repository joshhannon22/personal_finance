"""`fin sync gmail`: Gmail label -> raw_emails (bronze). Read-only, idempotent."""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.utils import parseaddr
from typing import Any, Protocol

from fin.db import iso, utcnow
from fin.ingest.gmail_auth import AuthRequired
from fin.models import RawEmail

SOURCE = "gmail"
OVERLAP = timedelta(days=2)


class GmailClient(Protocol):
    def list_message_ids(self, query: str) -> Iterator[str]: ...

    def get_message(self, message_id: str) -> dict[str, Any]: ...


class ApiGmailClient:
    """Thin wrapper over googleapiclient. Never calls anything but list/get."""

    def __init__(self, credentials: Any) -> None:
        from googleapiclient.discovery import build

        self._svc = build("gmail", "v1", credentials=credentials, cache_discovery=False)

    def _execute(self, request: Any) -> dict[str, Any]:
        from google.auth.exceptions import RefreshError
        from googleapiclient.errors import HttpError

        try:
            result: dict[str, Any] = request.execute()
            return result
        except RefreshError as exc:
            raise AuthRequired("token expired or was revoked") from exc
        except HttpError as exc:
            if exc.resp.status in (401, 403):
                raise AuthRequired(f"Gmail API returned {exc.resp.status}") from exc
            raise

    def list_message_ids(self, query: str) -> Iterator[str]:
        token: str | None = None
        while True:
            req = self._svc.users().messages().list(userId="me", q=query, pageToken=token)
            page = self._execute(req)
            for m in page.get("messages", []):
                yield m["id"]
            token = page.get("nextPageToken")
            if not token:
                return

    def get_message(self, message_id: str) -> dict[str, Any]:
        req = self._svc.users().messages().get(userId="me", id=message_id, format="full")
        return self._execute(req)


@dataclass
class SyncResult:
    query: str
    listed: int = 0
    inserted: int = 0
    already_present: int = 0
    watermark: str | None = None


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _walk(part: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield part
    for sub in part.get("parts", []) or []:
        yield from _walk(sub)


def html_to_text(html: str) -> str:
    from bs4 import BeautifulSoup

    text: str = BeautifulSoup(html, "html.parser").get_text("\n")
    lines = (ln.strip() for ln in text.splitlines())
    return "\n".join(ln for ln in lines if ln)


def extract_email(msg: dict[str, Any], label: str) -> RawEmail:
    payload = msg.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    plain: list[str] = []
    html: list[str] = []
    for part in _walk(payload):
        data = (part.get("body") or {}).get("data")
        if not data or part.get("filename"):
            continue
        mime = part.get("mimeType", "")
        if mime == "text/plain":
            plain.append(_decode(data))
        elif mime == "text/html":
            html.append(_decode(data))
    body_html = "\n".join(html) or None
    body_text = "\n".join(plain) or (html_to_text(body_html) if body_html else None)
    digest = hashlib.sha256(f"{body_text or ''}\x00{body_html or ''}".encode()).hexdigest()
    received = datetime.fromtimestamp(int(msg["internalDate"]) / 1000, tz=UTC)
    return RawEmail(
        message_id=msg["id"],
        thread_id=msg.get("threadId"),
        from_addr=parseaddr(headers.get("from", ""))[1].lower() or None,
        subject=headers.get("subject"),
        received_at=received,
        body_text=body_text,
        body_html=body_html,
        label=label,
        content_sha256=digest,
    )


def insert_raw_email(conn: sqlite3.Connection, email: RawEmail) -> int:
    cur = conn.execute(
        "INSERT OR IGNORE INTO raw_emails VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            email.message_id,
            email.thread_id,
            email.from_addr,
            email.subject,
            iso(email.received_at),
            email.body_text,
            email.body_html,
            email.label,
            email.content_sha256,
            iso(utcnow()),
        ),
    )
    return cur.rowcount


def build_query(
    label: str, watermark: str | None, since: date | None, now: datetime, lookback_days: int
) -> str:
    q = f"label:{label}"
    if since is not None:
        return f"{q} after:{since:%Y/%m/%d}"
    if watermark:
        return f"{q} after:{int(datetime.fromisoformat(watermark).timestamp())}"
    start = (now - timedelta(days=lookback_days)).date()
    return f"{q} after:{start:%Y/%m/%d}"


def _get_state(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT watermark FROM sync_state WHERE source = ?", (SOURCE,)).fetchone()
    return row["watermark"] if row else None


def _set_state(
    conn: sqlite3.Connection, watermark: str | None, status: str, error: str | None
) -> None:
    conn.execute(
        "INSERT INTO sync_state VALUES (?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET"
        " watermark=COALESCE(excluded.watermark, sync_state.watermark),"
        " last_run_at=excluded.last_run_at, last_status=excluded.last_status,"
        " last_error=excluded.last_error",
        (SOURCE, watermark, iso(utcnow()), status, error),
    )


def sync(
    conn: sqlite3.Connection,
    client: GmailClient,
    label: str,
    *,
    since: date | None = None,
    now: datetime | None = None,
    lookback_days: int = 90,
) -> SyncResult:
    now = now or utcnow()
    old_wm = _get_state(conn)
    result = SyncResult(query=build_query(label, old_wm, since, now, lookback_days))
    newest: datetime | None = None
    try:
        for mid in client.list_message_ids(result.query):
            result.listed += 1
            exists = conn.execute("SELECT 1 FROM raw_emails WHERE message_id = ?", (mid,))
            if exists.fetchone():
                result.already_present += 1
                continue
            email = extract_email(client.get_message(mid), label)
            with conn:
                result.inserted += insert_raw_email(conn, email)
            if newest is None or email.received_at > newest:
                newest = email.received_at
    except Exception as exc:
        with conn:
            _set_state(conn, None, "error", f"{type(exc).__name__}: {exc}")
        raise
    candidate = iso(newest - OVERLAP) if newest else None
    if candidate and old_wm and datetime.fromisoformat(old_wm) >= datetime.fromisoformat(candidate):
        candidate = None  # never move the watermark backwards
    with conn:
        _set_state(conn, candidate, "ok", None)
    result.watermark = candidate or old_wm
    return result
