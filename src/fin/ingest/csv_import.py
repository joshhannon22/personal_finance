"""`fin import csv`: CSV file -> raw_csv_rows (bronze) -> csv_transactions (silver).

Idempotency:
  * bronze key = (source_file, sha256(row content + occurrence index of identical rows in file))
  * silver key = (institution, source_ref); source_ref is the institution's id when it has one
    (Amex Reference), else date|amount|direction|description#n where n counts identical rows
    on the same day. Overlapping exports therefore never double-count.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from fin.db import iso, utcnow
from fin.models import CsvTransaction
from fin.money import to_cents
from fin.parsers.csv import CsvParser, find_parser


class CsvImportError(Exception):
    pass


@dataclass
class ImportResult:
    source_file: str
    institution: str
    rows_in_file: int = 0
    bronze_inserted: int = 0
    silver_inserted: int = 0
    silver_updated: int = 0  # re-derived in place by a newer parser version
    skipped_rows: int = 0  # e.g. pending
    net_total: Decimal = Decimal("0.00")  # credits - debits over parsed rows in the file
    unchanged: bool = False


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _source_ref(txn: CsvTransaction, seen: Counter[str]) -> str:
    if txn.natural_ref:
        return f"ref:{txn.natural_ref}"
    base = f"{txn.posted_date}|{txn.amount}|{txn.direction}|{txn.description_raw}"
    seen[base] += 1
    return f"key:{base}#{seen[base]}"


def _relative_name(path: Path, imports_dir: Path) -> str:
    try:
        return path.resolve().relative_to(imports_dir.resolve()).as_posix()
    except ValueError:
        return path.name


def import_file(
    conn: sqlite3.Connection,
    path: Path,
    imports_dir: Path,
    account_hints: dict[str, str | None] | None = None,
    *,
    force: bool = False,
) -> ImportResult:
    content = path.read_bytes()
    file_sha = _sha256(content)
    source_file = _relative_name(path, imports_dir)
    text = content.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration as exc:
        raise CsvImportError(f"{source_file}: empty file") from exc
    hint = path.parent.name.lower()
    parser = find_parser(header, hint)
    if parser is None:
        raise CsvImportError(f"{source_file}: no CSV parser matches header {header}")

    result = ImportResult(source_file=source_file, institution=parser.institution)
    prev = conn.execute(
        "SELECT sha256 FROM imported_files WHERE source_file = ?", (source_file,)
    ).fetchone()
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    result.rows_in_file = len(rows)
    outdated = conn.execute(
        "SELECT 1 FROM csv_transactions WHERE source_file = ? AND parser_version < ? LIMIT 1",
        (source_file, parser.PARSER_VERSION),
    ).fetchone()
    if prev and prev["sha256"] == file_sha and not force and not outdated:
        result.unchanged = True
        return result

    account_hint = (account_hints or {}).get(parser.institution)
    with conn:
        _load_rows(conn, parser, header, rows, source_file, account_hint, result)
        conn.execute(
            "INSERT INTO imported_files VALUES (?,?,?,?,?) ON CONFLICT(source_file) DO UPDATE"
            " SET sha256=excluded.sha256, row_count=excluded.row_count,"
            " imported_at=excluded.imported_at",
            (source_file, file_sha, parser.institution, len(rows), iso(utcnow())),
        )
    return result


def _load_rows(
    conn: sqlite3.Connection,
    parser: CsvParser,
    header: list[str],
    rows: list[list[str]],
    source_file: str,
    account_hint: str | None,
    result: ImportResult,
) -> None:
    now = iso(utcnow())
    header_json = json.dumps(header)
    row_seen: Counter[str] = Counter()
    ref_seen: Counter[str] = Counter()
    for index, cells in enumerate(rows, start=1):
        if len(cells) != len(header):
            raise CsvImportError(f"{source_file} row {index}: expected {len(header)} columns")
        row_json = json.dumps(cells)
        row_seen[row_json] += 1
        row_hash = _sha256(f"{row_json}#{row_seen[row_json]}".encode())
        cur = conn.execute(
            "INSERT OR IGNORE INTO raw_csv_rows VALUES (?,?,?,?,?,?,?)",
            (source_file, row_hash, parser.institution, index, header_json, row_json, now),
        )
        result.bronze_inserted += cur.rowcount
        txn = parser.parse_row(dict(zip(header, cells, strict=True)), account_hint)
        if txn is None:
            result.skipped_rows += 1
            continue
        result.net_total += txn.amount if txn.direction == "credit" else -txn.amount
        source_ref = _source_ref(txn, ref_seen)
        existed = conn.execute(
            "SELECT 1 FROM csv_transactions WHERE institution = ? AND source_ref = ?",
            (txn.institution, source_ref),
        ).fetchone()
        cur = conn.execute(
            "INSERT INTO csv_transactions (institution, account_hint, posted_date,"
            " description_raw, amount_cents, direction, csv_category, source_ref, source_file,"
            " row_hash, parser_name, parser_version, parsed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
            # A newer parser version re-derives the row in place; never a duplicate.
            " ON CONFLICT(institution, source_ref) DO UPDATE SET"
            " description_raw=excluded.description_raw, csv_category=excluded.csv_category,"
            " parser_name=excluded.parser_name, parser_version=excluded.parser_version,"
            " parsed_at=excluded.parsed_at"
            " WHERE excluded.parser_version > csv_transactions.parser_version",
            (
                txn.institution,
                txn.account_hint,
                txn.posted_date.isoformat(),
                txn.description_raw,
                to_cents(txn.amount),
                txn.direction,
                txn.csv_category,
                source_ref,
                source_file,
                row_hash,
                parser.name,
                parser.PARSER_VERSION,
                now,
            ),
        )
        if cur.rowcount:
            if existed:
                result.silver_updated += 1
            else:
                result.silver_inserted += 1


def discover(imports_dir: Path) -> list[Path]:
    return sorted(p for p in imports_dir.rglob("*") if p.suffix.lower() == ".csv" and p.is_file())


def import_path(
    conn: sqlite3.Connection,
    target: Path | None,
    imports_dir: Path,
    account_hints: dict[str, str | None] | None = None,
    *,
    force: bool = False,
) -> list[ImportResult]:
    root = target or imports_dir
    files = [root] if root.is_file() else discover(root)
    return [import_file(conn, f, imports_dir, account_hints, force=force) for f in files]
