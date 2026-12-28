"""Library verbs — the ``library`` stock card (xlii/stock_plugins/library.md,
proposals/collection-library.md Phase L0).

Fast local SQLite + FTS5 snapshot catalog for music and large collections.
Reads live under ``<config>/library/catalog.sqlite`` on the box's own disk —
never on a NAS share, and never writing to any collection file.
"""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

from xlii import library as lib
from xlii import library_enrich as lib_enrich
from xlii.instrument_scripts import Parser, Refusal, play

SCAN_START_WAIT_S = 5.0


def _csv_list(raw: Any) -> list[str]:
    return [part.strip() for part in str(raw or "").split(",") if part.strip()]


def _opt_csv_list(raw: Any) -> Optional[list[str]]:
    """``include`` / ``exclude`` as ``add`` takes them: left out (empty) is
    ``None``, which keeps what a collection that exists already has; the one
    word ``none`` is the empty list, which clears it; anything else is the
    list. A folder really named ``none`` is written ``none/``."""
    s = str(raw or "").strip()
    if not s:
        return None
    if s.lower() == "none":
        return []
    return _csv_list(s)


def _opt_int(raw: Any, name: str) -> Optional[int]:
    s = str(raw if raw is not None else "").strip()
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        raise Refusal(f"{name} must be an integer, got {s!r}") from None


def _opt_float(raw: Any, name: str) -> Optional[float]:
    s = str(raw if raw is not None else "").strip()
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        raise Refusal(f"{name} must be a number, got {s!r}") from None
    if v < 0:
        raise Refusal(f"{name} must be non-negative")
    return v


def _bool_flag(raw: Any) -> bool:
    return str(raw or "").strip().lower() in ("1", "true", "yes", "on")


def _fmt_dur(seconds: float) -> str:
    s = int(round(seconds or 0))
    if s <= 0:
        return ""
    return f"{s // 60}:{s % 60:02d}"


def _fmt_ts(ts: Any) -> str:
    if not ts:
        return "never"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts)))


# --------------------------------------------------------------------------- #
#  verbs
# --------------------------------------------------------------------------- #

def v_collections(a: Any) -> str:
    rows = lib.list_collections()
    if not rows:
        return "no collections registered yet — add one with library add name=<name> root=<folder>"
    lines = [f"{len(rows)} collection{'s' if len(rows) != 1 else ''} (catalog: {lib.catalog_path()}):"]
    for c in rows:
        excl = f" · exclude={','.join(c['exclude'])}" if c["exclude"] else ""
        pend = f" · {c['pending_extract']} pending tags" if c["pending_extract"] else ""
        miss = f" · {c['missing']} missing" if c["missing"] else ""
        air = "on-air" if c.get("on_air") else "off-air"
        lines.append(
            f"- {c['name']} ({c['kind']}, {air}, {c['status']}) · {c['present']} present{pend}{miss} · "
            f"last snapshot {_fmt_ts(c['last_snapshot_at'])} · root={c['root']}{excl}"
        )
    return "\n".join(lines)


def _opt_tri_bool(raw: Any, name: str) -> Optional[bool]:
    s = str(raw or "").strip().lower()
    if not s:
        return None
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    raise Refusal(f"{name} must be yes or no, got {raw!r}")


def v_add(a: Any) -> str:
    if not str(a.name or "").strip():
        raise Refusal("name is required (e.g. name=music)")
    if not str(a.root or "").strip():
        raise Refusal("root is required (folder path of the collection)")
    on_air = _opt_tri_bool(getattr(a, "on_air", ""), "on_air")
    try:
        col = lib.add_collection(
            a.name,
            a.root,
            kind=a.kind or "audio",
            include=_opt_csv_list(a.include),
            exclude=_opt_csv_list(a.exclude),
            on_air=on_air,
        )
    except ValueError as e:
        raise Refusal(str(e)) from None
    air = "on-air" if col.get("on_air") else "off-air"
    # say what the collection keeps back, named on this line or kept from before
    scope = "".join(f" · {key}={','.join(col[key])}" for key in ("include", "exclude") if col.get(key))
    return f"collection {col['name']} ({col['kind']}, {air}) saved · root={col['root']}{scope}"


