# HANDOFF

Branch `feature/gmail-pipeline`, one commit per phase, nothing pushed.
`pytest -q`: 112 passed. `ruff check`, `ruff format --check` and `mypy --strict` are clean.

## 1. What was built

| Phase | What you get |
|---|---|
| 1 | `src/fin` package, Typer CLI, SQLite + numbered `migrations/`, Amex/PNC CSV import (bronze `raw_csv_rows` → silver `csv_transactions`), Gmail read-only OAuth (macOS Keychain, falls back to a 0600 file), `fin sync gmail` with a 2-day watermark overlap. |
| 2 | Email parser registry, `fin parse`, quarantine + `ignored` for non-transaction notices, 15-minute duplicate-alert window, golden-fixture tests, `docs/institutions.md`. **PNC** parser: deposit credited, Zelle sent. **Amex** parser: payment received. Not seen yet (quarantine until a sample exists): PNC withdrawal/payment/transfer alerts, Amex Large Purchase. |
| 3 | Unified `transactions` ledger, merchant normalization, categorization (your `data/rules.yaml` → built-in merchant map → bank CSV category), gold views, `fin report`, `fin budget`, `fin review`. |
| 4 | `fin reconcile`: email alerts are matched to posted CSV rows (±3 days, tip and pre-auth tolerances, fuzzy merchant match), with stale detection. |
| 5 | `fin run` (every step isolated, with `run_log`) and `fin schedule install` (launchd: `fin run` every 30 min, plus daily and weekly briefs). |
| 6 | Read-only MCP server `fin-mcp` with 5 tools. Opt-in Claude fallbacks: `fin categorize --llm` and `fin parse --llm-fallback`. `fin brief daily|weekly`. |

**Roadmap:** everything planned and every enhancement idea lives in [`docs/ROADMAP.md`](docs/ROADMAP.md): next steps, planned work, ideas (debt payoff, AI, skills, core) and the suggested order.

## 0. Turn on automatic sync (the one remaining setup step)
Sync works today, but only when you run it. To run it every 30 minutes in the background (macOS launchd):
```bash
cd ~/personal/personal_finance
.venv/bin/fin run                  # sanity check: should print "run #N: ok"
.venv/bin/fin schedule install     # installs + loads 3 agents: run (every 30 min), daily brief 7:30, weekly brief Sun 18:00
.venv/bin/fin schedule status      # agents listed; a new run appears within a minute (RunAtLoad)
tail -f data/logs/com.fin.run.log  # watch a run happen
```
- **Keychain prompt:** the first background run reads the Gmail token from the macOS Keychain. If macOS asks whether `python3.12` may access "fin-gmail", click **Always Allow**. Otherwise background syncs fail with "Run `fin auth gmail`" (visible in `fin schedule status`).
- **Sleep vs. shut down:**
  - *Sleep* means macOS system sleep: lid closed, Apple menu → Sleep, or idle sleep. Jobs can't run while asleep. On wake, launchd runs each missed job **once**. So a brief scheduled for 7:30 pm with the laptop asleep runs when you open it at 8 pm.
  - *Screen off only* (display sleep, Mac still awake) doesn't stop anything; jobs run on time.
  - *Shut down / logged out:* the agents aren't running. A scheduled time missed while powered off is **not** made up at boot. But the sync agent runs at login (`RunAtLoad`) and every 30 min after, and the Gmail watermark keeps a 2-day overlap, so no emails are ever missed; only that day's brief would be skipped.
- **Options:** `--interval 60` for hourly runs, `--no-briefs` to skip the brief agents. `fin schedule uninstall` removes everything.
- **CSV drops stay manual:** export from Amex/PNC into `data/imports/<bank>/` now and then (monthly is fine). `fin run` imports new files automatically.

## 1e. Claude Code skills and the leak guard
Type these in a Claude Code session in this folder. Each only runs when you type it.
| Skill | Use it when | What it does |
|---|---|---|
| `/categorize` | new uncategorized items | AI suggestion per item; you answer yes / no / other |
| `/budget-setup` | now, then a few times a year | proposes per-category monthly budgets from your last 3 months; you accept / adjust / skip |
| `/monthly-review` | start of each month | checks data freshness, budget results, what moved and why, new merchants, price increases; saves `data/reports/YYYY-MM-review.md` |
| `/subscriptions` | every month or two | walks recurring charges: keep / cancel / unsure; flags price increases and "still charging after cancel" |
| `/import-check` | after dropping new CSV exports | verifies parser, dates, overlap and totals, imports, re-verifies |
| `/add-parser` | a new alert type shows as `no_parser:` in `fin review` | builds the parser from the real email, with a redacted fixture, tests and commit |
| `/add-institution` | adding Fidelity or another account | CSV parser from a real export's header, fixtures, tests, docs |

