"""`fin` command-line interface."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Annotated

import typer

from fin.config import Settings, load_settings
from fin.db import connect
from fin.ingest import gmail_auth, gmail_sync
from fin.ingest.csv_import import CsvImportError, import_path
from fin.money import fmt

app = typer.Typer(help="Personal finance pipeline.", no_args_is_help=True)
auth_app = typer.Typer(help="Authorize data sources.", no_args_is_help=True)
sync_app = typer.Typer(help="Pull new data into bronze.", no_args_is_help=True)
import_app = typer.Typer(help="Import files.", no_args_is_help=True)
app.add_typer(auth_app, name="auth")
app.add_typer(sync_app, name="sync")
app.add_typer(import_app, name="import")


def settings() -> Settings:
    return load_settings()


def open_db(s: Settings | None = None) -> sqlite3.Connection:
    return connect((s or settings()).db_path)


def gmail_client_factory(s: Settings) -> gmail_sync.GmailClient:
    """Indirection so tests can swap in a fake client."""
    store = gmail_auth.default_store(s.gmail_token_path)
    return gmail_sync.ApiGmailClient(gmail_auth.load_credentials(store))


def _fail(msg: str, code: int = 2) -> typer.Exit:
    typer.secho(msg, fg=typer.colors.RED, err=True)
    return typer.Exit(code)


@auth_app.command("gmail")
def auth_gmail() -> None:
    """One-time browser OAuth (gmail.readonly). Stores the refresh token."""
    s = settings()
    store = gmail_auth.default_store(s.gmail_token_path)
    try:
        gmail_auth.run_oauth_flow(s.gmail_client_path, store)
    except FileNotFoundError as exc:
        raise _fail(str(exc)) from None
    typer.echo(f"Gmail authorized (read-only). Token stored in {store.describe()}.")


@sync_app.command("gmail")
def sync_gmail(
    since: Annotated[
        datetime | None,
        typer.Option(formats=["%Y-%m-%d"], help="Backfill from this date (YYYY-MM-DD)."),
    ] = None,
) -> None:
    """Pull new alert emails from the Gmail label into bronze."""
    s = settings()
    conn = open_db(s)
    try:
        result = run_gmail_sync(conn, s, since.date() if since else None)
    except gmail_auth.AuthRequired as exc:
        raise _fail(str(exc)) from None
    typer.echo(
        f"query: {result.query}\nlisted {result.listed}, new {result.inserted}, "
        f"already had {result.already_present}; watermark {result.watermark}"
    )


def run_gmail_sync(
    conn: sqlite3.Connection, s: Settings, since: date | None = None
) -> gmail_sync.SyncResult:
    client = gmail_client_factory(s)
    return gmail_sync.sync(
        conn, client, s.gmail_label, since=since, lookback_days=s.initial_lookback_days
    )


@import_app.command("csv")
def import_csv(
    path: Annotated[Path | None, typer.Argument(help="CSV file or folder.")] = None,
    force: Annotated[bool, typer.Option(help="Re-read files even if unchanged.")] = False,
) -> None:
    """Import CSV exports (default: everything new under data/imports/)."""
    s = settings()
    conn = open_db(s)
    try:
        results = import_path(conn, path, s.imports_dir, s.account_hints, force=force)
    except CsvImportError as exc:
        raise _fail(str(exc)) from None
    if not results:
        typer.echo(f"No CSV files found under {path or s.imports_dir}.")
    for r in results:
        if r.unchanged:
            typer.echo(f"{r.source_file}: unchanged since last import ({r.rows_in_file} rows)")
            continue
        typer.echo(
            f"{r.source_file} [{r.institution}]: {r.rows_in_file} rows in file, "
            f"{r.bronze_inserted} new raw, {r.silver_inserted} new transactions, "
            f"{r.skipped_rows} skipped (pending), net {fmt(r.net_total)}"
        )


@app.command("parse")
def parse_cmd() -> None:
    """Parse bronze emails into alert_transactions; unparseable ones go to quarantine."""
    from fin.parse import run_parse

    r = run_parse(open_db())
    typer.echo(
        f"parsed {r.parsed}, up to date {r.up_to_date}, quarantined {r.quarantined}, "
        f"parser errors {r.errors}, duplicate alerts {r.duplicates}"
    )


def main() -> None:  # pragma: no cover
    app()