def v_scan(a: Any) -> str:
    mode = str(a.mode or "both").strip().lower()
    if mode not in ("both", "snapshot", "extract"):
        raise Refusal("mode must be both, snapshot, or extract")
    running = lib.scan_worker_running()
    if running is not None:
        raise Refusal(
            f"a background scan pass is already running for {running.get('collection')!r} "
            f"(pid {running.get('pid')}) — check with library scan-status or stop with library scan-stop"
        )
    # One scan at a time on the share, both ways: this scan holds the scan lock for as long as
    # it runs, so a pass approved meanwhile is refused (scan_busy_reason), as this scan is
    # refused beside a pass. Without it a pass started during this scan's walk ran beside it.
    lock_fd = lib._take_lock_file(lib.scan_lock_path())
    if lock_fd is None:
        raise Refusal(lib.scan_busy_reason() or "another scan holds the scan lock — wait for it to finish first")
    try:
        return _scan_in_turn(a, mode)
    finally:
        if lock_fd >= 0:
            os.close(lock_fd)


def _scan_in_turn(a: Any, mode: str) -> str:
    budget_s = _opt_float(a.budget, "budget") or 0.0
    limit = _opt_int(a.limit, "limit") or 0
    allow_prune = _bool_flag(a.allow_prune)

    target = str(a.collection or "").strip()
    if target:
        names = [target]
    else:
        cols = lib.list_collections()
        if not cols:
            raise Refusal("no collections registered yet — run library add first")
        names = [c["name"] for c in cols]

    out: list[str] = []
    for name in names:
        t0 = time.monotonic()
        if mode in ("both", "snapshot"):
            try:
                snap = lib.take_snapshot(name, budget_s=budget_s, allow_prune=allow_prune)
            except LookupError as e:
                raise Refusal(str(e)) from None
            line = (
                f"snapshot {name}: {snap.status} · {snap.dirs_seen} dirs, {snap.files_seen} files "
                f"(+{snap.added} added, ~{snap.modified} modified, ={snap.unchanged} unchanged, -{snap.missing} missing) "
                f"in {snap.elapsed_s:g}s"
            )
            if snap.note:
                line += f" — {snap.note}"
            out.append(line)
            if snap.status in ("offline", "aborted_vanish", "partial"):
                continue

        if mode in ("both", "extract"):
            rem_budget = max(0.0, budget_s - (time.monotonic() - t0)) if budget_s > 0 else 0.0
            if budget_s > 0 and rem_budget <= 0:
                out.append(f"extract {name}: skipped (budget reached during snapshot)")
                continue
            try:
                ext = lib.extract_pending(name, budget_s=rem_budget, limit=limit)
            except LookupError as e:
                raise Refusal(str(e)) from None
            if ext.stopped_by == "busy":
                out.append(
                    f"extract {name}: another run is reading the tags — one at a time on the share "
                    f"({ext.remaining} waiting); this one read nothing"
                )
                continue
            if ext.stopped_by == "no_reader":
                out.append(
                    f"extract {name}: no tag reader on this box (mutagen from the tags extra, or ffprobe) — "
                    f"{ext.remaining} left waiting, none closed; find and playlist answer by folder and file "
                    "names meanwhile"
                )
                continue
            err_bit = f", {ext.errors} errors" if ext.errors else ""
            gone_bit = f", {ext.unreachable} not there to read (left waiting)" if ext.unreachable else ""
            # a file closed as an error was not tagged: "2 tagged, 2 errors" was said of two
            # files that both failed
            line = (
                f"extract {name}: {ext.processed - ext.errors} tagged{err_bit}{gone_bit}, {ext.remaining} remaining "
                f"({ext.stopped_by}) in {ext.elapsed_s:g}s"
            )
            if ext.stopped_by == "offline":
                line += " — the share stopped answering: nothing more was closed; run it again when the share is back"
            out.append(line)
    return "\n".join(out)


