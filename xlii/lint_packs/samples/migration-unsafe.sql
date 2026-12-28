-- 0008: clean up after the import
BEGIN;
UPDATE users SET active = false WHERE last_login < '2025-01-01';
COMMIT;
DELETE FROM import_staging;
drop table import_errors;
