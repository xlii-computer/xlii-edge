"""The radio card's verbs (proposals/radio.md R0) — ``xlii/stock_plugins/radio.md``.

``python -m xlii.instrument_scripts.radio <verb> --desk <desk> …``

* ``start`` checks what will play (a setlist by name or path, or a folder),
  refuses a second station, starts ``python -m xlii.radio serve`` in its own
  session (it outlives this call) and waits until it is listening; answers
  where to tune in.
* ``stop`` ends the running station — only a process that IS the station
  (its command line says so), never a pid the state file merely names.
* ``status`` asks the station on loopback: what plays, for how long, who is
  listening. Free; reads nothing else.
* ``now`` (R1) is dj's answer to "what's playing": the track by its tags,
  how far in, what is up next, who is listening by their tailnet names.
* ``next`` cuts the playing track; ``queue item=`` puts a setlist, a folder
  or a track up next — both through the station's loopback door with its
  token (the state file holds it, 0600).
* ``like item=`` (R3) builds a setlist like a setlist, a track or an artist
  from the play ledger and the tags — shown, written as dj's
  ``like-<name>.m3u``, never played: the owner says when.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, play

# How long start waits for the station to say it is on. The station lists its
# tracks before it opens its doors, and on a share that is seconds for a big
# folder (3,846 tracks: 6.8 s, measured 2026-12-09); a station that dies is
# noticed at once, so the wait is only ever spent on one that is still coming.
START_WAIT_S = 60.0


def _tune_in(st: dict) -> str:
    from xlii.radio import listen_urls, page_url

    urls = listen_urls(st)
    who = ("anyone in your tailnet (radio.allow, radio.deny and radio.only_mine narrow it)"
           if any(h != "127.0.0.1" for h in st.get("binds") or []) else "this box only — the tailnet is not up")
    # the page first (2026-10-25: the owner opened the /radio stream in a phone
    # browser and saw only its bare player — no buttons, no Ask dj box)
    return (f"open on a phone or any browser: {page_url(st)} — the player, what is on, Next, Stop and Ask dj"
            f" · {who}\nstream only (VLC, a car): {' · '.join(urls)}")


def v_start(a: Any) -> str:
    from xlii import radio

    running = radio.read_state()
    if running is not None:
        raise Refusal(f"a station is already on ({running.get('source')}) — stop it first")
    given = [x for x in (str(a.list or "").strip(), str(a.folder or "").strip()) if x]
    talk = str(getattr(a, "talk", "") or "").strip().lower() in ("yes", "true", "1", "on")
    if talk and given:
        raise Refusal("talk=yes is the station with no music (walkie-talkie) — leave list= and folder= out")
    if not talk and len(given) != 1:
        raise Refusal("give list=<a setlist name or .m3u> or folder=<a folder of music>, one of them "
                      "(or talk=yes for the walkie-talkie with no music)")
    refused_air: list[tuple[Path, str]] = []
    if talk:
        tracks, source, flag = [Path("talk")], "talk only (no music)", ["--talk"]
    elif str(a.list or "").strip():
        path = radio.resolve_list(a.list, a.desk)
        if not path.is_file():
            raise Refusal(f"no setlist {path.name} — dj keeps them in .xlii/agents/dj/setlist/ (save-list makes one)")
        tracks, refused_air = radio.filter_on_air(radio.tracks_from_m3u(path))
        source, flag = f"setlist {path.stem}", ["--list", str(path)]
    else:
        folder = radio.item_path(str(a.folder), a.desk)
        if not folder.is_dir():
            raise Refusal(f"no such folder: {a.folder}")
        # only whether there is music: the station lists the folder itself, and listing
        # it here as well doubled a big artist's start on the share (7 s, twice)
        tracks, refused_air = radio.folder_tracks_for_station(folder, limit=1)
        source, flag = f"folder {folder.name}", ["--folder", str(folder)]
    if not tracks:
        if refused_air:
            raise Refusal(refused_air[0][1])
        raise Refusal(f"nothing playable in the {source} ({', '.join(sorted(radio.AUDIO_SUFFIXES))})")
    shuffle = str(a.shuffle or "").strip().lower() in ("yes", "true", "1", "on")
    argv = [sys.executable, "-P", "-m", "xlii.radio", "serve", *flag, "--source", source]
    if shuffle:
        argv.append("--shuffle")
    if a.port:
        argv += ["--port", str(int(a.port))]
    for attr, opt in (("live_dj", "--live-dj"), ("songs", "--songs"), ("length", "--length"), ("vibe", "--vibe")):
        val = str(getattr(a, attr, "") or "").strip()
        if val:
            argv += [opt, val]
    radio.state_dir().mkdir(parents=True, exist_ok=True)
    err = radio.state_dir() / "start.err"
    with open(err, "wb") as fh:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=fh,
                                start_new_session=True, cwd=a.desk or None)
    deadline = time.monotonic() + START_WAIT_S
    while time.monotonic() < deadline:
        st = radio.read_state()
        if st is not None and int(st.get("pid") or 0) == proc.pid:
            n = int(st.get("tracks") or len(tracks))     # the station's own count
            if talk:
                return f"radio on — {source}: Ask dj and Talk, spoken answers · {_tune_in(st)}"
            left = f" · {len(refused_air)} off-air track{'s' if len(refused_air) != 1 else ''} left out" if refused_air else ""
            return (f"radio on — {source}, {n} track{'s' if n != 1 else ''}"
                    f"{', shuffled' if shuffle else ''}{left} · {_tune_in(st)}")
        if proc.poll() is not None:
            why = err.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            raise Refusal(why[-1] if why else f"the station stopped at once (exit {proc.returncode})")
        time.sleep(0.1)
    proc.terminate()
    raise Refusal(f"the station did not come on within {START_WAIT_S:g} s")


def v_stop(a: Any) -> str:
    from xlii import radio

    st = radio.read_state()
    if st is None:
        return "radio is off"
    pid = int(st["pid"])
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as e:
        raise Refusal(f"cannot stop the station (pid {pid}): {e}") from None
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and radio.read_state() is not None:
        time.sleep(0.1)
    if radio.read_state() is not None:
        os.kill(pid, signal.SIGKILL)
    return f"radio off — {st.get('source')}"


# How long the card waits for the station, by verb: play and queue hand it up
# to TRACKS_MAX paths and the station looks at every one before it answers —
# seconds on a share (3,846 tracks: 6.8 s, measured 2026-12-09).
CONTROL_WAIT = {"play": 60, "queue": 60}


class NoAnswer(Refusal):
    """The station was asked and has not answered in time: it may still do it.
    A refusal to the card (nothing to show), but not "nothing changed" — the
    request line words the two apart."""


def _control(st: dict, verb: str, payload: Optional[dict] = None) -> dict:
    body = json.dumps(payload or {}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{int(st.get('port') or 0)}/control/{verb}", data=body,
                                 method="POST", headers={"X-Radio-Token": str(st.get("token") or ""),
                                                         "Content-Type": "application/json"})
    wait = CONTROL_WAIT.get(verb, 5)
    try:
        with urllib.request.urlopen(req, timeout=wait) as r:   # noqa: S310 — loopback
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raw = ""
        try:
            raw = e.read().decode("utf-8", errors="replace").strip()
            doc = json.loads(raw) if raw else {}
        except Exception:  # noqa: BLE001
            doc = {}
        if isinstance(doc, dict) and doc.get("error"):
            raise Refusal(str(doc["error"])) from None
        raise Refusal(raw or f"the station refused {verb}: HTTP {e.code}") from None
    except (OSError, ValueError) as e:
        if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
            raise NoAnswer(f"the station has not answered {verb} in {wait} s — it may still do it; "
                           "what is on tells whether it did") from None
        raise Refusal(f"the station did not answer: {e}") from None


def v_next(a: Any) -> str:
    from xlii import radio

    st = radio.read_state()
    if st is None:
        return "radio is off"
    was = _control(st, "next").get("skipped") or "the track"
    return f"skipped {was} — the next one is on"


def v_queue(a: Any) -> str:
    from xlii import radio

    st = radio.read_state()
    if st is None:
        raise Refusal("radio is off — start it with a setlist or a folder first")
    tracks, refused_air = radio.tracks_for_station(a.item, a.desk)
    if not tracks:
        if refused_air:
            raise Refusal(refused_air[0][1])
        raise Refusal(f"nothing playable in {a.item!r} — a setlist name, an .m3u, a folder or a track")
    got = _control(st, "queue", {"paths": [str(p) for p in tracks[:radio.QUEUE_MAX]]})
    n = int(got.get("queued") or 0)
    left = f" ({len(refused_air)} off-air left out)" if refused_air else ""
    return f"queued {n} track{'s' if n != 1 else ''} up next ({int(got.get('upnext') or 0)} waiting){left}"


def v_play(a: Any) -> str:
    """Switch the music NOW: a setlist, a folder (an album, an artist) or a
    track replaces the station's list and anything queued, and starts at
    once. ``queue`` is for "after this"."""
    from xlii import radio

    st = radio.read_state()
    if st is None:
        raise Refusal("radio is off — start it with a setlist or a folder first")
    if st.get("talk_only"):
        raise Refusal("this station plays no music (talk only) — stop it and start one with a setlist or a folder")
    item = str(a.item or "").strip()
    tracks, refused_air = radio.tracks_for_station(item, a.desk)
    if not tracks:
        if refused_air:
            raise Refusal(refused_air[0][1])
        raise Refusal(f"nothing playable in {item!r} — a setlist name, an .m3u, a folder or a track")
    p = radio.item_path(item, a.desk)
    kind = "folder" if p.is_dir() else ("track" if p.is_file() and p.suffix.lower() not in (".m3u", ".m3u8") else "setlist")
    source = f"{kind} {p.stem if kind != 'folder' else p.name}"
    hints: dict[str, str] = {}
    if kind == "setlist":
        from xlii.radio_interlude import m3u_interlude_hints

        lst = p if p.suffix else radio.resolve_list(item, a.desk)
        hints = m3u_interlude_hints(lst) if lst.is_file() else {}
    raw_shuf = str(getattr(a, "shuffle", "") or "").strip().lower()
    shuffle = (raw_shuf in ("yes", "true", "1", "on")
               or (not raw_shuf and str(hints.get("shuffle") or "").lower() in ("yes", "true", "1", "on")))
    payload: dict[str, Any] = {
        "paths": [str(t) for t in tracks[:radio.TRACKS_MAX]], "source": source,
        "shuffle": shuffle, "from": str(p) if kind == "folder" else "",
    }
    for key, hint_keys in (("live_dj", ("live_dj", "mode", "preset")), ("songs", ("songs",)),
                           ("length", ("length",)), ("vibe", ("vibe",))):
        val = str(getattr(a, key, "") or "").strip()
        if not val:
            val = next((hints[hk] for hk in hint_keys if hints.get(hk)), "")
        if val:
            payload[key] = val
    got = _control(st, "play", payload)
    n = int(got.get("playing") or 0)
    if not n:
        raise Refusal("the station would not switch (nothing it can play)")
    left = f" ({len(refused_air)} off-air left out)" if refused_air else ""
    return f"now playing {source} — {n} track{'s' if n != 1 else ''}{', shuffled' if shuffle else ''}; the queue is cleared{left}"


def v_live_dj(a: Any) -> str:
    """Turn Live-DJ between-track interludes on/off or change cadence, length range, or vibe."""
    from xlii import radio

    st = radio.read_state()
    if st is None:
        raise Refusal("radio is off — start it with a setlist or a folder first")
    if st.get("talk_only"):
        raise Refusal("this station plays no music (talk only)")
    payload: dict[str, Any] = {}
    for key in ("mode", "songs", "length", "vibe"):
        val = str(getattr(a, key, "") or "").strip()
        if val:
            payload[key] = val
    res = _control(st, "live_dj", payload)
    if res.get("error"):
        raise Refusal(str(res["error"]))
    got = res.get("live_dj") or {}
    if not got.get("enabled"):
        return "live-dj off — music plays straight through"
    return (f"live-dj on · every {got.get('songs')} songs · {got.get('length')} breaks · "
            f"vibe: {got.get('vibe')} (next break in {got.get('until_break')} song"
            f"{'' if got.get('until_break') == 1 else 's'})")


def v_break_next(a: Any) -> str:
    """Queue a fresh Live-DJ spoken interlude right after the song that is playing now."""
    from xlii import radio

    st = radio.read_state()
    if st is None:
        raise Refusal("radio is off — start it with a setlist or a folder first")
    if st.get("talk_only"):
        raise Refusal("this station plays no music (talk only)")
    got = _control(st, "break")
    if got.get("error"):
        raise Refusal(str(got["error"]))
    return "dj break queued — it will play right after this track finishes"


def _parse_bool_flag(raw: Any, field: str) -> Any:
    from xlii import radio

    if isinstance(raw, bool):
        return raw
    s = str(raw or "").strip().lower()
    if not s:
        return radio._UNSET
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    raise Refusal(f"{field} must be yes/on or no/off")


def v_station(a: Any) -> str:
    """View or update the station's face (name, news, weather, on_the).
    Works whether the station is on or off the air; notifies a running
    station on loopback when present."""
    from xlii import radio

    reset_name = str(getattr(a, "reset_name", "") or "").strip().lower() in ("1", "true", "yes", "on")
    raw_name = getattr(a, "name", "")
    if reset_name:
        name_arg: Any = ""
    elif isinstance(raw_name, str) and raw_name != "":
        name_arg = raw_name
    else:
        name_arg = radio._UNSET

    news_arg = _parse_bool_flag(getattr(a, "news", ""), "news")
    weather_arg = _parse_bool_flag(getattr(a, "weather", ""), "weather")

    raw_on_the = getattr(a, "on_the", "")
    if isinstance(raw_on_the, int) and not isinstance(raw_on_the, bool):
        on_the_arg: Any = raw_on_the
    else:
        s_ot = str(raw_on_the or "").strip()
        if not s_ot:
            on_the_arg = radio._UNSET
        elif s_ot.isdigit():
            on_the_arg = int(s_ot)
        else:
            raise Refusal("on_the must be an integer from 0 to 9")

    st = radio.read_state()
    binds = st.get("binds") if isinstance(st, dict) else None
    try:
        _wire, line = radio.update_station_face(
            name=name_arg, news=news_arg, weather=weather_arg, on_the=on_the_arg, binds=binds,
        )
    except ValueError as e:
        raise Refusal(str(e)) from None

    if st is not None:
        try:
            _control(st, "station", {"reload": True})
        except Exception:  # noqa: BLE001 — persisted face still stands if control door is unreachable
            pass
    return line


def v_news_feeds(a: Any) -> str:
    """Read-only view of configured public RSS news/podcast feeds and pool
    counts for the station (speak-easy #49, #53). Feed curation lives on the
    ``paperbot`` card (``paperbot news-feeds``, behind ``plan: true``)."""
    from xlii import radio_news as rn

    op = str(getattr(a, "op", "") or "list").strip().lower()
    if op != "list":
        raise Refusal(
            "feed curation moved to the paperbot card (paperbot news-feeds); "
            "radio news-feeds is a read-only view"
        )

    summary = rn.pool_summary()
    feeds = summary["feeds"]
    if not feeds:
        return (
            "no public RSS feeds configured yet (0 news, 0 podcast) — "
            "add one with paperbot news-feeds op=add url=https://... kind=news|podcast category=<word>"
        )
    lines = [
        f"{len(feeds)} feed{'s' if len(feeds) != 1 else ''} "
        f"({summary['news_feeds']} news, {summary['podcast_feeds']} podcast) · "
        f"{summary['fresh_news_count']} fresh headlines · {summary['fresh_podcast_count']} fresh podcast episodes:"
    ]
    st_map = summary["feed_status"]
    for e in feeds:
        meta = st_map.get(e["url"]) or {}
        err = f" · error: {meta['error']}" if meta.get("error") else ""
        lbl = f" ({e['label']})" if e.get("label") else ""
        lines.append(f"- [{e['kind']}/{e['category']}] {e['url']}{lbl}{err}")
    return "\n".join(lines)


def v_clear(a: Any) -> str:
    from xlii import radio

    st = radio.read_state()
    if st is None:
        return "radio is off"
    n = int(_control(st, "clear").get("cleared") or 0)
    return f"cleared {n} queued track{'s' if n != 1 else ''} — the list plays on"


def _clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 60}:{s % 60:02d}"


OFF = ("radio is off — nothing is on the air; start list=<a setlist> or folder=<a folder of music> puts it "
       "on, and start answers the address to tune in")


def v_now(a: Any) -> str:
    from xlii import radio

    st = radio.read_state()
    if st is None:
        return OFF
    now = _station_status(int(st.get("port") or 0))
    if now is None:
        return "radio is on but did not answer"
    title = now.get("title") or "between tracks"
    who = now.get("listeners") or []
    parts = [f"now: {title}" + (f" ({_clock(float(now.get('track_s') or 0))} in)" if now.get("title") else "")]
    queued = int(now.get("queued") or 0)
    coming = now.get("upnext") or []
    if coming:
        head = f"{queued} queued by hand, then the list" if queued else "the list plays on, nothing queued by hand"
        parts.append(f"up next ({head}): " + ", ".join(coming))
    parts.append(_listening(who))
    return " · ".join(parts)


def _listening(who: list) -> str:
    """How many listen, and who, by their tailnet names. A guest is told how
    many, as the page and dj's remote tell anyone (speak-easy #88)."""
    from xlii.child_env import guest_turn

    if not who:
        return "nobody listening"
    return f"{len(who)} listening" + ("" if guest_turn() else f" ({', '.join(who)})")


def _station_status(port: int) -> Optional[dict]:
    from xlii.radio import station_status

    return station_status(port)


def v_status(a: Any) -> str:
    from xlii import radio

    st = radio.read_state()
    if st is None:
        return OFF
    now = _station_status(int(st.get("port") or 0)) or {}
    track = str(now.get("title") or "") or Path(str(now.get("track") or "")).name or "between tracks"
    who = now.get("listeners") or []
    mins = int((time.time() - float(st.get("started") or time.time())) // 60)
    return (f"radio on {mins} min — {st.get('source')} · now: {track} · {_listening(who)} · {_tune_in(st)}")


def v_find(a: Any) -> str:
    """What the library holds for the words (R4): dj's setlists, album
    folders and tracks by their tags — the station's own setlist or folder,
    dj's setlists and what the ledger has played. Each with what ``queue
    item=`` takes."""
    from xlii import radio

    hits = radio.find(a.query, a.desk)
    if not hits:
        roots = radio.read_index().get("roots") or {}
        if not roots or any(not (r or {}).get("built") for r in roots.values()):
            n = sum(len((r or {}).get("dirs") or []) for r in roots.values())
            return (f"nothing for {a.query!r} yet — the music index is still being built ({n} folders so far; "
                    "the station makes it when it comes on the air, a big share takes a few minutes)")
        where = ", ".join(roots) or "no music folders"
        return f"nothing in the library for {a.query!r} (searched {where}, the playing list and dj's setlists)"
    # The path leads its line: the label after it names a folder by its path
    # below the music root, and dj passed that one to play (live 2026-12-08).
    return "\n".join([f"{len(hits)} found for {a.query!r} — each line starts with its path, "
                      "which is the item= for play and queue:",
                      *(f"{p} · {label}" for p, label in hits)])


def v_https(a: Any) -> str:
    """The station's https page (R5): the tailnet's own certificate for this
    box, from ``tailscale cert``, into ``<config>/radio/tls/`` (0600). The
    mic needs it — a browser gives a page the microphone only over https.
    The certificate's name goes into public Certificate Transparency logs, as
    every https name does; the station stays reachable from the tailnet only."""
    import shutil

    from xlii import radio, tailnet

    me = tailnet.self_status()
    if me is None or not me.up or not me.dns_name:
        raise Refusal("no tailnet here — the https page needs this box's tailnet name")
    name = me.dns_name.rstrip(".")
    exe = shutil.which("tailscale")
    if not exe:
        raise Refusal("tailscale is not on PATH")
    crt, key = radio.tls_paths(name)
    crt.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    cp = subprocess.run([exe, "cert", "--cert-file", str(crt), "--key-file", str(key), name],
                        capture_output=True, text=True, timeout=120, check=False)
    if cp.returncode != 0:
        said = (cp.stderr or cp.stdout).strip().splitlines()
        why = said[-1] if said else f"exit {cp.returncode}"
        if "access denied" in why.lower() or "permission" in why.lower() or "operator" in why.lower():
            raise Refusal(f"tailscale refused the certificate to this user ({why}) — run once in a terminal: "
                          "sudo tailscale set --operator=$USER  — then this again")
        if "https" in why.lower() and ("enable" in why.lower() or "not" in why.lower()):
            raise Refusal(f"{why} — turn on HTTPS certificates in the Tailscale admin console (DNS), then this again")
        raise Refusal(f"tailscale cert failed: {why}")
    for f in (crt, key):
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass
    st = radio.read_state()
    after = ("stop and start the station to open it" if st is not None else "it opens when the station starts")
    return (f"https certificate for {name} kept in {crt.parent} — the page with the mic is "
            f"https://{name}:{(int(st.get('port') or radio.DEFAULT_PORT) if st else radio.DEFAULT_PORT) + radio.HTTPS_PORT_OFFSET}/ ({after})")


LIKE_PREFIX = "like-"


def _like_name(item: str) -> str:
    safe = "".join(c if c.isalnum() else "-" for c in Path(item).stem.lower()).strip("-")
    return LIKE_PREFIX + ("-".join(x for x in safe.split("-") if x)[:40] or "mix")


def v_like(a: Any) -> str:
    """A setlist like *item*, from the ledger and the tags — shown and kept as
    dj's ``like-<name>.m3u``. Plays nothing: ``start list=`` or ``queue
    item=`` with that name is the owner's word."""
    from xlii import radio
    from xlii.atomicio import write_text_atomic

    try:
        got = radio.like(a.item, a.desk, folder=a.folder)
    except ValueError as e:
        raise Refusal(str(e)) from None
    out_note = ""
    if got.left_out:
        out_note = "\nleft out (skipped in the first 30 s three times or more this week): " + ", ".join(
            f"{radio.track_title(p)} ×{n}" for p, n in got.left_out)
    if not got.tracks:
        raise Refusal(f"nothing like {got.seed} — the ledger and the folder hold no track by "
                      f"{', '.join(got.artists) or 'that artist'}{out_note}")
    name = _like_name(a.item)
    lst = radio.resolve_list(name, a.desk)
    if lst.is_symlink():
        raise Refusal(f"{lst} is a link — refused")
    lst.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(lst, "#EXTM3U\n" + "".join(f"{p}\n" for p in got.tracks))
    rows = [f"{n}. {radio.track_title(p)}" for n, p in enumerate(got.tracks, 1)]
    return (f"like {got.seed}: {len(got.tracks)} track{'s' if len(got.tracks) != 1 else ''} by "
            f"{', '.join(got.artists)} (of {got.pool} looked at) — kept as the setlist {name}, NOT playing\n"
            + "\n".join(rows) + out_note
            + f"\nto play it: start list={name} — or queue item={name} — on the owner's word")


def v_pool_sources(a: Any) -> str:
    """List, register, unregister, or refresh daemon pool plugin sources (speak-easy #53)."""
    from xlii import pool_sources as ps

    op = str(getattr(a, "op", "list") or "list").strip().lower()
    plugin_id = str(getattr(a, "plugin", "") or "").strip()
    if op == "list":
        return ps.pool_sources_summary()
    if op == "on":
        if not plugin_id:
            raise Refusal("pool-sources op=on requires plugin=<card_id> (e.g. plugin=open-meteo)")
        try:
            entry = ps.register_pool_source(plugin_id)
        except ValueError as e:
            raise Refusal(str(e)) from None
        return (
            f"registered pool source {plugin_id} ({entry.get('kind')}/{entry.get('category')}, "
            f"every {int(entry.get('cadence_s', 1800)) // 60}m)\n" + ps.pool_sources_summary()
        )
    if op == "off":
        if not plugin_id:
            raise Refusal("pool-sources op=off requires plugin=<card_id>")
        removed = ps.unregister_pool_source(plugin_id)
        head = f"unregistered pool source {plugin_id}" if removed else f"{plugin_id} was not registered"
        return head + "\n" + ps.pool_sources_summary()
    if op == "refresh":
        stats = ps.refresh_registered_sources(force=True)
        if stats.get("dark"):
            return "house is DARK — skipped pool source refresh"
        return (
            f"refreshed pool sources: fetched {stats['fetched']}, skipped {stats['skipped']}, "
            f"errors {stats['errors']}\n" + ps.pool_sources_summary()
        )
    raise Refusal(f"unknown pool-sources op {op!r} — use list, on, off, or refresh")


def build_parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.radio", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    for verb, fn in (("start", v_start), ("stop", v_stop), ("status", v_status), ("now", v_now),
                     ("next", v_next), ("queue", v_queue), ("like", v_like), ("find", v_find),
                     ("https", v_https), ("play", v_play), ("clear", v_clear),
                     ("live-dj", v_live_dj), ("break-next", v_break_next), ("station", v_station),
                     ("news-feeds", v_news_feeds), ("pool-sources", v_pool_sources)):
        s = sub.add_parser(verb)
        s.add_argument("--desk", default="")
        if verb == "start":
            s.add_argument("--list", default="")
            s.add_argument("--folder", default="")
            s.add_argument("--shuffle", default="")
            s.add_argument("--port", default="")
            s.add_argument("--talk", default="")
            s.add_argument("--live-dj", dest="live_dj", default="")
            s.add_argument("--songs", default="")
            s.add_argument("--length", default="")
            s.add_argument("--vibe", default="")
        if verb in ("queue", "like", "play"):
            s.add_argument("--item", default="")
        if verb == "play":
            s.add_argument("--shuffle", default="")
            s.add_argument("--live-dj", dest="live_dj", default="")
            s.add_argument("--songs", default="")
            s.add_argument("--length", default="")
            s.add_argument("--vibe", default="")
        if verb == "live-dj":
            s.add_argument("--mode", default="")
            s.add_argument("--songs", default="")
            s.add_argument("--length", default="")
            s.add_argument("--vibe", default="")
        if verb == "station":
            s.add_argument("--name", default="")
            s.add_argument("--reset-name", dest="reset_name", default="")
            s.add_argument("--news", default="")
            s.add_argument("--weather", default="")
            s.add_argument("--on-the", dest="on_the", default="")
        if verb == "news-feeds":
            s.add_argument("--op", default="list")
        if verb == "pool-sources":
            s.add_argument("--op", default="list")
            s.add_argument("--plugin", default="")
        if verb == "like":
            s.add_argument("--folder", default="")
        if verb == "find":
            s.add_argument("--query", default="")
        s.set_defaults(verb_fn=fn)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


__all__ = ["build_parser", "main"]

if __name__ == "__main__":
    sys.exit(main())