def _format_scan_state(st: dict[str, Any]) -> str:
    col = str(st.get("collection") or "?")
    state = str(st.get("state") or "unknown")
    phase = str(st.get("phase") or "")
    started = _fmt_ts(st.get("started_at"))
    finished = _fmt_ts(st.get("finished_at")) if st.get("finished_at") else ""
    seen = int(st.get("files_seen") or st.get("present") or 0)
    read_n = int(st.get("read") or 0)
    pending = int(st.get("pending") or 0)
    failed = int(st.get("failed") or 0)
    slices = int(st.get("slices_done") or 0)
    unreach = int(st.get("unreachable") or 0)
    note = str(st.get("note") or "").strip()

    if state == "running":
        head = f"scan pass running for {col} (phase: {phase}, pid {st.get('pid')}, started {started})"
    elif state == "done":
        head = f"scan pass finished for {col} (started {started}, finished {finished})"
    else:
        head = f"scan pass {state} for {col} (started {started}" + (f", ended {finished})" if finished else ")")
    counts = (
        f"files seen: {seen} · read this pass: {read_n} · pending: {pending} · failed: {failed}"
        + (f" · unreachable: {unreach}" if unreach else "")
        + f" · slices: {slices}"
    )
    lines = [head, counts]
    if note and note != "pass complete":
        lines.append(note)
    return "\n".join(lines)


def v_scan_start(a: Any) -> str:
    """Start one detached, niced, owner-approved whole-pass scan of ONE
    collection. Returns immediately so it never holds a seat's turn."""
    target = str(getattr(a, "collection", "") or "").strip()
    if not target:
        raise Refusal("collection is required — one approval covers one collection's pass (e.g. collection=music)")
    mode = str(getattr(a, "mode", "both") or "both").strip().lower()
    if mode not in ("both", "extract", "snapshot"):
        raise Refusal("mode must be both, extract, or snapshot")
    slice_s = _opt_float(getattr(a, "slice_s", ""), "slice_s")
    if slice_s is None or slice_s <= 0:
        slice_s = lib.SCAN_SLICE_DEFAULT_S
    else:
        slice_s = max(lib.SCAN_SLICE_MIN_S, min(lib.SCAN_SLICE_MAX_S, slice_s))
    allow_prune = _bool_flag(getattr(a, "allow_prune", ""))

    try:
        col = lib.get_collection(target)
    except LookupError as e:
        raise Refusal(str(e)) from None

    busy = lib.scan_busy_reason()
    if busy:
        raise Refusal(busy)

    argv = [
        sys.executable, "-P", "-m", "xlii.library", "run-pass",
        "--collection", col["name"],
        "--mode", mode,
        "--slice-s", str(slice_s),
    ]
    if allow_prune:
        argv.append("--allow-prune")

    err_path = lib.scan_err_path()
    err_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(err_path, "wb") as fh:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=fh,
            start_new_session=True,
        )

    deadline = time.monotonic() + SCAN_START_WAIT_S
    while time.monotonic() < deadline:
        st = lib.read_scan_state()
        if st is not None and int(st.get("pid") or 0) == proc.pid:
            if st.get("state") == "done":
                return _format_scan_state(st)
            if st.get("state") in ("offline", "aborted_vanish", "no_reader", "error", "busy"):
                raise Refusal(_format_scan_state(st))
            return (
                f"scan pass started for {col['name']} (mode={mode}, pid {proc.pid}, slices of {slice_s:g}s, niced)\n"
                "check progress: library scan-status · stop cleanly: /play library scan-stop"
            )
        if proc.poll() is not None:
            st_done = lib.read_scan_state()
            if st_done is not None and int(st_done.get("pid") or 0) == proc.pid:
                if st_done.get("state") == "done":
                    return _format_scan_state(st_done)
                raise Refusal(_format_scan_state(st_done))
            why = err_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            raise Refusal(why[-1] if why else f"scan worker exited early (exit {proc.returncode})")
        time.sleep(0.05)

    return (
        f"scan pass launched for {col['name']} (mode={mode}, pid {proc.pid}, slices of {slice_s:g}s, niced)\n"
        "check progress: library scan-status · stop cleanly: /play library scan-stop"
    )


