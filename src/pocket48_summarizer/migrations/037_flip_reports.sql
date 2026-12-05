-- One row per SMS login in progress. The browser holds only the random id; the
-- device identity must stay the same between sending the code and logging in.
-- The phone number is kept only as a keyed hash, for rate limiting.
CREATE TABLE flip_login_attempts (
    id TEXT PRIMARY KEY,
    requester_hash TEXT NOT NULL,
    mobile_hash TEXT NOT NULL,
    identity_json TEXT NOT NULL,
    challenge_json TEXT,
    sms_count INTEGER NOT NULL DEFAULT 0,
    code_tries INTEGER NOT NULL DEFAULT 0,
    last_sms_at TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX flip_login_attempts_requester_idx
    ON flip_login_attempts (requester_hash, created_at);

CREATE INDEX flip_login_attempts_mobile_idx
    ON flip_login_attempts (mobile_hash, created_at);

-- The fan's flips are kept in input_json only until the poster is built;
-- result_json is cleared after the retention period like fan reports.
CREATE TABLE flip_report_jobs (
    id TEXT PRIMARY KEY,
    cache_key TEXT NOT NULL,
    requester_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    progress_text TEXT NOT NULL DEFAULT '',
    input_json TEXT,
    result_json TEXT,
    error_code TEXT,
    error_message TEXT,
    worker_id TEXT,
    lease_expires_at TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    CHECK (status IN ('queued', 'running', 'completed', 'failed'))
);

CREATE INDEX flip_report_jobs_status_idx
    ON flip_report_jobs (status, created_at);

CREATE INDEX flip_report_jobs_cache_idx
    ON flip_report_jobs (cache_key, created_at);

CREATE INDEX flip_report_jobs_requester_idx
    ON flip_report_jobs (requester_hash, created_at);
