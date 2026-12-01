"""SQLite connection helper and numbered-migration runner."""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from fin.config import REPO_ROOT

MIGRATIONS_DIR = REPO_ROOT / "migrations"
_MIGRATION_RE = re.compile(r"^(\d{4})_[\w-]+\.sql$")


def utcnow() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("naive datetime; timestamps must be timezone-aware")
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def connect(
    path: Path | str, *, migrate_db: bool = True, read_only: bool = False
) -> sqlite3.Connection:
    if read_only:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    else:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if not read_only:
        if str(path) != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
        if migrate_db:
            migrate(conn)
    return conn


def _migration_files(directory: Path) -> list[tuple[int, Path]]:
    found = []
    for f in sorted(directory.glob("*.sql")):
        m = _MIGRATION_RE.match(f.name)
        if m:
            found.append((int(m.group(1)), f))
    return found


def migrate(conn: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply any migration files not yet recorded. Returns the names applied."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    applied = []
    for version, path in _migration_files(directory):
        if version in done:
            continue
        sql = path.read_text()
        conn.executescript(
            "BEGIN;\n"
            + sql
            + "\nINSERT INTO schema_migrations VALUES"
            + f" ({version}, '{path.name}', '{iso(utcnow())}');"
            + "\nCOMMIT;"
        )
        applied.append(path.name)
    return applied
