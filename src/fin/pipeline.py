"""`fin run`: import csv -> sync gmail -> parse -> ledger -> categorize -> reconcile.

Each step is isolated: a failure (e.g. Gmail auth expired) is logged and the remaining steps
still run, so CSV-driven numbers stay fresh. Writes run_log and sync_state('fin_run').
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from fin.categorize import categorize_ledger, load_categorizer
from fin.config import Settings
from fin.db import iso, utcnow
from fin.ingest import gmail_auth, gmail_sync
from fin.ingest.csv_import import import_path
from fin.ledger import build_ledger
from fin.parse import run_parse
from fin.reconcile import reconcile

ClientFactory = Callable[[Settings], gmail_sync.GmailClient]


def refresh_ledger(conn: sqlite3.Connection, s: Settings) -> str:
    """Build ledger -> categorize -> reconcile (gold views are always current)."""
    lr = build_ledger(conn)
    parts = [f"ledger +{lr.csv_added} csv, +{lr.email_added} email, ~{lr.email_updated} updated"]
    # Categorize before reconcile so the Dining/Bars tip tolerance can see categories.
    cr = categorize_ledger(conn, load_categorizer(s.rules_path))
    rr = reconcile(conn)
    parts.append(f"reconciled {rr.matched}, unmatched {rr.unmatched}, stale +{rr.marked_stale}")
    parts.append(f"categorized ({cr.changed} changed, {cr.uncategorized} uncategorized)")
    return "; ".join(parts)


def _ai_suggest(conn: sqlite3.Connection, s: Settings) -> str:
    from fin import llm

    r = llm.categorize_uncategorized(conn, llm.default_client(), s.llm_max_per_run, s.llm_model)
    return f"{r.categorized} suggestion(s) waiting in fin review, {r.rejected} unusable"


@dataclass
class StepResult:
    name: str
    ok: bool
    detail: str


@dataclass
class RunReport:
    run_id: int
    status: str
    steps: list[StepResult] = field(default_factory=list)

    def summary(self) -> str:
        lines = [f"run #{self.run_id}: {self.status}"]
        lines += [f"  [{'ok' if s.ok else 'FAIL'}] {s.name}: {s.detail}" for s in self.steps]
        return "\n".join(lines)


def _step(report: RunReport, name: str, fn: Callable[[], str]) -> None:
    try:
        report.steps.append(StepResult(name, True, fn()))
    except gmail_auth.AuthRequired as exc:
        report.steps.append(StepResult(name, False, str(exc)))
    except Exception as exc:  # isolate steps; full detail goes to run_log
        report.steps.append(StepResult(name, False, f"{type(exc).__name__}: {exc}"))


def run_all(
    conn: sqlite3.Connection, s: Settings, client_factory: ClientFactory, since: date | None = None
) -> RunReport:
    with conn:
        cur = conn.execute(
            "INSERT INTO run_log (started_at, status) VALUES (?, 'running')", (iso(utcnow()),)
        )
    report = RunReport(run_id=int(cur.lastrowid or 0), status="running")

    def do_import() -> str:
        rs = (
            import_path(conn, None, s.imports_dir, s.account_hints)
            if s.imports_dir.exists()
            else []
        )
        new = sum(r.silver_inserted for r in rs)
        return f"{len(rs)} file(s), {new} new transaction(s)"

    def do_sync() -> str:
        r = gmail_sync.sync(
            conn,
            client_factory(s),
            s.gmail_label,
            since=since,
            lookback_days=s.initial_lookback_days,
        )
        return f"{r.inserted} new email(s), watermark {r.watermark}"

    def do_parse() -> str:
        r = run_parse(conn)
        return f"parsed {r.parsed}, quarantined {r.quarantined}, errors {r.errors}"

    _step(report, "import csv", do_import)
    _step(report, "sync gmail", do_sync)
    _step(report, "parse", do_parse)
    _step(report, "ledger/categorize/reconcile", lambda: refresh_ledger(conn, s))
    if s.llm_autocategorize:
        _step(report, "ai suggestions (api)", lambda: _ai_suggest(conn, s))

    failed = [st for st in report.steps if not st.ok]
    report.status = (
        "ok" if not failed else ("error" if len(failed) == len(report.steps) else "partial")
    )
    error = "; ".join(f"{st.name}: {st.detail}" for st in failed) or None
    steps_json = json.dumps([st.__dict__ for st in report.steps])
    now = iso(utcnow())
    with conn:
        conn.execute(
            "UPDATE run_log SET finished_at=?, status=?, steps_json=?, error=? WHERE run_id=?",
            (now, report.status, steps_json, error, report.run_id),
        )
        conn.execute(
            "INSERT INTO sync_state (source, watermark, last_run_at, last_status, last_error)"
            " VALUES ('fin_run', NULL, ?, ?, ?) ON CONFLICT(source) DO UPDATE SET"
            " last_run_at=excluded.last_run_at, last_status=excluded.last_status,"
            " last_error=excluded.last_error",
            (now, report.status, error),
        )
    return report
