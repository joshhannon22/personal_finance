# Roadmap

Where the project stands and what could come next. Update this file when an item ships (move it
to "Done") or when new ideas come up. Status: 🟢 next up · 🟡 planned · ⚪ idea.

**Goal context (Dec 2026):** pay off the Amex Pay Over Time balance (stop the ~$80/month
interest), then shift to saving and investing. Prioritize work that serves that goal.

---

## Current state (2026-12-04)
- Gmail alerts (PNC, Amex) + CSV exports sync every 30 min (launchd); email alerts reconcile
  against posted CSV rows; categorization ~100% via rules → merchant map → bank category → AI.
- Budgets set for 19 categories; daily (7:30) and weekly (Sun 18:00) briefs in `data/reports/`.
- Skills: `/categorize` `/budget-setup` `/monthly-review` `/subscriptions` `/import-check`
  `/add-parser` `/add-institution`. Read-only MCP server `fin-mcp`.
- Leak guard git hooks block personal data in commits.

## Open small items
- [ ] Finish the 3 practice transactions in `/categorize`.
- [ ] Rule so Amex statement credits (Resy, Dining) count against **Dining**, not Fees
      (currently filed under Fees via Amex's own category).
- [x] Merge `feature/gmail-pipeline` into `main` (done 2026-12-04, fast-forward).
- [ ] Register the MCP server with Claude Code / Desktop (HANDOFF §2).
- [ ] Delete `data/rules.yaml.bak` once rules look right.

---

## Planned (already agreed)
| | Item | Notes |
|---|---|---|
| 🟢 | **`fin backup`** | Nightly dated copy of `data/fin.db` + `data/rules.yaml` (keep N). Manual categories, rules, budgets and decisions exist only there; raw CSV/Gmail are re-derivable, the curation isn't. Schedule with `fin run`. |
| 🟢 | **Budget "left" + "per day" columns** | `fin budget list` / brief: "$923 left · ~$34/day for 27 days". |
| 🟡 | **Add Apple Card, Discover, Fidelity** | `/add-institution` for each, then re-run `/budget-setup`. Fidelity transfers pair with PNC "MONEYLINE" debits (Investments, not spend). |
| 🟡 | **Event-driven sync** | Gmail `users.watch` → Pub/Sub → always-on receiver (cloud function) → `fin run`. Replaces 30-min polling (~1 s/run today, so no urgency). |
| 🟡 | **AI categorization API mode cutover** | Already built, off (`llm_autocategorize: true` in `data/config.yaml` + API key; Haiku by default). Turn on together with event-driven sync. |
| 🟡 | **`fin recurring` refinements** | Drop inactive items (expected date missed by >1 cycle); only split a merchant by price for bill-like categories; require 3+ occurrences outside bill-like categories (cuts "two identical coffees" noise). |
| 🟡 | **New alert parsers** | PNC withdrawal / transfer alerts once they first arrive (they quarantine as `no_parser:pnc`) → `/add-parser`. |
| 🟡 | **Rewards / credits value report** | Total "Points for…" redemptions and statement credits per month without distorting spend. |
| 🟡 | **Local dashboard** | Charts of daily spend, budget pace, category trends. |
| 🟡 | **Cloud move (Azure)** | Function on a timer/event trigger, Key Vault for secrets, DB in Azure SQL or Blob-hosted SQLite, infra via the Terraform framework (PLAN Phase 5.3). |

---

## Ideas

### Debt payoff → saving (highest value for the current goal)
| | Idea | What it does |
|---|---|---|
| ⚪ | **Debt payoff tracker** | Account balances (statement import or `fin balance set amex <amount>`) → payoff date, interest paid/saved, progress in the brief. With multiple cards: avalanche (highest APR first) vs snowball (smallest balance first) comparison. |
| ⚪ | **Savings rate** | Per month: income − spend − debt payments = available to save/invest; trend in `/monthly-review`. Fidelity transfers count as invested. |
| ⚪ | **Cash-flow forecast** | Upcoming bills (rent, loan, subscriptions from `fin recurring`) vs checking balance; warn before a low balance happens. |
| ⚪ | **Amex Gold credits tracker** | Monthly used/unused credits (Dining, Resy, Dunkin', Uber Cash); annual fee vs credits actually used; reminder before a credit expires unused. |

### AI integration
| | Idea | What it does |
|---|---|---|
| ⚪ | **Order itemizing** | Parse Amazon / Uber / other order-confirmation emails so "Amazon $108.86" shows what was bought (Amazon is the most opaque category). |
| ⚪ | **Anomaly alerts** | Duplicate charges, unusual amounts for a merchant, new merchants over $X, price increases, charges after a cancel decision → push notification, not just the brief. |
| ⚪ | **Weekly AI coaching note** | Short, specific paragraph in the Sunday brief (generated via the Claude subscription, read-only). |
| ⚪ | **Shared-expense matching** | Link a friend's Venmo/Zelle payback to the purchase it covered, so a category shows Josh's true share. |
| ⚪ | **Merchant enrichment cache** | Ask the model once per new merchant for business type; reuse for categorization and reports. |

### Skills
| | Idea | What it does |
|---|---|---|
| ⚪ | `/payoff-plan` | Build and update the debt payoff plan interactively (balances, APRs, monthly amount). |
| ⚪ | `/trip` | Tag a date range ("Japan, Oct 3–17") and see the trip's true cost across all cards. |
| ⚪ | `/year-in-review` | December recap: totals, trends, biggest changes, subscriptions added/dropped, savings rate. |
| ⚪ | `/tax-prep` | Gather tax-relevant transactions (Taxes, charitable, medical) and summaries at tax time. |

### Core functionality
| | Idea | What it does |
|---|---|---|
| ⚪ | Annual / rollover budgets | For lumpy categories (Travel, Gifts, Personal Care, annual card fee); unused budget can roll forward. |
| ⚪ | Split transactions | One charge across categories (e.g. a warehouse-store run: Groceries + Shopping). |
| ⚪ | Notifications | Push the daily brief and alerts to the phone (macOS notification, email to self, or iMessage). |
| ⚪ | ATM description normalization | ATM withdrawals keep machine IDs/locations in the merchant name; normalize to "ATM withdrawal". |
| ⚪ | Budgets by pay period | Optional view aligned to paydays instead of calendar months. |

---

## Suggested order
1. `fin backup` (protects all curation work)
2. Budget left/per-day columns + Amex credits → Dining rule (daily-use quick wins)
3. Add Apple Card, Discover, Fidelity → debt payoff tracker → savings rate
4. Amex Gold credits tracker
5. Event-driven sync + AI API mode cutover; then cloud move

## Done
- 2026-12-04: Git workflow (branch per change, fast-forward main, hook blocks direct
  commits on main) and unpushed-commit reminder (daily brief, `fin status`, Claude).
- 2026-11-30 → 12-04: Phases 1–6 (CSV + Gmail ingestion, PNC/Amex parsers, ledger,
  categorization, reconcile, budgets, reports, briefs, scheduler, MCP), Laundry / Cannabis /
  Shared Expenses / Investments / Taxes categories, rent-period shift, `fin recurring`,
  `fin transactions`, `fin emails`, runtime categories, `/categorize` (+ API mode, off),
  six more skills, leak guard, fixed-bill budget pace.
