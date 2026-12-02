"""Read-only MCP server (stdio) over the fin ledger.

The SQLite connection is opened with mode=ro and PRAGMA query_only, and no tool issues
anything but SELECTs, so the server cannot write or delete even if asked to.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from mcp.server import MCPServer

from fin.config import REPORT_TZ, load_settings
from fin.db import connect
from fin_mcp import tools

READ_ONLY_TOOLS = (
    "spend_summary",
    "list_transactions",
    "budget_status",
    "category_trend",
    "review_queue",
    "recurring_charges",
)

mcp = MCPServer(
    "fin",
    instructions=(
        "Read-only access to Josh's personal spending ledger (PNC checking + Amex Gold). "
        "Amounts are USD strings. 'provisional' rows come from email alerts and are not yet "
        "reconciled against a bank CSV. Spend excludes Transfers, Income and Loan Payments."
    ),
)


def open_ro() -> sqlite3.Connection:
    conn = connect(load_settings().db_path, read_only=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def _today() -> Any:
    return datetime.now(REPORT_TZ).date()


@mcp.tool()
def spend_summary(
    period: str = "week", start: str | None = None, end: str | None = None
) -> dict[str, Any]:
    """Spend total, by category, top merchants and prior-period comparison.

    period: day | week | month | custom. For day/week/month, `start` (YYYY-MM-DD) picks the
    period containing that date (default today). For custom, give start and end (inclusive).
    """
    return tools.spend_summary(open_ro(), period, start, end, _today())


@mcp.tool()
def list_transactions(
    start: str,
    end: str,
    category: str | None = None,
    merchant: str | None = None,
    min_amount: float | None = None,
    status: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Transactions between start and end (YYYY-MM-DD, inclusive), newest first.

    Optional filters: category, merchant (substring), min_amount (USD), status
    (provisional | posted | email_only_stale).
    """
    return tools.list_transactions(
        open_ro(), start, end, category, merchant, min_amount, status, limit
    )


@mcp.tool()
def budget_status(month: str | None = None) -> dict[str, Any]:
    """Monthly budgets: limit, spent, % used and pace (>1 = spending faster than the month).

    month: YYYY-MM (default current month).
    """
    return tools.budget_status(open_ro(), month, _today())


@mcp.tool()
def category_trend(category: str, months: int = 6) -> dict[str, Any]:
    """Monthly spend for one category over the last N months (including the current one)."""
    return tools.category_trend(open_ro(), category, months, _today())


@mcp.tool()
def review_queue() -> dict[str, Any]:
    """Counts of quarantined emails, uncategorized, needs-review and stale items, plus a sample."""
    return tools.review_queue(open_ro())


@mcp.tool()
def recurring_charges(include_obligations: bool = True) -> list[dict[str, Any]]:
    """Recurring charges (subscriptions, memberships, rent...) with cadence, typical amount,
    yearly cost and next expected date. `obligation` marks rent/loans/utilities."""
    return tools.recurring_charges(open_ro(), include_obligations)


def main() -> None:  # pragma: no cover
    mcp.run()
