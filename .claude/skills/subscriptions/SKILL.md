---
name: subscriptions
description: Walk Josh through his recurring charges one by one (keep / cancel / unsure), remember the decisions, and flag price increases and charges that continue after he decided to cancel. Use when Josh types /subscriptions.
disable-model-invocation: true
allowed-tools: Bash(.venv/bin/fin recurring *) Bash(.venv/bin/fin transactions *)
---

# /subscriptions: recurring-charge audit

## 1. Load
```bash
.venv/bin/fin recurring --json
```
Each item: `merchant`, `category`, `cadence`, `occurrences`, `typical_amount`, `last_amount`,
`fixed_amount`, `yearly_cost`, `monthly_cost`, `last_date`, `next_expected`, `obligation`,
`decision` (keep / cancel / unsure / null), `decision_note`, `price_increase`,
`charged_after_cancel`.

## 2. Lead with alerts
Before anything else, list:
- **Still charging after cancel** (`charged_after_cancel: true`): the most important item.
  Josh probably needs to cancel with the merchant (or it was re-subscribed).
- **Price increases** (`price_increase: true`): typical vs last amount.

## 3. Clean the list
Detection is heuristic. Skip, without asking, items that are clearly not subscriptions:
- `obligation: true` (rent, loans, utilities): mention their total once at the end;
- items whose `last_date` is more than ~2 cadence periods ago (likely ended): list them briefly
  as "looks inactive";
- obvious coincidences (e.g. two identical coffee or restaurant orders a month apart), which
  you can recognise from the category (Dining, Coffee, Groceries) and only 2 occurrences.
Say briefly what you skipped and why.

## 4. Ask about each remaining charge (largest yearly cost first)
Use AskUserQuestion. Question text: merchant, category, cadence, typical amount, yearly cost,
last charge date, and the current decision if one exists. If a merchant is unclear, check
`.venv/bin/fin transactions --merchant "<name>" -n 5` first and describe what it is.

Header: merchant (≤12 chars). Options:
1. `Keep`
2. `Cancel`
3. `Unsure / remind me`
4. `Skip`

Josh can choose "Other" to add a note (e.g. "cancel after the trip"). Store the note with the
decision he means.

Apply immediately:
```bash
.venv/bin/fin recurring decide "<merchant exactly as shown>" keep|cancel|unsure --note "<note>"
```

## 5. Wrap up
- Total yearly cost of everything marked **cancel**, i.e. the potential savings.
- For each "cancel": a one-line how-to hint if you know it (e.g. "Apple subscriptions: iPhone
  Settings → your name → Subscriptions"). Don't invent account-specific steps.
- Remind Josh that `fin recurring` shows decisions and will flag "STILL CHARGING after cancel"
  if a cancelled charge shows up again.