def v_scan_status(a: Any) -> str:
    """Report where the current or most recent whole-pass scan stands."""
    del a
    st = lib.read_scan_state()
    if st is None:
        return "no background scan pass has run yet — start one with /play library scan-start collection=<name>"
    return _format_scan_state(st)


def v_scan_stop(a: Any) -> str:
    """Stop a running whole-pass scan cleanly, leaving the catalog whole."""
    del a
    ok, msg, st = lib.stop_scan_pass()
    if not ok:
        return msg
    if st is not None:
        return f"{msg}\n{_format_scan_state(st)}"
    return msg


def _search_from_args(a: Any, *, on_air_only: bool = False) -> list[dict[str, Any]]:
    year = _opt_int(getattr(a, "year", ""), "year")
    year_min = _opt_int(getattr(a, "year_min", ""), "year_min")
    year_max = _opt_int(getattr(a, "year_max", ""), "year_max")
    max_dur = _opt_float(getattr(a, "max_duration", ""), "max_duration")
    min_dur = _opt_float(getattr(a, "min_duration", ""), "min_duration")
    limit = _opt_int(getattr(a, "limit", ""), "limit") or 30
    return lib.find_items(
        query=str(getattr(a, "query", "") or ""),
        artist=str(getattr(a, "artist", "") or ""),
        album=str(getattr(a, "album", "") or ""),
        genre=str(getattr(a, "genre", "") or ""),
        year=year,
        year_min=year_min,
        year_max=year_max,
        media_class=str(getattr(a, "media_class", "") or ""),
        collection=str(getattr(a, "collection", "") or ""),
        max_duration_s=max_dur,
        min_duration_s=min_dur,
        on_air_only=on_air_only,
        limit=limit,
    )


def v_find(a: Any) -> str:
    hits = _search_from_args(a)
    if not hits:
        if not lib.list_collections():
            return "catalog is empty — add a collection and run library scan first"
        return "no matching items in the local catalog"
    offline = sorted({h["collection"] for h in hits if h["collection_status"] == "offline"})
    lines = [f"{len(hits)} item{'s' if len(hits) != 1 else ''} in catalog:"]
    if offline:
        lines.append(f"(offline mount — local snapshot only for: {', '.join(offline)})")
    for h in hits:
        meta_bits = []
        if h["album"]:
            meta_bits.append(h["album"])
        if h["year"]:
            meta_bits.append(str(h["year"]))
        if h["genre"]:
            meta_bits.append(h["genre"])
        dur = _fmt_dur(h["duration_s"])
        if dur:
            meta_bits.append(dur)
        if h["media_class"] != "music":
            meta_bits.append(f"[{h['media_class']}]")
        if not h.get("on_air"):
            meta_bits.append("[off-air]")
        who = f"{h['artist']} — {h['title']}" if h["artist"] else h["title"]
        tail = f" ({' · '.join(meta_bits)})" if meta_bits else ""
        lines.append(f"{h['abs_path']} · {who}{tail}")
    return "\n".join(lines)


def v_browse(a: Any) -> str:
    what = str(a.what or "artists").strip().lower()
    limit = _opt_int(a.limit, "limit") or 50
    try:
        rows = lib.browse(what, collection=a.collection or "", media_class=a.media_class or "", limit=limit)
    except ValueError as e:
        raise Refusal(str(e)) from None
    if not rows:
        return f"no {what} in the local catalog yet"
    lines = [f"{what} ({len(rows)} shown):"]
    for label, count in rows:
        lines.append(f"- {label}: {count}")
    return "\n".join(lines)


def _station_setlist(dest: Path, desk: Path) -> bool:
    """True when *dest* is in the folder the radio reads as its own: every
    ``.m3u`` there is found by the station's ``find``, counted in its library
    and started by ``list=<name>`` (``radio.resolve_list``)."""
    from xlii import radio

    try:
        return dest.parent.resolve() == radio.resolve_list("x", str(desk)).parent.resolve()
    except (OSError, ValueError):
        return True


