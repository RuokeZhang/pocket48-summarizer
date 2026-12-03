CREATE TABLE member_fan_accounts (
    member_pocket_id TEXT PRIMARY KEY,
    accounts_blob BLOB NOT NULL,
    generated_at TEXT NOT NULL
);
