"""`fin review`: quarantine, uncategorized, needs-review and stale items."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from fin.categorize import Rule, RuleMatch, append_rule, known_categories
from fin.db import iso, utcnow
from fin.money import fmt_cents

SPIKE_MIN = 3
SPIKE_FACTOR = 3


@dataclass
class QuarantineSummary:
    total: int
    last_7_days: int
    weekly_baseline: float
    spike: bool
    by_reason: list[tuple[str, int]]


def quarantine_summary(conn: sqlite3.Connection, now: datetime | None = None) -> QuarantineSummary:
    now = now or utcnow()
    week_ago = iso(now - timedelta(days=7))
    month_ago = iso(now - timedelta(days=35))
    total = conn.execute("SELECT COUNT(*) FROM parse_quarantine").fetchone()[0]
    recent = conn.execute(
        "SELECT COUNT(*) FROM parse_quarantine WHERE created_at >= ?", (week_ago,)
    ).fetchone()[0]
    prior = conn.execute(
        "SELECT COUNT(*) FROM parse_quarantine WHERE created_at >= ? AND created_at < ?",
        (month_ago, week_ago),
    ).fetchone()[0]
    baseline = prior / 4
    spike = recent >= SPIKE_MIN and recent > SPIKE_FACTOR * max(baseline, 1)
    reasons = conn.execute(
        "SELECT reason, COUNT(*) FROM parse_quarantine GROUP BY reason ORDER BY 2 DESC"
    ).fetchall()
    return QuarantineSummary(total, recent, baseline, spike, [(r[0], r[1]) for r in reasons])


def review_items(conn: sqlite3.Connection, limit: int = 50) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM transactions WHERE matched_txn_id IS NULL AND"
        " (category = 'Uncategorized' OR needs_review = 1 OR status = 'email_only_stale')"
        " ORDER BY posted_date DESC LIMIT ?",
        (limit,),
    ).fetchall()


def set_category(conn: sqlite3.Connection, txn_id: int, category: str) -> None:
    if category not in known_categories(conn):
        raise ValueError(f"unknown category {category!r}")
    with conn:
        conn.execute(
            "UPDATE transactions SET category=?, category_source='manual', needs_review=0,"
            " updated_at=? WHERE txn_id=?",
            (category, iso(utcnow()), txn_id),
        )


def rule_for(row: sqlite3.Row, category: str) -> Rule:
    basis = row["merchant_normalized"] or row["merchant_raw"] or ""
    words = re.sub(r"[^A-Za-z0-9 ]", " ", basis).split()[:3]
    pattern = r"\b" + r"\s*".join(re.escape(w) for w in words) if words else re.escape(basis)
    return Rule(
        match=RuleMatch(merchant_regex=pattern, institution=row["institution"]), category=category
    )


def describe(row: sqlite3.Row) -> str:
    sign = "-" if row["direction"] == "credit" else ""
    flags = []
    if row["status"] == "email_only_stale":
        flags.append("STALE: no posted match (declined/reversed?)")
    if row["needs_review"]:
        flags.append(f"needs review ({row['category_source']})")
    return (
        f"#{row['txn_id']} {row['posted_date']} {row['institution']:<5} "
        f"{sign}{fmt_cents(row['amount_cents']):>10}  {row['merchant_raw'] or '(no merchant)'}"
        f"  [{row['category']}]" + (f"  {'; '.join(flags)}" if flags else "")
    )


Prompt = Callable[[str, str], str]
Confirm = Callable[[str], bool]


def category_table(conn: sqlite3.Connection) -> str:
    """Categories in columns; non-spend ones (Transfers, Income) are marked."""
    rows = conn.execute("SELECT name, is_spend FROM categories ORDER BY name").fetchall()
    cells = [f"{r[0]}{'' if r[1] else ' (not spend)'}" for r in rows]
    width = max(len(c) for c in cells) + 2
    per_line = max(1, 96 // width)
    lines = [
        "".join(c.ljust(width) for c in cells[i : i + per_line]).rstrip()
        for i in range(0, len(cells), per_line)
    ]
    return "\n".join(lines)


MAX_CATEGORY_LEN = 40


def add_category(conn: sqlite3.Connection, name: str, is_spend: bool) -> str:
    """Create a user category (data, not schema). Names are unique case-insensitively."""
    name = " ".join(name.split())
    if not name or len(name) > MAX_CATEGORY_LEN:
        raise ValueError(f"category name must be 1-{MAX_CATEGORY_LEN} characters")
    existing = {c.lower(): c for c in known_categories(conn)}
    if name.lower() in existing:
        raise ValueError(f"category {existing[name.lower()]!r} already exists")
    with conn:
        conn.execute("INSERT INTO categories (name, is_spend) VALUES (?, ?)", (name, int(is_spend)))
    return name


def _match_category(answer: str, cats: list[str]) -> list[str]:
    a = answer.lower()
    return [c for c in cats if c.lower() == a] or [c for c in cats if c.lower().startswith(a)]


def interactive_review(
    conn: sqlite3.Connection,
    rules_path: Path,
    ask: Prompt,
    confirm: Confirm,
    echo: Callable[[str], None],
) -> int:
    """Walk review items. Returns the number of transactions changed."""
    from fin.categorize import categorize_ledger, load_categorizer

    cats = sorted(known_categories(conn))
    echo(
        "Categories (type a name or a unique prefix, e.g. 'groc'; '?' shows this list; "
        "'+Name' creates a new category):"
    )
    echo(category_table(conn))
    echo("")
    changed = 0
    for row in review_items(conn):
        current = conn.execute(
            "SELECT category, category_source FROM transactions WHERE txn_id = ?",
            (row["txn_id"],),
        ).fetchone()
        if current["category"] != row["category"]:
            continue  # already handled by a rule saved earlier in this session
        echo(describe(row))
        suggestion = conn.execute(
            "SELECT category, confidence, reason FROM category_suggestions WHERE txn_id = ?"
            " AND decision IS NULL",
            (row["txn_id"],),
        ).fetchone()
        prompt = "Category (Enter = skip, ? = list, +Name = new, s = stop)"
        if suggestion and row["category_source"] == "llm":
            echo(
                f"  Suggested: {suggestion['category']} ({suggestion['confidence']})"
                f" - {suggestion['reason']}"
            )
            prompt = "Accept? (Enter/y = yes, n = no, or type a category; ? = list, s = stop)"
        while True:
            answer = ask(prompt, "").strip()
            if suggestion and row["category_source"] == "llm":
                if answer.lower() in ("", "y", "yes"):
                    answer = suggestion["category"]
                elif answer.lower() in ("n", "no"):
                    from fin.suggest import reject

                    reject(conn, row["txn_id"])
                    answer = ""
                    break
            if answer == "?":
                echo(category_table(conn))
                continue
            if answer.startswith("+"):
                try:
                    spend = confirm(f"  Count '{answer[1:].strip()}' as spending?")
                    created = add_category(conn, answer[1:], spend)
                except ValueError as exc:
                    echo(f"  ? {exc}")
                    continue
                cats = sorted(known_categories(conn))
                echo(f"  created category {created}" + ("" if spend else " (not spend)"))
                answer, match = created, [created]
                break
            if answer.lower() == "s" or not answer:
                break
            match = _match_category(answer, cats)
            if len(match) == 1:
                break
            hint = ", ".join(match) if match else "no category starts with that"
            echo(f"  ? {hint}. Type more letters, or '?' for the list.")
        if answer.lower() == "s":
            break
        if not answer:
            if row["needs_review"] and not (suggestion and row["category_source"] == "llm"):
                with conn:
                    conn.execute(
                        "UPDATE transactions SET needs_review=0, category_source="
                        "'manual' WHERE txn_id=?",
                        (row["txn_id"],),
                    )
            continue
        set_category(conn, row["txn_id"], match[0])
        if suggestion:
            with conn:
                conn.execute(
                    "UPDATE category_suggestions SET decision = ?, decided_at = ? WHERE txn_id = ?",
                    (
                        "accepted" if match[0] == suggestion["category"] else "changed",
                        iso(utcnow()),
                        row["txn_id"],
                    ),
                )
        changed += 1
        if confirm(f"  Save a rule so similar '{row['merchant_raw']}' become {match[0]}?"):
            rule = rule_for(row, match[0])
            append_rule(rules_path, rule)
            # Apply it now so other transactions from this merchant don't come up again.
            result = categorize_ledger(conn, load_categorizer(rules_path))
            echo(
                f"  saved rule: {rule.match.merchant_regex} -> {match[0]}"
                + (f" (also applied to {result.changed} other txn(s))" if result.changed else "")
            )
    return changed
