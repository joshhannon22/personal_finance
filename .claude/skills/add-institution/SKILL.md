---
name: add-institution
description: Add a new bank, card or brokerage (e.g. Fidelity) - CSV parser from a real export's header, registry, synthetic fixtures, tests, docs, and alert-email setup. Use when Josh types /add-institution.
argument-hint: "<institution name>"
disable-model-invocation: true
allowed-tools: Bash(.venv/bin/fin import *) Bash(.venv/bin/fin emails *) Bash(.venv/bin/pytest *) Bash(.venv/bin/ruff *) Bash(.venv/bin/mypy *)
---

# /add-institution: plug in a new account

Follow CLAUDE.md: pluggable parsers, Decimal money, idempotent imports, synthetic fixtures,
never commit `data/`. The institution key is a short lowercase slug (e.g. `fidelity`).

## 1. Get a real export
Ask Josh to drop one CSV export into `data/imports/<slug>/` (any filename). Then inspect
**only** the header and the shape of values, never echoing real rows:
```bash
.venv/bin/fin import check --json     # shows "no parser matches header: ..."
```
For value shapes, read the file and summarize per column (empty count, distinct count, a
masked pattern like `99/99/9999` or `-9,999.99`), like the original survey did. Determine:
date format, sign convention (which direction is money out), whether amounts are split into
debit/credit columns, a unique transaction id (if any), the bank's own category, account
number columns (keep at most the last 4-5 digits as `account_hint`), and pending markers.
Ask Josh about anything ambiguous (e.g. for a brokerage: which rows are cash movements vs
trades; trades and dividends usually belong to new not-spend categories).

## 2. Parser
Create `src/fin/parsers/csv/<slug>.py` modelled on `amex.py` / `pnc.py`:
`name`, `institution`, `PARSER_VERSION = 1`, `matches_header()` (exact header list),
`parse_row()` → `CsvTransaction` with a positive `amount` and `direction`; return `None` for
rows to skip (pending, non-cash). Set `natural_ref` if the export has a unique id. Otherwise
the importer's date|amount|description#n key handles overlaps. Register it in
`src/fin/parsers/csv/__init__.py`.

Categories: map the bank's own categories in `src/fin/categorize/csv_category_map.yaml`.
Transfers between Josh's own accounts (e.g. PNC → Fidelity "MONEYLINE") must not count as
spend on either side; use Investments/Transfers accordingly.

## 3. Synthetic fixture + tests
`tests/fixtures/csv/<slug>/activity.csv` with the **real header** and fake rows (cover: money
out, money in, pending/skip rows, identical same-day rows, multi-line fields if the format
has them). Add tests like `tests/test_phase1_csv.py`: counts, net total, idempotent re-import,
overlapping exports don't duplicate. Note: adding a fixture folder changes the totals of tests
that import all of `tests/fixtures/csv/` - keep the new fixture's rows out of those months
or update the expected numbers deliberately.

## 4. Real import + checks
```bash
.venv/bin/fin import check     # new file now has a parser; review the counts
.venv/bin/fin import csv && .venv/bin/fin categorize
.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests && .venv/bin/mypy && .venv/bin/pytest -q
```

## 5. Alerts and docs
- Ask whether the institution sends email alerts; if so, Josh adds the sender to the Gmail
  filter (label `personal_finance/alerts`), and the parser comes later via `/add-parser`
  once real alerts exist. Add the sender domain to `KNOWN_SENDER_DOMAINS` now.
- Document the institution in `docs/institutions.md` (header, date, sign, id, categories,
  gaps), update CLAUDE.md "Scope" and HANDOFF.md.
- Commit on the current branch (never push). The leak-guard hooks check the diff and message.
