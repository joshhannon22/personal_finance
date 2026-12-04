"""`fin status`: data freshness and pipeline health at a glance."""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

STALE_CSV_DAYS = 35


def status(conn: sqlite3.Connection, today: date) -> dict[str, Any]:
    csv = {}
    for inst, latest in conn.execute(
        "SELECT institution, MAX(posted_date) FROM csv_transactions GROUP BY institution"
    ):
        age = (today - date.fromisoformat(latest)).days
        csv[inst] = {"latest_date": latest, "days_old": age, "stale": age > STALE_CSV_DAYS}
    last_run = conn.execute(
        "SELECT started_at, status, error FROM run_log ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    gmail = conn.execute(
        "SELECT watermark, last_run_at, last_status, last_error FROM sync_state"
        " WHERE source = 'gmail'"
    ).fetchone()

    def count(sql: str) -> int:
        return int(conn.execute(sql).fetchone()[0])

    from datetime import UTC, datetime

    from fin.gitinfo import unpushed

    u = unpushed()
    return {
        "today": today.isoformat(),
        "unpushed": (
            {"commits": u.commits, "message": u.message(datetime.now(UTC))}
            if u and u.commits
            else None
        ),
        "csv": csv,
        "last_run": dict(last_run) if last_run else None,
        "gmail": dict(gmail) if gmail else None,
        "counts": {
            "provisional_awaiting_csv": count(
                "SELECT COUNT(*) FROM transactions WHERE status='provisional'"
                " AND matched_txn_id IS NULL"
            ),
            "stale_email_only": count(
                "SELECT COUNT(*) FROM transactions WHERE status='email_only_stale'"
            ),
            "uncategorized": count(
                "SELECT COUNT(*) FROM transactions WHERE category='Uncategorized'"
                " AND matched_txn_id IS NULL"
            ),
            "ai_suggestions_waiting": count(
                "SELECT COUNT(*) FROM transactions WHERE needs_review=1 AND category_source='llm'"
            ),
            "quarantined_emails": count("SELECT COUNT(*) FROM parse_quarantine"),
            "budgets": count("SELECT COUNT(*) FROM budgets"),
        },
    }


def render(s: dict[str, Any]) -> str:
    lines = [f"Status as of {s['today']}"]
    for inst, c in sorted(s["csv"].items()):
        flag = "  <- export a fresh CSV" if c["stale"] else ""
        lines.append(f"  CSV {inst:<5} latest {c['latest_date']} ({c['days_old']} days old){flag}")
    if s["last_run"]:
        r = s["last_run"]
        lines.append(
            f"  Last fin run: {r['started_at']} {r['status']}"
            + (f"  ({r['error'][:80]})" if r["error"] else "")
        )
    if s["gmail"]:
        g = s["gmail"]
        lines.append(f"  Gmail sync: {g['last_run_at']} {g['last_status']}")
    if s.get("unpushed"):
        lines.append(f"  Git: {s['unpushed']['message']}")
    c = s["counts"]
    lines.append(
        f"  Provisional (awaiting CSV): {c['provisional_awaiting_csv']}  stale: "
        f"{c['stale_email_only']}  uncategorized: {c['uncategorized']}  AI suggestions "
        f"waiting: {c['ai_suggestions_waiting']}  quarantined: {c['quarantined_emails']}  "
        f"budgets: {c['budgets']}"
    )
    return "\n".join(lines)
