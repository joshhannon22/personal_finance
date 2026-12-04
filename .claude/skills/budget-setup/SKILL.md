---
name: budget-setup
description: Propose monthly budgets per category from Josh's recent spending and set the ones he accepts. Use when Josh types /budget-setup.
argument-hint: "[months of history, default 3]"
disable-model-invocation: true
allowed-tools: Bash(.venv/bin/fin budget *)
---

# /budget-setup: monthly budgets from real history

Help Josh set (or revise) monthly budgets. Everything goes through the `fin` CLI in this repo;
never edit `data/` or the database directly.

## 1. Load the numbers
```bash
.venv/bin/fin budget suggest --json --months 3
```
(If Josh passed a number after `/budget-setup`, use it for `--months`: `$ARGUMENTS`.)

Each item has: `category`, `months` (spend per month), `average`, `median`, `low`, `high`,
`current_budget` (null if none), `suggested`, `lean`, `generous`, and a `note`.

Open with a compact table (category, the monthly amounts, average, current budget, suggested)
and one line explaining the logic: *suggested = a typical month plus ~10%, rounded; fixed bills
(rent, loans) use the usual amount; lean = typical month; generous = the highest month.*

## 2. Ask category by category (biggest first)
Use AskUserQuestion for each category. Put everything in the question text (Josh may see only
the dialog): the monthly amounts, average, current budget if any, the note, and one sentence of
your own read (e.g. "October was high because of a one-off $480 jacket").

Header: the category name (≤12 chars). Options:
1. `$<suggested>/month (Recommended)`
2. `$<lean>/month (lean)`, but only if it differs from suggested
3. `$<generous>/month (generous)`, but only if it differs from both
4. `Skip (no budget)`

Josh can pick "Other" and type any amount. Treat bare numbers as dollars ("850" → 850).

Skip asking about categories whose note says "lumpy" unless Josh already has a budget for them.
Mention them at the end instead ("Gifts and Personal Care are irregular, so I left them
unbudgeted").

## 3. Apply each answer immediately
```bash
.venv/bin/fin budget set "<Category>" <amount>
```
On Skip, do nothing (an existing budget stays as it is).

## 4. Wrap up
```bash
.venv/bin/fin budget list
```
Show the result, the total monthly budget, and the total versus average monthly spend. Remind
Josh that the daily brief and `fin report month` now show pace (">1.0x" means spending faster
than the month is passing). He can re-run `/budget-setup` any time.
