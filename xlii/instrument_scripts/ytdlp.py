"""The ``yt-dlp`` card's verbs: a YouTube video's details and subtitles on this box (G2).

proposals/google-ecosphere.md §3.5. ``python -m xlii.instrument_scripts.ytdlp
<verb> [args]`` runs the owner's ``yt-dlp`` with a FIXED argv — never a shell,
never a flag a seat or a page wrote:

* ``info --url <link>`` — a look: ``--dump-single-json`` (nothing downloaded)
  of one video, or of a playlist read flat (at most :data:`PLAYLIST_MAX`
  entries — a longer one is refused), boiled down to the details a study
  needs (title, channel, date, duration, chapters, description, the subtitle
  languages). Its answer is a stranger's words: fenced on the card.
* ``transcript --url <link> --langs en --into <new folder> --desk <desk>
  --by <seat>`` — subtitles only (``--skip-download --write-subs
  --write-auto-subs --sub-format vtt``, a manual track before YouTube's
  automatic one, the language keys picked in code from the video's own list),
  written into a NEW folder in the playing seat's own area as the ``.vtt``
  files and ``transcript.txt``: plain text, a ``[m:ss]`` stamp every
  :data:`STAMP_EVERY_S` seconds, the rolling repeats of automatic captions
  dropped.

The links: http(s) only, a YouTube host (:data:`HOSTS`), no login, no port;
read into a video id (or a playlist id) and handed to yt-dlp REBUILT from that
id (``https://www.youtube.com/watch?v=<id>``) after ``--`` — so nothing the
caller typed reaches yt-dlp but eleven checked characters. A channel page, a
search page, a live stream (or one not yet aired, or still being processed) is
refused by name. Every run carries :data:`FIXED_FLAGS`: no config file is read
(``--ignore-config``, and a throwaway HOME), no plugin is loaded
(``--no-plugin-dirs`` — yt-dlp 2025.02.19 or newer), no ``--exec`` hook runs
(``--no-exec``), no cookie is read or written, no cache is kept, and every
download is yt-dlp's own (``--downloader native``: no aria2c, curl, wget or
ffmpeg downloader). yt-dlp runs through :func:`~xlii.instrument_scripts.run_reader`:
its own process group, an env of PATH, HOME and the locale only, a CPU and a
wall clock, its answer capped — and for ``transcript`` a file it writes may be
at most :data:`SUB_FILE_MAX` bytes, into a private temp folder; this script
copies the subtitle files it asked for into the new folder (``O_EXCL``, never
through a link), nothing else.

The audio and the video of a video are not here: they are porter's
(``ytdlp_intake``, the ``yt-dlp-intake`` traffic card) — a stranger's file
lands in porter's quarantine on the owner's approve, never in a seat's folder.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import re
import shutil
import stat
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence
from urllib.parse import parse_qs, urlsplit

from xlii.instrument_scripts import Parser, Refusal, play, run_reader

__all__ = ["FIXED_FLAGS", "HOSTS", "PLAYLIST_MAX", "Target", "check_params", "info_argv", "main", "parse_langs",
           "parse_url", "pick_tracks", "subs_argv", "summary", "vtt_lines", "vtt_to_text"]

PROGRAM = "yt-dlp"
CARD = "yt-dlp"
HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"})
URL_MAX = 2048
PLAYLIST_MAX = 50                    # entries a playlist look may hold
INFO_TIMEOUT_S = 90.0
SUBS_TIMEOUT_S = 180.0
INFO_MAX = 32 << 20                  # a video's JSON (every format) runs to megabytes
SUB_FILE_MAX = 16 << 20              # one subtitle file
YTDLP_MEMORY = 8 << 30               # yt-dlp's address space (a JS runtime reserves a lot of it)
LANGS_MAX = 5
SHOW_MAX = 100_000                   # transcript characters in the answer (the file keeps all)
STAMP_EVERY_S = 30                   # a [m:ss] stamp at least this often
DESCRIPTION_MAX = 5000
CHAPTERS_MAX = 200
TAGS_MAX = 30
SUBS_LISTED_MAX = 60
LIVE_STATES = ("is_live", "is_upcoming", "post_live")
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_LIST_ID = re.compile(r"^[A-Za-z0-9_-]{2,64}$")
_LANG = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8}){0,3}$")

# Every yt-dlp run starts with these (and ends with ``-- <url rebuilt from its id>``).
FIXED_FLAGS: tuple[str, ...] = (
    "--ignore-config",            # no system, user or portable config file
    "--no-plugin-dirs",           # no plugin from any folder (yt-dlp 2025.02.19+)
    "--no-exec",                  # no --exec hook, whatever else asked for one
    "--no-cache-dir",             # nothing kept between runs
    "--no-cookies",               # no cookie file read or written
    "--no-batch-file",            # the one URL, never a list from a file
    "--downloader", "native",     # yt-dlp's own downloader for every protocol
    "--no-progress",
)


# --------------------------------------------------------------------------- #
#  a link: a YouTube host, one video id (or a playlist id), rebuilt
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Target:
    kind: str                         # video | playlist
    id: str

    @property
    def url(self) -> str:
        if self.kind == "playlist":
            return f"https://www.youtube.com/playlist?list={self.id}"
        return f"https://www.youtube.com/watch?v={self.id}"


def _odd(text: str) -> bool:
    return any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp", "Zs") for c in text)


def parse_url(raw: Any, *, playlist_ok: bool = False) -> Target:
    """A YouTube link as this card takes it — static, nothing sent: http(s),
    a host of :data:`HOSTS`, no login, no port; ``watch?v=``, ``youtu.be/``,
    ``/shorts/``, ``/live/``, ``/embed/`` name one video (a ``list=`` beside
    ``v=`` is dropped: one video); ``/playlist?list=`` a playlist, only where
    *playlist_ok*. Anything else is refused by name."""
    text = str(raw or "").strip()
    if not text:
        raise Refusal("give a YouTube link: url=https://www.youtube.com/watch?v=… (or youtu.be/…)")
    if len(text) > URL_MAX:
        raise Refusal(f"a link is at most {URL_MAX} characters")
    if _odd(text):
        raise Refusal("a link with a space, a control or a format character — yt-dlp is never handed one")
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise Refusal("that link does not read as a URL") from None
    if parts.scheme.lower() not in ("http", "https"):
        raise Refusal(f"{parts.scheme or 'a link with no scheme'}: a YouTube link is http(s) only")
    if parts.username is not None or parts.password is not None:
        raise Refusal("a link with a login in it (user@host) is refused — yt-dlp gets none")
    if port is not None:
        raise Refusal("a link with a port is refused — YouTube's own hosts only")
    host = (parts.hostname or "").lower()
    if host not in HOSTS:
        raise Refusal(f"{host or 'no host'} is not YouTube — the card reads {', '.join(sorted(HOSTS))} only")
    path = parts.path or "/"
    query = parse_qs(parts.query, keep_blank_values=True)
    vid = ""
    if host == "youtu.be":
        vid = path.strip("/").split("/")[0]
    elif path.rstrip("/") == "/watch":
        vid = (query.get("v") or [""])[0]
    elif re.match(r"^/(shorts|live|embed|v)/[^/]+/?$", path):
        vid = path.strip("/").split("/")[1]
    elif path.rstrip("/") == "/playlist":
        lid = (query.get("list") or [""])[0]
        if not playlist_ok:
            raise Refusal("a playlist is refused here — one video at a time (watch?v=…)")
        if not _LIST_ID.match(lid):
            raise Refusal("that playlist link has no playlist id (list=…)")
        return Target("playlist", lid)
    else:
        raise Refusal("a channel, a search or a page is not a video — name one video (watch?v=…, youtu.be/…)"
                      + (" or a playlist (playlist?list=…)" if playlist_ok else "")
                      + "; a channel's newest videos are youtube channel-rss")
    if not _VIDEO_ID.match(vid):
        raise Refusal("that link has no video id (eleven letters, digits, - or _)")
    return Target("video", vid)


def program() -> str:
    exe = shutil.which(PROGRAM)
    if not exe:
        raise Refusal("yt-dlp is not on PATH — install it (pipx install yt-dlp, or your package manager's yt-dlp)")
    return exe


def assert_live(what: str) -> None:
    from xlii.power import HouseDark
    from xlii.power import assert_live as _live

    try:
        _live(what=what)
    except HouseDark as e:
        raise Refusal(f"{e} — nothing was sent") from None


# --------------------------------------------------------------------------- #
#  info
# --------------------------------------------------------------------------- #

JS_RUNTIMES_SINCE = (2025, 11, 12)    # the yt-dlp that has --js-runtimes (YouTube's challenge, on deno)
_VERSIONS: dict[str, tuple] = {}


def ytdlp_version(exe: str) -> tuple:
    """``(year, month, day)`` of the yt-dlp at *exe* (``--version``, read once
    per process through the same bare runner), ``()`` when it does not say."""
    if exe not in _VERSIONS:
        from xlii import instrument_scripts as _door

        try:
            ran = _door.run_reader([exe, "--version"], timeout=20, max_bytes=4096, memory=YTDLP_MEMORY)
            m = re.search(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", ran.out or "")
            _VERSIONS[exe] = tuple(int(x) for x in m.groups()) if m and ran.code == 0 else ()
        except Refusal:
            _VERSIONS[exe] = ()
    return _VERSIONS[exe]


def base_argv(exe: str) -> list[str]:
    """yt-dlp and :data:`FIXED_FLAGS` — plus ``--js-runtimes deno`` on a yt-dlp
    that has the flag (2025.11.12+), so the JS runtime it may run for
    YouTube's challenge is named, never guessed; ``--remote-components`` is
    never passed (no script is fetched from the network)."""
    js = ["--js-runtimes", "deno"] if ytdlp_version(exe) >= JS_RUNTIMES_SINCE else []
    return [exe, *FIXED_FLAGS, *js]


def info_argv(exe: str, t: Target, *, fmt: str = "") -> list[str]:
    """The look's argv: one video's JSON (``--no-playlist``), or a playlist
    read flat, its first :data:`PLAYLIST_MAX` + 1 entries (one more than the
    cap, so a longer playlist is seen and refused)."""
    argv = [*base_argv(exe), "--dump-single-json"]
    if t.kind == "playlist":
        argv += ["--flat-playlist", "--playlist-items", f"1:{PLAYLIST_MAX + 1}"]
    else:
        argv += ["--no-playlist"]
    if fmt:
        argv += ["--format", fmt]
    return argv + ["--", t.url]


def clean(v: Any, limit: int = 300, *, lines: bool = False) -> str:
    """A stranger's string: control and format characters dropped (line
    breaks kept when *lines*), at most *limit* characters."""
    s = str(v if v is not None else "")
    keep = "\n" if lines else ""
    s = "".join(c for c in s if c in keep or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp"))
    if not lines:
        s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _said(ran: Any) -> str:
    """yt-dlp's own last error line, cleaned (a stranger's reason: fenced on the card)."""
    lines = [ln for ln in (ran.err or "").splitlines() if ln.strip()]
    errs = [ln for ln in lines if ln.lstrip().startswith("ERROR")] or lines
    return clean(errs[-1], 240) if errs else ""


def _ran_ok(ran: Any, what: str) -> None:
    if ran.timed_out:
        raise Refusal(f"yt-dlp did not finish the {what} in time — stopped")
    if ran.code != 0:
        said = _said(ran)
        if ran.code == 2 and "no such option" in said:
            raise Refusal(f"this yt-dlp is too old for the card ({said}) — it needs 2025.02.19 or newer "
                          "(--no-plugin-dirs); update yt-dlp")
        raise Refusal(f"yt-dlp failed the {what} (exit {ran.code})" + (f": {said}" if said else ""))


def read_info(exe: str, t: Target, *, fmt: str = "") -> dict[str, Any]:
    """yt-dlp's JSON for *t* — refused when it is not what the link named
    (another id, a playlist for a video), a live stream, or a playlist over
    :data:`PLAYLIST_MAX`."""
    ran = run_reader(info_argv(exe, t, fmt=fmt), timeout=INFO_TIMEOUT_S, max_bytes=INFO_MAX, memory=YTDLP_MEMORY)
    if ran.truncated:
        raise Refusal(f"yt-dlp's answer is over {INFO_MAX >> 20} MB — refused")
    _ran_ok(ran, "look")
    doc: Any = None
    for line in reversed(ran.out.splitlines()):
        if line.lstrip().startswith("{"):
            try:
                doc = json.loads(line)
            except (ValueError, RecursionError):
                doc = None
            break
    if not isinstance(doc, dict):
        raise Refusal("yt-dlp printed no details")
    is_list = doc.get("_type") == "playlist"
    if t.kind == "video":
        if is_list or str(doc.get("id") or "") != t.id:
            raise Refusal("yt-dlp answered for something else than the video the link named — refused")
        if doc.get("is_live") is True or doc.get("live_status") in LIVE_STATES:
            raise Refusal("a live stream (or one not aired yet, or still being processed) is refused — "
                          "ask again once it is an ordinary video")
    else:
        entries = doc.get("entries") if isinstance(doc.get("entries"), list) else []
        count = doc.get("playlist_count")
        if len(entries) > PLAYLIST_MAX or (isinstance(count, int) and not isinstance(count, bool)
                                           and count > PLAYLIST_MAX):
            raise Refusal(f"a playlist of more than {PLAYLIST_MAX} videos is refused — name its videos one "
                          "at a time")
    return doc


def _num(v: Any) -> Optional[int]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 or v > 10**15:
        return None
    return int(v)


def _stamp(sec: Any) -> str:
    s = _num(sec)
    if s is None:
        return "?"
    h, rem = divmod(s, 3600)
    return f"{h}:{rem // 60:02d}:{rem % 60:02d}" if h else f"{rem // 60}:{rem % 60:02d}"


def summary(doc: dict[str, Any], t: Target) -> dict[str, Any]:
    """What a study needs of yt-dlp's JSON — every string cleaned and capped,
    the link rebuilt from the id (never the page's own)."""
    if t.kind == "playlist":
        entries = [e for e in (doc.get("entries") or []) if isinstance(e, dict)][:PLAYLIST_MAX]
        return {"kind": "playlist", "id": t.id, "url": t.url, "title": clean(doc.get("title")),
                "channel": clean(doc.get("channel") or doc.get("uploader"), 120),
                "videos": [{"id": str(e.get("id")) if _VIDEO_ID.match(str(e.get("id") or "")) else "?",
                            "title": clean(e.get("title"), 200), "duration": _stamp(e.get("duration"))}
                           for e in entries]}
    desc = clean(doc.get("description"), DESCRIPTION_MAX, lines=True)
    chapters = []
    for c in (doc.get("chapters") or [])[:CHAPTERS_MAX]:
        if isinstance(c, dict):
            chapters.append({"at": _stamp(c.get("start_time")), "title": clean(c.get("title"), 200)})
    manual = sorted(str(k) for k in (doc.get("subtitles") or {}) if _LANG.match(str(k)))
    auto = [str(k) for k in (doc.get("automatic_captions") or {}) if _LANG.match(str(k))]
    out = {"kind": "video", "id": t.id, "url": t.url, "title": clean(doc.get("title")),
           "channel": clean(doc.get("channel") or doc.get("uploader"), 120),
           "channel_id": clean(doc.get("channel_id"), 40), "upload_date": clean(doc.get("upload_date"), 12),
           "duration": _stamp(doc.get("duration")), "views": _num(doc.get("view_count")),
           "likes": _num(doc.get("like_count")), "comments": _num(doc.get("comment_count")),
           "language": clean(doc.get("language"), 16),
           "categories": [clean(c, 60) for c in (doc.get("categories") or [])[:5]],
           "tags": [clean(c, 60) for c in (doc.get("tags") or [])[:TAGS_MAX]],
           "chapters": chapters,
           "subtitles": manual[:SUBS_LISTED_MAX],
           "automatic_captions": len(auto),
           "description": desc}
    return out


LOOKS_DEFAULT = 50
LOOKS_FILE = "ytdlp-looks.json"


def looks_cap() -> int:
    """``ytdlp_looks_per_day`` from the GLOBAL config (no seat writes it)."""
    import warnings

    from xlii.config import GlobalConfig, global_config_dir

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            v = getattr(GlobalConfig.load(global_config_dir() / "config.json"), "ytdlp_looks_per_day", LOOKS_DEFAULT)
    except Exception:  # noqa: BLE001 — an unreadable config means the default
        v = LOOKS_DEFAULT
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else LOOKS_DEFAULT


def count_look(by: str) -> None:
    """A seat's look (``info``, ``transcript``) against ``ytdlp_looks_per_day``
    — all seats together, a day at a time, counted under the config dir with
    a lock (G2 review L7). The owner's line and the house (a job the owner
    posted, the watch engine) are not counted."""
    import fcntl
    import time as _time

    from xlii.config import global_config_dir
    from xlii.seat_caps import is_seat

    if not is_seat(by):
        return
    cap = looks_cap()
    d = global_config_dir()
    d.mkdir(parents=True, exist_ok=True)
    fd = os.open(d / LOOKS_FILE, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            doc = json.loads(fh.read() or "{}")
        except ValueError:
            doc = {}
        day = _time.strftime("%Y-%m-%d")
        n = int(doc.get("count") or 0) if isinstance(doc, dict) and doc.get("day") == day else 0
        if n >= cap:
            raise Refusal(f"refused: {n} YouTube looks by seats today — the cap ytdlp_looks_per_day is {cap} "
                          "(the owner's own /play line is not counted)")
        fh.seek(0)
        fh.truncate()
        fh.write(json.dumps({"day": day, "count": n + 1}))


def v_info(a: argparse.Namespace) -> str:
    t = parse_url(a.url, playlist_ok=True)
    exe = program()
    assert_live("a YouTube look")
    count_look(str(a.by or ""))
    return json.dumps(summary(read_info(exe, t), t), ensure_ascii=False, indent=1)


# --------------------------------------------------------------------------- #
#  transcript: subtitles only, into a NEW folder in the seat's own area
# --------------------------------------------------------------------------- #

def parse_langs(raw: Any) -> list[str]:
    """``en`` or ``en,de-DE`` — at most :data:`LANGS_MAX` language codes
    (letters, then up to three ``-part``s): never a pattern, never ``all``,
    never ``live_chat``."""
    items = [x.strip() for x in str(raw or "").split(",") if x.strip()]
    if not items:
        raise Refusal("name a subtitle language: langs=en (or en,de)")
    if len(items) > LANGS_MAX:
        raise Refusal(f"at most {LANGS_MAX} languages")
    for x in items:
        if x.lower() in ("all", "und"):
            raise Refusal(f"{x!r} is not one language — name the languages (en, de)")
        if not _LANG.match(x):
            raise Refusal(f"{clean(x, 20)!r} is not a language code (en, en-GB, pt-BR) — never a pattern")
    return list(dict.fromkeys(items))


def pick_tracks(doc: dict[str, Any], langs: list[str]) -> list[tuple[str, str]]:
    """``(yt-dlp's language key, manual|automatic)`` per asked language, in
    the asked order: the video's own subtitles first (``en`` also takes
    ``en-US``), then YouTube's automatic captions (``en``, ``en-orig``).
    Keys are read from the video's own lists and checked — yt-dlp gets exact
    keys, never a pattern."""
    manual = [str(k) for k in (doc.get("subtitles") or {}) if _LANG.match(str(k))]
    auto = [str(k) for k in (doc.get("automatic_captions") or {}) if _LANG.match(str(k))]
    out: list[tuple[str, str]] = []
    for lang in langs:
        low = lang.lower()
        hit = next((k for k in manual if k.lower() == low), "") or next(
            (k for k in sorted(manual) if k.lower().startswith(low + "-")), "")
        if hit:
            out.append((hit, "manual"))
            continue
        hit = next((k for k in auto if k.lower() == low), "") or next(
            (k for k in auto if k.lower() == low + "-orig"), "")
        if hit:
            out.append((hit, "automatic"))
    return list(dict.fromkeys(out))


def subs_argv(exe: str, t: Target, keys: list[str], workdir: str) -> list[str]:
    return [*base_argv(exe), "--no-playlist", "--skip-download", "--write-subs", "--write-auto-subs",
            "--sub-langs", ",".join(keys), "--sub-format", "vtt",
            "--output", os.path.join(workdir, "%(id)s.%(ext)s"), "--", t.url]


_CUE = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s+-->\s+")
_TAG = re.compile(r"<[^>]*>")


def vtt_lines(vtt: str) -> list[tuple[float, str]]:
    """A WebVTT file's cue text as ``(start seconds, line)``: tags stripped
    (YouTube's word timings ``<00:00:01.234><c>``), entities read, the rolling
    repeats of automatic captions (a cue's first line is the last cue's
    second) dropped, NOTE/STYLE/REGION blocks skipped."""
    out: list[tuple[float, str]] = []
    recent: list[str] = []
    # cues part at an EMPTY line; a line of spaces is a cue's own (YouTube's
    # automatic captions open each cue with one)
    for block in re.split(r"\r?\n\r?\n", vtt.replace("\ufeff", "")):
        rows = [r for r in block.splitlines() if r.strip()]
        start = None
        body: list[str] = []
        for r in rows:
            m = _CUE.match(r.strip())
            if start is None and m:
                h, mi, s, ms = m.groups()
                start = int(h or 0) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000
                continue
            if start is not None:
                body.append(r)
        if start is None:
            continue
        for r in body:
            line = " ".join(html.unescape(_TAG.sub("", r)).replace("\xa0", " ").split())
            # a speaker's own brackets become parentheses: no cue text can forge a [m:ss] stamp
            line = clean(line, 2000).replace("[", "(").replace("]", ")")
            if not line or line in recent:
                continue
            out.append((start, line))
            recent = (recent + [line])[-3:]
    return out


def vtt_to_text(vtt: str, every: int = STAMP_EVERY_S) -> str:
    """Plain text with a ``[m:ss]`` stamp at least every *every* seconds."""
    paras: list[str] = []
    cur: list[str] = []
    at = -1.0
    for start, line in vtt_lines(vtt):
        if at < 0 or start - at >= every:
            if cur:
                paras.append(" ".join(cur))
            cur, at = [f"[{_stamp(start)}]", line], start
        else:
            cur.append(line)
    if cur:
        paras.append(" ".join(cur))
    return "\n".join(paras)


def _areas(desk: str) -> list[Path]:
    from xlii.project_paths import xlii_user_root

    roots = [Path(os.path.normpath(str(xlii_user_root() / "agents")))]
    if desk:
        roots.append(Path(os.path.normpath(os.path.join(os.path.expanduser(desk), ".xlii", "agents"))))
    return roots


def into_folder(raw: Any, *, desk: str, by: str) -> tuple[Path, tuple[str, ...]]:
    """``(the agents root, the parts below it — the seat's area first)`` for a NEW folder the
    transcript goes into — static, nothing made: inside the playing seat's own
    area (``~/.xlii/agents/<seat>/…`` or ``<desk>/.xlii/agents/<seat>/…``;
    the owner's and the house's line: any seat's but porter's), never the
    area itself, no hidden part below it (a desk's ``.xlii`` is xlii's), and
    nothing by that name yet."""
    from xlii.project_paths import seat_slug
    from xlii.seat_caps import is_seat

    value = str(raw or "").strip()
    if not value:
        raise Refusal("name the NEW folder the transcript goes into: into=<a folder in your own area>")
    if _odd(value.replace(" ", "x")):
        raise Refusal("a folder name with a control or format character is refused")
    p = os.path.expanduser(value)
    if not os.path.isabs(p):
        if not desk:
            raise Refusal("a relative folder needs the desk it is read from")
        p = os.path.join(os.path.expanduser(desk), p)
    p = os.path.normpath(p)
    if os.path.lexists(p):
        raise Refusal(f"{p} already exists — the transcript goes into a NEW folder; name another")
    who = str(by or "").strip()
    for root in _areas(desk):
        rel = os.path.relpath(p, root)
        if rel == "." or rel.startswith(".."):
            continue
        parts = tuple(Path(rel).parts)
        if len(parts) < 2:
            raise Refusal(f"{p} is a seat's whole area — name a NEW folder inside it")
        area = parts[0]
        if area == "porter":
            raise Refusal("porter's area holds strangers' files in quarantine — a transcript goes into another "
                          "seat's area")
        if is_seat(who) and area != seat_slug(who):
            raise Refusal(f"{p} is in {area}'s area — a seat writes a transcript into its own area only "
                          f"(~/.xlii/agents/{seat_slug(who)}/…)")
        if any(x.startswith(".") for x in parts[1:]):
            raise Refusal(f"{p} has a hidden folder on its path — a desk's .xlii is xlii's; name a plain folder")
        return root, parts
    raise Refusal("a transcript goes into the playing seat's own area — ~/.xlii/agents/<seat>/<folder> or "
                  "<desk>/.xlii/agents/<seat>/<folder>")


def make_folder(root: Path, parts: tuple[str, ...]) -> int:
    """Make the new folder (0700) below the agents root *root*: every level
    from the seat's area down (``<seat>/…``) opened without following a link
    — a seat's area that is itself a link is refused (G2 review L1) — the
    last one created exclusively; its descriptor (the caller closes it)."""
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
    fd = os.open(root, flags)
    area = root
    try:
        for i, name in enumerate(parts):
            last = i == len(parts) - 1
            try:
                os.mkdir(name, 0o700, dir_fd=fd)
            except FileExistsError:
                if last:
                    raise Refusal(f"{area.joinpath(*parts)} already exists — a NEW folder only") from None
            try:
                nfd = os.open(name, flags | os.O_NOFOLLOW, dir_fd=fd)
            except OSError:
                raise Refusal(f"{area.joinpath(*parts[: i + 1])} is a link or not a folder — never written "
                              "through") from None
            os.close(fd)
            fd = nfd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _write_in(dir_fd: int, name: str, data: bytes) -> None:
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dir_fd)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def _read_sub(path: str) -> str:
    """A subtitle file yt-dlp wrote in the temp folder: a regular file (no
    link), at most :data:`SUB_FILE_MAX`, read as UTF-8, a WEBVTT header —
    else ''."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return ""
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            return ""
        data = fh.read(SUB_FILE_MAX + 1)
    if len(data) > SUB_FILE_MAX:
        return ""
    vtt = data.decode("utf-8", "replace")
    return vtt if vtt.lstrip("\ufeff").startswith("WEBVTT") else ""


def v_transcript(a: argparse.Namespace) -> str:
    t = parse_url(a.url)
    langs = parse_langs(a.langs)
    area, parts = into_folder(a.into, desk=str(a.desk or ""), by=str(a.by or ""))
    exe = program()
    assert_live("a YouTube transcript")
    count_look(str(a.by or ""))
    doc = read_info(exe, t)
    tracks = pick_tracks(doc, langs)
    if not tracks:
        manual = sorted(str(k) for k in (doc.get("subtitles") or {}) if _LANG.match(str(k)))
        n_auto = len([k for k in (doc.get("automatic_captions") or {}) if _LANG.match(str(k))])
        raise Refusal(f"no subtitles in {', '.join(langs)} for {t.url} — it has "
                      + (f"subtitles in {', '.join(manual[:12])}" if manual else "no subtitles of its own")
                      + f" and automatic captions in {n_auto} language(s)")
    got: list[tuple[str, str, str]] = []
    with tempfile.TemporaryDirectory(prefix="xlii-ytdlp-subs-") as work:
        ran = run_reader(subs_argv(exe, t, [k for k, _ in tracks], work), timeout=SUBS_TIMEOUT_S,
                         max_bytes=1 << 20, fsize=SUB_FILE_MAX, memory=YTDLP_MEMORY)
        _ran_ok(ran, "subtitles")
        for key, kind in tracks:
            vtt = _read_sub(os.path.join(work, f"{t.id}.{key}.vtt"))
            if vtt:
                got.append((key, kind, vtt))
    if not got:
        raise Refusal(f"yt-dlp wrote no readable subtitles for {t.url} ({', '.join(k for k, _ in tracks)})")
    # only cleaned text is kept (G2 review L2): no raw .vtt leaves the temp folder
    fd = make_folder(area, parts)
    folder = area.joinpath(*parts)
    names = []
    try:
        for i, (key, kind, vtt) in enumerate(got):
            text = vtt_to_text(vtt)
            head = (f"# {clean(doc.get('title'), 200)} — {t.url}\n# subtitles: {key} ({kind}) · "
                    f"{_stamp(doc.get('duration'))}\n\n")
            names.append("transcript.txt" if i == 0 else f"transcript.{key}.txt")
            _write_in(fd, names[-1], (head + text + "\n").encode("utf-8"))
            if i == 0:
                body, key0, kind0 = text, key, kind
    finally:
        os.close(fd)
    n = body.count("\n") + 1 if body else 0
    return (f"transcript of {t.url} · {key0} ({kind0}) · {n} line(s) · {_stamp(doc.get('duration'))} · kept in "
            f"{folder}/ ({', '.join(names)})\n\n{shown_transcript(body)}")


def shown_transcript(body: str, cap: int = SHOW_MAX) -> str:
    """The transcript as the answer carries it — whole, or cut at a line
    within *cap* characters with one plain line that says where (never a
    pointer to the file: the answer is the fenced copy, G2 review M1)."""
    if len(body) <= cap:
        return body
    cut = body.rfind("\n", 0, cap)
    cut = cut if cut > 0 else cap
    last = body[:cut].rsplit("\n", 1)[-1]
    at = last[1: last.index("]")] if last.startswith("[") and "]" in last else "?"
    return (body[:cut] + f"\n— the transcript is cut here, after {at}: {cut} of {len(body)} characters "
            "(the rest is not in this answer)")


# --------------------------------------------------------------------------- #
#  the door's hook
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's static check of a step's params ('' when fine) — nothing is sent."""
    try:
        if action_id == "info":
            parse_url(params.get("url"), playlist_ok=True)
        elif action_id == "transcript":
            parse_url(params.get("url"))
            parse_langs(params.get("langs") or "en")
            if not str(params.get("into") or "").strip():
                return "name the NEW folder the transcript goes into: into=<a folder in your own area>"
    except Refusal as e:
        return str(e)
    return ""


def _parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.ytdlp", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    s = sub.add_parser("info")
    s.add_argument("--url", default="")
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_info)
    s = sub.add_parser("transcript")
    s.add_argument("--url", default="")
    s.add_argument("--langs", default="en")
    s.add_argument("--into", default="")
    s.add_argument("--desk", default="")
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_transcript)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    return play(_parser(), argv)


if __name__ == "__main__":
    raise SystemExit(main())
