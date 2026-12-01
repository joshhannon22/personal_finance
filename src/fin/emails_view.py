"""Read-only viewer for synced alert emails (`fin emails list|show`)."""

from __future__ import annotations

import sqlite3

STATUS_SQL = """
SELECT e.message_id, e.received_at, e.from_addr, e.subject,
       CASE WHEN a.source_message_id IS NOT NULL THEN 'parsed:' || a.parser_name
            WHEN i.message_id IS NOT NULL THEN 'ignored:' || i.reason
            WHEN q.message_id IS NOT NULL THEN 'QUARANTINED:' || q.reason
            ELSE 'not parsed yet' END AS status
FROM raw_emails e
LEFT JOIN alert_transactions a ON a.source_message_id = e.message_id
LEFT JOIN ignored_emails i ON i.message_id = e.message_id
LEFT JOIN parse_quarantine q ON q.message_id = e.message_id
WHERE (? IS NULL OR e.from_addr LIKE '%' || ? || '%')
  AND (? IS NULL OR e.subject LIKE '%' || ? || '%')
ORDER BY e.received_at DESC LIMIT ?
"""


def list_emails(
    conn: sqlite3.Connection, sender: str | None, subject: str | None, limit: int
) -> list[sqlite3.Row]:
    return conn.execute(STATUS_SQL, (sender, sender, subject, subject, limit)).fetchall()


def get_email(conn: sqlite3.Connection, message_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM raw_emails WHERE message_id = ?", (message_id,)
    ).fetchone()
    return row
