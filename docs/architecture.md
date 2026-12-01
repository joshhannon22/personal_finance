# Architecture

```
Gmail label personal_finance/alerts ─sync─▶ raw_emails ─┐            (bronze, immutable)
data/imports/<inst>/*.csv ───fin import csv──▶ raw_csv_rows ┤
                                                            │
             fin parse (parsers/email registry) ◀───────────┘
                 ├─▶ alert_transactions (dedupe: 15-min window)          (silver)
                 └─▶ parse_quarantine (no parser / parser error)
             csv parsers (parsers/csv registry) ─▶ csv_transactions
                                   │
             ledger build + fin reconcile ─▶ transactions                (silver, unified)
                 status: provisional | posted | email_only_stale
                 categorize: rules.yaml → merchant map → bank category → LLM (needs_review)
                                   │
             gold views: v_spend, daily_spend; queries: spend_by_category,  (gold)
             budget_status, top_merchants  ─▶ fin report / fin_mcp (read-only)
```

## Layout
| Path | Purpose |
|---|---|
| `migrations/NNNN_*.sql` | The only place schema is defined. Applied in order by `fin.db.migrate` on connect. |
| `src/fin/config.py` | Paths (`FIN_HOME`, `FIN_DB_PATH`), Gmail label (`FIN_GMAIL_LABEL`, default `personal_finance/alerts`), optional `data/config.yaml`. |
| `src/fin/db.py` | Connection helper (WAL, foreign keys), migration runner, UTC helpers. |
| `src/fin/money.py` | Decimal ⇄ integer cents. No floats anywhere. |
| `src/fin/models.py` | Pydantic models at layer boundaries. |
| `src/fin/ingest/` | `csv_import`, `gmail_auth` (readonly OAuth, keyring/0600 file), `gmail_sync`. |
| `src/fin/parsers/csv/` | One module per institution, `@register`ed, with `PARSER_VERSION`. |
| `src/fin/parsers/email/` | Same, for alert emails (`matches` / `parse`). |

## Key decisions
- **Money**: `Decimal` in code, integer cents in SQLite, magnitude + `direction` (`debit` = money out).
- **Bronze immutability** is enforced by SQLite triggers, not just convention.
- **CSV idempotency**: bronze key = (file, hash(row + occurrence index)); silver key =
  (institution, source_ref) where source_ref is the bank's id (Amex `Reference`) or
  `date|amount|direction|description#n` (PNC). Overlapping exports never double count.
- **PNC pending rows** are kept in bronze but skipped in silver (their content changes on posting).
- **Gmail watermark** = newest `internalDate` − 2 days; it never moves backwards; `--since` backfills
  without moving it back.
- **Timezones**: stored UTC; reports bucket by America/New_York.
