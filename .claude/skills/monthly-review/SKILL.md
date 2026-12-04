---
name: monthly-review
description: Month-end review of Josh's spending - data freshness, budget results, changes vs prior months, new merchants, price increases - written up as a short report. Use when Josh types /monthly-review.
argument-hint: "[YYYY-MM, default last month]"
disable-model-invocation: true
allowed-tools: Bash(.venv/bin/fin month-review *) Bash(.venv/bin/fin status *) Bash(.venv/bin/fin transactions *) Bash(.venv/bin/fin recurring *)
---

# /monthly-review: month-end check-in

Read-only analysis plus one report file. Never change categories, budgets or data here; point
Josh to the right command or skill instead.

## 1. Gather
```bash
.venv/bin/fin month-review --month <YYYY-MM>   # omit --month for last month; $ARGUMENTS if given
```
JSON fields: `month`, `complete`, `total_spend`, `last_month_total`, `categories` (spend,
last_month, avg_prior_3_months, budget, pct_of_budget), `largest`, `new_merchants`,
`recurring_price_increases`, `open_items`, and `data` (CSV freshness per bank, last run, counts).

If you need detail on something specific, drill in with `.venv/bin/fin transactions --since ...
--category ...` (read-only).

## 2. Check the data first
Before any conclusions, say whether the month is trustworthy:
- `data.csv.<bank>.latest_date` should be on/after the month's last day. If not, say the
  numbers are provisional and ask Josh to drop fresh exports into `data/imports/<bank>/`
  (then `fin run`), or run `/import-check`.
- `open_items`: unreconciled email-only items, uncategorized (suggest `/categorize`), stale.
- `complete: false` means the month isn't over yet; say "so far".

## 3. Write the review (keep it short and concrete)
1. **Headline**: total spend vs last month and vs the 3-month average, in one sentence.
2. **Budgets**: categories over budget (pct > 100) and close to it. If no budgets exist,
   suggest `/budget-setup`.
3. **What moved**: the 2-4 categories with the biggest change vs their 3-month average, each
   with the likely reason (use `largest` and drill-downs; name merchants and amounts).
4. **New merchants** worth noticing (skip trivial ones).
5. **Recurring**: price increases, and anything to look at with `/subscriptions`.
6. **One suggestion** for next month, specific and actionable.

Use dollar amounts, not just percentages. No moralizing.

## 4. Save it
Write the review as Markdown to `data/reports/<YYYY-MM>-review.md` (gitignored; overwrite if it
exists), show it to Josh, and mention the path.
