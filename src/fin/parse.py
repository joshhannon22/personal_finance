"""`fin parse`: raw_emails (bronze) -> alert_transactions / parse_quarantine (silver)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from fin.db import iso, utcnow
from fin.models import AlertTransaction, RawEmail
from fin.money import to_cents
from fin.normalize import merchant_key
from fin.parsers.email import find_parser, ignore_reason, institution_for_sender

DEDUPE_WINDOW = timedelta(minutes=15)


@dataclass
class ParseResult:
    parsed: int = 0
    up_to_date: int = 0
    quarantined: int = 0
    ignored: int = 0
    errors: int = 0
    duplicates: int = 0


def _row_to_email(row: sqlite3.Row) -> RawEmail:
    return RawEmail(
        message_id=row["message_id"],
        thread_id=row["thread_id"],
        from_addr=row["from_addr"],
        subject=row["subject"],
        received_at=datetime.fromisoformat(row["received_at"]),
        body_text=row["body_text"],
        body_html=row["body_html"],
        label=row["label"],
        content_sha256=row["content_sha256"],
    )


def quarantine(conn: sqlite3.Connection, email: RawEmail, reason: str) -> None:
    now = iso(utcnow())
    conn.execute(
        "INSERT INTO parse_quarantine VALUES (?,?,?,?,?,?) ON CONFLICT(message_id) DO UPDATE"
        " SET reason=excluded.reason, last_seen_at=excluded.last_seen_at",
        (email.message_id, reason[:500], email.from_addr, email.subject, now, now),
    )


def mark_ignored(conn: sqlite3.Connection, email: RawEmail, reason: str) -> None:
    conn.execute(
        "INSERT INTO ignored_emails VALUES (?,?,?) ON CONFLICT(message_id) DO UPDATE"
        " SET reason=excluded.reason",
        (email.message_id, reason, iso(utcnow())),
    )
    conn.execute("DELETE FROM parse_quarantine WHERE message_id = ?", (email.message_id,))


def upsert_alert(conn: sqlite3.Connection, txn: AlertTransaction) -> None:
    conn.execute(
        "INSERT INTO alert_transactions (source_message_id, institution, account_hint,"
        " merchant_raw, merchant_key, amount_cents, currency, direction, alert_type, occurred_at,"
        " parser_name, parser_version, parsed_at, needs_review)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(source_message_id) DO UPDATE SET institution=excluded.institution,"
        " account_hint=excluded.account_hint, merchant_raw=excluded.merchant_raw,"
        " merchant_key=excluded.merchant_key, amount_cents=excluded.amount_cents,"
        " currency=excluded.currency, direction=excluded.direction,"
        " alert_type=excluded.alert_type, occurred_at=excluded.occurred_at,"
        " parser_name=excluded.parser_name, parser_version=excluded.parser_version,"
        " parsed_at=excluded.parsed_at, needs_review=excluded.needs_review",
        (
            txn.source_message_id,
            txn.institution,
            txn.account_hint,
            txn.merchant_raw,
            merchant_key(txn.merchant_raw),
            to_cents(txn.amount),
            txn.currency,
            txn.direction,
            txn.alert_type,
            iso(txn.occurred_at),
            txn.parser_name,
            txn.parser_version,
            iso(txn.parsed_at),
            int(txn.needs_review),
        ),
    )
    conn.execute("DELETE FROM parse_quarantine WHERE message_id = ?", (txn.source_message_id,))
    conn.execute("DELETE FROM ignored_emails WHERE message_id = ?", (txn.source_message_id,))


def _is_current(conn: sqlite3.Connection, message_id: str, name: str, version: int) -> bool:
    row = conn.execute(
        "SELECT parser_name, parser_version FROM alert_transactions WHERE source_message_id = ?",
        (message_id,),
    ).fetchone()
    return bool(row and row["parser_name"] == name and row["parser_version"] == version)


def parse_one(conn: sqlite3.Connection, email: RawEmail, result: ParseResult) -> None:
    parser = find_parser(email)
    if parser is None:
        if _is_current(conn, email.message_id, "llm", 1):
            result.up_to_date += 1  # LLM-extracted (needs_review) until a real parser exists
            return
        reason = ignore_reason(email)
        if reason:
            mark_ignored(conn, email, reason)
            result.ignored += 1
            return
        inst = institution_for_sender(email.from_addr)
        quarantine(conn, email, f"no_parser:{inst or 'unknown_sender'}")
        result.quarantined += 1
        return
    if _is_current(conn, email.message_id, parser.name, parser.PARSER_VERSION):
        result.up_to_date += 1
        return
    try:
        txn = parser.parse(email)
    except Exception as exc:  # a parser bug must never crash the run
        quarantine(conn, email, f"parser_error:{parser.name}:{type(exc).__name__}: {exc}")
        result.errors += 1
        return
    if txn is None:
        quarantine(conn, email, f"parse_returned_none:{parser.name}")
        result.quarantined += 1
        return
    upsert_alert(conn, txn)
    result.parsed += 1


def dedupe_alerts(conn: sqlite3.Connection) -> int:
    """Mark repeat alerts (same account, amount, direction, merchant within 15 min)."""
    conn.execute("UPDATE alert_transactions SET duplicate_of = NULL")
    rows = conn.execute(
        "SELECT source_message_id, institution, account_hint, amount_cents, direction,"
        " merchant_key, occurred_at FROM alert_transactions ORDER BY occurred_at, source_message_id"
    ).fetchall()
    last_seen: dict[tuple[object, ...], tuple[str, datetime]] = {}
    marked = 0
    for r in rows:
        key = (
            r["institution"],
            r["account_hint"],
            r["amount_cents"],
            r["direction"],
            r["merchant_key"],
        )
        at = datetime.fromisoformat(r["occurred_at"])
        prev = last_seen.get(key)
        if prev and at - prev[1] <= DEDUPE_WINDOW:
            conn.execute(
                "UPDATE alert_transactions SET duplicate_of = ? WHERE source_message_id = ?",
                (prev[0], r["source_message_id"]),
            )
            marked += 1
            continue
        last_seen[key] = (r["source_message_id"], at)
    return marked


def run_parse(conn: sqlite3.Connection) -> ParseResult:
    result = ParseResult()
    rows = conn.execute("SELECT * FROM raw_emails ORDER BY received_at").fetchall()
    for row in rows:
        with conn:
            parse_one(conn, _row_to_email(row), result)
    with conn:
        result.duplicates = dedupe_alerts(conn)
    return result
