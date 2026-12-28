"""The ``yt-dlp-intake`` card's verbs: porter's YouTube intake (G2, proposals/google-ecosphere.md §3.5).

``python -m xlii.instrument_scripts.ytdlp_intake <verb> [args]`` brings a
YouTube video's audio or its video into porter's quarantine on the owner's
approve — the same intake every traffic card makes (proposals/porter.md):

* ``audio --url <link> --by owner [--for <seat>]`` — one audio-only stream as
  YouTube serves it (:data:`AUDIO_FORMAT`: m4a, else webm; no conversion, so
  no ffmpeg runs).
* ``download --url <link> --quality 720 --by owner [--for <seat>]`` — the
  video at most that tall: the best video and audio merged into one mp4 where
  ffmpeg is on PATH (yt-dlp's own merger), else the best single file.
* ``handoff --id <intake id> --to <seat> --by owner|job`` — W1's coded check
  over the intake's inbox folder (``transmission.handoff_entries``), the copy
  into ``~/.xlii/agents/<seat>/downloads/``; the inbox is never changed.

Both intakes are ``--by owner`` only (the card's ``plan: true``: a seat
proposes, the owner's ``/play`` line runs it). Before a byte comes in, a look
(``ytdlp.read_info`` with the same format) reads the video: one video (never
a playlist), not live, at most :data:`DURATION_MAX_S` long, and its size where
YouTube says one — over ``porter_gb_per_add`` is refused. Then, under porter's
ledger lock, ``porter_adds_per_day`` (one day cap with Transmission's adds,
Soulseek's gets and the transfer card's pulls — the ledger verb is
:data:`VERB`), a fresh ``inbox/<id>/`` folder (0700) and the ``yt`` ledger
line. yt-dlp then runs with ``ytdlp.FIXED_FLAGS`` (no config, no plugins, no
``--exec``, no cookies, its own downloader), ``--max-filesize`` at the cap,
``--output <inbox>/<video id>.<ext>``, through ``run_reader`` with every file
it writes capped at the cap by the kernel (``RLIMIT_FSIZE``), a throwaway
HOME, its own process group and a clock. Done is exactly one plain file named
``<video id>.<ext>`` of an allowed suffix in the folder and nothing else; the
ledger says ``yt-done`` or ``yt-failed`` and why. Nothing in the inbox is
opened. ``for=<seat>`` posts the stock durable task ``fetch-for-youtube``,
whose one step runs ``handoff --by job`` — proved by
``transmission.approved_continuation`` against the ledger line written here.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import stat
from pathlib import Path
from typing import Any, Optional, Sequence

from xlii.instrument_scripts import Parser, Refusal, play, run_reader
from xlii.instrument_scripts import transmission as tx
from xlii.instrument_scripts import ytdlp as yt

__all__ = ["AUDIO_FORMAT", "FETCH_TASK", "VERB", "check_params", "download_argv", "main", "preview_line",
           "video_format", "yt_done"]

SOURCE = "youtube"
FETCH_TASK = "fetch-for-youtube"      # the stock durable task an intake for=<seat> posts
VERB = "yt"                           # its ledger verb: one of transmission.INTAKE_VERBS (the day cap)
AUDIO_FORMAT = "ba[ext=m4a]/ba[ext=webm]/ba"
QUALITIES = ("360", "480", "720", "1080")
DURATION_MAX_S = 4 * 3600
DOWNLOAD_TIMEOUT_S = 3500.0           # inside the card's own 3600 s
KEEP = {"audio": (".m4a", ".webm", ".opus", ".ogg", ".mp3"), "video": (".mp4", ".webm", ".mkv")}
_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")


def video_format(quality: str, *, merge: bool) -> str:
    """The video's format: at most *quality* lines tall — the best video and
    audio merged (yt-dlp's ffmpeg merger, when ffmpeg is here), else the best
    one file that holds both."""
    q = quality if quality in QUALITIES else "720"
    if merge:
        return f"bv*[height<={q}]+ba/b[height<={q}]/b"
    return f"b[height<={q}]/b"


def _merge() -> bool:
    return shutil.which("ffmpeg") is not None


def download_argv(exe: str, t: yt.Target, fmt: str, folder: Path, cap: int, *, merge: bool) -> list[str]:
    argv = [*yt.base_argv(exe), "--no-playlist", "--format", fmt]
    if merge:
        argv += ["--merge-output-format", "mp4"]
    # a merge writes the video and the audio, then the mp4 of both, before it
    # removes the two: each stream is held to half the cap, so the whole stays
    # within the cap and the disk holds at most twice it for that moment (G2 review L8)
    per = cap // 2 if merge else cap
    return argv + ["--max-filesize", str(per), "--no-mtime", "--no-overwrites",
                   "--output", str(folder / "%(id)s.%(ext)s"), "--", t.url]


def _owners_only(a: argparse.Namespace, verb: str) -> str:
    if str(getattr(a, "by", "") or "").strip() != "owner":
        raise Refusal(f"{verb} is the owner's approve — it runs from the owner's /play line only")
    return "owner"


def _cap(st: dict[str, Any]) -> int:
    return int(float(st["gb_per_add"]) * tx.GB)


def _size(doc: dict[str, Any]) -> Optional[int]:
    """What YouTube says the chosen format(s) weigh, when it says (a merge's
    parts summed); None when any part is unknown."""
    parts = doc.get("requested_formats") if isinstance(doc.get("requested_formats"), list) else [doc]
    total = 0
    for f in parts:
        if not isinstance(f, dict):
            return None
        n = yt._num(f.get("filesize")) or yt._num(f.get("filesize_approx"))
        if n is None:
            return None
        total += n
    return total


def _claim(t: yt.Target, what: str, size: Optional[int], st: dict[str, Any], by: str,
           for_seat: str) -> tuple[str, Path]:
    """Under the ledger lock: the caps, a fresh inbox folder, the ``yt``
    ledger line — ``(id, folder)``. Nothing has come in yet."""
    cap = _cap(st)
    with tx._ledger_lock():
        n, day_cap = tx.adds_today(), int(st["adds_per_day"])
        if n >= day_cap:
            tx.ledger({"verb": "refused-over-cap", "url": t.url, "cap": "porter_adds_per_day", "cap_value": day_cap,
                       "by": by, "source": SOURCE})
            raise Refusal(f"refused: {n} intakes today — the cap porter_adds_per_day is {day_cap}")
        if size is not None and size > cap:
            tx.ledger({"verb": "refused-over-cap", "url": t.url, "size": size, "cap": "porter_gb_per_add",
                       "cap_value": st["gb_per_add"], "by": by, "source": SOURCE})
            raise Refusal(f"refused: YouTube says {tx.human_size(size)} — over the cap porter_gb_per_add of "
                          f"{st['gb_per_add']:g} GB")
        dest = tx.new_inbox_dir()
        entry = {"verb": VERB, "inbox": dest.name, "url": t.url, "video": t.id, "what": what, "size": size,
                 "dir": str(dest), "approved": "owner", "by": by, "source": SOURCE}
        if for_seat:
            entry["for"] = for_seat
        tx.ledger(entry)
    return dest.name, dest


def _outcome(folder: Path, video_id: str, what: str) -> tuple[str, int, str]:
    """``(file, size, '')`` when the intake folder holds exactly one plain
    file ``<video id>.<ext>`` of an allowed suffix (read with ``lstat``,
    never opened), else ``('', 0, why)``."""
    try:
        entries = list(os.scandir(folder))
    except OSError as e:
        return "", 0, f"its inbox folder cannot be read ({type(e).__name__})"
    if len(entries) != 1:
        names = ", ".join(sorted(yt.clean(e.name, 60) for e in entries)[:6]) or "nothing"
        return "", 0, f"the folder holds {len(entries)} entries ({names}), not one finished file"
    e = entries[0]
    st = e.stat(follow_symlinks=False)
    stem, suffix = os.path.splitext(e.name)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        return "", 0, "what arrived is not one plain file"
    if stem != video_id or suffix.lower() not in KEEP[what]:
        return "", 0, f"what arrived ({yt.clean(e.name, 60)}) is not the {what} file asked for"
    return e.name, st.st_size, ""


def _intake(a: argparse.Namespace, what: str) -> str:
    by = _owners_only(a, what)
    for_seat = tx.receiving_seat(a.for_seat) if str(a.for_seat or "").strip() else ""
    t = yt.parse_url(a.url)
    exe = yt.program()
    yt.assert_live("a YouTube intake")
    merge = what == "video" and _merge()
    fmt = AUDIO_FORMAT if what == "audio" else video_format(str(a.quality or "720"), merge=merge)
    doc = yt.read_info(exe, t, fmt=fmt)
    dur = yt._num(doc.get("duration"))
    if dur is not None and dur > DURATION_MAX_S:
        raise Refusal(f"refused: the video is {yt._stamp(dur)} long — an intake is at most "
                      f"{DURATION_MAX_S // 3600} h")
    st = tx.settings()
    cap = _cap(st)
    iid, dest = _claim(t, what, _size(doc), st, by, for_seat)
    ran = run_reader(download_argv(exe, t, fmt, dest, cap, merge=merge), timeout=DOWNLOAD_TIMEOUT_S,
                     max_bytes=1 << 20, fsize=cap, memory=yt.YTDLP_MEMORY)
    why = ""
    if ran.timed_out:
        why = f"yt-dlp did not finish within {DOWNLOAD_TIMEOUT_S / 60:.0f} min — stopped"
    elif ran.code != 0:
        said = yt._said(ran)
        why = f"yt-dlp failed (exit {ran.code})" + (f": {said}" if said else "")
    name, size, bad = _outcome(dest, t.id, what) if not why else ("", 0, "")
    why = why or bad
    if not why and size > cap:
        why = f"{tx.human_size(size)} arrived — over the cap porter_gb_per_add"
    if why:
        with tx._ledger_lock():
            tx.ledger({"verb": f"{VERB}-failed", "inbox": iid, "url": t.url, "reason": why, "by": by,
                       "source": SOURCE})
        raise Refusal(f"intake {iid} failed: {why} — what arrived stays in {dest}/ (nothing there is opened)")
    with tx._ledger_lock():
        tx.ledger({"verb": f"{VERB}-done", "inbox": iid, "url": t.url, "file": name, "size": size, "by": by,
                   "source": SOURCE})
    fetch = _post_fetch_for(iid, for_seat, by) if for_seat else ""
    return (f"{what} of {t.url} · {tx.human_size(size)} → {dest}/{name} as intake {iid} — one file in porter's "
            f"quarantine, never opened; it leaves only through the hand-off check (handoff id={iid} to=<seat>)"
            + fetch)


def v_audio(a: argparse.Namespace) -> str:
    return _intake(a, "audio")


def v_download(a: argparse.Namespace) -> str:
    return _intake(a, "video")


def _post_fetch_for(iid: str, seat: str, by: str) -> str:
    """After an owner-approved intake for=<seat>: the stock ``fetch-for-youtube``
    durable job bound to that intake's inbox id and seat, and its ledger line —
    the one a job's hand-off is later proved against."""
    try:
        from xlii import job_runs
        from xlii.tasks.store import load_stock_pipeline

        rec = job_runs.post(load_stock_pipeline(FETCH_TASK), {"inbox": iid, "seat": seat},
                            project_root=tx.porter_area(), xli_dir=None,
                            options={"yes": True, "confirm_shell": True},
                            posted_by=f"yt-dlp-intake for={seat} (the owner's approve)")
    except Exception as e:  # noqa: BLE001 — the intake stands; the hand-off is the owner's by hand
        why = tx.clean(f"{type(e).__name__}: {e}", 160)
        tx.ledger({"verb": "fetch-for-failed", "inbox": iid, "for": seat, "reason": why, "source": SOURCE})
        return f" · no fetch-for job ({why}); /play yt-dlp-intake handoff id={iid} to={seat} hands it off by hand"
    with tx._ledger_lock():
        tx.ledger({"verb": tx.FETCH_FOR, "inbox": iid, "for": seat, "job": rec["id"], "approved": "owner",
                   "by": by, "source": SOURCE})
    return (f" · fetch-for {seat}: durable job {rec['id']} hands the file to {tx.downloads_dir(seat)}/ if it passes "
            f"the check (jobs://{rec['id']})")


# --------------------------------------------------------------------------- #
#  the hand-off
# --------------------------------------------------------------------------- #

def yt_done(iid: str) -> dict[str, Any]:
    """The ``yt-done`` ledger line of intake *iid*, or a refusal."""
    for e in tx.ledger_reversed():
        if e.get("inbox") != iid:
            continue
        if e.get("verb") == f"{VERB}-done" and e.get("source") == SOURCE:
            return e
        if e.get("verb") == f"{VERB}-failed":
            raise Refusal(f"refused: intake {iid} failed — nothing is handed off")
        if e.get("verb") == VERB:
            break
    raise Refusal(f"refused: {iid} is not a finished YouTube intake of porter's — a hand-off copies a finished "
                  "intake only")


def v_handoff(a: argparse.Namespace) -> str:
    from xlii.instrument_scripts import sockseek as ss

    by, job_id = tx._handoff_authority(a)
    iid = str(a.id or "").strip()
    if not _ID.match(iid):
        raise Refusal("an id is the intake's <yyyymmdd>-<hhmmss>-<6 hex>, as the intake named it")
    seat = tx.receiving_seat(a.to)
    if by == "job":
        tx.approved_continuation(job_id, iid, seat, key="inbox", task=FETCH_TASK, intake=VERB,
                                 by_hand=f"/play yt-dlp-intake handoff id={iid} to={seat}")
    done = yt_done(iid)
    folder = tx.inbox_folder(iid)
    if by == "job":
        tx.claim_job_handoff(job_id, iid, seat, key="inbox")
    kept, size = str(done.get("file") or ""), done.get("size")
    entries = []
    for name, length, why in ss.inbox_entries(folder):
        if name == kept:
            entries.append((name, size if isinstance(size, int) else length, why))
        else:
            entries.append((name, length, lambda: "not the file the intake brought in"))
    copied, held, dest = tx.handoff_entries(folder, entries, seat, _cap(tx.settings()), teller="the intake")
    entry: dict[str, Any] = {"verb": "handoff", "inbox": iid, "seat": seat, "to": str(dest),
                             "copied": [{"file": f, "as": n} for f, n in copied],
                             "held": [{"file": f, "reason": r} for f, r in held], "approved": "owner",
                             "by": "owner" if by == "owner" else f"job {job_id}", "source": SOURCE}
    if job_id:
        entry["job"] = job_id
    with tx._ledger_lock():
        tx.ledger(entry)
    if by == "job":
        return f"handed off {len(copied)}, held {len(held)} — names in porter's ledger"
    lines = [f"held {f}: {r} — left in the inbox" for f, r in held]
    shown = ", ".join(f"downloads/{n}" for _f, n in copied[:6])
    tail = f" · held {len(held)} (named above), left in the inbox" if held else ""
    lines.append(f"handed off {len(copied)} file(s) to {seat}" + (f": {shown}" if shown else "") + tail)
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  the door's hooks
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's static check of a proposed or refused step ('' when fine) —
    nothing is read or sent."""
    try:
        if action_id in ("audio", "download"):
            yt.parse_url(params.get("url"))
            if action_id == "download" and str(params.get("quality") or "720") not in QUALITIES:
                return f"quality is one of {', '.join(QUALITIES)}"
            seat = str(params.get("for") or "").strip()
            if seat:
                why = tx.seat_name_problem(seat)
                if why:
                    return f"for={tx.clean(seat, 40)}: {why}"
        elif action_id == "handoff":
            if not _ID.match(str(params.get("id") or "").strip()):
                return "an id is the intake's <yyyymmdd>-<hhmmss>-<6 hex>, as the intake named it"
            why = tx.seat_name_problem(str(params.get("to") or "").strip())
            if why:
                return f"to=: {why}"
    except Refusal as e:
        return str(e)
    return ""


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """The preview the face shows under a proposed ``/play yt-dlp-intake …``
    line — read here by code from the line's own params and the owner's
    config; nothing is sent to YouTube."""
    st = tx.settings()
    try:
        if action_id in ("audio", "download"):
            t = yt.parse_url(params.get("url"))
            if action_id == "audio":
                what = "its audio (one audio-only stream, m4a or webm, no conversion)"
            else:
                q = str(params.get("quality") or "720")
                what = (f"its video, at most {q} lines tall"
                        + (" (video and audio merged into one mp4 by ffmpeg)" if _merge() else " (one file)"))
            text = (f"{what} of {t.url} — one video, never a playlist or a live stream, at most "
                    f"{DURATION_MAX_S // 3600} h · one file into {tx.inbox_root()}/<a fresh id>/, never opened · "
                    f"refused over porter_gb_per_add of {st['gb_per_add']:g} GB (YouTube's size first, then the "
                    f"bytes as they arrive) · intakes today {tx.adds_today()} of {int(st['adds_per_day'])}")
            seat = str(params.get("for") or "").strip()
            if seat:
                text += (f" · for={tx.clean(seat, 40)}: a durable fetch-for-youtube job then copies it into "
                         f"{tx.downloads_dir(seat)}/ if it passes the hand-off check — else it is held, named")
            return text
        if action_id == "handoff":
            seat = tx.clean(str(params.get("to") or ""), 40)
            return (f"hand off intake {tx.clean(str(params.get('id') or ''), 40)} to {seat}: its file is checked "
                    "(the suffix allowlist, its first bytes, the size cap, inside the inbox, no links) and COPIED to "
                    f"{tx.downloads_dir(seat) if seat else '<seat>/downloads'}/, or held in the inbox, named; the "
                    "inbox is never changed")
    except Refusal as e:
        return f"preview refused: {e}"
    return ""


def _parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.ytdlp_intake", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    for name, fn in (("audio", v_audio), ("download", v_download)):
        s = sub.add_parser(name)
        s.add_argument("--url", default="")
        s.add_argument("--quality", default="720")
        s.add_argument("--by", default="")
        s.add_argument("--for", dest="for_seat", default="")
        s.set_defaults(verb_fn=fn)
    s = sub.add_parser("handoff")
    s.add_argument("--id", required=True)
    s.add_argument("--to", required=True)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_handoff)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run one verb; everything it prints passes the ledger's scrub first."""
    import contextlib
    import io
    import sys

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = play(_parser(), argv)
    sys.stdout.write(tx.scrub(out.getvalue()))
    sys.stderr.write(tx.scrub(err.getvalue()))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
