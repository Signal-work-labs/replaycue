-- Latest accepted Zoom signing time protects refreshed sources from older deliveries.
ALTER TABLE calls ADD COLUMN zoom_delivery_at_ms BIGINT;
