-- Gives every long-term memory summary an owner.
-- Destructive: summaries written before sign-in have no owner and are deleted.
BEGIN;
ALTER TABLE memory_summaries ADD COLUMN IF NOT EXISTS user_id TEXT;
DELETE FROM memory_summaries WHERE user_id IS NULL;
ALTER TABLE memory_summaries ALTER COLUMN user_id SET NOT NULL;
CREATE INDEX IF NOT EXISTS memory_summaries_user_id_idx ON memory_summaries (user_id);
COMMIT;
