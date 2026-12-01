-- Non-transaction emails from known senders (statements, security notices, reminders, ...).
-- Recorded so `fin parse` never quarantines them and `fin review` stays clean.
CREATE TABLE ignored_emails (
    message_id TEXT PRIMARY KEY REFERENCES raw_emails(message_id),
    reason     TEXT NOT NULL,
    created_at TEXT NOT NULL
);
