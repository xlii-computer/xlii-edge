---
id: sql-migration
kind: sql
comparisons: [sql-migration]
suffixes: [".sql"]
comments: ["--"]
# SQL keywords are case-insensitive: drop table == DROP TABLE.
ignore_case: true
vocabulary: [BEGIN, START TRANSACTION, COMMIT, ROLLBACK, DROP TABLE, DROP COLUMN, DELETE FROM, TRUNCATE]
# A transaction is sticky: open from BEGIN until COMMIT or ROLLBACK.
state:
  - {word: BEGIN, persists: txn, "off": COMMIT, note: "a transaction is open until COMMIT"}
  - {word: BEGIN, persists: txn, "off": ROLLBACK, note: "…or until ROLLBACK"}
  - {word: START TRANSACTION, persists: txn, "off": COMMIT, note: "a transaction is open until COMMIT"}
  - {word: START TRANSACTION, persists: txn, "off": ROLLBACK, note: "…or until ROLLBACK"}
# Destructive statements belong inside a transaction, so a failure halfway
# through can be rolled back instead of leaving the schema half-migrated.
requirements:
  - {word: DROP TABLE, needs: txn, note: "destructive — run it inside BEGIN … COMMIT"}
  - {word: DROP COLUMN, needs: txn, note: "destructive — run it inside BEGIN … COMMIT"}
  - {word: DELETE FROM, needs: txn, note: "destructive — run it inside BEGIN … COMMIT"}
  - {word: TRUNCATE, needs: txn, note: "destructive — run it inside BEGIN … COMMIT"}
---

# sql-migration

A starter database pack: **destructive statements run inside a
transaction.** `DROP TABLE`, `DROP COLUMN`, `DELETE FROM` and `TRUNCATE`
outside a `BEGIN … COMMIT` are flagged, with the line. A migration that
fails halfway then rolls back cleanly instead of leaving the schema
half-changed.

Try it: `lint sample:migration-ok.sql` (clean) and `lint sample:migration-unsafe.sql`
(flags the drop that runs after the COMMIT).

What this preview does not do yet: it reads statements line by line, so a
`BEGIN` inside a stored procedure body counts as opening a transaction, and
databases where some DDL can't be rolled back (MySQL) need their own pack.
