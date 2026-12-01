-- One row per `fin run` (what the scheduler calls).
CREATE TABLE run_log (
    run_id      INTEGER PRIMARY KEY,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL CHECK (status IN ('running', 'ok', 'partial', 'error')),
    steps_json  TEXT,
    error       TEXT
);
