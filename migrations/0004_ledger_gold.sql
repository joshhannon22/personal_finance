-- Silver: unified ledger. Gold: spend views. Budgets.

CREATE TABLE categories (
    name     TEXT PRIMARY KEY,
    is_spend INTEGER NOT NULL CHECK (is_spend IN (0, 1))
);
INSERT INTO categories (name, is_spend) VALUES
    ('Groceries', 1), ('Dining', 1), ('Coffee', 1), ('Bars/Nightlife', 1), ('Transport', 1),
    ('Rideshare', 1), ('Travel', 1), ('Shopping', 1), ('Clothing', 1), ('Subscriptions', 1),
    ('Utilities', 1), ('Rent/Housing', 1), ('Health/Fitness', 1), ('Entertainment', 1),
    ('Personal Care', 1), ('Gifts', 1), ('Fees', 1), ('Cash', 1), ('Uncategorized', 1),
    ('Transfers', 0), ('Income', 0), ('Loan Payments', 0);

CREATE TABLE transactions (
    txn_id              INTEGER PRIMARY KEY,
    source              TEXT NOT NULL CHECK (source IN ('email', 'csv')),
    source_ref          TEXT NOT NULL,       -- csv: csv_transactions.id; email: message_id
    institution         TEXT NOT NULL,
    account_hint        TEXT,
    posted_date         TEXT NOT NULL,       -- local (America/New_York) date YYYY-MM-DD
    occurred_at         TEXT,                -- UTC timestamp when known (email)
    merchant_raw        TEXT,
    merchant_normalized TEXT,
    amount_cents        INTEGER NOT NULL CHECK (amount_cents >= 0),
    direction           TEXT NOT NULL CHECK (direction IN ('debit', 'credit')),
    csv_category        TEXT,
    category            TEXT NOT NULL DEFAULT 'Uncategorized' REFERENCES categories(name),
    category_source     TEXT CHECK (category_source IN ('rule', 'map', 'csv', 'llm', 'manual')),
    status              TEXT NOT NULL
        CHECK (status IN ('provisional', 'posted', 'email_only_stale')),
    needs_review        INTEGER NOT NULL DEFAULT 0,
    matched_txn_id      INTEGER REFERENCES transactions(txn_id),  -- email row -> canonical CSV row
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    UNIQUE (source, source_ref)
);
CREATE INDEX transactions_date ON transactions(posted_date);
CREATE INDEX transactions_status ON transactions(status);

CREATE TABLE budgets (
    category            TEXT PRIMARY KEY REFERENCES categories(name),
    monthly_limit_cents INTEGER NOT NULL CHECK (monthly_limit_cents >= 0),
    updated_at          TEXT NOT NULL
);

-- Gold. Spend = debits minus credits (refunds) in spend categories, excluding email rows that
-- were superseded by a posted CSV row and stale email-only rows.
CREATE VIEW v_spend AS
SELECT t.*,
       CASE t.direction WHEN 'debit' THEN t.amount_cents ELSE -t.amount_cents END AS spend_cents
FROM transactions t
JOIN categories c ON c.name = t.category
WHERE c.is_spend = 1
  AND t.matched_txn_id IS NULL
  AND t.status IN ('provisional', 'posted');

CREATE VIEW daily_spend AS
SELECT posted_date AS day, SUM(spend_cents) AS spend_cents, COUNT(*) AS txn_count
FROM v_spend GROUP BY posted_date;
