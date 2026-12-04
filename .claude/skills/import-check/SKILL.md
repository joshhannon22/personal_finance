---
name: import-check
description: Verify new bank/card CSV exports in data/imports/ - parser, date range, overlap, nothing missing or double-counted - then import them and confirm. Use when Josh types /import-check or says he dropped new exports.
disable-model-invocation: true
allowed-tools: Bash(.venv/bin/fin import *) Bash(.venv/bin/fin categorize *) Bash(.venv/bin/fin status *) Bash(.venv/bin/fin review *)
---

# /import-check: verify CSV exports

Never print raw CSV rows; report counts, date ranges and totals only.

## 1. Before importing
```bash
.venv/bin/fin import check --json
```
Per file: `parser` (null = unknown format), `rows`, `posted_rows`, `skipped_pending`,
`first_date`..`last_date`, `imported`, `new_transactions`, `file_net`, `matches_db` (every
transaction in the file is in the DB), `extra_in_db` (rows from newer overlapping exports,
which is normal), `problems`. Top level: `possible_cross_file_duplicates`, `ok`.

Summarize in a small table. Explain anything unusual in plain words:
- **No parser**: the export format differs (another bank, an older layout, or the wrong
  export type). Show the header line from the problem text and offer to add support
  (`/add-institution` for a new bank, or a parser update for a new layout).
- **Pending rows skipped** (PNC): expected. They import once they post.
- **Gaps**: if the new files leave a gap after the previous latest date, say which dates are
  missing.

## 2. Import
If there are new files and no blocking problems, ask Josh to confirm, then:
```bash
.venv/bin/fin import csv
.venv/bin/fin categorize        # ledger + categorize + reconcile email alerts
```

## 3. After importing
Run `.venv/bin/fin import check --json` again and confirm:
- every file `matches_db: true`;
- `possible_cross_file_duplicates` is 0 (if not, list them and stop; don't try to fix data);
- per file: new rows imported, and file net total vs DB.

Then `.venv/bin/fin status` (freshness) and `.venv/bin/fin review --list`. If new merchants
are uncategorized, suggest `/categorize`.
