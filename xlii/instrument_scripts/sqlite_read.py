"""Read-only SQLite — the ``sqlite3`` stock card (xlii/stock_plugins/sqlite3.md;
proposals/instruments.md P5.0), a look into a database file in the playing
seat's own area.

``query --seat S --desk D -- <db>`` with ONE statement on stdin, and
``tables --seat S --desk D -- <db>``. The statement runs IN THIS PROCESS on
Python's stdlib ``sqlite3`` module — no sqlite3 shell (2026-10-17: the shell's
``-safe`` mode does not refuse its own ``fsdir()``, which reads any file, so
only a hand-built grammar had stood between a brain's SQL and the disk). The
stdlib library has none of the shell's file functions (``readfile``,
``writefile``, ``edit``, ``fsdir``, ``zipfile``: "no such function"), and
nothing here writes. The walls, each on its own:

1. **The authorizer** (:class:`Wall`, ``set_authorizer``): SQLite asks it
   about every step of its OWN parse — every table and column read, every
   function called, every pragma, a view's and a CTE's insides included —
   so no quoting or tokenizer trick reaches past it. It allows only
   ``SELECT``; ``READ`` of a table, view or shadow table this database holds
   (by ``PRAGMA table_list`` — never a virtual table its schema declares, a
   ``CREATE VIRTUAL TABLE … USING sqlite_dbpage`` included),
   ``sqlite_schema``, or a table function on :data:`TABLE_FUNCTIONS`, in the
   main database (never ``temp``, never an attached one); ``FUNCTION`` for a
   name on :data:`FUNCTIONS`; ``PRAGMA`` off the reading lists, with no
   value on a :data:`PRAGMAS_BARE` pragma and a name of this database's on a
   :data:`PRAGMAS_ARG` one; and ``RECURSIVE`` (a recursive CTE). Everything
   else — INSERT, UPDATE, DELETE, every CREATE and DROP, ALTER, ATTACH,
   DETACH, ANALYZE, REINDEX, a transaction, a savepoint, a code it does not
   know — is denied, and the first denial is the refusal ("refused: … is not
   something a read may do").
2. **The connection:** ``file:<db>?mode=ro&immutable=1`` (the path
   percent-quoted; no lock, no ``-journal``, ``-wal`` or ``-shm`` made), no
   implicit transaction (``isolation_level=None``), ``trusted_schema`` off,
   ``query_only`` on, ``temp_store`` in memory, ``cell_size_check`` on,
   defensive mode (Python 3.12+: ``setconfig``; not set on 3.11) and no
   extension loading; refused while a ``-wal`` or ``-journal`` beside the
   file holds changes, which ``immutable=1`` would silently skip
   (:func:`_still_there`); SQLite's own limits
   (:data:`LIMITS`: a value of at most 1 MiB, the statement's length, the
   expression depth, the compound selects, the program's size, no attached
   database); a progress handler stops the statement at
   :data:`RUN_TIMEOUT_S`; one statement only — the module's ``execute``
   refuses a second (SQLite's own parse finds where the first ends).
3. **The process:** the door runs this script as its own program; before
   the first statement it caps itself (:func:`limit_self`): no file it may
   write (``RLIMIT_FSIZE`` 0), CPU and 1 GiB of memory.

The database must be a regular file (not a link) with one name (a hard link
would bring any file into the area), start with the SQLite header, and lie in
the playing seat's own area — by its real path, under the real
``~/.xlii/agents/<seat>/`` or ``<desk>/.xlii/agents/<seat>/``, never a
``.xlii/agents/<seat>`` spelled elsewhere (:func:`in_own_area`). Only the
owner's own ``/play`` line (``--seat owner``) names any database; the house
and a caller that names no seat (the door's ``${XLII_SEAT}`` reads ``house``)
are held to ``.xlii/agents/house/`` like any seat. The file is opened once,
``O_NOFOLLOW``, and every check reads that descriptor; the file SQLite opens
must be the same inode, or nothing is read (:func:`connect`).

The answer is capped (:data:`ROWS_MAX` rows, :data:`READ_MAX` of values read,
:data:`ANSWER_MAX` characters, values cut at :data:`VALUE_MAX`) and is
strangers' words — the card marks it ``untrusted_output``.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import stat
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from xlii.instrument_scripts import Parser, Refusal, input_file, limit_self, play

MAGIC = b"SQLite format 3\x00"
SQL_MAX = 16_000               # bytes of one statement (SQLITE_LIMIT_SQL_LENGTH too)
ROWS_MAX = 200                 # rows an answer shows; the statement is stopped at the next one
READ_MAX = 1 << 20             # bytes of values read before the answer is cut
ANSWER_MAX = 32 << 10          # characters of an answer
VALUE_MAX = 500                # characters of one value shown
ROW_MAX = 2000                 # characters of one row's line
OBJECTS_MAX = 200              # schema entries `tables` lists
SCHEMA_MAX = 20_000            # tables, views and indexes a database may hold to be read
RUN_TIMEOUT_S = 20             # the progress handler's wall clock
PROGRESS_OPS = 1000            # virtual-machine steps between two looks at the clock
STARTS = frozenset({"select", "with", "values", "pragma", "explain"})

PRAGMAS_ARG = frozenset({"table_info", "table_xinfo", "index_list", "index_info", "index_xinfo",
                         "foreign_key_list", "foreign_key_check", "table_list"})
PRAGMAS_BARE = frozenset({"table_list", "database_list", "user_version", "application_id", "schema_version",
                          "data_version", "page_count", "page_size", "freelist_count", "encoding",
                          "quick_check", "integrity_check", "foreign_key_check", "compile_options",
                          "collation_list", "function_list", "module_list", "pragma_list"})
# Pure functions only: no file, no program, no clock beyond the date functions' own,
# no blob of a caller-chosen size (randomblob, zeroblob are out), nothing that reports
# on the connection. `->` and `->>` are JSON's operators and CURRENT_DATE, _TIME and
# _TIMESTAMP keywords, which SQLite authorizes as functions of those names.
FUNCTIONS = frozenset({
    # core scalars
    "abs", "char", "coalesce", "concat", "concat_ws", "format", "glob", "hex", "ifnull", "iif", "instr",
    "length", "like", "likelihood", "likely", "lower", "ltrim", "max", "min", "nullif", "octet_length",
    "printf", "quote", "random", "replace", "round", "rtrim", "sign", "substr", "substring", "trim",
    "typeof", "unhex", "unicode", "unlikely", "upper", "sqlite_version",
    # aggregates
    "avg", "count", "group_concat", "string_agg", "sum", "total",
    # window functions
    "row_number", "rank", "dense_rank", "percent_rank", "cume_dist", "ntile", "lag", "lead",
    "first_value", "last_value", "nth_value",
    # dates
    "date", "time", "datetime", "julianday", "unixepoch", "strftime", "timediff",
    # math
    "acos", "acosh", "asin", "asinh", "atan", "atan2", "atanh", "ceil", "ceiling", "cos", "cosh", "degrees",
    "exp", "floor", "ln", "log", "log10", "log2", "mod", "pi", "pow", "power", "radians", "sin", "sinh",
    "sqrt", "tan", "tanh", "trunc",
    # JSON (values in, values out)
    "json", "json_array", "json_array_length", "json_error_position", "json_extract", "json_group_array",
    "json_group_object", "json_insert", "json_object", "json_patch", "json_pretty", "json_quote",
    "json_remove", "json_replace", "json_set", "json_type", "json_valid", "->", "->>",
    # the date keywords, which SQLite authorizes as functions of those names
    "current_date", "current_time", "current_timestamp",
})
# What a FROM may read besides the database's own tables and views: a table function
# SQLite authorizes as a READ of its name (a pragma one also as that PRAGMA).
TABLE_FUNCTIONS = frozenset({"json_each", "json_tree", "pragma_table_info",
                             "pragma_table_xinfo", "pragma_index_list", "pragma_index_info",
                             "pragma_index_xinfo", "pragma_foreign_key_list", "pragma_table_list"})
SCHEMA_TABLES = frozenset({"sqlite_master", "sqlite_schema"})     # SQLite reports sqlite_schema as sqlite_master
LIMITS = {
    sqlite3.SQLITE_LIMIT_LENGTH: 1 << 20,             # a string, blob or row of at most 1 MiB
    sqlite3.SQLITE_LIMIT_SQL_LENGTH: SQL_MAX,
    sqlite3.SQLITE_LIMIT_COLUMN: 1000,
    sqlite3.SQLITE_LIMIT_EXPR_DEPTH: 100,
    sqlite3.SQLITE_LIMIT_COMPOUND_SELECT: 50,
    sqlite3.SQLITE_LIMIT_VDBE_OP: 100_000,
    sqlite3.SQLITE_LIMIT_FUNCTION_ARG: 64,
    sqlite3.SQLITE_LIMIT_ATTACHED: 0,
    sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH: 1000,
    sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER: 10,          # nothing is bound; integrity_check on fts/rtree binds a few
    sqlite3.SQLITE_LIMIT_TRIGGER_DEPTH: 1,
}
SCHEMA_SQL = "SELECT type, name FROM sqlite_schema"
TABLE_LIST_SQL = "PRAGMA main.table_list"      # its type tells a virtual table from a table (sqlite_schema says table)
READABLE_TYPES = ("table", "view", "shadow")   # never 'virtual': a declared sqlite_dbpage, dbstat or fts4 is a module
SIDE_FILES = ("-wal", "-journal")              # what immutable=1 would silently ignore
TABLES_SQL = ("SELECT type, name, sql FROM sqlite_schema WHERE substr(name, 1, 7) <> 'sqlite_' "
              "ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'view' THEN 1 WHEN 'index' THEN 2 ELSE 3 END, name")

# the authorizer's action codes, by name, for a refusal line
_ACTIONS = {getattr(sqlite3, n): n[len("SQLITE_"):] for n in (
    "SQLITE_CREATE_INDEX", "SQLITE_CREATE_TABLE", "SQLITE_CREATE_TEMP_INDEX", "SQLITE_CREATE_TEMP_TABLE",
    "SQLITE_CREATE_TEMP_TRIGGER", "SQLITE_CREATE_TEMP_VIEW", "SQLITE_CREATE_TRIGGER", "SQLITE_CREATE_VIEW",
    "SQLITE_DELETE", "SQLITE_DROP_INDEX", "SQLITE_DROP_TABLE", "SQLITE_DROP_TEMP_INDEX", "SQLITE_DROP_TEMP_TABLE",
    "SQLITE_DROP_TEMP_TRIGGER", "SQLITE_DROP_TEMP_VIEW", "SQLITE_DROP_TRIGGER", "SQLITE_DROP_VIEW",
    "SQLITE_INSERT", "SQLITE_PRAGMA", "SQLITE_READ", "SQLITE_SELECT", "SQLITE_TRANSACTION", "SQLITE_UPDATE",
    "SQLITE_ATTACH", "SQLITE_DETACH", "SQLITE_ALTER_TABLE", "SQLITE_REINDEX", "SQLITE_ANALYZE",
    "SQLITE_CREATE_VTABLE", "SQLITE_DROP_VTABLE", "SQLITE_FUNCTION", "SQLITE_SAVEPOINT", "SQLITE_RECURSIVE")
    if hasattr(sqlite3, n)}
_TEMP_SCHEMA = frozenset({"sqlite_temp_master", "sqlite_temp_schema"})


def _is_main(db: Optional[str]) -> bool:
    """The main database — named in any case (``MAIN.prices``), or not named
    at all (a READ of no column, ``count(*)``, names no database)."""
    return str(db or "").lower() in ("", "main")


# --------------------------------------------------------------------------- #
#  the statement — sqlite's own parse decides; this only gives clearer lines
# --------------------------------------------------------------------------- #

_SPACE = " \t\n\f\r"          # SQLite's whitespace: ASCII only (U+00A0, U+3000 are name characters to it)


def first_word(sql: str) -> str:
    """The statement's first keyword, past SQLite's whitespace and comments
    (``--`` to the line's end, ``/* … */``), lower-cased; ``""`` when it
    starts with anything else."""
    i, n = 0, len(sql)
    while i < n:
        if sql[i] in _SPACE:
            i += 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            break
    j = i
    while j < n and sql[j].isascii() and sql[j].isalpha():
        j += 1
    return sql[i:j].lower()


def check_sql(raw: str) -> str:
    """The statement to run, or a refusal by name: not empty, at most
    :data:`SQL_MAX` bytes, no NUL, every quote and comment closed (SQLite's
    own ``sqlite3_complete``), and a first keyword a read starts with
    (:data:`STARTS` — a clearer line than the authorizer's for REINDEX or
    CREATE, and nothing more: whatever passes, the authorizer judges). Where
    one statement ends is SQLite's parse, at ``execute``."""
    sql = str(raw or "").replace("\r\n", "\n").strip()
    if not sql:
        raise Refusal("sql is empty — one SELECT, WITH or PRAGMA statement")
    if len(sql.encode("utf-8", "surrogatepass")) > SQL_MAX:
        raise Refusal(f"the statement is over {SQL_MAX} bytes")
    if "\x00" in sql:
        raise Refusal("a NUL character in the statement")
    if not sqlite3.complete_statement(sql + "\n;"):
        raise Refusal("the statement does not end — an open quote, identifier or comment")
    head = first_word(sql)
    if head not in STARTS:
        shown = head or sql.lstrip(_SPACE)[:20]
        raise Refusal(f"a read starts with SELECT, WITH, VALUES, PRAGMA or EXPLAIN, not {shown.upper()!r} — "
                      "this card only reads")
    return sql


# --------------------------------------------------------------------------- #
#  the authorizer — the wall
# --------------------------------------------------------------------------- #

@dataclass
class Wall:
    """The authorizer: SQLITE_OK for a read step, SQLITE_DENY for anything
    else, the first denial kept for the refusal line. *sources* are the
    lower-cased names a READ may name (this database's tables and views,
    ``sqlite_schema``, :data:`TABLE_FUNCTIONS`); *objects* the names a
    :data:`PRAGMAS_ARG` pragma may take (its tables, views and indexes);
    *barred* the names never read, not even for a count: the virtual-table
    modules this library carries (``PRAGMA module_list``: ``dbstat``,
    ``sqlite_dbpage``, …), every virtual table the file's own schema
    declares (``CREATE VIRTUAL TABLE dp USING sqlite_dbpage`` is a ``table``
    to ``sqlite_schema``, ``virtual`` to ``PRAGMA table_list``), and the temp
    schema's table."""
    sources: frozenset = frozenset()
    objects: frozenset = frozenset()
    barred: frozenset = frozenset()
    denied: str = ""
    hint: str = ""
    seen: list = field(default_factory=list)     # (action, arg1, arg2, db, inner) — a test's look

    def __call__(self, action: int, arg1: Optional[str], arg2: Optional[str], db: Optional[str],
                 inner: Optional[str]) -> int:
        try:
            if len(self.seen) < 10_000:
                self.seen.append((_ACTIONS.get(action, action), arg1, arg2, db, inner))
            what, hint = self.judge(action, arg1, arg2, db)
        except Exception:  # noqa: BLE001 — a fault in the wall is a denial, never a pass
            what, hint = f"authorizer action {action}", ""
        if not what:
            return sqlite3.SQLITE_OK
        if not self.denied:
            self.denied = what + (f" (inside {inner})" if inner else "")
            self.hint = hint
        return sqlite3.SQLITE_DENY

    def judge(self, action: int, a1: Optional[str], a2: Optional[str], db: Optional[str]) -> tuple[str, str]:
        """``("", "")`` for a step a read may take, else what it is and a hint."""
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            return "", ""
        if action == sqlite3.SQLITE_READ:
            name = str(a1 or "").lower()
            if not _is_main(db):
                return f"reading {db}.{a1}", " — a query reads the main database only"
            if name in self.sources:
                return "", ""
            if a2 == "" and name not in self.barred and not name.startswith("pragma_"):
                # a source read for no column (count(*), SELECT 1 FROM c): SQLite names a CTE
                # here before its body is authorized, so a CTE's name cannot be known yet; no
                # value is read, and a virtual table is never let through this way
                return "", ""
            return f"reading {a1}", (" — a query reads this database's tables and views, its own CTEs, "
                                     "sqlite_schema and the card's table functions")
        if action == sqlite3.SQLITE_FUNCTION:
            name = str(a2 or "").lower()
            if name in FUNCTIONS:
                return "", ""
            return f"the function {name}()", " — the card's list holds the pure functions only"
        if action == sqlite3.SQLITE_PRAGMA:
            return self._pragma(str(a1 or "").lower(), a2, db)
        if action == sqlite3.SQLITE_INSERT:
            return f"INSERT into {a1}", " — this card only reads"
        if action == sqlite3.SQLITE_UPDATE:
            return f"UPDATE of {a1}.{a2}", " — this card only reads"
        if action == sqlite3.SQLITE_DELETE:
            return f"DELETE from {a1}", " — this card only reads"
        if action == sqlite3.SQLITE_ATTACH:
            return f"ATTACH {a1!r}" if a1 else "ATTACH (VACUUM)", " — this card reads one database file"
        if action == sqlite3.SQLITE_TRANSACTION:
            return f"{a1 or 'a transaction'} (a transaction)", " — each read is its own"
        if action == sqlite3.SQLITE_SAVEPOINT:
            verb = {"BEGIN": "SAVEPOINT", "RELEASE": "RELEASE", "ROLLBACK": "ROLLBACK TO"}.get(str(a1), str(a1))
            return f"{verb} {a2 or ''}".rstrip(), " — each read is its own"
        if action == sqlite3.SQLITE_ALTER_TABLE:
            return f"ALTER TABLE {a2}", " — this card only reads"
        name = _ACTIONS.get(action)
        if name:
            words = name.replace("_", " ")
            return f"{words} {a1 or ''}".rstrip(), " — this card only reads"
        return f"authorizer action {action}", " — a step this card does not know is refused"

    def _pragma(self, name: str, arg: Optional[str], db: Optional[str]) -> tuple[str, str]:
        if not _is_main(db):
            return f"PRAGMA {db}.{name}", " — a query reads the main database only"
        if arg is None:
            if name in PRAGMAS_BARE | PRAGMAS_ARG:
                return "", ""                       # an ARG pragma's runtime argument (pragma_table_info(m.name)) is None at prepare
        elif name in PRAGMAS_ARG:
            if str(arg).lower() in self.objects:
                return "", ""
            return (f"PRAGMA {name}({arg!r})", " — it takes the name of a table, view or index of this database")
        elif name in PRAGMAS_BARE:
            return f"PRAGMA {name} = {arg}", " — a reading pragma takes no value; a value sets one"
        return f"PRAGMA {name}", (" — the reading pragmas are "
                                  + ", ".join(sorted(PRAGMAS_BARE | PRAGMAS_ARG)))

    def refusal(self) -> Refusal:
        return Refusal(f"refused: {self.denied} is not something a read may do{self.hint}")


# --------------------------------------------------------------------------- #
#  the database — a regular SQLite file, in the seat's own area, opened once
# --------------------------------------------------------------------------- #

def in_own_area(real: Path | str, seat: str, desk: str) -> bool:
    """*real* (a resolved path) lies under ``<root>/<seat>/`` for one of the
    two real agents roots — ``~/.xlii/agents`` and ``<desk>/.xlii/agents``,
    each resolved. By place only: a ``.xlii/agents/<seat>/`` spelled anywhere
    else on the box is not the seat's area (review fold 2026-10-16)."""
    from xlii.project_paths import seat_slug, xlii_user_root

    own = seat_slug(str(seat or ""))
    if not own:
        return False
    roots = [os.path.realpath(xlii_user_root() / "agents")]
    if desk:
        roots.append(os.path.realpath(os.path.join(str(desk), ".xlii", "agents")))
    text = str(real)
    for root in dict.fromkeys(roots):
        head = root.rstrip(os.sep) + os.sep
        if text.startswith(head):
            rest = text[len(head):].split(os.sep)
            if len(rest) >= 2 and seat_slug(rest[0]) == own:
                return True
    return False


@dataclass
class Database:
    """The vetted file: its real path, the descriptor every check read, and
    that descriptor's stat (the inode SQLite must open)."""
    path: Path
    fd: int
    st: os.stat_result

    def close(self) -> None:
        if self.fd >= 0:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = -1


def _fd_path(fd: int) -> str:
    """Where descriptor *fd* really is, from the kernel (Linux ``/proc``),
    else ``""``."""
    try:
        where = os.readlink(f"/proc/self/fd/{fd}")
    except OSError:
        return ""
    return where if where.startswith(os.sep) else ""


def database(raw: str, seat: str, desk: str) -> Database:
    """The database file: there, a regular file and not a link, in *seat*'s
    own area (by its real path, under the real agents roots; only the owner
    names any), with one name (a hard link would bring any file into the
    area), and an SQLite file by its header. Opened ONCE with ``O_NOFOLLOW``
    and every check reads that descriptor — the kernel's own path of it
    (``/proc/self/fd``) for the area, its ``fstat`` and its first bytes.
    Refused by name otherwise."""
    p = input_file(raw)
    if os.path.islink(p):
        raise Refusal(f"{raw} is a link — name the database file itself")
    real = os.path.realpath(p)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(real, flags)
    except OSError as e:
        raise Refusal(f"cannot read {raw}: {e.strerror}") from None
    db = Database(Path(real), fd, os.fstat(fd))
    try:
        if not stat.S_ISREG(db.st.st_mode):
            raise Refusal(f"not a regular file: {raw}")
        where = _fd_path(fd)
        if where:
            db.path = Path(where)
        else:
            try:
                now = os.stat(real)
            except OSError as e:
                raise Refusal(f"cannot read {raw}: {e.strerror}") from None
            if (now.st_dev, now.st_ino) != (db.st.st_dev, db.st.st_ino):
                raise Refusal(f"{raw} changed while it was opened — not read")
        from xlii.project_paths import seat_slug
        from xlii.seat_caps import SEAT_AREA_HINT

        own = seat_slug(str(seat or ""))
        if own != "owner":
            if not in_own_area(db.path, own, desk):
                raise Refusal(f"{raw} is not in {seat or 'an unnamed caller'}'s own area — a seat queries only a "
                              f"database in its own ({SEAT_AREA_HINT.replace('<seat>', own or '<seat>')})")
            if db.st.st_nlink != 1:
                raise Refusal(f"{raw} has {db.st.st_nlink} names (a hard link) — a seat queries only a database "
                              "file with one name; copy it into your area instead")
        try:
            head = os.pread(fd, len(MAGIC), 0)
        except OSError as e:
            raise Refusal(f"cannot read {raw}: {e.strerror}") from None
        if head != MAGIC:
            raise Refusal(f"not an SQLite database (no 'SQLite format 3' header): {raw}")
    except BaseException:
        db.close()
        raise
    return db


def db_uri(path: Path | str) -> str:
    """The read-only, lock-free URI for *path* (``?``, ``#``, ``%`` and spaces quoted)."""
    return "file:" + quote(str(path), safe="/") + "?mode=ro&immutable=1"


def _open_fds() -> Optional[set[int]]:
    """The descriptors open now — the listing's own (closed once it is
    read) left out, so a number it held cannot pass for a new one."""
    for folder in ("/proc/self/fd", "/dev/fd"):
        try:
            listed = {int(n) for n in os.listdir(folder) if n.isdigit()}
        except OSError:
            continue
        out = set()
        for fd in listed:
            try:
                os.fstat(fd)
            except OSError:
                continue
            out.add(fd)
        return out
    return None


def _pinned(db: Database, before: Optional[set[int]]) -> bool:
    """The file SQLite opened is the inode :func:`database` vetted: every
    regular file among the descriptors the connect opened is that inode, and
    there is one. Where descriptors cannot be listed, the path still names
    the inode."""
    pin = (db.st.st_dev, db.st.st_ino)
    after = _open_fds()
    if before is None or after is None:
        try:
            now = os.stat(db.path)
        except OSError:
            return False
        return (now.st_dev, now.st_ino) == pin
    found = False
    for fd in sorted(after - before - {db.fd}):
        try:
            st = os.fstat(fd)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        if (st.st_dev, st.st_ino) != pin:
            return False
        found = True
    return found


# --------------------------------------------------------------------------- #
#  the connection and the answer
# --------------------------------------------------------------------------- #

def _still_there(db: Database) -> None:
    """Right before the connect: the path is still the vetted regular inode
    (``lstat``, no link followed — a FIFO swapped in would block the open),
    and nothing beside it holds changes ``immutable=1`` would silently skip
    — a ``-wal`` with frames not yet checkpointed, a hot ``-journal`` of a
    write that never finished. A side file is looked at by ``lstat`` too: a
    link there counts as present."""
    try:
        now = os.lstat(db.path)
    except OSError as e:
        raise Refusal(f"cannot read {db.path}: {e.strerror}") from None
    if not stat.S_ISREG(now.st_mode) or (now.st_dev, now.st_ino) != (db.st.st_dev, db.st.st_ino):
        raise Refusal(f"{db.path} changed while it was opened — not read")
    for side in SIDE_FILES:
        try:
            st = os.lstat(f"{db.path}{side}")
        except FileNotFoundError:
            continue
        except OSError as e:
            raise Refusal(f"cannot look beside {db.path} ({side}): {e.strerror}") from None
        if stat.S_ISREG(st.st_mode) and st.st_size == 0:
            continue
        raise Refusal(f"refused: {db.path} is being written right now (a {side} beside it holds changes) — "
                      "read it again when the writer is done")


class Reader:
    """One read-only connection to a vetted :class:`Database`, the wall in
    place, the clock running from the connect."""

    def __init__(self, db: Database, *, timeout: float = RUN_TIMEOUT_S) -> None:
        self.db = db
        self.timeout = float(timeout)
        self.deadline = time.monotonic() + self.timeout
        self.wall = Wall()
        _still_there(db)
        before = _open_fds()           # one connection per process: the fds the connect adds are its own (L6)
        try:
            self.con = sqlite3.connect(db_uri(db.path), uri=True, isolation_level=None,
                                       check_same_thread=True, cached_statements=0)
        except sqlite3.Error as e:
            raise Refusal(f"sqlite3: {str(e)[:300]}") from None
        try:
            if not _pinned(db, before):
                raise Refusal(f"{db.path} changed while it was opened — not read")
            try:
                self._close_the_doors()
            except sqlite3.Error as e:
                raise self._why(e) from None
        except BaseException:
            self.con.close()
            raise

    def _close_the_doors(self) -> None:
        con = self.con
        con.text_factory = lambda b: b.decode("utf-8", "replace")
        if hasattr(con, "enable_load_extension"):
            con.enable_load_extension(False)
        for name in ("SQLITE_DBCONFIG_DEFENSIVE", "SQLITE_DBCONFIG_TRUSTED_SCHEMA",
                     "SQLITE_DBCONFIG_ENABLE_LOAD_EXTENSION"):
            if hasattr(con, "setconfig") and hasattr(sqlite3, name):
                con.setconfig(getattr(sqlite3, name), name == "SQLITE_DBCONFIG_DEFENSIVE")
        for pragma in ("trusted_schema=OFF", "query_only=ON", "temp_store=MEMORY", "cell_size_check=ON",
                       "mmap_size=0"):
            con.execute(f"PRAGMA {pragma}")
        con.set_progress_handler(self._late, PROGRESS_OPS)
        # The schema loads here, under the clock but before the limits (a long CREATE line
        # in the file is not a long statement of the caller's); the wall needs its names.
        rows = con.execute(SCHEMA_SQL).fetchmany(SCHEMA_MAX + 1)
        if len(rows) > SCHEMA_MAX:
            raise Refusal(f"the database holds over {SCHEMA_MAX} tables, views and indexes — not read")
        indexes = {str(n).lower() for t, n in rows if t == "index"}
        listed = [(str(r[1]).lower(), str(r[2]).lower()) for r in con.execute(TABLE_LIST_SQL).fetchall()]
        readable = {n for n, t in listed if t in READABLE_TYPES}
        virtual = {n for n, t in listed if t not in READABLE_TYPES}
        # a declared virtual table named like a table function (json_each USING sqlite_dbpage)
        # shadows the function: subtracted from both
        self.wall.sources = frozenset((readable | TABLE_FUNCTIONS) - virtual | SCHEMA_TABLES)
        self.wall.objects = frozenset(((readable | indexes) - virtual) | SCHEMA_TABLES)
        modules = {str(r[0]).lower() for r in con.execute("PRAGMA module_list").fetchall()}
        self.wall.barred = frozenset(modules | virtual | _TEMP_SCHEMA)
        for which, value in LIMITS.items():
            con.setlimit(which, value)
        con.set_authorizer(self.wall)

    def _late(self) -> int:
        return 1 if time.monotonic() > self.deadline else 0

    def _why(self, e: Exception) -> Refusal:
        if self.wall.denied:
            return self.wall.refusal()
        text = str(e)
        if "interrupted" in text and time.monotonic() > self.deadline:
            return Refusal(f"the query took over {self.timeout:g}s — narrow it (a WHERE, a LIMIT)")
        if "one statement at a time" in text:
            return Refusal("more than one statement — one SELECT, WITH or PRAGMA at a time")
        return Refusal(f"sqlite3: {text[:300]}")

    def run(self, sql: str, *, rows_max: int = ROWS_MAX) -> tuple[list[list[tuple[str, Any]]], str]:
        """Run one statement; its rows, and which cap cut them: ``rows``
        (more than *rows_max*), ``bytes`` (the values passed :data:`READ_MAX`)
        or ``""``."""
        rows: list[list[tuple[str, Any]]] = []
        size = 0
        try:
            cur = self.con.execute(sql)
            cols = [d[0] for d in (cur.description or ())]
            while True:
                batch = cur.fetchmany(min(64, rows_max + 1 - len(rows)))
                if not batch:
                    return rows, ""
                for raw in batch:
                    if len(rows) >= rows_max:
                        return rows, "rows"
                    row = [(c, _value(v)) for c, v in zip(cols, raw)]
                    size += sum(len(str(v)) for _c, v in row) + 1
                    if size > READ_MAX:
                        return rows, "bytes"
                    rows.append(row)
                if time.monotonic() > self.deadline:
                    raise sqlite3.OperationalError("interrupted")
        except (sqlite3.Error, sqlite3.Warning) as e:
            raise self._why(e) from None
        except MemoryError:
            raise Refusal("the answer needs more memory than a read may use — narrow it (fewer columns, a LIMIT)") from None

    def close(self) -> None:
        try:
            self.con.close()
        finally:
            self.db.close()

    def __enter__(self) -> "Reader":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def connect(db: Database, *, timeout: float = RUN_TIMEOUT_S) -> Reader:
    """A :class:`Reader` on *db*: the URI opened, the file SQLite opened
    checked to be *db*'s inode (every new regular-file descriptor the connect
    made, by ``fstat``), the doors closed, the schema's names read, the limits
    set, and the wall in place before any caller's statement."""
    return Reader(db, timeout=timeout)


def _value(v: Any) -> Any:
    if isinstance(v, (bytes, bytearray, memoryview)):
        b = bytes(v)
        return "x'" + b[:VALUE_MAX].hex() + ("'" if len(b) <= VALUE_MAX else "…")
    return v


def _cut(value: Any) -> Any:
    if isinstance(value, str) and len(value) > VALUE_MAX:
        return value[: VALUE_MAX - 1] + "…"
    return value


def render_rows(rows: list[list[tuple[str, Any]]], cut: str = "") -> str:
    """The answer: a count, a ``columns:`` line, one JSON array per row; the
    cap that cut it named — the row cap, the bytes read, or this answer's own
    :data:`ANSWER_MAX`."""
    if not rows:
        return "0 rows" + (f" — the values were over {READ_MAX >> 20} MiB before one whole row" if cut == "bytes" else "")
    cols = [k for k, _v in rows[0]]
    head = f"{len(rows)} row{'s' if len(rows) != 1 else ''}"
    if cut == "rows":
        head += f" — the first {ROWS_MAX}; more not read (add a LIMIT or a WHERE)"
    elif cut == "bytes":
        head += f" — the output was over {READ_MAX >> 20} MiB, cut after these rows (narrow the columns)"
    lines = [head, "columns: " + json.dumps(cols, ensure_ascii=False)]
    size = sum(len(x) + 1 for x in lines)
    for n, row in enumerate(rows):
        line = json.dumps([_cut(v) for _k, v in row], ensure_ascii=False)
        if len(line) > ROW_MAX:
            line = line[: ROW_MAX - 1] + "…"
        if size + len(line) + 1 > ANSWER_MAX:
            lines.append(f"… output over {ANSWER_MAX >> 10} KiB — cut; {len(rows) - n} more rows not shown")
            break
        lines.append(line)
        size += len(line) + 1
    return "\n".join(lines)


def query(raw_db: str, sql: str, *, seat: str, desk: str, timeout: float = RUN_TIMEOUT_S,
          rows_max: int = ROWS_MAX) -> tuple[Path, list[list[tuple[str, Any]]], str]:
    """One checked statement on one vetted database: its real path, rows and cut."""
    statement = check_sql(sql)
    db = database(raw_db, seat, desk)
    with _reader(db, timeout) as r:
        rows, cut = r.run(statement, rows_max=rows_max)
    return db.path, rows, cut


_SELF_LIMITS = False           # set by the program's own entry, never by an import (the tests' process)


def _reader(db: Database, timeout: float) -> Reader:
    if _SELF_LIMITS:
        limit_self(int(timeout) + 2)                    # after every import, before any statement
    try:
        return connect(db, timeout=timeout)
    except BaseException:
        db.close()
        raise


def _read_stdin() -> str:
    data = sys.stdin.read(SQL_MAX + 1)
    if len(data) > SQL_MAX:
        raise Refusal(f"the statement is over {SQL_MAX} bytes")
    return data


def query_verb(args: argparse.Namespace) -> str:
    path, rows, cut = query(args.db, _read_stdin(), seat=args.seat, desk=args.desk)
    return f"database: {path}\n" + render_rows(rows, cut)


def tables_verb(args: argparse.Namespace) -> str:
    db = database(args.db, args.seat, args.desk)
    size = db.st.st_size
    with _reader(db, RUN_TIMEOUT_S) as r:
        rows, _cut_by = r.run(TABLES_SQL, rows_max=OBJECTS_MAX)
    lines = [f"database: {db.path} · {size} bytes · {len(rows)} objects"]
    for row in rows:
        kv = dict(row)
        sql = " ".join(str(kv.get("sql") or "(automatic)").split())
        lines.append(f"{kv.get('type')} {kv.get('name')}: {sql[:1000]}")
    if not rows:
        lines.append("(no tables)")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  the command line
# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.sqlite_read",
               description="Read-only SQLite for the sqlite3 card; the statement comes on stdin.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)
    for name, fn, help_ in (("query", query_verb, "one SELECT, WITH or PRAGMA (on stdin), rows as JSON lines"),
                            ("tables", tables_verb, "every table, view and index with its schema")):
        s = sub.add_parser(name, help=help_)
        s.add_argument("--seat", required=True)            # the door's ${XLII_SEAT}: never assumed the owner
        s.add_argument("--desk", required=True)
        s.add_argument("db")
        s.set_defaults(verb_fn=fn)
    return p


def main(argv: Optional[list[str]] = None, *, limit: bool = False) -> int:
    """The card's verbs. *limit* (the program's own entry) caps this process
    with :func:`limit_self` before the first statement."""
    global _SELF_LIMITS
    _SELF_LIMITS = bool(limit)
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main(limit=True))
