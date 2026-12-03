CREATE TABLE fan_super_buddies (
    account_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY (account_id, scope)
);
