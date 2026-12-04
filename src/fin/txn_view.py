"""Read-only transaction listing (`fin transactions`)."""

from __future__ import annotations

import sqlite3
from datetime import date


def recent(
    conn: sqlite3.Connection,
    limit: int = 20,
    since: date | None = None,
    category: str | None = None,
    merchant: str | None = None,
    status: str | None = None,
) -> list[sqlite3.Row]:
    """Newest first. Email alerts already matched to a posted CSV row are hidden (the CSV row
    is shown instead), so nothing appears twice."""
    sql = (
        "SELECT txn_id, posted_date, institution, direction, amount_cents, merchant_raw,"
        " merchant_normalized, category, status FROM transactions WHERE matched_txn_id IS NULL"
    )
    params: list[object] = []
    if since:
        sql += " AND posted_date >= ?"
        params.append(since.isoformat())
    if category:
        sql += " AND category = ? COLLATE NOCASE"
        params.append(category)
    if merchant:
        sql += " AND (merchant_raw LIKE ? OR merchant_normalized LIKE ?)"
        params += [f"%{merchant}%"] * 2
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY posted_date DESC, txn_id DESC LIMIT ?"
    params.append(max(1, limit))
    return conn.execute(sql, params).fetchall()