def v_playlist(a: Any) -> str:
    raw_name = str(a.name or "").strip()
    safe = "".join(c for c in raw_name if c.isalnum() or c in "._- ").strip()
    if not safe or safe in (".", ".."):
        raise Refusal("name is required (letters, digits, space, dot, dash, underscore)")
    seat = str(a.seat or "dj").strip() or "dj"
    safe_seat = "".join(c for c in seat if c.isalnum() or c in "._-") or "dj"
    desk = Path(str(a.desk or ".")).resolve()
    dest = desk / ".xlii" / "agents" / safe_seat / "setlist" / f"{safe}.m3u"
    # A setlist in the station's own folder is on the air the moment it is
    # written: the radio's find answers with its tracks and list=<name> starts
    # it. So only collections the owner marked for the air go into one
    # (speak-easy #49, 2026-12-15). A setlist anywhere else takes any collection.
    station = _station_setlist(dest, desk)
    hits = _search_from_args(a, on_air_only=station)
    off_air = {str(c["name"]) for c in lib.list_collections() if not c.get("on_air")}
    left_out: list[str] = []
    if station and off_air:
        left_out = sorted({str(h["collection"]) for h in _search_from_args(a)} & off_air)
    if not hits:
        if left_out:
            raise Refusal(
                "nothing matched in a collection marked for the air — playlist was not written. Matches are "
                f"only in: {', '.join(left_out)} (not marked for the air). This seat's setlists are the "
                "station's; marking a collection is the owner's line: /play library add … on_air=yes")
        raise Refusal("no catalog items matched — playlist was not written")
    try:
        lib.export_playlist(hits, dest, header=f"xlii library playlist: {safe}")
    except ValueError as e:
        raise Refusal(str(e)) from None
    note = f"\nleft out, not marked for the air: {', '.join(left_out)}" if left_out else ""
    saved = f"playlist {safe} saved ({len(hits)} track{'s' if len(hits) != 1 else ''}) → {dest}\n"
    speakers = f"play on speakers: mpv load-list path={dest}"
    held_back = sorted({str(h["collection"]) for h in hits} & off_air)
    if held_back:
        # only a setlist outside the station's folder can hold these: no word of the radio for it
        return f"{saved}{speakers} · not for the radio: it holds {', '.join(held_back)} (not marked for the air)"
    # the radio finds a list by its bare name only in its own folder; any other goes by its path
    return f"{saved}play on radio: radio start list={safe if station else dest} · {speakers}{note}"


def v_tag_class(a: Any) -> str:
    if not str(a.collection or "").strip():
        raise Refusal("collection is required")
    if not str(a.media_class or "").strip():
        raise Refusal(f"media_class is required ({', '.join(lib.MEDIA_CLASSES)})")
    try:
        n = lib.tag_class(a.collection, media_class=a.media_class, path_prefix=a.path_prefix or "")
    except (ValueError, LookupError) as e:
        raise Refusal(str(e)) from None
    scope = f" under {a.path_prefix!r}" if a.path_prefix else ""
    return f"marked {n} catalog item{'s' if n != 1 else ''}{scope} as {a.media_class} (catalog-only; files untouched)"


def v_tidbits(a: Any) -> str:
    text = str(a.text or "").strip()
    if text:
        try:
            row = lib.add_tidbit(
                a.scope or "artist",
                a.key or "",
                text,
                label=a.label or "",
                source=a.source or "",
            )
        except ValueError as e:
            raise Refusal(str(e)) from None
        src = f" [{row['source']}]" if row["source"] else ""
        return f"tidbit #{row['id']} saved for {row['scope']}:{row['label']}{src}: {row['text']}"
    limit = _opt_int(a.limit, "limit") or 10
    rows = lib.get_tidbits(
        scope=str(a.scope or ""),
        scope_key=str(a.key or ""),
        limit=limit,
        mark_used=_bool_flag(a.mark_used),
    )
    if not rows:
        return "no tidbits stored for that query yet"
    lines = [f"{len(rows)} tidbit{'s' if len(rows) != 1 else ''}:"]
    for r in rows:
        src = f" ({r['source']})" if r["source"] else ""
        lines.append(f"- [{r['scope']}:{r['label']}]{src} {r['text']}")
    return "\n".join(lines)


