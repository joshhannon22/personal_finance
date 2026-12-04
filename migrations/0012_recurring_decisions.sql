-- What Josh decided about each recurring charge (from /subscriptions or `fin recurring decide`).
CREATE TABLE recurring_decisions (
    merchant     TEXT PRIMARY KEY,           -- as shown by `fin recurring` (incl. "(price)")
    decision     TEXT NOT NULL CHECK (decision IN ('keep', 'cancel', 'unsure')),
    note         TEXT,
    amount_cents INTEGER,                    -- typical amount when decided (to spot increases)
    decided_at   TEXT NOT NULL
);
