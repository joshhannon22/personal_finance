---
name: add-parser
description: Build or extend an email-alert parser from real quarantined emails in raw_emails - redacted fixture, golden test, version bump, leak check, commit. Use when Josh types /add-parser or a new alert type shows up as no_parser in fin review.
argument-hint: "[institution or subject text]"
disable-model-invocation: true
allowed-tools: Bash(.venv/bin/fin emails *) Bash(.venv/bin/fin parse *) Bash(.venv/bin/fin review *) Bash(.venv/bin/fin categorize *) Bash(.venv/bin/pytest *) Bash(.venv/bin/ruff *) Bash(.venv/bin/mypy *)
---

# /add-parser: new alert type → parser

Follow CLAUDE.md strictly. Never guess a format: build only from emails actually in
`raw_emails`. Fixtures must be synthetic/redacted. Never commit anything under `data/`.

## 1. Find the emails
```bash
.venv/bin/fin review --list                      # quarantine reasons, e.g. no_parser:pnc
.venv/bin/fin emails list --subject "<text>"     # or --sender pnc / americanexpress
.venv/bin/fin emails show <message_id>           # read 1-3 real examples (text body)
```
`$ARGUMENTS` (if given) narrows the search. Decide: is this a **transaction** alert (amount,
merchant/payee, date) or a **notice** (statement ready, security, marketing)?

## 2a. Notice → ignore rule
Add a `register_ignore(...)` entry at the bottom of
`src/fin/parsers/email/<institution>.py` with a reason like `<inst>:<what>`.

## 2b. Transaction → parser branch
In `src/fin/parsers/email/<institution>.py`:
- add a subject regex and a branch in `matches()` / `parse()` (one module per institution;
  create one, registered like `pnc.py`, if the sender is new; also add its domain to
  `KNOWN_SENDER_DOMAINS`);
- extract with `fin.parsers.email.common` (`field`, `money`, `last_digits`, `parse_date`,
  `occurred_at`); direction `debit`/`credit`; `alert_type` from
  purchase|card_not_present|refund|payment|other;
- `account_hint` = last 4-5 digits at most; never store full numbers;
- **bump `PARSER_VERSION`** (re-parses that institution's emails in place; no duplicates).
Payments/transfers to own accounts must categorize as Transfers: check
`src/fin/categorize/merchant_map.yaml` and add a generic pattern if needed.

## 3. Redacted fixture + golden test
Copy the real structure into `tests/fixtures/emails/<inst>/<name>.eml` (headers From/Subject/
Date + text/plain body) with **every** personal value replaced: names → JANE DOE, account
digits → 0000/00000, amounts, merchants → EXAMPLE ..., IDs, addresses. Write the expected
`<name>.json` beside it (see existing fixtures). Notices go in `ignored_<name>.eml` (no JSON).
`tests/test_phase2_parse.py` and `tests/test_email_parsers.py` pick fixtures up automatically.
If the email-parser count tests (`test_parse_counts_and_idempotency`) change, update them.

## 4. Verify on real data
```bash
.venv/bin/fin parse          # expect the new emails parsed, nothing new quarantined
.venv/bin/fin categorize     # ledger + reconcile
.venv/bin/fin review --list
```
Report what the new alerts parsed to (amount, merchant, date, category) and whether they
matched CSV rows.

## 5. Checks, docs, commit
```bash
.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests && .venv/bin/mypy && .venv/bin/pytest -q
```
Update `docs/institutions.md` (subject, handling, fields present) and HANDOFF.md if relevant.
Commit on the current branch (never push). The leak-guard git hooks check the diff and the
message. If they block, replace the flagged value with a synthetic one; don't bypass.
