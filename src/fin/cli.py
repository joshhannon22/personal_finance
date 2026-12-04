"""`fin` command-line interface."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any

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
            + (f"{r.silver_updated} re-parsed, " if r.silver_updated else "")
            + f"{r.skipped_rows} skipped (pending), net {fmt(r.net_total)}"
        )


@app.command("parse")
def parse_cmd(
    llm_fallback: Annotated[
        bool,
        typer.Option(help="Ask Claude to extract quarantined known-sender emails (needs_review)."),
    ] = False,
) -> None:
    """Parse bronze emails into alert_transactions; unparseable ones go to quarantine."""
    from fin.parse import run_parse

    conn = open_db()
    r = run_parse(conn)
    typer.echo(
        f"parsed {r.parsed}, up to date {r.up_to_date}, ignored {r.ignored}, "
        f"quarantined {r.quarantined}, "
        f"parser errors {r.errors}, duplicate alerts {r.duplicates}"
    )
    if llm_fallback:
        from fin import llm

        lr = llm.parse_quarantined(conn, llm_client_factory())
        typer.echo(
            f"LLM fallback: {lr.extracted} extracted (needs review), "
            f"{lr.not_transactions} not transactions, of {lr.attempted}"
        )


def llm_client_factory() -> Any:
    """Indirection so tests can swap in a fake client."""
    from fin import llm

    return llm.default_client()


budget_app = typer.Typer(help="Monthly budgets.", no_args_is_help=True)
app.add_typer(budget_app, name="budget")


def _today() -> date:
    from fin.config import REPORT_TZ

    return datetime.now(REPORT_TZ).date()


def refresh_ledger(conn: sqlite3.Connection, s: Settings) -> str:
    from fin.pipeline import refresh_ledger as _refresh

    return _refresh(conn, s)


@app.command("run")
def run_cmd(
    since: Annotated[
        datetime | None,
        typer.Option(formats=["%Y-%m-%d"], help="Gmail backfill start (YYYY-MM-DD)."),
    ] = None,
) -> None:
    """import + sync + parse + ledger + categorize + reconcile. What the scheduler calls."""
    from fin.pipeline import run_all

    s = settings()
    report = run_all(open_db(s), s, gmail_client_factory, since.date() if since else None)
    typer.echo(report.summary())
    if report.status == "error":
        raise typer.Exit(1)


schedule_app = typer.Typer(help="macOS launchd scheduling.", no_args_is_help=True)
app.add_typer(schedule_app, name="schedule")


@schedule_app.command("install")
def schedule_install(
    interval: Annotated[int, typer.Option(help="Minutes between `fin run`s.")] = 30,
    briefs: Annotated[bool, typer.Option(help="Also schedule daily/weekly briefs.")] = True,
    load: Annotated[bool, typer.Option(help="Load into launchd now.")] = True,
) -> None:
    """Write launchd agents to ~/Library/LaunchAgents (and load them)."""
    from fin import scheduler

    if not 15 <= interval <= 240:
        raise _fail("interval must be between 15 and 240 minutes")
    s = settings()
    paths = scheduler.write_plists(s.home, scheduler.launch_agents_dir(), interval, briefs)
    for p in paths:
        typer.echo(f"wrote {p}")
    if load:
        for msg in scheduler.load(paths):
            typer.echo(msg)


@schedule_app.command("uninstall")
def schedule_uninstall() -> None:
    """Unload and remove the fin launchd agents."""
    from fin import scheduler

    for msg in scheduler.unload(scheduler.launch_agents_dir()) or ["nothing installed"]:
        typer.echo(msg)


@schedule_app.command("status")
def schedule_status() -> None:
    """Show installed agents and the last few runs."""
    from fin import scheduler

    installed = sorted(scheduler.launch_agents_dir().glob(f"{scheduler.LABEL_PREFIX}.*.plist"))
    typer.echo("agents: " + (", ".join(p.stem for p in installed) or "none installed"))
    rows = open_db().execute(
        "SELECT run_id, started_at, status, error FROM run_log ORDER BY run_id DESC LIMIT 5"
    )
    for r in rows:
        typer.echo(f"  #{r[0]} {r[1]} {r[2]}" + (f"  {r[3][:120]}" if r[3] else ""))


@app.command("categorize")
def categorize_cmd(
    use_llm: Annotated[
        bool, typer.Option("--llm", help="Ask Claude for still-Uncategorized rows (needs_review).")
    ] = False,
    llm_limit: Annotated[int, typer.Option(help="Max rows sent to Claude per run.")] = 50,
) -> None:
    """Rebuild the unified ledger and (re)apply categorization."""
    s = settings()
    conn = open_db(s)
    try:
        typer.echo(refresh_ledger(conn, s))
    except ValueError as exc:
        raise _fail(str(exc)) from None
    if use_llm:
        from fin import llm

        r = llm.categorize_uncategorized(conn, llm_client_factory(), llm_limit, s.llm_model)
        typer.echo(
            f"LLM: {r.categorized} categorized (needs review), {r.rejected} rejected, "
            f"of {r.attempted}. Confirm them with `fin review`."
        )


@app.command("brief")
def brief_cmd(kind: Annotated[str, typer.Argument(help="daily | weekly")]) -> None:
    """Write and print the daily/weekly brief (data/reports/)."""
    from fin import brief

    if kind not in ("daily", "weekly"):
        raise _fail("kind must be daily or weekly")
    s = settings()
    today = _today()
    text = brief.daily(open_db(s), today) if kind == "daily" else brief.weekly(open_db(s), today)
    path = brief.write(s.reports_dir, today, kind, text)
    typer.echo(text)
    typer.echo(f"(saved to {path})")


@app.command("reconcile")
def reconcile_cmd() -> None:
    """Match provisional email transactions to posted CSV transactions."""
    s = settings()
    typer.echo(refresh_ledger(open_db(s), s))


@app.command("report")
def report_cmd(
    period: Annotated[str, typer.Argument(help="day | week | month")],
    on: Annotated[
        datetime | None, typer.Option("--date", formats=["%Y-%m-%d"], help="Reference date.")
    ] = None,
) -> None:
    """Print a spend summary for the period containing --date (default today)."""
    from fin.report import render

    if period not in ("day", "week", "month"):
        raise _fail("period must be day, week or month")
    today = _today()
    ref = on.date() if on else today
    typer.echo(render(open_db(), period, ref, today))  # type: ignore[arg-type]


@app.command("categories")
def categories_cmd(
    add: Annotated[str | None, typer.Option(help="Create a new category with this name.")] = None,
    spend: Annotated[
        bool, typer.Option("--spend/--not-spend", help="Whether the new category counts as spend.")
    ] = True,
) -> None:
    """List the categories you can assign, or create one with --add."""
    from fin.review import add_category, category_table

    conn = open_db()
    if add is not None:
        try:
            name = add_category(conn, add, spend)
        except ValueError as exc:
            raise _fail(str(exc)) from None
        typer.echo(f"Created category {name}" + ("" if spend else " (not spend)") + ".")
    typer.echo(category_table(conn))


@budget_app.command("set")
def budget_set(
    category: Annotated[str, typer.Argument()],
    amount: Annotated[str, typer.Argument(help="Monthly limit in dollars, e.g. 400")],
) -> None:
    from decimal import Decimal, InvalidOperation

    from fin.categorize import known_categories
    from fin.db import iso, utcnow
    from fin.money import to_cents

    conn = open_db()
    if category not in known_categories(conn):
        raise _fail(f"Unknown category {category!r}. Known: {sorted(known_categories(conn))}")
    try:
        value = Decimal(amount.replace("$", "").replace(",", ""))
    except InvalidOperation:
        raise _fail(f"Not an amount: {amount}") from None
    with conn:
        conn.execute(
            "INSERT INTO budgets VALUES (?,?,?) ON CONFLICT(category) DO UPDATE SET"
            " monthly_limit_cents=excluded.monthly_limit_cents, updated_at=excluded.updated_at",
            (category, to_cents(value), iso(utcnow())),
        )
    typer.echo(f"Budget for {category}: {fmt(value)}/month")


@budget_app.command("list")
def budget_list() -> None:
    from fin.gold import budget_status

    today = _today()
    lines = budget_status(open_db(), today, today)
    if not lines:
        typer.echo("No budgets. Add one with `fin budget set <category> <amount>`.")
    for b in lines:
        typer.echo(
            f"{b.category:<16} {fmt(b.spent):>10} / {fmt(b.limit):>10}  {b.pct_used:>5}%"
            f"  pace {b.pace}x"
        )


@app.command("review")
def review_cmd(
    list_only: Annotated[
        bool, typer.Option("--list", help="Print items without prompting.")
    ] = False,
) -> None:
    """Walk quarantine + uncategorized + needs-review + stale items."""
    from fin import review

    s = settings()
    conn = open_db(s)
    q = review.quarantine_summary(conn)
    typer.echo(f"Quarantine: {q.total} total, {q.last_7_days} in the last 7 days")
    ignored = conn.execute("SELECT COUNT(*) FROM ignored_emails").fetchone()[0]
    typer.echo(f"Ignored (non-transaction notices): {ignored}")
    if q.spike:
        typer.secho(
            f"  ! Spike: {q.last_7_days} this week vs ~{q.weekly_baseline:.1f}/week before. "
            "An email format may have changed.",
            fg=typer.colors.YELLOW,
        )
    for reason, n in q.by_reason:
        typer.echo(f"  {n:>4}  {reason}")
    items = review.review_items(conn)
    typer.echo(f"Transactions to review: {len(items)}")
    if list_only or not items:
        for row in items:
            typer.echo("  " + review.describe(row))
        return
    n = review.interactive_review(
        conn,
        s.rules_path,
        ask=lambda text, default: str(typer.prompt(text, default=default, show_default=False)),
        confirm=lambda text: bool(typer.confirm(text, default=False)),
        echo=typer.echo,
    )
    typer.echo(f"Updated {n} transaction(s).")


emails_app = typer.Typer(help="Browse synced alert emails (read-only).", no_args_is_help=True)
app.add_typer(emails_app, name="emails")


@emails_app.command("list")
def emails_list(
    sender: Annotated[str | None, typer.Option(help="Filter: sender contains, e.g. amex")] = None,
    subject: Annotated[str | None, typer.Option(help="Filter: subject contains")] = None,
    limit: Annotated[int, typer.Option()] = 50,
) -> None:
    """Synced emails, newest first, with how each was handled."""
    from fin.emails_view import list_emails

    for r in list_emails(open_db(), sender, subject, limit):
        typer.echo(
            f"{r['message_id']}  {r['received_at'][:16]}  {(r['subject'] or '')[:55]:<55}"
            f"  {r['status']}"
        )


@emails_app.command("show")
def emails_show(
    message_id: Annotated[str, typer.Argument(help="Id from `fin emails list`.")],
    html: Annotated[bool, typer.Option(help="Print the raw HTML instead of text.")] = False,
) -> None:
    """Print one synced email (text body by default)."""
    from fin.emails_view import get_email

    row = get_email(open_db(), message_id)
    if row is None:
        raise _fail(f"No email {message_id}. See `fin emails list`.")
    typer.echo(
        f"From: {row['from_addr']}\nSubject: {row['subject']}\nReceived: {row['received_at']}\n"
    )
    typer.echo((row["body_html"] if html else row["body_text"]) or "(empty)")


suggest_app = typer.Typer(
    help="AI categorization helpers (used by the /categorize Claude Code skill).",
    no_args_is_help=True,
)
app.add_typer(suggest_app, name="suggest")


@suggest_app.command("context")
def suggest_context(
    limit: Annotated[int, typer.Option(help="Max transactions to include.")] = 25,
) -> None:
    """JSON: uncategorized transactions with bank details, similar past ones, and categories."""
    import json

    from fin.suggest import build_context

    typer.echo(json.dumps(build_context(open_db(), limit), indent=1))


@suggest_app.command("apply")
def suggest_apply(
    txn_id: Annotated[int, typer.Argument()],
    category: Annotated[str, typer.Argument()],
    rule: Annotated[bool, typer.Option("--rule/--no-rule", help="Also save a rule.")] = False,
    rule_pattern: Annotated[
        str | None, typer.Option(help="Regex for the rule (default: derived from merchant).")
    ] = None,
    create: Annotated[bool, typer.Option(help="Create the category if it doesn't exist.")] = False,
    spend: Annotated[bool, typer.Option("--spend/--not-spend")] = True,
    suggested: Annotated[
        str | None, typer.Option(help="The category that was suggested (for the record).")
    ] = None,
) -> None:
    """Apply the user's decision for one transaction."""
    from fin.suggest import apply

    s = settings()
    try:
        r = apply(
            open_db(s),
            s.rules_path,
            txn_id,
            category,
            save_rule=rule,
            rule_pattern=rule_pattern,
            create=create,
            spend=spend,
            suggested=suggested,
        )
    except ValueError as exc:
        raise _fail(str(exc)) from None
    msg = f"#{txn_id} -> {r.category}"
    if r.created:
        msg += " (new category" + ("" if spend else ", not spend") + ")"
    if r.rule_pattern:
        msg += f"; rule saved: {r.rule_pattern}"
        if r.also_categorized:
            msg += f" (also categorized {r.also_categorized} other transaction(s))"
    typer.echo(msg)


