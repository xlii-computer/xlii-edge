---
id: sqlite3
name: sqlite3
style: instrument
description: Read-only SQLite — list a database's tables and schemas, or run ONE SELECT, WITH or reading PRAGMA on a database file in the seat's own area; nothing is ever written (Python's own sqlite3 module behind an authorizer, an immutable read-only URI, no file the process may write)
categories: [data, database, instrument]
effect: local-system
trust: subscription
risk: observe
probe:
  module: _sqlite3
transport:
  kind: argv
actions:
  - id: tables
    description: Every table, view and index of a database with its CREATE statement, one line each
    risk: observe
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.sqlite_read", "tables",
           "--seat", "${XLII_SEAT}", "--desk", "${XLII_DESK}", "--", "${db}"]
    params:
      db: {required: true, kind: file, accept: [.db, .sqlite, .sqlite3, .db3, .s3db, .sl3], description: "SQLite database file in your own area"}
  - id: query
    description: ONE read-only statement — SELECT, WITH … SELECT, or a reading PRAGMA (table_info(t), index_list(t), user_version …) — rows as JSON arrays under a columns line, at most 200 rows and 32 KiB
    risk: observe
    untrusted_output: true
    output: interpret
    stdin: sql
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.sqlite_read", "query",
           "--seat", "${XLII_SEAT}", "--desk", "${XLII_DESK}", "--", "${db}"]
    params:
      db: {required: true, kind: file, accept: [.db, .sqlite, .sqlite3, .db3, .s3db, .sl3], description: "SQLite database file in your own area"}
      sql: {required: true, description: "One statement: SELECT …, WITH … SELECT …, or PRAGMA table_info(t); no second statement"}
---

# sqlite3

A look into a database file: `tables` lists its tables, views and indexes
with their schemas; `query` runs one statement and answers with its rows.
Both only read — the card is `observe` from end to end.

**The database.** A regular file (not a link) that starts with the SQLite
header, named by a seat only inside its own area — by its real path, under
the real `~/.xlii/agents/<seat>/` or `<desk>/.xlii/agents/<seat>/` (a
`.xlii/agents/<seat>` spelled anywhere else is not the area) — and with one
name: a hard link would bring any file into the area. The door refuses
another seat's area for every card, and the script refuses anywhere else.
The owner's own `/play sqlite3 …` line names any database. The file is
opened once (`O_NOFOLLOW`) and every check reads that descriptor; the file
SQLite then opens must be the same inode, or nothing is read.

**No sqlite3 program runs.** The statement comes on the script's stdin,
never in its argv, and runs inside the script on Python's own `sqlite3`
module (the probe is that module, `_sqlite3`). That library has none of the
sqlite3 shell's file functions — `readfile`, `writefile`, `edit`, `fsdir`,
`zipfile` are "no such function" — and extension loading is off. (Until
2026-10-17 the card ran the shell `-safe -readonly`; `-safe` does not refuse
the shell's `fsdir()`, which reads any file, so a hand-built SQL grammar was
all that stood in the way. It is gone.)

**The authorizer is the wall.** SQLite asks it about every step of its own
parse of the statement — every table and column read, every function call,
every pragma, the insides of a view and a CTE too — so no quoting or
comment trick reaches past it. It allows: SELECT; reading a table, view or
shadow table of this database (by `PRAGMA table_list` — never a virtual
table, even one the file's own schema declares: `CREATE VIRTUAL TABLE dp
USING sqlite_dbpage` is a "table" to `sqlite_schema`), `sqlite_schema`, or
one of the table functions `json_each`, `json_tree`, `pragma_table_info`,
`pragma_table_xinfo`, `pragma_index_list`, `pragma_index_info`,
`pragma_index_xinfo`, `pragma_foreign_key_list`, `pragma_table_list` (the
main database only — never `temp`, never another file; a CTE's rows
counted); a function on the card's list of pure ones (the core scalars,
aggregates and window functions, the date, math and JSON functions,
`CURRENT_DATE` / `_TIME` / `_TIMESTAMP` — never
`randomblob`, `zeroblob`, `load_extension`, or anything that reports on the
connection); a reading pragma (`table_info(t)`, `index_list(t)` … with the
name of a table, view or index of this database; `user_version`,
`page_count`, `integrity_check` … with no value — a value sets one); and a
recursive CTE. Everything else is refused at its first step, by name:
"refused: INSERT into prices is not something a read may do", "refused: the
function randomblob() (inside leaked) …", "refused: PRAGMA user_version = 5
…", ATTACH, DETACH, CREATE, DROP, ALTER, ANALYZE, REINDEX, a transaction, a
savepoint, and any step SQLite may add that the card does not know. Before
it, one cheap line for clarity: a statement must start SELECT, WITH, VALUES,
PRAGMA or EXPLAIN, and close its quotes and comments (SQLite's own
`sqlite3_complete`). One statement only — where the first ends is SQLite's
own parse; a second is refused.

**The connection** is `file:<db>?mode=ro&immutable=1` (the path
percent-quoted): no write, no lock, no `-journal`, `-wal` or `-shm` file
appears. Because an immutable read skips them, a database is refused while
a `-wal` or `-journal` beside it holds changes ("refused: <db> is being
written right now (a -wal beside it holds changes) — read it again when the
writer is done"); an empty one is fine, a link there counts as present.
Right before the connect the path is looked at again (`lstat`) and must
still be the same regular file. `trusted_schema` off, `query_only` on,
temp storage in memory, defensive mode (Python 3.12 and newer; on 3.11 it
is not set), and SQLite's own limits: a value of at most 1 MiB, a
statement of 16,000 bytes, expression depth 100, 50 compound selects,
100,000 program steps, no attached database, 10 variables (nothing is
bound; an fts table's integrity check binds a few). A progress
handler stops a statement at 20 s ("the query took over 20s"). The script
itself is its own process: before the first statement it may write no file
(`RLIMIT_FSIZE` 0) and is capped at 1 GiB of memory and its CPU time.

**The answer:** `<N> rows`, a `columns:` line, then one JSON array per row
(a blob as `x'…'` hex) — at most 200 rows (the statement is stopped at the
next one; the head says more were there), 1 MiB of values read (the head
says the output was cut), 32 KiB shown ("output over 32 KiB — cut"), a value
cut at 500 characters; an answer that needs more memory than the 1 GiB
cap is a line ("narrow it"), not a crash. A database holds whatever was put in it, so the
answer is strangers' words: both actions are `untrusted_output`, and the
brain reads them fenced.
