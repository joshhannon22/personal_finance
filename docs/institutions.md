# Institutions

What each source provides, as observed in the real exports and samples. Nothing here is
guessed. Anything still unknown is marked **unknown**.

## PNC checking ("Spend")

### Alert emails (sender `pncalerts@pnc.com`, parser `pnc_email` v2)
| Subject | Handling | Fields present |
|---|---|---|
| `A $X deposit was credited to your account.` | credit (`other`) | account ending (`x1234`), amount, "Deposit made by" (ACH description, e.g. `ACH DEP VENMO x…`), date `MM/DD/YY` (no time) |
| `You sent a Zelle® payment to NAME` | debit (`payment`); merchant = recipient | from account, amount, payment date, transaction id |
| `A preauthorized payment greater than $X was deducted from your account.` | debit (`payment`); merchant = "Payment To" (e.g. `AMEX EPAYMENT` → Transfers) | account ending, payment to, amount, date `MM/DD/YYYY` |
| Withdrawal / transfer alerts | **not seen yet**: quarantine `no_parser:pnc` | unknown |
| Alerts profile changed, new device, account linking (Plaid), low-balance notice | `ignored` | n/a |

Alerts carry a date but no time; `occurred_at` keeps the stated date and the email's time of day.

### CSV export
| | |
|---|---|
| Header | `Transaction Date,Transaction Description,Amount,Category` |
| Date | `YYYY-MM-DD`; pending rows read `PENDING - MM/DD/YYYY` |
| Amount | `+ $1234.56` (credit) / `- $9` (debit); cents may be omitted |
| Category | Bank-provided, e.g. Cash Withdrawals, Credit Card Payments, Loans, Other Expenses, Paychecks, Service Charges and Fees, Transfers, `PENDING` |
| Transaction id | **none**. Dedupe uses date+amount+direction+description+occurrence index. |
| Account number | **none**. `account_hint` comes from `data/config.yaml` (`account_hints: {pnc: "1234"}`) if set. |
| Merchant | Not a separate field; the description holds ACH/ATM text (no merchant for card spend via ATM/ACH). |
| Gaps | Pending rows have no category and change on posting, so they are skipped in silver. |

## American Express Gold

### Alert emails (sender `AmericanExpress@welcome.americanexpress.com`, parser `amex_email` v2)
| Subject | Handling | Fields present |
|---|---|---|
| `We've received your payment` | credit (`payment`) → Transfers | account ending (5 digits), payment amount, "Processed on" date. **No merchant**, so merchant_raw is the label `AMEX PAYMENT RECEIVED`; reconcile accepts an exact Transfer↔Transfer match without a merchant. |
| `Large Purchase Approved` (threshold > $1) | debit (`purchase`) | account ending (label, lone `:`, digits on separate lines), then an **unlabeled** block: merchant line, `$12.34*` (`*` = may be a pre-authorization; the CSV has the final amount), `Tue, Dec 1, 2026`. No time; no card-present flag. |
| Payment reminder, statement ready, terms update, benefit-credit notice (e.g. Dunkin') | `ignored` (the statement credit itself arrives in the CSV) | n/a |

### CSV export
| | |
|---|---|
| Header | `Date,Description,Amount,Extended Details,Appears On Your Statement As,Address,City/State,Zip Code,Country,Reference,Category` |
| Date | `MM/DD/YYYY`. This is the transaction date, not the post date. |
| Amount | positive = charge (debit), negative = payment / refund / statement credit |
| Reference | unique per transaction, wrapped as `'NNNN…'`. Used as the dedupe key. |
| Category | `Group-Subgroup`, e.g. `Restaurant-Restaurant`, `Merchandise & Supplies-Groceries`; blank for payments |
| Account number | **none** (no card digits column) |
| Quirks | `Description` is fixed-width merchant + location; `City/State` and `Extended Details` contain embedded newlines (must use a real CSV parser). |
