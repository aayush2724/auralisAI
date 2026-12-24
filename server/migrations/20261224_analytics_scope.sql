-- Existing events remain unscoped and excluded; do not guess their ownership.
BEGIN;
ALTER TABLE conversation_events ADD COLUMN IF NOT EXISTS owner_id VARCHAR(320);
ALTER TABLE conversation_events ADD COLUMN IF NOT EXISTS workspace_id VARCHAR(64);
CREATE INDEX IF NOT EXISTS idx_events_owner_workspace
    ON conversation_events (owner_id, workspace_id);
COMMIT;
