# CLAUDE.md — Personal Finance Automation

## What this project is
A personal finance pipeline for one user (Josh). It answers "what did I spend today / this week / this month, on what, and how am I tracking against budget?" with no manual work day to day.

This is a **new repo with no code yet**. Build the package from scratch, following `PLAN.md`.

## Scope (v1)
Two accounts only. More will come later, so keep institutions pluggable.
- **PNC checking**: the "Spend" account. Email alerts are on for deposits, payments, transfers, and withdrawals.
- **American Express Gold**: the main credit card. The "Large Purchase" email alert is on at > $1, which is effectively per-purchase. Build the Amex email parser only once a real sample exists. Until then, Amex emails go to quarantine and Amex spending comes from CSV imports.

## Data sources
1. **Gmail alert emails** (near-real-time). We read the emails through the Gmail API, parse them, and record a *provisional* transaction.
2. **CSV exports** from each institution (source of truth). Josh drops them in `data/imports/<institution>/`. Samples covering the last 60 days are already there for `amex/` and `pnc/`. They reconcile the email-derived transactions and fill gaps: purchases with no alert, refunds, final amounts with tips, fees, interest, and, for now, all Amex purchases.

No Plaid or other aggregator. Don't add one unless Josh asks.

## Architecture (medallion)
- **Bronze**: raw, immutable inputs. `raw_emails` (one row per Gmail message) and `raw_csv_rows` (one row per CSV line, with source file and row hash). Never mutate bronze rows.
- **Silver**: parsed and normalized. `alert_transactions` (from emails), `csv_transactions` (from CSV), `parse_quarantine` (emails we couldn't parse), and `transactions` (the unified, deduplicated, reconciled ledger with a `status` of `provisional` | `posted` | `email_only_stale`).
- **Gold**: reporting. Daily and weekly spend, spend by category and period, budget status and pace.

Read `PLAN.md` for phases, schemas and acceptance criteria, and `docs/ROADMAP.md` for planned work and enhancement ideas (keep it current: move shipped items to Done). Read `SETUP_CHECKLIST.md` to see which of Josh's manual steps are done.

## Stack and conventions
- Python 3.11+, SQLite, Pydantic v2 models at every layer boundary, Typer CLI (`fin ...`), pytest, ruff, mypy. Package managed with `pyproject.toml` (uv preferred).
- Money is always `decimal.Decimal` in code and is stored as **integer cents** in SQLite. Never use float.
- Timestamps are timezone-aware. Store UTC and report in America/New_York.
- Schema changes go through numbered SQL migration files in `migrations/`. No ad-hoc `CREATE TABLE` calls scattered through code.
- Users can add categories at runtime (`fin categories --add`, `+Name` in `fin review`), so migrations that seed categories must use `INSERT OR IGNORE`.
- Every ingestion step is **idempotent**. Re-running a sync, import or parse over the same data must never create duplicates. Gmail `message_id` is the email bronze key, and file name + row hash is the CSV bronze key.
- Parsers are pluggable. One module per institution in `parsers/email/` and `parsers/csv/`, each registered in a registry, with a `PARSER_VERSION` constant. Email parsers expose `matches(email) -> bool` and `parse(email) -> AlertTransaction | None`.
- If an email matches no parser, or a parser raises, it goes to `parse_quarantine` with a reason. It never crashes the run and is never silently dropped.
- Categorization order: user rules → merchant-normalization map → mapped bank CSV category → AI suggestion (never final until the user confirms via `/categorize` or `fin review`). User rules always win.
- AI categorization runs two ways, sharing `fin.suggest`: the `/categorize` skill (`.claude/skills/categorize/`, uses Josh's Claude subscription, the default) and API mode (`llm_autocategorize: true` in `data/config.yaml`, model `llm_model`, default Haiku; off until the event-driven cutover).
- Keep functions small and typed. `ruff check`, `ruff format --check`, `mypy` and `pytest` must pass before a phase is done.

## Security and privacy (hard rules)
- Gmail scope is **`gmail.readonly` only**. Never request modify, send, or full-mail scopes.
- Never store full card or account numbers. Keep at most the last 4–5 digits as `account_hint`.
- `data/` and `secrets/` are gitignored and hold real financial data and credentials. Never commit anything from them, never print their full contents into commits or docs, and check `.gitignore` before the first commit.
- A leak guard runs as git pre-commit and commit-msg hooks (`.githooks/`, enabled with `fin leak-guard --install`). It blocks staged lines or messages containing personal terms derived from local data. If it blocks, replace the value with a synthetic one; don't bypass with `--no-verify`.
- Test fixtures are **synthetic or redacted**. Use the real CSV headers and formats with fake rows. Email fixtures are copies with names, addresses, card digits and amounts changed. Never commit a real row or email.
- Nothing in this project moves money or writes to any bank, card or email account. It's read-only end to end.

## Commands (keep this section current as commands are added)
```bash
fin auth gmail            # one-time OAuth browser flow, stores refresh token
fin sync gmail [--since]  # pull new alert emails into bronze (label: FIN_GMAIL_LABEL, default personal_finance/alerts)
fin parse                 # bronze emails -> silver alert_transactions / quarantine
fin import csv [<path>]   # import CSVs (default: everything new under data/imports/)
fin reconcile             # match provisional email txns to posted CSV txns
fin review [--list]       # walk quarantine + uncategorized + stale items (? = list categories)
fin categories [--add NAME --not-spend]  # list categories / create one
/categorize               # (Claude Code skill) AI suggestions, you answer yes/no per item
fin suggest context|apply|reject         # helpers the /categorize skill uses
fin status [--json]       # data freshness + pipeline health
fin budget suggest [--months 3] [--json] # budget proposals (used by /budget-setup)
fin month-review [--month YYYY-MM]       # month facts as JSON (used by /monthly-review)
fin recurring [--json] | fin recurring decide <merchant> keep|cancel|unsure  # (/subscriptions)
fin import check [--json]                # verify CSVs vs DB, read-only (/import-check)
fin leak-guard [--install]               # personal-data commit guard (git hooks)
# Claude Code skills (.claude/skills/): /categorize /budget-setup /monthly-review /subscriptions
#   /import-check /add-parser /add-institution
fin report day|week|month # print a spend summary
fin transactions [-n 20] [--since --category --merchant --status]  # newest transactions
fin recurring             # recurring charges / subscriptions, biggest yearly cost first
fin emails list|show      # browse synced alert emails and how each was handled
fin budget set <category> <amount>
fin run                   # import + sync + parse + categorize + gold refresh (what the scheduler calls)
pytest -q
```

## Working agreements
- Before you start a phase, restate its acceptance criteria from `PLAN.md`. When you finish, show that each one is met (tests, sample output).
- **Never guess an email format.** Write an email parser only from a real sample in `data/samples/emails/<institution>/`, or one pulled with `fin sync gmail`. If there's no sample yet, skip that parser, let those emails quarantine, and list it in `HANDOFF.md`.
- If an institution's alerts or CSVs lack something we need (merchant name, for example), record that in `docs/institutions.md`. Don't invent data.
- Anything that needs Josh (OAuth browser login, OS scheduler install, API keys) gets built and mocked in tests, then listed in `HANDOFF.md`. Don't block on it.
- Follow the **git workflow** below for every change. Never push; pushing is Josh's call.

## Git workflow (always)
One short-lived branch per roadmap item or change; `main` only ever moves by fast-forward.
1. **Start** from an up-to-date `main` with a clean tree:
   `git switch main && git switch -c feature/<short-name>` (e.g. `feature/backup`,
   `fix/recurring-noise`, `docs/roadmap`). Name it after the roadmap item when there is one.
2. **Work** in small commits. Before each commit: `ruff check`, `ruff format --check`, `mypy`,
   `pytest -q` all pass. The leak-guard hooks check every commit; never bypass them.
3. **Finish**: update `docs/ROADMAP.md` (move the item to Done) and HANDOFF.md/CLAUDE.md if
   commands changed, then fast-forward main:
   `git switch main && git merge --ff-only feature/<short-name> && git branch -d feature/<short-name>`.
   If `--ff-only` fails (main moved), rebase the branch on main first; don't create merge commits.
4. **Report** to Josh: branch, commits, test results, and that `main` was fast-forwarded (not pushed).
   Then **remind him to push**: run `git rev-list --count origin/main..main` and say e.g.
   "`main` is 3 commits ahead of GitHub. Push when ready: `git push origin main`". Also remind
   him at the start of a session if `fin status` shows unpushed commits from earlier. (The daily
   brief and `fin status` show the same reminder until he pushes.)

The pre-commit hook refuses commits directly on `main`. For a deliberate exception (Josh's own
quick edit), use `ALLOW_MAIN_COMMIT=1 git commit ...`.