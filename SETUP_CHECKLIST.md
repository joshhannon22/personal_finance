# Setup checklist

Josh's manual steps, and what's blocked on them. Tick items as they're done. Claude Code reads this file to see what's available.

## Before the first Claude Code run
- [x] Repo created with `CLAUDE.md`, `PLAN.md`, `README.md`
- [x] `.gitignore` added with `data/` and `secrets/`. Claude Code verifies before the first commit.
- [x] CSV exports, last 60 days: `data/imports/amex/last_60.csv`, `data/imports/pnc/last_60.csv`
- [x] PNC alerts on: Withdrawal, Payment, Transfer and Deposit, each > $1
- [x] **PNC email samples**: parsers were built from the synced emails in `raw_emails` (deposit, Zelle sent). Withdrawal/payment/transfer alerts haven't arrived yet. Original instructions (after a day of alerts): in Gmail, open one of each PNC alert you have (payment, transfer, deposit, withdrawal once one arrives) → ⋮ → Download message, and save the files to `data/samples/emails/pnc/`.
- [x] Amex "Large Purchase" email alert on at > $1, which is effectively per-purchase (Fraud tab). Card Not Present is left off to avoid duplicate alerts.

## Can wait (Claude Code mocks these and lists them in HANDOFF.md)
- [x] Gmail filter: alert senders from PNC and Amex → label `personal_finance/alerts`
- [x] Google Cloud: project, Gmail API, OAuth consent screen (External, **publishing status: In production**), Desktop OAuth client → `secrets/gmail_client.json`
- [x] `fin auth gmail` (browser login; only Josh can do this)
- [ ] Install the scheduler (`fin run` every 30–60 minutes)
- [x] Amex "Large Purchase" email sample (parser built from the synced alerts on 2026-12-01), once the first real alert arrives → `data/samples/emails/amex/`, then ask Claude Code: "Add the Amex email parser from the sample in data/samples/emails/amex/"

## Until the email parsers exist
The build starts CSV-first. Spending is only as fresh as the latest CSV until the PNC and Amex parsers are added from real samples. Options:
1. Drop a fresh Amex CSV into `data/imports/amex/` weekly. It takes about a minute, and `fin import csv` picks up new files.
2. Card Not Present email alerts alone still catch online purchases live.
3. Later: an aggregator for Amex only (e.g. SimpleFIN, about $15/yr), added as one more importer.

## Start the build
```bash
cd ~/path/to/personal_finance
claude
```
1) Optional check-in first:
```text
Read CLAUDE.md, PLAN.md and SETUP_CHECKLIST.md, look at the headers of the CSVs in data/imports/, and confirm .gitignore covers data/ and secrets/. Tell me anything unclear or blocking. Don't write feature code yet.
```
2) Then the autonomous run (set the OS first):
```text
/goal Implement PLAN.md Phases 1–6 in this repo, following every rule in CLAUDE.md. Work on a new branch feature/gmail-pipeline, one phase at a time. At the end of each phase, run pytest, ruff and mypy, show the results, and commit with a message naming the phase. Never push.

Inputs: CSVs in data/imports/amex and data/imports/pnc; email samples (if any) in data/samples/emails/. Build only synthetic or redacted test fixtures and never commit anything under data/ or secrets/. Skip any email parser that has no real sample.

Anything that needs me (Gmail OAuth browser login, installing the scheduler, API keys, missing samples): build it, mock it in tests, and add it to HANDOFF.md. Don't stop and wait for me. My OS is [macOS/Windows], for the Phase 5 scheduler.

Done when: every acceptance criterion in PLAN.md Phases 1–6 is either shown passing in this session or listed in HANDOFF.md with the reason it needs me; pytest -q passes; ruff and mypy are clean; and HANDOFF.md contains (1) what was built, (2) exact step-by-step commands for me to test each feature, starting with fin import csv and then fin auth gmail, (3) open questions, and (4) an updated copy of SETUP_CHECKLIST.md's remaining items. Or stop after 60 turns.
```