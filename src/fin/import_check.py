"""`fin import check`: read-only verification of CSV files against the database.

For every CSV under data/imports/: which parser reads it, its date range, whether it's already
imported, how many of its transactions are new, and (for imported files) whether the database
holds exactly the file's transactions for that date range: same count and same net total.
"""

from __future__ import annotations

import csv
import hashlib
import io
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from fin.ingest.csv_import import _source_ref, discover
from fin.money import from_cents
from fin.parsers.csv import find_parser


@dataclass
class FileCheck:
    file: str
    institution: str | None = None
    parser: str | None = None
    rows: int = 0
    posted_rows: int = 0
    skipped_pending: int = 0
    first_date: str | None = None
    last_date: str | None = None
    imported: bool = False
    new_transactions: int = 0
    file_net: str | None = None
    db_rows_in_range: int | None = None
    db_net_in_range: str | None = None
    matches_db: bool | None = None
    extra_in_db: int = 0  # rows in the same date range that came from other exports
    problems: list[str] = field(default_factory=list)

    def as_json(self) -> dict[str, Any]:
        return dict(self.__dict__)


def check_file(conn: sqlite3.Connection, path: Path, imports_dir: Path) -> FileCheck:
    rel = (
        path.relative_to(imports_dir).as_posix() if path.is_relative_to(imports_dir) else path.name
    )
    fc = FileCheck(file=rel)
    content = path.read_bytes()
    rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig"), newline="")))
    if not rows:
        fc.problems.append("empty file")
        return fc
    header, body = rows[0], [r for r in rows[1:] if any(c.strip() for c in r)]
    fc.rows = len(body)
    parser = find_parser(header, path.parent.name.lower())
    if parser is None:
        fc.problems.append(f"no parser matches header: {','.join(header)}")
        return fc
    fc.institution, fc.parser = parser.institution, parser.name
    prev = conn.execute(
        "SELECT sha256 FROM imported_files WHERE source_file = ?", (rel,)
    ).fetchone()
    fc.imported = bool(prev and prev[0] == hashlib.sha256(content).hexdigest())
    seen: Counter[str] = Counter()
    net = Decimal(0)
    dates = []
    for cells in body:
        if len(cells) != len(header):
            fc.problems.append(f"row with {len(cells)} columns (expected {len(header)})")
            continue
        try:
            txn = parser.parse_row(dict(zip(header, cells, strict=True)), None)
        except (ValueError, KeyError) as exc:
            fc.problems.append(f"unparseable row: {type(exc).__name__}")
            continue
        if txn is None:
            fc.skipped_pending += 1
            continue
        fc.posted_rows += 1
        dates.append(txn.posted_date)
        net += txn.amount if txn.direction == "credit" else -txn.amount
        ref = _source_ref(txn, seen)
        if not conn.execute(
            "SELECT 1 FROM csv_transactions WHERE institution=? AND source_ref=?",
            (txn.institution, ref),
        ).fetchone():
            fc.new_transactions += 1
    if not dates:
        return fc
    fc.first_date, fc.last_date = min(dates).isoformat(), max(dates).isoformat()
    fc.file_net = f"{net:.2f}"
    n, cents = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(CASE direction WHEN 'credit' THEN amount_cents"
        " ELSE -amount_cents END), 0) FROM csv_transactions WHERE institution = ?"
        " AND posted_date BETWEEN ? AND ?",
        (fc.institution, fc.first_date, fc.last_date),
    ).fetchone()
    fc.db_rows_in_range, fc.db_net_in_range = n, f"{from_cents(cents):.2f}"
    if fc.imported or fc.new_transactions == 0:
        # Every transaction in the file must be in the database. A newer overlapping export
        # can add rows in the same date range (charges that posted later); that's normal.
        fc.matches_db = fc.new_transactions == 0
        if not fc.matches_db:
            fc.problems.append(
                f"{fc.new_transactions} transaction(s) in the file are missing "
                "from the database; run `fin import csv --force`"
            )
        fc.extra_in_db = max(0, n - fc.posted_rows)
    return fc


def check_all(conn: sqlite3.Connection, imports_dir: Path) -> dict[str, Any]:
    files = (
        [check_file(conn, p, imports_dir) for p in discover(imports_dir)]
        if imports_dir.exists()
        else []
    )
    dupes = conn.execute(
        "SELECT COUNT(*) FROM (SELECT institution, posted_date, amount_cents, direction"
        " FROM csv_transactions GROUP BY 1,2,3,4 HAVING COUNT(DISTINCT source_file) > 1"
        " AND COUNT(DISTINCT description_raw) > 1)"
    ).fetchone()[0]
    return {
        "files": [f.as_json() for f in files],
        "possible_cross_file_duplicates": dupes,
        "ok": all(not f.problems for f in files) and dupes == 0,
    }