def v_audit_tags(a: Any) -> str:
    limit = _opt_int(a.limit, "limit") or 25
    rows = lib.audit_tags(collection=a.collection or "", limit=limit)
    if not rows:
        return "no extracted audio files with missing core tags found"
    lines = [
        f"{len(rows)} track{'s' if len(rows) != 1 else ''} missing tags (propose-only; nothing was written):"
    ]
    for r in rows:
        miss = ",".join(r["missing"])
        line = f"- {r['rel_path']} · missing: {miss}"
        if r["suggestions"]:
            parts = [f"{k}={shlex.quote(v)}" for k, v in r["suggestions"].items()]
            line += f"\n  propose: /play tags set file={shlex.quote(r['abs_path'])} {' '.join(parts)}"
        lines.append(line)
    return "\n".join(lines)


def v_enrich(a: Any) -> str:
    raw_lim = _opt_int(getattr(a, "limit", ""), "limit")
    if raw_lim is not None and (raw_lim < 1 or raw_lim > lib_enrich.ENRICH_LIMIT_MAX):
        raise Refusal(f"limit must be between 1 and {lib_enrich.ENRICH_LIMIT_MAX}, got {raw_lim}")
    limit = raw_lim if raw_lim is not None else lib_enrich.ENRICH_LIMIT_DEFAULT
    budget_s = _opt_float(getattr(a, "budget", ""), "budget") or 0.0
    sources = str(getattr(a, "sources", "") or "").strip() or "musicbrainz,wikipedia"
    retry_errors = _bool_flag(getattr(a, "retry_errors", ""))
    collection = str(getattr(a, "collection", "") or "").strip()

    stop_flag = {"stop": False}

    def _on_stop(_signum: int, _frame: Any) -> None:
        stop_flag["stop"] = True

    old_term = signal.getsignal(signal.SIGTERM)
    old_int = signal.getsignal(signal.SIGINT)
    try:
        signal.signal(signal.SIGTERM, _on_stop)
        signal.signal(signal.SIGINT, _on_stop)
    except ValueError:
        pass
    try:
        rep = lib_enrich.enrich_batch(
            collection,
            limit=limit,
            budget_s=budget_s,
            sources=sources,
            retry_errors=retry_errors,
            should_stop=lambda: stop_flag["stop"],
        )
    except (ValueError, LookupError) as e:
        raise Refusal(str(e)) from None
    finally:
        try:
            signal.signal(signal.SIGTERM, old_term)
            signal.signal(signal.SIGINT, old_int)
        except ValueError:
            pass

    if rep.stopped_by == "busy":
        return f"enrich {rep.collection}: {rep.note} ({rep.remaining} pending); this run did nothing"
    if rep.stopped_by == "empty":
        return f"enrich {rep.collection}: {rep.note}"
    err_bit = f", {rep.errors} errors" if rep.errors else ""
    line = (
        f"enrich {rep.collection}: {rep.done} enriched, {rep.skipped} skipped{err_bit}, "
        f"{rep.tidbits_added} tidbits saved ({rep.requests_made} lookups, {rep.remaining} pending) "
        f"[{rep.stopped_by}] in {rep.elapsed_s:g}s"
    )
    if rep.note:
        line += f" — {rep.note}"
    return line


