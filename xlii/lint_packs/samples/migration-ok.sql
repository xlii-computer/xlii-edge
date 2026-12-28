-- 0007: retire the legacy sessions table
BEGIN;
DROP TABLE legacy_sessions;
ALTER TABLE users DROP COLUMN session_token;
COMMIT;
