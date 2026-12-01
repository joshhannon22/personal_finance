-- Bronze: raw, immutable inputs.

CREATE TABLE raw_emails (
    message_id     TEXT PRIMARY KEY,
    thread_id      TEXT,
    from_addr      TEXT,
    subject        TEXT,
    received_at    TEXT NOT NULL,          -- UTC ISO-8601
    body_text      TEXT,
    body_html      TEXT,
    label          TEXT,
    content_sha256 TEXT NOT NULL,
    ingested_at    TEXT NOT NULL
);
CREATE INDEX raw_emails_received ON raw_emails(received_at);

CREATE TABLE raw_csv_rows (
    source_file  TEXT NOT NULL,            -- path relative to the imports dir, e.g. amex/last_60.csv
    row_hash     TEXT NOT NULL,            -- sha256 of row content + occurrence index within the file
    institution  TEXT NOT NULL,
    row_index    INTEGER NOT NULL,
    header_json  TEXT NOT NULL,
    row_json     TEXT NOT NULL,
    ingested_at  TEXT NOT NULL,
    PRIMARY KEY (source_file, row_hash)
);

CREATE TABLE imported_files (
    source_file TEXT PRIMARY KEY,
    sha256      TEXT NOT NULL,
    institution TEXT NOT NULL,
    row_count   INTEGER NOT NULL,
    imported_at TEXT NOT NULL
);

CREATE TABLE sync_state (
    source       TEXT PRIMARY KEY,
    watermark    TEXT,
    last_run_at  TEXT,
    last_status  TEXT,
    last_error   TEXT
);

-- Bronze rows are never mutated.
CREATE TRIGGER raw_emails_no_update BEFORE UPDATE ON raw_emails
BEGIN SELECT RAISE(ABORT, 'bronze table raw_emails is immutable'); END;
CREATE TRIGGER raw_emails_no_delete BEFORE DELETE ON raw_emails
BEGIN SELECT RAISE(ABORT, 'bronze table raw_emails is immutable'); END;
CREATE TRIGGER raw_csv_rows_no_update BEFORE UPDATE ON raw_csv_rows
BEGIN SELECT RAISE(ABORT, 'bronze table raw_csv_rows is immutable'); END;
CREATE TRIGGER raw_csv_rows_no_delete BEFORE DELETE ON raw_csv_rows
BEGIN SELECT RAISE(ABORT, 'bronze table raw_csv_rows is immutable'); END;
