"""Build the unified `transactions` ledger from csv_transactions and alert_transactions."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from fin.config import REPORT_TZ
from fin.db import iso, utcnow
from fin.normalize import normalize_merchant


@dataclass
class LedgerResult:
    csv_added: int = 0
    renormalized: int = 0
    email_added: int = 0
    email_updated: int = 0
    email_removed: int = 0


def local_date(utc_iso: str) -> str:
    return datetime.fromisoformat(utc_iso).astimezone(REPORT_TZ).date().isoformat()


def _add_csv_rows(conn: sqlite3.Connection, now: str) -> int:
    rows = conn.execute(
        "SELECT c.* FROM csv_transactions c WHERE NOT EXISTS (SELECT 1 FROM transactions t"
        " WHERE t.source = 'csv' AND t.source_ref = CAST(c.id AS TEXT))"
    ).fetchall()
    for r in rows:
        conn.execute(
            "INSERT INTO transactions (source, source_ref, institution, account_hint, posted_date,"
            " merchant_raw, merchant_normalized, amount_cents, direction, csv_category, status,"
            " created_at, updated_at) VALUES ('csv',?,?,?,?,?,?,?,?,?,'posted',?,?)",
            (
                str(r["id"]),
                r["institution"],
                r["account_hint"],
                r["posted_date"],
                r["description_raw"],
                normalize_merchant(r["description_raw"]),
                r["amount_cents"],
                r["direction"],
                r["csv_category"],
                now,
                now,
            ),
        )
    return len(rows)


def _sync_email_rows(conn: sqlite3.Connection, now: str, result: LedgerResult) -> None:
    alerts = conn.execute("SELECT * FROM alert_transactions WHERE duplicate_of IS NULL").fetchall()
    for a in alerts:
        values = (
            a["institution"],
            a["account_hint"],
            local_date(a["occurred_at"]),
            a["occurred_at"],
            a["merchant_raw"],
            normalize_merchant(a["merchant_raw"]),
            a["amount_cents"],
            a["direction"],
        )
        existing = conn.execute(
            "SELECT txn_id, institution, account_hint, posted_date, occurred_at, merchant_raw,"
            " merchant_normalized, amount_cents, direction FROM transactions"
            " WHERE source = 'email' AND source_ref = ?",
            (a["source_message_id"],),
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO transactions (source, source_ref, institution, account_hint,"
                " posted_date, occurred_at, merchant_raw, merchant_normalized, amount_cents,"
                " direction, status, needs_review, created_at, updated_at)"
                " VALUES ('email',?,?,?,?,?,?,?,?,?,'provisional',?,?,?)",
                (a["source_message_id"], *values, a["needs_review"], now, now),
            )
            result.email_added += 1
        elif tuple(existing)[1:] != values:
            conn.execute(
                "UPDATE transactions SET institution=?, account_hint=?, posted_date=?,"
                " occurred_at=?, merchant_raw=?, merchant_normalized=?, amount_cents=?,"
                " direction=?, updated_at=? WHERE txn_id=?",
                (*values, now, existing["txn_id"]),
            )
            result.email_updated += 1
    removed = conn.execute(
        "DELETE FROM transactions WHERE source = 'email' AND matched_txn_id IS NULL AND"
        " source_ref NOT IN (SELECT source_message_id FROM alert_transactions"
        " WHERE duplicate_of IS NULL)"
    )
    result.email_removed = removed.rowcount


def _refresh_merchants(conn: sqlite3.Connection, now: str) -> int:
    """Pick up re-parsed CSV descriptions and normalizer changes for every row."""
    conn.execute(
        "UPDATE transactions SET merchant_raw = (SELECT c.description_raw FROM csv_transactions c"
        " WHERE CAST(c.id AS TEXT) = transactions.source_ref), updated_at = ?"
        " WHERE source = 'csv' AND merchant_raw IS NOT (SELECT c.description_raw FROM"
        " csv_transactions c WHERE CAST(c.id AS TEXT) = transactions.source_ref)",
        (now,),
    )
    changed = 0
    for r in conn.execute("SELECT txn_id, merchant_raw, merchant_normalized FROM transactions"):
        norm = normalize_merchant(r["merchant_raw"])
        if norm != r["merchant_normalized"]:
            conn.execute(
                "UPDATE transactions SET merchant_normalized=?, updated_at=? WHERE txn_id=?",
                (norm, now, r["txn_id"]),
            )
            changed += 1
    return changed


def build_ledger(conn: sqlite3.Connection) -> LedgerResult:
    """Idempotent: re-running adds nothing; parser-version bumps update rows in place."""
    now = iso(utcnow())
    result = LedgerResult()
    with conn:
        result.csv_added = _add_csv_rows(conn, now)
        _sync_email_rows(conn, now, result)
        result.renormalized = _refresh_merchants(conn, now)
    return result
