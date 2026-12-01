# Institutions

What each source provides, as observed in the real exports and samples. Nothing here is
guessed. Anything still unknown is marked **unknown**.

## PNC checking ("Spend")

### Alert emails
| | |
|---|---|
| Sender | **unknown**. No sample yet. `KNOWN_SENDER_DOMAINS` maps `*.pnc.com` → `pnc` only to label quarantine reasons. |
| Alert types enabled | Withdrawal, Payment, Transfer, Deposit (each > $1) |
| Fields present | **unknown**. Need samples in `data/samples/emails/pnc/`. |
| Parser | **not built**. Emails quarantine as `no_parser:pnc`. |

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

### Alert emails
| | |
|---|---|
| Sender | **unknown**. No sample yet. `*.americanexpress.com` / `*.aexp.com` → `amex` for quarantine labels only. |
| Alert types enabled | "Large Purchase" at > $1 (effectively per purchase). Card Not Present is **off**. |
| Fields present | **unknown** |
| Parser | **not built**. Emails quarantine as `no_parser:amex`. Amex spend comes from CSV for now. |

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
