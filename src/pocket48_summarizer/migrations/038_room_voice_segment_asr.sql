-- Speech recognition of each closed recording segment, done while the member is
-- still on mic, so only the last segment is left when the session ends.
CREATE TABLE room_voice_segment_asr (
    session_id TEXT NOT NULL,
    segment_name TEXT NOT NULL,
    asr_raw_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (session_id, segment_name)
);

-- Chunk summaries made during recording. room_voice_summary_chunks needs the
-- processing job, which only exists once the session has ended.
CREATE TABLE room_voice_live_summary_chunks (
    session_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    prompt_version TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (session_id, chunk_index, prompt_version)
);
