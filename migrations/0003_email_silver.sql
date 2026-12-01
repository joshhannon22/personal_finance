-- Silver: parsed alert emails and the quarantine for emails we could not parse.

CREATE TABLE alert_transactions (
    source_message_id TEXT PRIMARY KEY REFERENCES raw_emails(message_id),
    institution       TEXT NOT NULL,
    account_hint      TEXT,
    merchant_raw      TEXT,
    merchant_key      TEXT,                 -- normalized merchant, used for dedupe
    amount_cents      INTEGER NOT NULL CHECK (amount_cents >= 0),
    currency          TEXT NOT NULL DEFAULT 'USD',
    direction         TEXT NOT NULL CHECK (direction IN ('debit', 'credit')),
    alert_type        TEXT NOT NULL
        CHECK (alert_type IN ('purchase', 'card_not_present', 'refund', 'payment', 'other')),
    occurred_at       TEXT NOT NULL,        -- UTC
    parser_name       TEXT NOT NULL,
    parser_version    INTEGER NOT NULL,
    parsed_at         TEXT NOT NULL,
    needs_review      INTEGER NOT NULL DEFAULT 0,
    duplicate_of      TEXT REFERENCES alert_transactions(source_message_id)
);
CREATE INDEX alert_transactions_dedupe
    ON alert_transactions(institution, amount_cents, occurred_at);

CREATE TABLE parse_quarantine (
    message_id   TEXT PRIMARY KEY REFERENCES raw_emails(message_id),
    reason       TEXT NOT NULL,
    from_addr    TEXT,
    subject      TEXT,
    created_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);
