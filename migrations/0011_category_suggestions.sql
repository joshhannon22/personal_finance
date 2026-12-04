-- AI category suggestions (from the /categorize Claude Code skill or the optional API mode).
-- One row per transaction; `decision` records what the user did with it.
CREATE TABLE category_suggestions (
    txn_id     INTEGER PRIMARY KEY REFERENCES transactions(txn_id),
    category   TEXT NOT NULL,
    confidence TEXT CHECK (confidence IN ('high', 'medium', 'low')),
    reason     TEXT,
    source     TEXT NOT NULL CHECK (source IN ('claude_code', 'api')),
    model      TEXT,
    created_at TEXT NOT NULL,
    decision   TEXT CHECK (decision IN ('accepted', 'changed', 'rejected')),
    decided_at TEXT
);
