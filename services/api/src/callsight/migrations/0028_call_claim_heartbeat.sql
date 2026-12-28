-- Keep claimed_at immutable as the attempt fence and history event identity.
-- Null supports pre-upgrade processing rows; they retain their original age.
ALTER TABLE calls ADD COLUMN claim_heartbeat_at TIMESTAMPTZ;
CREATE INDEX calls_processing_heartbeat ON calls ((COALESCE(claim_heartbeat_at, claimed_at)))
    WHERE status = 'processing';
