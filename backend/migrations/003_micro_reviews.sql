-- Per-microzone manual confirmation.  A run's algorithm-flagged microzones
-- must each receive a verdict before the run can be approved or released.
-- One row per (run, microzone); bulk re-submission upserts the same row so a
-- repeated 240-microzone review batch never creates duplicate results.
CREATE TABLE IF NOT EXISTS micro_reviews (
    run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    micro_id text NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('confirmed', 'cleared')),
    reviewer_id uuid NOT NULL REFERENCES users(id),
    note text CHECK (note IS NULL OR char_length(note) <= 600),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, micro_id)
);

CREATE INDEX IF NOT EXISTS micro_reviews_run_idx ON micro_reviews (run_id);
CREATE INDEX IF NOT EXISTS micro_reviews_reviewer_idx ON micro_reviews (reviewer_id, created_at DESC);
