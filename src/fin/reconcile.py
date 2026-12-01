"""`fin reconcile`: match provisional email transactions to posted CSV transactions.

Match when: same institution; account_hint equal (NULL on either side is a wildcard); same
direction; date within ±3 days; amount exact, or CSV within +0-25% for Dining/Bars (tips), or
±$5 for gas/hotel pre-auths; merchant fuzzy score ≥ 80 or the email merchant is NULL.

On match the CSV row is canonical: the email row gets matched_txn_id (leaving spend totals) and
status 'posted'; a manual category on the email row carries over to the CSV row.
Email rows still unmatched 10 days after the latest CSV coverage for their institution become
'email_only_stale' (likely declined auths or reversals). A later CSV can still match them.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from rapidfuzz import fuzz

from fin.db import iso, utcnow

DATE_WINDOW_DAYS = 3
TIP_CATEGORIES = {"Dining", "Bars/Nightlife"}
TIP_MAX_PCT = 25
PREAUTH_TOLERANCE_CENTS = 500
FUZZ_MIN = 80
STALE_AFTER_DAYS = 10
_PREAUTH = re.compile(
    r"Fuel|Lodging|Hotel|Gas Station|\b(SHELL|EXXON|MOBIL|CHEVRON|SUNOCO|BP|CITGO|SPEEDWAY|"
    r"HOTEL|MARRIOTT|HILTON|HYATT|INN)\b",
    re.IGNORECASE,
)


@dataclass
class ReconcileResult:
    matched: int = 0
    unmatched: int = 0
    marked_stale: int = 0
    unstaled: int = 0


def _is_preauth(email: sqlite3.Row, csv: sqlite3.Row) -> bool:
    text = " ".join(
        str(x or "") for x in (csv["csv_category"], csv["merchant_raw"], email["merchant_raw"])
    )
    return bool(_PREAUTH.search(text))


def amount_ok(email: sqlite3.Row, csv: sqlite3.Row) -> bool:
    e, c = email["amount_cents"], csv["amount_cents"]
    if e == c:
        return True
    if {email["category"], csv["category"]} & TIP_CATEGORIES and e <= c <= e * (
        100 + TIP_MAX_PCT
    ) // 100:
        return True
    return _is_preauth(email, csv) and abs(c - e) <= PREAUTH_TOLERANCE_CENTS


def merchant_score(email: sqlite3.Row, csv: sqlite3.Row) -> float:
    em = email["merchant_normalized"] or email["merchant_raw"]
    if not em:
        return 100.0
    cm = csv["merchant_normalized"] or csv["merchant_raw"] or ""
    score: float = fuzz.token_set_ratio(em.lower(), cm.lower())
    return score


def _candidates(conn: sqlite3.Connection, email: sqlite3.Row) -> list[sqlite3.Row]:
    d = date.fromisoformat(email["posted_date"])
    return conn.execute(
        "SELECT c.* FROM transactions c WHERE c.source = 'csv' AND c.institution = ?"
        " AND c.direction = ? AND c.posted_date BETWEEN ? AND ?"
        " AND (c.account_hint IS NULL OR ? IS NULL OR c.account_hint = ?)"
        " AND NOT EXISTS (SELECT 1 FROM transactions e WHERE e.matched_txn_id = c.txn_id)",
        (
            email["institution"],
            email["direction"],
            (d - timedelta(days=DATE_WINDOW_DAYS)).isoformat(),
            (d + timedelta(days=DATE_WINDOW_DAYS)).isoformat(),
            email["account_hint"],
            email["account_hint"],
        ),
    ).fetchall()


def best_match(conn: sqlite3.Connection, email: sqlite3.Row) -> sqlite3.Row | None:
    d = date.fromisoformat(email["posted_date"])
    scored = []
    for c in _candidates(conn, email):
        if not amount_ok(email, c):
            continue
        exact = c["amount_cents"] == email["amount_cents"]
        score = merchant_score(email, c)
        # Card-payment alerts name no merchant: an exact Transfer<->Transfer match suffices.
        transfer_pair = exact and email["category"] == c["category"] == "Transfers"
        if score < FUZZ_MIN and not transfer_pair:
            continue
        gap = abs((date.fromisoformat(c["posted_date"]) - d).days)
        scored.append(((not exact, gap, -score, c["txn_id"]), c))
    return min(scored, key=lambda x: x[0])[1] if scored else None


def _link(conn: sqlite3.Connection, email: sqlite3.Row, csv: sqlite3.Row, now: str) -> None:
    conn.execute(
        "UPDATE transactions SET matched_txn_id=?, status='posted', updated_at=? WHERE txn_id=?",
        (csv["txn_id"], now, email["txn_id"]),
    )
    if email["category_source"] == "manual":
        conn.execute(
            "UPDATE transactions SET category=?, category_source='manual', needs_review=0,"
            " updated_at=? WHERE txn_id=?",
            (email["category"], now, csv["txn_id"]),
        )


def _coverage(conn: sqlite3.Connection) -> dict[str, date]:
    rows = conn.execute(
        "SELECT institution, MAX(posted_date) FROM transactions WHERE source='csv' GROUP BY 1"
    ).fetchall()
    return {r[0]: date.fromisoformat(r[1]) for r in rows}


def reconcile(conn: sqlite3.Connection) -> ReconcileResult:
    """Idempotent: matched rows are never revisited; a second run changes nothing."""
    result = ReconcileResult()
    now = iso(utcnow())
    coverage = _coverage(conn)
    emails = conn.execute(
        "SELECT * FROM transactions WHERE source = 'email' AND matched_txn_id IS NULL"
        " AND status IN ('provisional', 'email_only_stale') ORDER BY posted_date, txn_id"
    ).fetchall()
    with conn:
        for e in emails:
            match = best_match(conn, e)
            if match is not None:
                _link(conn, e, match, now)
                result.matched += 1
                result.unstaled += e["status"] == "email_only_stale"
                continue
            result.unmatched += 1
            covered = coverage.get(e["institution"])
            stale = covered is not None and date.fromisoformat(
                e["posted_date"]
            ) < covered - timedelta(days=STALE_AFTER_DAYS)
            if stale and e["status"] != "email_only_stale":
                conn.execute(
                    "UPDATE transactions SET status='email_only_stale', updated_at=?"
                    " WHERE txn_id=?",
                    (now, e["txn_id"]),
                )
                result.marked_stale += 1
    return result
