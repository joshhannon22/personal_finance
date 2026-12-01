# PLAN.md — Gmail-driven spending pipeline

**Goal:** Every purchase shows up in my ledger within minutes to hours, categorized automatically, with daily, weekly and monthly spend summaries and budget status. Claude can read and report on it. No manual steps except a monthly CSV drop for reconciliation.

**Approach:** Bank and card purchase-alert emails → Gmail API → existing medallion pipeline. Monthly statement CSVs stay as the source of truth that corrects and completes the email data.

---

## Known limits of email-only data (design around these)
| Limit | Mitigation |
|---|---|
| Some issuers have a minimum alert amount. Older reports say Amex's was $10. | Monthly CSV reconcile fills in small purchases. Reports show an "unreconciled / estimated" note. |
| Alert amount is the *authorization* (e.g. restaurant before tip, gas pre-auth). | Reconcile against the posted CSV amount with a tolerance (see Phase 4). |
| Refunds, credits, fees and interest often get no alert. | They come from the CSV. |
| Duplicate alerts for one purchase (e.g. Amex "card not present" plus purchase alert). | Dedupe key: account + amount + normalized merchant within a 15-minute window. |
| Email formats change without notice. | Parser versioning, quarantine, and a `fin review` check that flags a spike in quarantined emails. |
| Some alerts omit the merchant. | Store `merchant_raw = NULL`. Categorize as `Uncategorized` until reconcile fills it in. |

---

## Phase 0 — Prerequisites (Josh does these by hand; Claude Code provides the checklist)
1. **Turn on purchase alerts by email** at every card and bank, with the lowest threshold each allows:
   - Amex: Account Services → Alerts → purchase or large-purchase alert at minimum amount, plus "card not present" alerts.
   - PNC: debit card purchase / transaction alerts.
   - Each other credit card: "transaction over $X" alert set to $0 or the minimum.
2. **Gmail filter**: for each alert sender address, Skip Inbox (optional) and apply the label `finance/alerts`. The pipeline reads only this label.
3. **Google Cloud setup**:
   - Create a project and enable the Gmail API.
   - OAuth consent screen: user type External, add yourself as a test user, then **set publishing status to "In production"**. In Testing status, refresh tokens expire after 7 days and the daily job breaks every week. You can skip verification for personal use; you'll click through the "unverified app" warning once.
   - Create an OAuth client of type **Desktop app**. Download the JSON to `secrets/gmail_client.json`, which is gitignored.
4. Collect one sample alert email per institution and alert type (purchase, card-not-present, refund if there is one). These become fixtures in Phase 2.

**Done when:** alerts are on for every account, the label is collecting emails, and the client JSON exists.

---

## Phase 1 — Repo survey and Gmail ingestion to bronze
1. Survey the existing repo: models, DB layer, CLI, how the CSV importers write bronze and silver. Write a short `docs/architecture.md` describing what exists and where the new pieces plug in.
2. `fin auth gmail`: installed-app OAuth flow with scope `https://www.googleapis.com/auth/gmail.readonly`. Store the refresh token with `keyring`, falling back to `secrets/gmail_token.json` with 600 permissions.
3. `fin sync gmail [--since YYYY-MM-DD]`:
   - Query `label:finance/alerts after:<watermark>`, then page through `users.messages.list`.
   - Skip IDs already in bronze. Fetch with `format=full`. Extract headers, `text/plain` body (fall back to HTML converted to text), and keep the raw HTML too.
   - Insert into `raw_emails`.
   - Move the watermark to the newest `internalDate` minus a 2-day overlap. The overlap is safe because inserts are idempotent.
4. Table `raw_emails`: `message_id PK, thread_id, from_addr, subject, received_at (UTC), body_text, body_html, label, content_sha256, ingested_at`.
5. Table `sync_state`: `source PK, watermark, last_run_at, last_status, last_error`.

**Acceptance criteria**
- Running sync twice in a row adds 0 rows the second time.
- `--since` backfills history (test with 90 days).
- An expired or revoked token gives a clear "run `fin auth gmail`" message, not a stack trace.
- Unit tests mock the Gmail client. No network calls in tests.

---

## Phase 2 — Parsers to silver
1. Pydantic model `AlertTransaction`:
   `source_message_id, institution, account_hint (last 4–5, nullable), merchant_raw (nullable), amount: Decimal, currency='USD', direction: debit|credit, alert_type: purchase|card_not_present|refund|payment|other, occurred_at (from email body if present, else received_at), parser_name, parser_version, parsed_at`.
2. `parsers/` package with a registry. One module per institution: `amex.py`, `pnc.py`, and one per other card. Match on sender plus a subject regex. Parse with regex or BeautifulSoup against the fixture formats.
3. `fin parse`: processes bronze rows that have no silver row for the current parser version. A successful parse goes to `alert_transactions`. No match or an exception goes to `parse_quarantine (message_id, reason, from_addr, subject, created_at)`.
4. **Dedupe** inside `alert_transactions`, using the 15-minute window rule above, before rows feed the unified ledger.
5. Fixtures in `tests/fixtures/emails/<institution>/*.eml` (redacted), with one golden-output test per fixture.
6. `docs/institutions.md` lists each institution's sender, alert types, which fields are present, and the minimum threshold.

**Acceptance criteria**
- Every fixture parses to its expected `AlertTransaction`.
- An unknown sender in the label ends up in quarantine, and the run still exits 0.
- Bumping `PARSER_VERSION` and re-running `fin parse` reprocesses that institution's emails without duplicating ledger rows.