@suggest_app.command("reject")
def suggest_reject(txn_id: Annotated[int, typer.Argument()]) -> None:
    """Reject a suggestion: leave the transaction Uncategorized and don't suggest it again."""
    from fin.suggest import reject

    reject(open_db(), txn_id)
    typer.echo(f"#{txn_id}: suggestion rejected")


@app.command("transactions")
def transactions_cmd(
    limit: Annotated[int, typer.Option("--limit", "-n", help="How many to show.")] = 20,
    since: Annotated[
        datetime | None, typer.Option(formats=["%Y-%m-%d"], help="Only on/after this date.")
    ] = None,
    category: Annotated[str | None, typer.Option(help="Exact category name.")] = None,
    merchant: Annotated[str | None, typer.Option(help="Merchant/description contains.")] = None,
    status: Annotated[
        str | None, typer.Option(help="provisional | posted | email_only_stale")
    ] = None,
) -> None:
    """Most recent transactions, newest first (money in shown with +)."""
    from fin.money import fmt_cents
    from fin.txn_view import recent

    rows = recent(open_db(), limit, since.date() if since else None, category, merchant, status)
    if not rows:
        typer.echo("No transactions match.")
    for r in rows:
        amount = fmt_cents(r["amount_cents"])
        amount = f"+{amount}" if r["direction"] == "credit" else amount
        name = (r["merchant_normalized"] or r["merchant_raw"] or "(no merchant)")[:30]
        flag = (
            "  (provisional: from email alert)"
            if r["status"] == "provisional"
            else ("  (stale)" if r["status"] == "email_only_stale" else "")
        )
        typer.echo(
            f"#{r['txn_id']:<5} {r['posted_date']}  {r['institution']:<4} {amount:>11}  "
            f"{name:<30} {r['category']}{flag}"
        )


