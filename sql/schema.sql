-- Schema for the extraction pipeline. Safe to re-run (IF NOT EXISTS).

-- One row per PDF file we have seen.
CREATE TABLE IF NOT EXISTS documents (
    id          SERIAL PRIMARY KEY,
    filename    TEXT        NOT NULL,
    sha256      CHAR(64)    NOT NULL UNIQUE,   -- UNIQUE = the idempotency guarantee
    page_count  INTEGER     NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per attempt to process a document (a document can be re-run many times).
CREATE TABLE IF NOT EXISTS extraction_runs (
    id             SERIAL PRIMARY KEY,
    -- RESTRICT: you cannot delete a document that still has runs (protects the audit trail)
    document_id    INTEGER     NOT NULL REFERENCES documents(id) ON DELETE RESTRICT,
    status         TEXT        NOT NULL CHECK (status IN ('running', 'succeeded', 'failed')),
    model          TEXT        NOT NULL,           -- e.g. 'fake', 'ollama:qwen2.5:7b', 'claude-haiku-5-5'
    started_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at    TIMESTAMPTZ,
    n_verified     INTEGER NOT NULL DEFAULT 0,
    n_failed       INTEGER NOT NULL DEFAULT 0,
    n_missing      INTEGER NOT NULL DEFAULT 0,
    input_tokens   INTEGER NOT NULL DEFAULT 0,
    output_tokens  INTEGER NOT NULL DEFAULT 0,
    cost_usd       NUMERIC(10,6) NOT NULL DEFAULT 0,
    error_message  TEXT                            -- NULL unless the run failed
);

-- One row per field per run. This is the audit table.
CREATE TABLE IF NOT EXISTS extracted_values (
    id          SERIAL PRIMARY KEY,
    run_id      INTEGER NOT NULL REFERENCES extraction_runs(id) ON DELETE CASCADE,
    field_name  TEXT    NOT NULL,                  -- 'revenue', 'net_income', ...
    value       NUMERIC(24,4),                     -- as printed in the report (NOT yet multiplied by the scale)
    unit_scale  TEXT CHECK (unit_scale IN ('units', 'thousands', 'millions', 'billions')),
    currency    TEXT,                              -- 'EUR', 'USD', ...
    page        INTEGER,
    quote       TEXT,
    status      TEXT    NOT NULL CHECK (status IN ('verified', 'failed_check', 'missing')),
    reason      TEXT,                              -- why it failed / is missing
    UNIQUE (run_id, field_name),                   -- one answer per field per run
    -- A missing field must have NO value (never 0, never a guess):
    CHECK ((status = 'missing') = (value IS NULL))
);

-- Raw model output, kept separate so big JSON blobs don't slow down queries on runs.
CREATE TABLE IF NOT EXISTS raw_llm_outputs (
    id          SERIAL PRIMARY KEY,
    run_id      INTEGER NOT NULL REFERENCES extraction_runs(id) ON DELETE CASCADE,
    raw         JSONB   NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The "review list": everything a human must look at.
CREATE OR REPLACE VIEW review_list AS
SELECT d.filename, r.id AS run_id, v.field_name, v.value, v.page, v.quote, v.status, v.reason
FROM extracted_values v
JOIN extraction_runs r ON r.id = v.run_id
JOIN documents d       ON d.id = r.document_id
WHERE v.status <> 'verified';
