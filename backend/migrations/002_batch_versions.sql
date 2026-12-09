-- Source batches grow by appending boards.  The same logical batch name may
-- therefore identify several immutable dataset versions; each run and each
-- published release keeps pointing at the exact version it was computed from.
ALTER TABLE datasets DROP CONSTRAINT IF EXISTS datasets_name_key;

ALTER TABLE datasets ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1;
ALTER TABLE datasets ADD COLUMN IF NOT EXISTS lineage_id uuid;

-- Existing rows are the first version of their own lineage.
UPDATE datasets SET lineage_id = id WHERE lineage_id IS NULL;
ALTER TABLE datasets ALTER COLUMN lineage_id SET NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS datasets_name_version_idx ON datasets (name, version);
CREATE UNIQUE INDEX IF NOT EXISTS datasets_name_checksum_idx ON datasets (name, checksum);
CREATE INDEX IF NOT EXISTS datasets_lineage_idx ON datasets (lineage_id, version);
