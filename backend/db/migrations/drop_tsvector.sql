-- Removes the tsvector sparse-retrieval objects from an existing database.
-- Destructive: take a backup first. Deploy the code that no longer uses them before this.
BEGIN;
DROP INDEX IF EXISTS idx_chunks_content_tsv;
ALTER TABLE chunks DROP COLUMN IF EXISTS content_tsv;
ALTER TABLE chunks DROP COLUMN IF EXISTS content_pretokenized;
COMMIT;
