-- Silver: parsed CSV transactions. One row per real transaction across overlapping exports.

CREATE TABLE csv_transactions (
    id              INTEGER PRIMARY KEY,
    institution     TEXT NOT NULL,
    account_hint    TEXT,
    posted_date     TEXT NOT NULL,          -- YYYY-MM-DD (institution's transaction/posting date)
    description_raw TEXT NOT NULL,
    amount_cents    INTEGER NOT NULL CHECK (amount_cents >= 0),
    direction       TEXT NOT NULL CHECK (direction IN ('debit', 'credit')),
    csv_category    TEXT,
    source_ref      TEXT NOT NULL,          -- institution-stable dedupe key
    source_file     TEXT NOT NULL,
    row_hash        TEXT NOT NULL,
    parser_name     TEXT NOT NULL,
    parser_version  INTEGER NOT NULL,
    parsed_at       TEXT NOT NULL,
    UNIQUE (institution, source_ref),
    FOREIGN KEY (source_file, row_hash) REFERENCES raw_csv_rows(source_file, row_hash)
);
CREATE INDEX csv_transactions_date ON csv_transactions(institution, posted_date);
