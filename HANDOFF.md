# HANDOFF

Branch `feature/gmail-pipeline`, one commit per phase, nothing pushed.
`pytest -q`: 74 passed. `ruff check`, `ruff format --check` and `mypy --strict` are clean.

## 1. What was built

| Phase | What you get |
|---|---|
| 1 | `src/fin` package, Typer CLI, SQLite + numbered `migrations/`, Amex/PNC CSV import (bronze `raw_csv_rows` → silver `csv_transactions`), Gmail read-only OAuth (macOS Keychain, falls back to a 0600 file), `fin sync gmail` with a 2-day watermark overlap. |
| 2 | Email parser registry, `fin parse`, `parse_quarantine`, 15-minute duplicate-alert window, `.eml` loader and golden-fixture harness, `docs/institutions.md`. **No PNC/Amex email parser yet: there are no real samples.** Their emails quarantine as `no_parser:pnc` / `no_parser:amex`. |
| 3 | Unified `transactions` ledger, merchant normalization, categorization (your `data/rules.yaml` → built-in merchant map → bank CSV category), gold views, `fin report`, `fin budget`, `fin review`. |
| 4 | `fin reconcile`: email alerts are matched to posted CSV rows (±3 days, tip and pre-auth tolerances, fuzzy merchant match), with stale detection. |
| 5 | `fin run` (every step isolated, with `run_log`) and `fin schedule install` (launchd: `fin run` every 30 min, plus daily and weekly briefs). |
| 6 | Read-only MCP server `fin-mcp` with 5 tools. Opt-in Claude fallbacks: `fin categorize --llm` and `fin parse --llm-fallback`. `fin brief daily|weekly`. |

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
fin auth gmail                     # browser login; approve the read-only scope
fin sync gmail --since 2026-09-01  # backfill from label personal_finance/alerts (FIN_GMAIL_LABEL overrides)
fin sync gmail                     # run again: should say "new 0"
fin parse                          # PNC/Amex mail will show as quarantined (expected, no parsers yet)
fin review --list                  # quarantine reasons + review items
```
If the token is ever revoked or expired, `fin sync gmail` prints `Run fin auth gmail` and exits 2, with no stack trace.

**CSV and ledger**
```bash
fin import csv                     # drop new exports into data/imports/amex|pnc/ any time
fin categorize                     # rebuild ledger, apply rules, reconcile
fin report day | week | month      # optionally: --date 2026-11-15
fin budget set Dining 400
fin budget list
fin review                         # fix categories; say "y" to save a rule to data/rules.yaml
fin reconcile                      # also runs inside categorize/run; a second run is a no-op
```

**Pipeline and scheduler (macOS)**
```bash
fin run                            # status "partial" until Gmail is authorized; CSV parts still run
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

**Adding the email parsers once you have samples**
Save one `.eml` per alert type into `data/samples/emails/pnc/` (and later `amex/`), then ask Claude Code:
"Add the PNC email parser from the samples in data/samples/emails/pnc/". It will write
`src/fin/parsers/email/pnc.py`, redacted fixtures in `tests/fixtures/emails/pnc/`, and golden tests.

## 3. Acceptance criteria

| Phase | Criterion | Status |
|---|---|---|
| 1 | Import loads both files; second run adds 0; counts and net totals match | ✅ real data + `test_phase1_csv.py` |
| 1 | Second sync adds 0 rows | ✅ mocked (`test_sync_twice_adds_zero`). Real run **needs you** (`fin auth gmail`). |
| 1 | `--since` backfills 90 days | ✅ mocked. Real run **needs you**. |
| 1 | Expired/revoked token → clear message | ✅ `test_revoked_token…`, `test_cli_sync_without_token…` |
| 1 | No network in tests | ✅ Gmail and Claude clients are fakes |
| 2 | Every fixture parses to the expected `AlertTransaction` | ⚠️ Harness proven on a synthetic fixture. **Real PNC/Amex fixtures need your `.eml` samples.** |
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
- [ ] **PNC email samples** → `data/samples/emails/pnc/` (one per alert type: withdrawal, payment, transfer, deposit)
- [x] Gmail filter: PNC and Amex alert senders → label `personal_finance/alerts`
- [x] Google Cloud: project, Gmail API, OAuth consent screen (External, **In production**), Desktop OAuth client → `secrets/gmail_client.json`
- [x] `fin auth gmail`
- [ ] `fin schedule install` (macOS launchd)
- [ ] Amex "Large Purchase" sample → `data/samples/emails/amex/`
- [ ] Optional: register the MCP server (section 2); set an Anthropic key for the LLM fallbacks

## 5. How money flows are categorized (your decisions, 2026-11-30)
| Flow | Category | Counts as spend? |
|---|---|---|
| Zelle to your building's management company (rent) | Rent/Housing | yes. Personal rule in `data/rules.yaml` (gitignored, not in the repo) |
| Other Zelle / Venmo / Cash App, sent | Shared Expenses | yes (splitting restaurants, bars, concerts… with friends) |
| Zelle / Venmo received (incl. Venmo cashout) | Shared Expenses | reduces spend (friends paying you back) |
| Apple Cash → checking (Apple Card cash back) | Transfers | no |
| Card payments (Amex, Apple Card, Discover…), both sides | Transfers | no |
| Loan payments (PNC "Loans") | Loan Payments | yes, its own category and budgetable (`fin budget set "Loan Payments" 230`) |
| Paychecks / deposits | Income | no |

Shared Expenses is net: if you pay a $120 dinner on Amex (Dining $120) and two friends Venmo you
$80, Dining shows $120 and Shared Expenses shows -$80, so total spend is your real $40. To
move a specific P2P payment to a real category instead, fix it in `fin review` (or add a rule).
`rules.example.yaml` shows the rule format.

**Note on month-over-month numbers:** the current PNC export starts 2026-10-02, so October's
rent isn't in the data. November therefore shows "+73% vs prior". This evens out once an
export covering the 1st of each month is imported.

## 6. Open questions
1. **New categories:** `Cash` (ATM withdrawals, counted as spend) and `Shared Expenses` were added to the starter list.
2. **Amex "Restaurant-Bar & Café"** maps to Dining. Coffee shops still go to Coffee through the merchant map.
3. **14 all-time uncategorized rows** are Amex `Business Services-Other Services` / `Other-Miscellaneous` and one PNC `Other Expenses`. Run `fin review` once to turn them into rules.
4. **Stale rule:** "10 days after statement close" is approximated as 10 days before the newest CSV date imported for that institution, because there are no statement dates. That's fine as long as you drop CSVs regularly.
5. **Claude refusal fallback** (`fallbacks` parameter) is not enabled on the LLM calls. A refused request is simply skipped (left Uncategorized / quarantined).
6. **Account hints:** neither CSV carries card or account digits. If you add a second Amex or PNC account, set `account_hints` per import folder in `data/config.yaml`.
7. **Merchant normalization of Amex descriptions** is heuristic. Amex sometimes glues the city onto the merchant. Top-merchant names may look slightly off; reconcile uses fuzzy matching, so it isn't affected.
8. **Your goal prompt mentioned "existing bronze tables / CSV importer schemas":** none existed, so there was nothing to preserve. Everything was built fresh through migrations.
9. **Rent rule and email alerts:** the rent rule in `data/rules.yaml` is written loosely (abbreviated or spelled-out street, "Associates" truncated) so a future PNC Zelle email alert should also match. Confirm once the PNC parser exists.