def v_enrich_status(a: Any) -> str:
    collection = str(getattr(a, "collection", "") or "").strip()
    st = lib_enrich.enrichment_status(collection)
    if not st["collections"]:
        if collection:
            return f"unknown collection {collection!r} in the catalog"
        return "no collections registered in the catalog yet"
    lines = [
        f"catalog enrichment: {st['done']} done, {st['pending']} pending, "
        f"{st['skipped']} skipped, {st['error']} error ({st['total_pairs']} unique artist/album pairs) · "
        f"{st['tidbits_total']} tidbits stored"
    ]
    for c in st["collections"]:
        lines.append(
            f"- {c['name']}: {c['done']} done, {c['pending']} pending, "
            f"{c['skipped']} skipped, {c['error']} error ({c['total']} pairs)"
        )
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  CLI parser
# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.library", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)

    def _add_filter_args(s: Parser) -> None:
        s.add_argument("--query", default="")
        s.add_argument("--artist", default="")
        s.add_argument("--album", default="")
        s.add_argument("--genre", default="")
        s.add_argument("--year", default="")
        s.add_argument("--year-min", dest="year_min", default="")
        s.add_argument("--year-max", dest="year_max", default="")
        s.add_argument("--media-class", dest="media_class", default="")
        s.add_argument("--collection", default="")
        s.add_argument("--max-duration", dest="max_duration", default="")
        s.add_argument("--min-duration", dest="min_duration", default="")
        s.add_argument("--limit", default="")

    for verb, fn in (
        ("collections", v_collections),
        ("add", v_add),
        ("scan", v_scan),
        ("scan-start", v_scan_start),
        ("scan-status", v_scan_status),
        ("scan-stop", v_scan_stop),
        ("find", v_find),
        ("browse", v_browse),
        ("playlist", v_playlist),
        ("tag-class", v_tag_class),
        ("tidbits", v_tidbits),
        ("audit-tags", v_audit_tags),
        ("enrich", v_enrich),
        ("enrich-status", v_enrich_status),
    ):
        s = sub.add_parser(verb)
        s.add_argument("--desk", default="")
        s.add_argument("--seat", default="dj")
        if verb == "add":
            s.add_argument("--name", default="")
            s.add_argument("--root", default="")
            s.add_argument("--kind", default="audio")
            s.add_argument("--include", default="")
            s.add_argument("--exclude", default="")
            s.add_argument("--on-air", dest="on_air", default="")
        elif verb == "scan":
            s.add_argument("--collection", default="")
            s.add_argument("--mode", default="both")
            s.add_argument("--budget", default="")
            s.add_argument("--limit", default="")
            s.add_argument("--allow-prune", dest="allow_prune", default="")
        elif verb == "scan-start":
            s.add_argument("--collection", default="")
            s.add_argument("--mode", default="both")
            s.add_argument("--slice-s", dest="slice_s", default="")
            s.add_argument("--allow-prune", dest="allow_prune", default="")
        elif verb == "find":
            _add_filter_args(s)
        elif verb == "browse":
            s.add_argument("--what", default="artists")
            s.add_argument("--collection", default="")
            s.add_argument("--media-class", dest="media_class", default="")
            s.add_argument("--limit", default="")
        elif verb == "playlist":
            s.add_argument("--name", default="")
            _add_filter_args(s)
        elif verb == "tag-class":
            s.add_argument("--collection", default="")
            s.add_argument("--media-class", dest="media_class", default="")
            s.add_argument("--path-prefix", dest="path_prefix", default="")
        elif verb == "tidbits":
            s.add_argument("--scope", default="")
            s.add_argument("--key", default="")
            s.add_argument("--label", default="")
            s.add_argument("--text", default="")
            s.add_argument("--source", default="")
            s.add_argument("--mark-used", dest="mark_used", default="")
            s.add_argument("--limit", default="")
        elif verb == "audit-tags":
            s.add_argument("--collection", default="")
            s.add_argument("--limit", default="")
        elif verb == "enrich":
            s.add_argument("--collection", default="")
            s.add_argument("--limit", default="")
            s.add_argument("--budget", default="")
            s.add_argument("--sources", default="musicbrainz,wikipedia")
            s.add_argument("--retry-errors", dest="retry_errors", default="")
        elif verb == "enrich-status":
            s.add_argument("--collection", default="")
        s.set_defaults(verb_fn=fn)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


__all__ = ["build_parser", "main"]

if __name__ == "__main__":
    sys.exit(main())
