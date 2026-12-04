---
name: categorize
description: Suggest categories for uncategorized personal-finance transactions and ask Josh to confirm each one (yes/no, a different category, or a new one). Use when Josh types /categorize.
argument-hint: "[max items, default 25]"
disable-model-invocation: true
allowed-tools: Bash(.venv/bin/fin suggest *)
---

# /categorize: AI-assisted categorization

You are helping Josh categorize transactions in his local finance ledger. Everything runs
through the `fin` CLI in this repo. Never edit `data/` files or the SQLite DB directly, and never
print account numbers.

## 1. Load the work
Run (from the repo root):
```bash
.venv/bin/fin suggest context --limit 25
```
(If Josh passed a number after `/categorize`, use it as the limit: `$ARGUMENTS`.)
It prints JSON with `categories` (name + counts_as_spend), `items` (uncategorized transactions,
plus any AI suggestions waiting for review) and `notes`. If `items` is empty, say "Nothing to
categorize 🎉" and stop.

Show Josh the category list once, as a compact table (mark the ones that don't count as spend),
and say how many items there are.

## 2. Decide a suggestion for each item
For each item, pick the single most likely category from `categories`. Use the evidence the way
a careful person would:
- `similar_past_transactions` is the strongest signal: how Josh categorized look-alike charges
  (same merchant, or the same payment style, e.g. "PURCHASE ACH WEB" dispensary payments).
- `bank_fields`: the bank's category, the merchant address/city, extended details.
- The description itself and your general knowledge of merchants.
- `existing_suggestion`, if present, is an earlier AI guess. Re-check it rather than trusting it.

Give a confidence (high / medium / low) and a one-sentence reason that names the evidence.
If nothing fits well, it's fine to suggest creating a new category; say so in the reason.

## 3. Ask Josh, one item at a time
If this is a non-interactive run (for example `claude -p "/categorize"`) and AskUserQuestion is
unavailable, do NOT apply anything: print a table of proposals (txn id, description, amount,
suggested category, confidence, reason) and stop, so Josh can run `/categorize` interactively.

Use the AskUserQuestion tool for every item. Josh may see only the question dialog, so put
everything he needs in the question text:
- date, institution, amount (money in vs out), the description, and the city if known;
- your suggestion, confidence and reason;
- the full category list (comma-separated) so he can type any of them.

Header: the merchant name (≤12 chars). Options (2-4):
1. `Yes: <Suggested> + save rule (Recommended)`: applies it and categorizes future charges
   from this merchant automatically. Recommend this unless the merchant is generic
   (e.g. Zelle to a person, Venmo, Amazon, PayPal) where one rule would mislabel others.
2. `Yes: <Suggested>, this one only`
3. `<Alternative category>`: your second-best guess, if there is a plausible one.
4. `Skip`

Josh can also pick "Other" and type a category name, or `+Name` to create a new one. If he
creates one, ask in a follow-up question whether it counts as spending (Investments-style
categories don't).

## 4. Apply each answer immediately
```bash
# accepted / changed category (add --rule to save a rule; --suggested records your guess)
.venv/bin/fin suggest apply <txn_id> "<Category>" --suggested "<Suggested>" [--rule]
# brand-new category typed as +Name
.venv/bin/fin suggest apply <txn_id> "<Name>" --create [--spend|--not-spend] --suggested "<Suggested>" [--rule]
# "no" to a waiting AI suggestion (so it isn't suggested again)
.venv/bin/fin suggest reject <txn_id>
```
For Skip, do nothing. Category names are case-insensitive. If `apply` reports that a rule also
categorized other transactions, drop those from your remaining list (re-run
`fin suggest context` if unsure) so Josh isn't asked twice.

If a command fails, show Josh the one-line error and continue with the next item.

## 5. Wrap up
Summarize: how many accepted, changed, skipped, rules saved, new categories. Then suggest
`fin review --list` to confirm the queue is empty, or `fin report month` to see the effect.