---

## Phase 3 — Unified ledger, categorization, gold reports
1. Table `transactions` (silver, unified): `txn_id, source (email|csv), source_ref, institution, account_hint, posted_date, occurred_at, merchant_raw, merchant_normalized, amount, direction, category, category_source (rule|map|llm|manual), status (provisional|posted|email_only_stale), needs_review`.
2. **Merchant normalization**: strip processor prefixes (`SQ *`, `TST*`, `PAYPAL *`, store numbers, city/state suffixes) into `merchant_normalized`.
3. **Categorization**:
   - `rules.yaml` holds ordered rules (`match: {merchant_regex | institution | amount_range}` → `category`). User rules always win.
   - A starter category list: Groceries, Dining, Coffee, Bars/Nightlife, Transport, Rideshare, Travel, Shopping, Clothing, Subscriptions, Utilities, Rent/Housing, Health/Fitness, Entertainment, Personal Care, Gifts, Fees, Transfers (excluded from spend), Income (excluded), Uncategorized.
   - `fin review` lets Josh fix a category and offers to save the fix as a new rule.
4. **Gold**: views or tables for `daily_spend`, `spend_by_category(period)`, `budget_status` (`category, monthly_limit, spent_mtd, pct_used, pace = spent_mtd / (limit × day_of_month / days_in_month)`), and `top_merchants(period)`. Transfers, card payments and income are excluded from "spend".
5. `budgets` table plus `fin budget set|list`.
6. `fin report day|week|month` prints a compact summary: total, delta vs prior period, top 5 categories, budget lines over 100% pace, largest purchases, and the count of provisional/unreconciled items.

**Acceptance criteria**
- A credit-card payment from checking is never counted twice (once as a checking debit, once as a card credit). It's tagged as a Transfer.
- A report against a seeded test DB matches hand-computed totals.
- At least 80% of real transactions from the last 30 days are categorized by rules or the map with no LLM.

---

## Phase 4 — Monthly CSV reconciliation
1. `fin reconcile` matches each provisional email transaction to a posted CSV transaction when:
   - the institution and account_hint match,
   - the date is within ±3 days,
   - the amount matches exactly, **or** within +25% for Dining/Bars (tips) and ±$5 for gas/hotel pre-auths,
   - the merchant is a fuzzy match (rapidfuzz ≥ 80) or the email merchant is NULL.
2. On a match, the CSV row becomes the canonical `posted` row. The email row links to it (`matched_txn_id`) and leaves the spend totals. The category carries over from the email row if it was set manually.
3. CSV rows with no email match are inserted as `posted` (small purchases, refunds, fees).
4. Email rows still unmatched 10 days after the statement period closes become `email_only_stale` and are flagged in `fin review`. They could be declined authorizations or reversals.

**Acceptance criteria**
- Reconciling the same CSV twice is a no-op.
- Totals after reconciling equal the statement total for the period, to the cent.

---

## Phase 5 — Scheduling
1. `fin run` = sync gmail → parse → build ledger → categorize → refresh gold. It writes a run log and a `sync_state` row.
2. Schedule it every 30–60 minutes while the laptop is awake: launchd on macOS, Task Scheduler on Windows. Ask Josh which OS. The 2-day overlap and idempotent inserts cover sleep gaps.
3. *(Later, optional)* Move to an Azure Function on a timer trigger. Secrets go in Key Vault, the DB moves to Azure SQL or Blob-hosted SQLite, and infra is defined in Josh's Terraform framework. Not in scope until Phases 1–4 are stable.

**Acceptance criteria:** after the laptop wakes from 12+ hours of sleep, the next run catches up with no gaps and no duplicates.

---

## Phase 6 — Claude integration
1. **MCP server** (`fin_mcp/`, Python `mcp` SDK, stdio transport). It's **read-only**, querying gold and silver tables. Tools:
   - `spend_summary(period: day|week|month|custom, start?, end?)`
   - `list_transactions(start, end, category?, merchant?, min_amount?, status?)`
   - `budget_status(month?)`
   - `category_trend(category, months=6)`
   - `review_queue()`: quarantine, uncategorized and stale counts plus a sample
2. Register it with Claude Desktop and Claude Code so Josh can ask "how much did I spend on dining this week vs last?"
3. **LLM categorization fallback** (optional): for transactions still `Uncategorized` after rules, call the Claude API with merchant, amount, institution and the allowed category list, and request structured JSON output. Store the result with `category_source='llm', needs_review=1`. When Josh confirms an LLM category in `fin review`, suggest a rule for it.
4. **LLM parse fallback** (optional): for quarantined emails from a known financial sender, ask Claude to extract `AlertTransaction` fields as JSON, mark them `needs_review`, and use them as evidence for writing a real parser.
5. **Scheduled reports**: a daily morning summary (yesterday's spend, MTD vs budget, anything unusual) and a weekly Sunday recap, generated from the MCP tools or `fin report`.

**Acceptance criteria:** MCP tools return correct numbers against the seeded test DB, and the server has no tool that can write or delete.

---

## Later ideas (not scheduled)
- Subscription and recurring-charge detection (same merchant ±10% amount on a monthly cadence).
- Anomaly flags: a new merchant over $X, a category spike vs its 3-month average.
- A small local dashboard (charts of daily spend and budget pace).
- Investment/Fidelity balance snapshots from statement emails.