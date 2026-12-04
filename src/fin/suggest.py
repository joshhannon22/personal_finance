"""AI-assisted categorization: context for the model, and applying the user's decision.

Used by both front ends:
  * the `/categorize` Claude Code skill (runs on the user's Claude subscription), which calls
    `fin suggest context` and `fin suggest apply`;
  * the optional API mode (`fin categorize --llm`, or automatically in `fin run` when
    `llm_autocategorize: true`), which stores suggestions for `fin review` to confirm.

Context mirrors what makes a human guess good: the bank's extra fields (address, bank category,
extended details), similar past transactions and how they were categorized, and the category
list. Long digit runs are masked; account numbers never leave the machine.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

from fin.categorize import UNCATEGORIZED, Rule, RuleMatch, append_rule, known_categories
from fin.db import iso, utcnow
from fin.money import from_cents
from fin.review import add_category, rule_for

_LONG_DIGITS = re.compile(r"\d{6,}")
_SKIP_FIELDS = {
    "Date",
    "Amount",
    "Description",
    "Transaction Date",
    "Transaction Description",
    "Reference",
}
SIMILAR_MIN_SCORE = 60
PENDING_SQL = (
    "SELECT t.* FROM transactions t LEFT JOIN category_suggestions s ON s.txn_id = t.txn_id"
    " WHERE t.matched_txn_id IS NULL AND t.status != 'email_only_stale'"
    " AND (t.category = 'Uncategorized' OR (t.needs_review = 1 AND t.category_source = 'llm'))"
    " AND (s.decision IS NULL OR s.decision != 'rejected')"
    " ORDER BY t.posted_date DESC LIMIT ?"
)


def mask(text: str) -> str:
    return _LONG_DIGITS.sub(lambda m: "#" * (len(m.group()) - 4) + m.group()[-4:], text)


def _bank_fields(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, str]:
    if row["source"] != "csv":
        return {}
    raw = conn.execute(
        "SELECT r.header_json, r.row_json FROM csv_transactions c JOIN raw_csv_rows r"
        " ON r.source_file = c.source_file AND r.row_hash = c.row_hash WHERE c.id = ?",
        (int(row["source_ref"]),),
    ).fetchone()
    if raw is None:
        return {}
    out = {}
    for key, value in zip(json.loads(raw[0]), json.loads(raw[1]), strict=False):
        value = " ".join(value.split())
        if key not in _SKIP_FIELDS and value:
            out[key] = mask(value)
    return out


_STYLE_WORDS = frozenset(
    (
        "PURCHASE",
        "ACH",
        "WEB",
        "DEBIT",
        "CREDIT",
        "PMT",
        "PAYMENT",
        "RECUR",
        "WEB-RECUR",
        "PPD",
        "CCD",
        "ZEL",
        "ZELLE",
        "TO",
        "FROM",
        "WITHDRAWAL",
        "DEP",
        "DEPOSIT",
        "XFER",
        "TRANSFER",
        "MONEYLINE",
        "CASHOUT",
        "EPAYMENT",
        "POS",
    )
)


def payment_style(description: str) -> frozenset[str]:
    """Bank payment-type words in a description, e.g. {PURCHASE, ACH, WEB} for ACH purchases."""
    return frozenset(w for w in description.upper().split() if w in _STYLE_WORDS)


def similar(conn: sqlite3.Connection, row: sqlite3.Row, n: int = 5) -> list[dict[str, Any]]:
    """Past categorized transactions that look alike: by merchant name, or by the same bank
    payment style (e.g. "<merchant> PURCHASE ACH WEB" dispensary payments) at the same bank."""
    text = (row["merchant_raw"] or "").lower()
    if not text:
        return []
    style = payment_style(text)
    candidates = conn.execute(
        "SELECT merchant_raw, institution, category, COUNT(*) AS n FROM transactions"
        " WHERE category NOT IN ('Uncategorized') AND txn_id != ? AND matched_txn_id IS NULL"
        " AND (category_source IS NULL OR category_source != 'llm')"
        " GROUP BY merchant_raw, institution, category",
        (row["txn_id"],),
    ).fetchall()
    by_name, by_style = [], []
    for c in candidates:
        other = (c["merchant_raw"] or "").lower()
        score = fuzz.token_set_ratio(text, other)
        if score >= SIMILAR_MIN_SCORE:
            by_name.append((score, "similar name", c))
        elif (
            len(style) >= 2
            and c["institution"] == row["institution"]
            and payment_style(other) == style
        ):
            by_style.append((0, "same payment style", c))
    by_name.sort(key=lambda x: -x[0])
    picked = (by_name + by_style)[:n]
    return [
        {
            "description": mask(" ".join(c["merchant_raw"].split())),
            "category": c["category"],
            "times": c["n"],
            "match": why,
            **({"similarity": round(score)} if score else {}),
        }
        for score, why, c in picked
    ]


def item_context(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    suggestion = conn.execute(
        "SELECT category, confidence, reason FROM category_suggestions WHERE txn_id = ?",
        (row["txn_id"],),
    ).fetchone()
    return {
        "txn_id": row["txn_id"],
        "date": row["posted_date"],
        "institution": row["institution"],
        "direction": "money out" if row["direction"] == "debit" else "money in",
        "amount": f"{from_cents(row['amount_cents']):.2f}",
        "description": mask(" ".join((row["merchant_raw"] or "").split())),
        "merchant": row["merchant_normalized"],
        "bank_fields": _bank_fields(conn, row),
        "similar_past_transactions": similar(conn, row),
        "existing_suggestion": dict(suggestion) if suggestion else None,
    }


def categories(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [
        {"name": r[0], "counts_as_spend": bool(r[1])}
        for r in conn.execute("SELECT name, is_spend FROM categories ORDER BY name")
        if r[0] != UNCATEGORIZED
    ]


def pending(conn: sqlite3.Connection, limit: int = 25) -> list[sqlite3.Row]:
    return conn.execute(PENDING_SQL, (limit,)).fetchall()


def build_context(conn: sqlite3.Connection, limit: int = 25) -> dict[str, Any]:
    return {
        "categories": categories(conn),
        "items": [item_context(conn, r) for r in pending(conn, limit)],
        "notes": [
            "Transfers/Income/Investments-style categories do not count as spend.",
            "Rent paid by Zelle and dispensaries paid by ACH appear as PNC ACH/ZEL lines.",
            "Prefer the category of similar past transactions when the merchant matches.",
        ],
    }


def record(
    conn: sqlite3.Connection,
    txn_id: int,
    category: str,
    confidence: str | None,
    reason: str | None,
    source: str,
    model: str | None,
) -> None:
    conn.execute(
        "INSERT INTO category_suggestions (txn_id, category, confidence, reason, source, model,"
        " created_at) VALUES (?,?,?,?,?,?,?) ON CONFLICT(txn_id) DO UPDATE SET"
        " category=excluded.category, confidence=excluded.confidence, reason=excluded.reason,"
        " source=excluded.source, model=excluded.model, created_at=excluded.created_at,"
        " decision=NULL, decided_at=NULL",
        (txn_id, category, confidence, reason, source, model, iso(utcnow())),
    )


@dataclass
class ApplyResult:
    category: str
    created: bool
    rule_pattern: str | None
    also_categorized: int


def apply(
    conn: sqlite3.Connection,
    rules_path: Path,
    txn_id: int,
    category: str,
    *,
    save_rule: bool = False,
    rule_pattern: str | None = None,
    create: bool = False,
    spend: bool = True,
    suggested: str | None = None,
    source: str = "claude_code",
) -> ApplyResult:
    """Set the user's chosen category (manual), optionally create it and save a rule."""
    from fin.categorize import categorize_ledger, load_categorizer
    from fin.review import set_category

    row = conn.execute("SELECT * FROM transactions WHERE txn_id = ?", (txn_id,)).fetchone()
    if row is None:
        raise ValueError(f"no transaction #{txn_id}")
    created = False
    existing = {c.lower(): c for c in known_categories(conn)}
    if category.lower() in existing:
        category = existing[category.lower()]
    elif create:
        category = add_category(conn, category, spend)
        created = True
    else:
        raise ValueError(f"unknown category {category!r} (pass --create to make it)")
    set_category(conn, txn_id, category)
    with conn:
        if suggested:
            record(conn, txn_id, suggested, None, None, source, None)
        conn.execute(
            "UPDATE category_suggestions SET decision = ?, decided_at = ? WHERE txn_id = ?",
            (
                "accepted" if (suggested or "").lower() in ("", category.lower()) else "changed",
                iso(utcnow()),
                txn_id,
            ),
        )
    pattern = None
    also = 0
    if save_rule:
        rule = (
            Rule(
                match=RuleMatch(merchant_regex=rule_pattern, institution=row["institution"]),
                category=category,
            )
            if rule_pattern
            else rule_for(row, category)
        )
        append_rule(rules_path, rule)
        pattern = rule.match.merchant_regex
        also = categorize_ledger(conn, load_categorizer(rules_path)).changed
    return ApplyResult(category, created, pattern, also)


def reject(conn: sqlite3.Connection, txn_id: int) -> None:
    """User said no: back to Uncategorized, and don't suggest the same thing again."""
    with conn:
        conn.execute(
            "UPDATE transactions SET category = ?, category_source = NULL, needs_review = 0,"
            " updated_at = ? WHERE txn_id = ? AND category_source = 'llm'",
            (UNCATEGORIZED, iso(utcnow()), txn_id),
        )
        conn.execute(
            "UPDATE category_suggestions SET decision = 'rejected', decided_at = ?"
            " WHERE txn_id = ?",
            (iso(utcnow()), txn_id),
        )
