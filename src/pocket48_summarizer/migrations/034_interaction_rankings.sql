CREATE TABLE interaction_rankings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    result_json TEXT NOT NULL,
    generated_at TEXT NOT NULL
);
