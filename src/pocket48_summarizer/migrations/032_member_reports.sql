CREATE TABLE member_archive (
    member_pocket_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload_blob BLOB NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (member_pocket_id, kind)
);

CREATE TABLE member_reports (
    member_pocket_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    member_name TEXT NOT NULL,
    result_json TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    PRIMARY KEY (member_pocket_id, scope),
    CHECK (scope IN ('2025-2026', '2026'))
);