recurring_app = typer.Typer(help="Recurring charges and subscriptions.")
app.add_typer(recurring_app, name="recurring")


@recurring_app.callback(invoke_without_command=True)
def recurring_cmd(
    ctx: typer.Context,
    min_count: Annotated[int, typer.Option(help="Minimum occurrences to count as recurring.")] = 2,
    include_obligations: Annotated[
        bool, typer.Option(help="Also list rent, loans and utilities.")
    ] = True,
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Recurring charges (subscriptions etc.), biggest yearly cost first."""
    if ctx.invoked_subcommand is not None:
        return
    import json

    from fin.money import fmt
    from fin.recurring import as_json as rec_json
    from fin.recurring import find_recurring

    items = find_recurring(open_db(), min_count)
    if not include_obligations:
        items = [r for r in items if not r.obligation]
    if as_json:
        typer.echo(json.dumps([rec_json(r) for r in items], indent=1))
        return
    if not items:
        typer.echo("No recurring charges found yet (needs at least 2 occurrences).")
        return
    typer.echo(
        f"{'Merchant':<24} {'Category':<15} {'Cadence':<9} {'Typical':>9} "
        f"{'Per year':>10}  Seen  Last        Next        Decision"
    )
    section = None
    for r in items:
        label = "Obligations (not cancellable)" if r.obligation else "Could review / cancel"
        if label != section:
            typer.echo(f"-- {label}")
            section = label
        flags = []
        if r.charged_after_cancel:
            flags.append("STILL CHARGING after cancel")
        elif r.price_increase:
            flags.append(f"price up: last {fmt(r.last_amount)}")
        typer.echo(
            f"{r.merchant[:24]:<24} {r.category[:15]:<15} {r.cadence:<9} "
            f"{fmt(r.typical_amount):>9}{'' if r.fixed_amount else '~'} {fmt(r.yearly_cost):>10}"
            f"  {r.count:>4}  {r.last_date}  {r.next_expected}  {r.decision or '-'}"
            + (f"  ! {'; '.join(flags)}" if flags else "")
        )
    total = sum((r.yearly_cost for r in items if not r.obligation), start=Decimal(0))
    cancel = sum((r.yearly_cost for r in items if r.decision == "cancel"), start=Decimal(0))
    typer.echo(
        f"Cancellable recurring total: {fmt(total)}/year ({fmt(total / 12)}/month). "
        "~ = amount varies." + (f" Marked to cancel: {fmt(cancel)}/year." if cancel else "")
    )


@recurring_app.command("decide")
def recurring_decide(
    merchant: Annotated[str, typer.Argument(help="Name exactly as `fin recurring` shows it.")],
    decision: Annotated[str, typer.Argument(help="keep | cancel | unsure")],
    note: Annotated[
        str | None, typer.Option(help="Optional note, e.g. 'cancel after trip'.")
    ] = None,
) -> None:
    """Remember what you decided about a recurring charge."""
    from fin.recurring import decide

    try:
        decide(open_db(), merchant, decision, note)
    except ValueError as exc:
        raise _fail(str(exc)) from None
    typer.echo(f"{merchant}: {decision}")


@budget_app.command("suggest")
def budget_suggest_cmd(
    months: Annotated[int, typer.Option(help="Complete months of history to use.")] = 3,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Suggested monthly budgets per category from recent history."""
    import json

    from fin.budget_suggest import suggest
    from fin.money import fmt

    items = suggest(open_db(), _today(), months)
    if as_json:
        typer.echo(json.dumps([i.as_json() for i in items], indent=1))
        return
    typer.echo(f"{'Category':<16} {'Avg':>10} {'Low':>10} {'High':>10} {'Suggest':>9} {'Now':>9}")
    for i in items:
        now = fmt(i.current_budget) if i.current_budget is not None else "-"
        typer.echo(
            f"{i.category[:16]:<16} {fmt(i.average):>10} {fmt(i.low):>10} {fmt(i.high):>10}"
            f" {fmt(i.suggested):>9} {now:>9}" + (f"  ({i.note})" if i.note else "")
        )


@app.command("status")
def status_cmd(as_json: Annotated[bool, typer.Option("--json")] = False) -> None:
    """Data freshness and pipeline health."""
    import json

    from fin.status import render, status

    st = status(open_db(), _today())
    typer.echo(json.dumps(st, indent=1) if as_json else render(st))


@app.command("month-review")
def month_review_cmd(
    month: Annotated[
        datetime | None, typer.Option(formats=["%Y-%m"], help="YYYY-MM (default: last month).")
    ] = None,
) -> None:
    """One month's facts as JSON (used by the /monthly-review skill)."""
    import json
    from datetime import timedelta

    from fin.month_review import review

    today = _today()
    ref = month.date() if month else (today.replace(day=1) - timedelta(days=1))
    typer.echo(json.dumps(review(open_db(), ref, today), indent=1))


@import_app.command("check")
def import_check_cmd(as_json: Annotated[bool, typer.Option("--json")] = False) -> None:
    """Verify CSV files against the database (read-only; imports nothing)."""
    import json

    from fin.import_check import check_all

    s = settings()
    result = check_all(open_db(s), s.imports_dir)
    if as_json:
        typer.echo(json.dumps(result, indent=1))
        return
    for f in result["files"]:
        state = "imported" if f["imported"] else f"NEW ({f['new_transactions']} new txns)"
        verdict = {True: "all in DB", False: "MISSING ROWS", None: "-"}[f["matches_db"]]
        if f["extra_in_db"]:
            verdict += f" (+{f['extra_in_db']} from newer exports)"
        typer.echo(
            f"{f['file']:<34} {f['parser'] or 'NO PARSER':<9} {f['posted_rows']:>5} rows"
            f"  {f['first_date']}..{f['last_date']}  net {f['file_net']}  {state}  {verdict}"
        )
        for prob in f["problems"]:
            typer.echo(f"    ! {prob}")
    dupes = result["possible_cross_file_duplicates"]
    typer.echo(
        ("OK" if result["ok"] else "CHECK THE ITEMS ABOVE")
        + (f"; {dupes} possible cross-file duplicate(s)" if dupes else "")
    )


@app.command("leak-guard")
def leak_guard_cmd(
    install: Annotated[bool, typer.Option(help="Point git at the repo's .githooks.")] = False,
    message: Annotated[Path | None, typer.Option(help="Check a commit-message file.")] = None,
) -> None:
    """Block commits that add personal data (runs from the git hooks)."""
    import subprocess

    from fin import leak_guard

    if install:
        subprocess.run(["git", "config", "core.hooksPath", ".githooks"], check=True)
        typer.echo("git hooks installed (core.hooksPath=.githooks)")
        return
    argv = ["--message", str(message)] if message else []
    raise typer.Exit(leak_guard.main(argv))


def main() -> None:  # pragma: no cover
    app()