Backing commands: `fin status`, `fin budget suggest`, `fin month-review`,
`fin recurring --json` / `fin recurring decide`, `fin import check`.

**Git workflow:** one short-lived branch per change (`git switch -c feature/<name>`), then fast-forward `main` (`git merge --ff-only`). Unpushed commits on `main` show up as a "Housekeeping" reminder in the daily brief and in `fin status` until you `git push origin main`. The pre-commit hook refuses direct commits on `main`; for a deliberate exception use `ALLOW_MAIN_COMMIT=1 git commit ...`. Details are in CLAUDE.md, "Git workflow".

**Leak guard:** git hooks in `.githooks/` (enabled with `fin leak-guard --install`) block any
commit whose added lines or message contain personal terms. The terms come from your local data:
account digits, Zelle counterparties, employer, card-holder name, personal rules, plus anything
you list in `data/leak_denylist.txt`. The list itself is never written to the repo.

## 1d. AI categorization (`/categorize`)
- **What it is:** a Claude Code *skill*: instructions checked in at `.claude/skills/categorize/SKILL.md`. In an interactive Claude Code session in this repo, type `/categorize`. It runs on your Claude subscription, with no API key and no extra cost.
- **What it does:**
  1. Shows your category list.
  2. Loads each uncategorized transaction with context (`fin suggest context`: bank address and category, similar past transactions and how you categorized them).
  3. Asks you per item, with clickable answers: **Yes + save rule** / **Yes, just this one** / an alternative / **Skip**, or type any category or `+NewName`.
  4. Applies your answer (`fin suggest apply`).
- **API mode (built, OFF):** set `llm_autocategorize: true` in `data/config.yaml` (plus an `ANTHROPIC_API_KEY`). `fin run` then pre-fills suggestions with `llm_model` (default `claude-haiku-5-5`, fractions of a cent each), and `fin review` asks "Accept? Enter/y = yes, n = no, or type a category". A rejected suggestion is never re-suggested. To try it once by hand: `fin categorize --llm`. Planned cutover: alongside event-driven sync.

## 1c. CSV history and new exports
- **Where data lives:** drop files in `data/imports/amex/` or `data/imports/pnc/` (any `.csv` name). Importing copies every row into the local SQLite DB `data/fin.db`. Both are gitignored and stay on this Mac.
- **Last year's data:** export a 12-month (or longer) range from each bank, drop the files in, and run `fin run`. Overlapping ranges are fine: Amex rows dedupe by their Reference id, PNC rows by date+amount+description. Nothing is counted twice.
- **New exports:** only add the new file. Old files can stay (an unchanged file is skipped instantly) or be deleted; deleting a file does **not** remove its transactions from the DB. Keeping them is a handy backup.
- **Reconcile:** just run `fin run` (or wait for the scheduler). It imports any new/changed CSV, syncs Gmail, parses, categorizes and reconciles email alerts against the CSV rows. `fin import csv` + `fin categorize` does the same without the Gmail step.
- **After a big import:** run `fin review` to categorize new merchants (one-time), and `fin recurring` to see subscriptions over the longer history.
- If an older export has a different column layout, `fin import csv` stops with "no CSV parser matches header". Send me that header and I'll add it.

## 1b. What changed later on 2026-12-01
- **Amex "Large Purchase Approved"** parser (amex_email v2): purchases now show up live, within minutes. The amount may be a pre-authorization; reconcile allows for that.
- **PNC "preauthorized payment ... deducted"** parser (pnc_email v2): your Amex autopay (`AMEX EPAYMENT`) is a Transfer on both sides, never spend.
- **Zelle answers applied** (rules in `data/rules.yaml`): the rent payee is Rent/Housing, and the friend who orders things for you is Shared Expenses.
- **`fin emails list|show`**: browse synced alert emails and see how each was handled (parsed / ignored / QUARANTINED).
- Real data: 27 emails → 16 parsed, 11 ignored, 0 quarantined.

**Adding email examples:** nothing to download. Any alert your Gmail filter puts in `personal_finance/alerts` is pulled by `fin sync gmail` (or the scheduler) into the local DB. To look at them:
```bash
fin sync gmail
fin emails list --sender americanexpress     # or --subject "Large Purchase"
fin emails show <message_id>                 # text body; add --html for the raw HTML
```
A new alert type no parser knows shows up in `fin review` as `no_parser:amex` / `no_parser:pnc`. Ask Claude Code to "add the parser for the quarantined <type> alert"; it builds it from the synced email plus a redacted fixture.

