# CLAUDE.md — Personal Finance Automation

## What this project is
A personal finance pipeline for one user (Josh). It answers "what did I spend today / this week / this month, on what, and how am I tracking against budget?" with no manual work day to day.

**Data sources**
1. **Gmail purchase-alert emails** (primary, near-real-time). Card issuers and banks email an alert for each purchase. We read those emails through the Gmail API, parse them, and record a *provisional* transaction.
2. **Statement CSV exports** (monthly, source of truth). The existing CSV importers stay. Once a month they reconcile the email-derived transactions and fill gaps: small purchases under alert thresholds, refunds, final amounts with tips, fees, interest.

No Plaid or other aggregator. Don't add one unless Josh asks.

## Architecture (medallion, already in use; extend it, don't replace it)
- **Bronze**: raw, immutable inputs. `raw_emails` (one row per Gmail message) and the existing raw CSV tables. Never mutate bronze rows.
- **Silver**: parsed and normalized. `alert_transactions` (from emails), existing posted transactions (from CSV), `parse_quarantine` (emails we couldn't parse), and `transactions` (the unified, deduplicated, reconciled ledger with a `status` of `provisional` | `posted` | `email_only_stale`).
- **Gold**: reporting. Daily and weekly spend, spend by category and period, budget status and pace.

Read `PLAN.md` for phases, schemas and acceptance criteria. Read the existing code before you add anything. Match its patterns.

## Stack and conventions
- Python 3.11+, SQLite, Pydantic v2 models at every layer boundary, Typer CLI (`fin ...`), pytest.
- Money is always `decimal.Decimal`, never float. Store it as an integer number of cents or as a TEXT decimal in SQLite. Pick whichever the existing code uses.
- Timestamps are timezone-aware. Store UTC and report in America/New_York.
- Every ingestion step is **idempotent**. Re-running a sync or parse over the same window must never create duplicates. Gmail `message_id` is the bronze primary key.
- Parsers are pluggable. One module per institution in `parsers/`, each with `matches(email) -> bool` and `parse(email) -> AlertTransaction | None`, plus a `PARSER_VERSION` constant. Register new parsers in the registry, never in if/else chains.
- If an email matches no parser, or a parser raises, it goes to `parse_quarantine` with a reason. It never crashes the run and is never silently dropped.
- Categorization order: user rules → merchant-normalization map → (later) LLM fallback marked `needs_review`. User rules always win.
- Keep functions small and typed. Run `ruff` and `mypy` (or whatever the repo already uses) before you call a task done.

## Security and privacy (hard rules)
- Gmail scope is **`gmail.readonly` only**. Never request modify, send, or full-mail scopes.
- Never store full card or account numbers. Keep at most the last 4–5 digits as `account_hint`.
- OAuth client secrets and tokens, the SQLite DB, and any real email content stay **out of git**. Keep them gitignored under `data/` and `secrets/`, or in the OS keychain through `keyring`.
- Test fixtures are redacted copies of real alert emails: replace names, addresses and card digits. Never commit an unredacted email.
- Nothing in this project moves money or writes to any bank, card or email account. It's read-only end to end.

## Commands (keep this section current as commands are added)
```bash
fin auth gmail            # one-time OAuth browser flow, stores refresh token
fin sync gmail [--since]  # pull new alert emails into bronze
fin parse                 # bronze emails -> silver alert_transactions / quarantine
fin import csv <path>     # existing statement importer
fin reconcile             # match provisional email txns to posted CSV txns
fin review                # walk quarantine + uncategorized + stale items
fin report day|week|month # print a spend summary
fin budget set <category> <amount>
fin run                   # sync + parse + categorize + gold refresh (what the scheduler calls)
pytest -q
```

## Working agreements
- Before you start a phase, restate its acceptance criteria from `PLAN.md`. When you finish, show that each one is met (tests, sample output).
- When you need a real email sample to write a parser, ask Josh, or pull one through `fin sync gmail` and write a redacted fixture. Never guess an email format.
- If an institution's alerts lack something we need (merchant name, for example), record that in `docs/institutions.md`. Don't invent data.
- Ask before changing the existing CSV importers' schemas or any bronze table.