## 1a. What changed on 2026-12-01
1. **Gmail label** is configurable: default `personal_finance/alerts`, override with `FIN_GMAIL_LABEL` or `gmail_label:` in `data/config.yaml` (env wins).
2. **Sync:** `fin sync gmail --since 2026-10-01` pulled 24 emails (the label holds 1,276 in total; the rest are older). A second run adds 0.
3. **Email parsers** built from those real emails (redacted fixtures in `tests/fixtures/emails/`):
   - PNC deposit credited → credit (payroll → Income, Venmo → Shared Expenses, Apple Cash → Transfers)
   - PNC Zelle sent → debit, merchant = recipient
   - Amex "We've received your payment" → Transfers (card payment, never spend)
   - 11 non-transaction emails (statements, reminders, terms, new device, profile changed, Plaid linking, low balance, Dunkin' benefit notice) → `ignored`, not quarantined
   - Result: 24 emails → **13 parsed, 11 ignored, 0 quarantined**. 10 of the 13 matched their CSV rows; the other 3 are newer than your latest CSVs (PNC 11/23, Amex 11/29) and stay `provisional` until the next export.
4. **Categorization:**
   - New **Laundry** category; your laundry service has a rule in `data/rules.yaml` (6 charges, $240.04).
   - **Zelle is no longer guessed.** Each recipient stays Uncategorized until you tell me what it is (rent already has a rule).
   - **Merchant names:** Amex descriptions are fixed width (20-char merchant, 20-char city, 2-char state), so the merchant field is now sliced exactly. `AplPay`/`TST*`/`SP` prefixes, store numbers, phone numbers and glued cities are gone, and Amex-truncated chain names are restored (e.g. `Morton Williams`, `Whole Foods`). The Amex CSV parser is v2, and re-importing upgraded the 236 existing rows in place with no duplicates.

**Your Zelle recipients** are listed in `data/review/zelle_recipients.md`. That file is gitignored because it names a private person, so it isn't in this doc. There are 2 so far: the rent payee (already a rule) and one person (1 payment, $133.00 on 2026-11-19). Tell me what each one is.

Results on your real data (in your local `data/fin.db`, never committed):
- Both CSVs import with row counts and net totals matching to the cent: Amex 236 rows, PNC 24 posted plus 2 pending skipped. A re-run adds 0 rows.
- 96.7% of the last 30 days is categorized with no LLM and no personal rules.

## 2. How to test each feature

```bash
cd ~/personal/personal_finance
source .venv/bin/activate          # or prefix commands with .venv/bin/
```

**Gmail.** Setup is done (filter → `personal_finance/alerts`, Google Cloud, `fin auth gmail`).
```bash
fin sync gmail --since 2026-10-01  # expect "listed 24, new 0" now (already synced)
fin parse                          # expect: parsed 0, up to date 13, ignored 11, quarantined 0
fin categorize                     # ledger + categorize + reconcile
fin review --list                  # Quarantine: 0; Ignored: 11; then the items to review
fin report month                   # Laundry and Rent/Housing appear as categories
```
If the token is ever revoked or expired, `fin sync gmail` prints `Run fin auth gmail` and exits 2, with no stack trace.

**CSV and ledger**
```bash
fin import csv                     # drop new exports into data/imports/amex|pnc/ any time
fin categorize                     # rebuild ledger, apply rules, reconcile
fin report day | week | month      # optionally: --date 2026-11-15
fin transactions -n 20             # newest first; filters: --since, --category, --merchant, --status
fin budget set Dining 400
fin budget list
fin categories                     # list the categories you can assign
fin categories --add Investments --not-spend   # create one (or type +Name inside fin review)
fin review                         # fix categories (name or prefix, ? = list); "y" saves a rule and applies it right away
fin reconcile                      # also runs inside categorize/run; a second run is a no-op
```

**Pipeline and scheduler (macOS)**
```bash
fin run                            # should now report "ok" (Gmail authorized)
fin schedule install               # writes ~/Library/LaunchAgents/com.fin.*.plist and loads them
fin schedule status                # installed agents + last 5 runs
tail -f data/logs/com.fin.run.log
fin schedule uninstall
```

**Briefs**
```bash
fin brief daily                    # yesterday + month to date + unusual items → data/reports/
fin brief weekly
```

**MCP server (register it once)**
```bash
claude mcp add fin --scope user -e FIN_HOME="$PWD" -- "$PWD/.venv/bin/fin-mcp"
```
For Claude Desktop, add this to `~/Library/Application Support/Claude/claude_desktop_config.json`:
```json
{ "mcpServers": { "fin": { "command": "/Users/joshhannon/personal/personal_finance/.venv/bin/fin-mcp",
                           "env": { "FIN_HOME": "/Users/joshhannon/personal/personal_finance" } } } }
```
Then ask, for example: "How much did I spend on dining this week vs last?"

**Claude fallbacks (optional; needs `ANTHROPIC_API_KEY` or `ant auth login`)**
```bash
fin categorize --llm               # still-Uncategorized rows → category, needs_review=1
fin parse --llm-fallback           # quarantined PNC/Amex alerts → provisional txns, needs_review=1
fin review                         # confirm; confirming offers to save a rule
```
The model defaults to `claude-opus-5-5`. Override it with `FIN_LLM_MODEL`, e.g. `claude-haiku-5-5` for cost. Long digit runs in email bodies are masked to their last 4 digits before sending.

**What to check after this update**
1. `fin review --list` shows `Quarantine: 0 total` and `Ignored (non-transaction notices): 11`.
2. `fin report month --date 2026-11-15`: merchant names in "Largest purchases" look clean; Laundry is its own category; the Zelle to the one person shows as Uncategorized.
3. Answer the two Zelle questions (see section 1a). I'll turn the answers into rules.
4. When a new alert type arrives (Amex Large Purchase, a PNC withdrawal/payment/transfer), it shows in `fin review` as `no_parser:amex` / `no_parser:pnc`. Then ask Claude Code: "Add the parser for the quarantined <type> alert". Parsers are built from the emails already in `raw_emails`; no download needed.

## 3. Acceptance criteria

| Phase | Criterion | Status |
|---|---|---|
| 1 | Import loads both files; second run adds 0; counts and net totals match | ✅ real data + `test_phase1_csv.py` |
| 1 | Second sync adds 0 rows | ✅ mocked + real (24 → 0 new) |
| 1 | `--since` backfills 90 days | ✅ mocked + real (`--since 2026-10-01`) |
| 1 | Expired/revoked token → clear message | ✅ `test_revoked_token…`, `test_cli_sync_without_token…` |
| 1 | No network in tests | ✅ Gmail and Claude clients are fakes |
| 2 | Every fixture parses to the expected `AlertTransaction` | ✅ PNC deposit ×2, Zelle sent, Amex payment (redacted) + ignored-notice fixtures |
| 2 | Unknown sender → quarantine, exit 0 | ✅ |
| 2 | `PARSER_VERSION` bump reprocesses without duplicates | ✅ |
| 3 | Card payment never counted twice (Transfer) | ✅ |
| 3 | Report on a seeded DB matches hand-computed totals | ✅ |
| 3 | ≥80% of real last-30-day txns categorized without LLM | ✅ 96.7% |
| 4 | Reconciling twice is a no-op | ✅ synthetic + real CSVs |
| 4 | Totals after reconcile = CSV net, to the cent | ✅ synthetic + real CSVs (no statements available) |
| 5 | 12h+ sleep → catch up, no gaps, no dupes | ✅ simulated 14h gap incl. late-delivered mail. Real launchd behaviour **needs you** (`fin schedule install`). |
| 6 | MCP tools correct on seeded DB | ✅ plus a stdio smoke test against your real DB |
| 6 | No tool can write or delete | ✅ only 5 read tools; DB opened `mode=ro` + `query_only` (write attempts raise) |

## 4. Still needs you (from SETUP_CHECKLIST.md)
- [x] PNC email samples (parsers built from synced emails; withdrawal/payment/transfer still unseen)
- [x] Gmail filter: PNC and Amex alert senders → label `personal_finance/alerts`
- [x] Google Cloud: project, Gmail API, OAuth consent screen (External, **In production**), Desktop OAuth client → `secrets/gmail_client.json`
- [x] `fin auth gmail`
- [ ] `fin schedule install` (macOS launchd). See section 0.
- [x] Amex "Large Purchase" alert: parser built from your real alerts (2026-12-01).
- [ ] Optional: register the MCP server (section 2); set an Anthropic key for the LLM fallbacks

## 5. How money flows are categorized (your decisions, 2026-11-30 / 12-01)
| Flow | Category | Counts as spend? |
|---|---|---|
| Zelle to your building's management company (rent) | Rent/Housing | yes. Personal rule in `data/rules.yaml` (gitignored, not in the repo) |
| Zelle to the friend who orders things for you | Shared Expenses (rule) | yes |
| Other / new Zelle recipients | **Uncategorized until you say** (one rule per recipient) | yes while Uncategorized |
| Venmo / Cash App, sent | Shared Expenses | yes (splitting restaurants, bars, concerts… with friends) |
| Venmo received (incl. Venmo cashout and Venmo ACH deposits) | Shared Expenses | reduces spend (friends paying you back) |
| Laundry service | Laundry | yes (personal rule in `data/rules.yaml`) |
| Gym membership via the work perks portal | Health/Fitness | yes (rule) |
| Google Cloud (CSV `GOOGLE*CLOUD`, alerts `GOOGLE SERVICES`) | Subscriptions | yes (rule) |
| Dispensary near the apartment | Cannabis (new category) | yes (rule) |
| Bar / mini golf | Bars/Nightlife | yes (rule) |
| Lunch at an office-building cafeteria | Dining | yes (rule) |
| Apple Cash → checking (Apple Card cash back) | Transfers | no |
| Card payments (Amex, Apple Card, Discover…), both sides | Transfers | no |
| Loan payments (PNC "Loans") | Loan Payments | yes, its own category and budgetable (`fin budget set "Loan Payments" 230`) |
| Paychecks / deposits | Income | no |

Shared Expenses is net: if you pay a $120 dinner on Amex (Dining $120) and two friends Venmo you
$80, Dining shows $120 and Shared Expenses shows -$80, so total spend is your real $40. To
move a specific P2P payment to a real category instead, fix it in `fin review` (or add a rule).
`rules.example.yaml` shows the rule format.

**Rent belongs to the month after it's paid.** Rent/Housing counts toward the month of
(payment date + 15 days), reported on the 1st of that month: paid 10/31 (posted 11/02) →
November; paid 11/30 → December. Largest-purchase lists still show the actual payment date.
October currently shows no rent because its payment (around 9/30) predates the exports; importing
last year's CSVs fixes that.

**Recurring charges:** `fin recurring` lists repeating charges (monthly/quarterly/yearly, plus
strictly weekly ones) with typical amount, yearly cost and next expected date. Cancellable ones
come first; rent, loans and utilities are listed separately as obligations. A charge seen only
twice must have a fixed amount or be a bill-like category, so two similar dinners don't count.
Claude can ask the same thing through the MCP tool `recurring_charges`. It gets more accurate
with more history.

## 6. Open questions
1. **New categories:** `Cash` (ATM withdrawals, counted as spend), `Shared Expenses`, `Laundry` and `Cannabis` were added to the starter list.
2. **Amex "Restaurant-Bar & Café"** maps to Dining. Coffee shops still go to Coffee through the merchant map.
3. **0 uncategorized rows** as of 2026-12-01. New unknown merchants will show up in `fin review`.
4. **Stale rule:** "10 days after statement close" is approximated as 10 days before the newest CSV date imported for that institution, because there are no statement dates. That's fine as long as you drop CSVs regularly.
5. **Claude refusal fallback** (`fallbacks` parameter) is not enabled on the LLM calls. A refused request is simply skipped (left Uncategorized / quarantined).
6. **Account hints:** neither CSV carries card or account digits. If you add a second Amex or PNC account, set `account_hints` per import folder in `data/config.yaml`.
7. **Amex truncates merchant names at 20 characters** (13 after `AplPay `). Known chains are restored, but other names stay truncated (e.g. "The Penny Farth"). Tell me if you want specific ones expanded.
8. **Your goal prompt mentioned "existing bronze tables / CSV importer schemas":** none existed, so there was nothing to preserve. Everything was built fresh through migrations.
9. **Rent rule and email alerts:** confirmed. The rent rule matches both the CSV row and the PNC Zelle email alert.
10. **Dunkin' benefit emails are ignored.** They only announce a credit; the statement credit itself arrives in the Amex CSV (and reduces Coffee).
11. **PNC low-balance alerts are ignored.** They're informational, not transactions. Tell me if you'd rather they surface somewhere, e.g. in the daily brief.
12. **Historical mail:** only mail since 2026-10-01 is synced. `fin sync gmail --since 2025-12-01` would pull about 178 more; an earlier date pulls up to all 1,276. Older alerts may surface other alert types to build parsers from.
13. **Recurring-charge detection** (find subscriptions you could cancel) isn't built yet. It's in PLAN.md's "Later ideas". It needs a few months of data to be reliable; with 60 days it can flag monthly charges seen twice.
14. **`fin recurring` refinements (later):** drop inactive items (expected date missed by more than one cycle, e.g. a charge last seen in June); only split a merchant by price for bill-like categories, so two identical coffee/Chipotle orders aren't "subscriptions"; and require 3+ occurrences outside bill-like categories.
