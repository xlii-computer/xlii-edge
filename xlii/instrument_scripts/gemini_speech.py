"""Spoken audio on Google's Gemini TTS — the ``gemini-speech`` stock card
(xlii/stock_plugins/gemini-speech.md, proposals/antigravity-google-parity.md
§3.2 and §4.3): words in, a NEW ``.wav`` out, through the voices registry's
``gemini`` engine (:mod:`xlii.voices`).

``python -m xlii.instrument_scripts.gemini_speech <verb> …`` on the owner's
Gemini key (the gig slot's ``GEMINI_API_KEY``, vault first), for any seat on
any home brain:

* ``speak`` — one prebuilt voice reads the line's own text (up to
  :data:`TEXT_MAX` characters) into a NEW ``.wav`` at ``output``. Paid: the
  owner's line, its price in the preview.
* ``script`` — a two-host script (a seat's answer, on stdin: data, parsed
  and never opened as a path) checked against its two hosts — every turn
  ``Name: words`` — and kept as ``script.txt`` in the brief's folder,
  ``<desk>/.xlii/agents/<seat>/brief/<name>/`` (made level by level, no
  link on the way; an earlier ``script.txt`` is set aside, never written
  over). Answers the pin ``script:<sha256>,words:<n>``. Free.
* ``dialogue`` — the pinned ``script.txt`` (its sha256 checked: what the
  owner read is what is spoken) said by the two hosts' voices, Gemini's
  multi-speaker passes joined into one NEW ``brief.wav`` beside it. Paid:
  the owner's line, priced from the pin's word count.

A refusal after Google answered (no speech came back, a later pass failed)
exits 3 — the call may have been billed, so a grant counts it; an HTTP error
status exits 1. Prices are Google's list prices (:data:`xlii.voices.GEMINI_TTS_PRICES`,
read 2026-10-28 — verify on https://ai.google.dev/gemini-api/docs/pricing):
speech out at 25 tokens a second, a speaker's pace taken as 150 words a minute.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any, Optional

from xlii import voices as V
from xlii.instrument_scripts import Parser, Refusal, SentUnknown, dest_file, play

TEXT_MAX = 5000                          # characters a speak line reads
REPLY_MAX = 1 << 20                      # a script on stdin
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
PIN = re.compile(r"script:([0-9a-f]{64}),words:([0-9]{1,6})")
SCRIPT = "script.txt"
BRIEF = "brief.wav"
DEFAULT_HOSTS = "Ana,Ben"
DEFAULT_VOICES = "Kore,Puck"
DEFAULT_SEAT = "scribe"
MODELS = tuple(V.GEMINI_TTS_PRICES)
DATA_PARAMS = {"script": ("reply",)}
_SECRETS: list[str] = []


# It sends model traffic: a DARK house refuses it before it starts
# (instrument_run.dark_refusal, security audit 2026-11 rank 9).
MODEL_TRAFFIC = True


def scrub(text: str) -> str:
    from xlii.key_scrub import scrub as _scrub

    return _scrub(str(text), _SECRETS)


def clean(text: Any, limit: int) -> str:
    s = " ".join(scrub(str(text or "")).split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


# --------------------------------------------------------------------------- #
#  the checks — before any request
# --------------------------------------------------------------------------- #

def _model(raw: Any) -> str:
    model = str(raw or V.GEMINI_TTS_MODEL).strip()
    if model not in MODELS:
        raise Refusal(f"model is one of {', '.join(MODELS)}, got {clean(model, 60)!r}")
    return model


def _voice(raw: Any) -> str:
    name = V.gemini_voice(raw or V.GEMINI_DEFAULT_VOICE)
    if not name:
        raise Refusal(f"voice is one of Gemini's prebuilt voices ({', '.join(V.GEMINI_VOICES)}), got {clean(raw, 40)!r}")
    return name


def hosts_of(hosts: Any, voice_list: Any) -> dict[str, str]:
    """``hosts=Ana,Ben voices=Kore,Puck`` → ``{"Ana": "Kore", "Ben": "Puck"}``, checked."""
    names = [" ".join(h.split()) for h in str(hosts or DEFAULT_HOSTS).split(",") if h.strip()]
    picks = [v.strip() for v in str(voice_list or DEFAULT_VOICES).split(",") if v.strip()]
    if len(names) != 2:
        raise Refusal(f"hosts is two names, comma separated (Ana,Ben), got {clean(hosts, 80)!r}")
    if len(picks) != len(names):
        raise Refusal(f"voices is one Gemini voice per host, in order ({DEFAULT_VOICES}), got {clean(voice_list, 80)!r}")
    try:
        return V.check_hosts(dict(zip(names, picks)))
    except V.VoiceError as e:
        raise Refusal(str(e)) from None


def _name(raw: Any) -> str:
    if not NAME.fullmatch(str(raw or "")):
        raise Refusal(f"name is the brief's folder name (letters, digits, . _ -), got {clean(raw, 60)!r}")
    return str(raw)


def _seat(raw: Any, by: Any) -> str:
    """The seat whose area holds the brief — never porter's quarantine; a
    seat playing this writes only into its own area (the house and the
    owner write any seat's)."""
    from xlii.project_paths import seat_slug
    from xlii.seat_look import valid_seat_name

    seat = str(raw or DEFAULT_SEAT).strip()
    if not valid_seat_name(seat):
        raise Refusal(f"seat is a seat's name, got {clean(raw, 40)!r}")
    if seat_slug(seat) == "porter":
        raise Refusal("porter's area holds strangers' files in quarantine — a brief goes into another seat's area")
    who = str(by or "").strip()
    if who and who not in ("owner", "house") and valid_seat_name(who) and seat_slug(who) != seat_slug(seat):
        raise Refusal(f"{who} writes a brief into its own area only (seat={seat_slug(who)})")
    return seat_slug(seat)


def _pin(raw: Any) -> tuple[str, int]:
    m = PIN.fullmatch(str(raw or "").strip())
    if not m:
        raise Refusal("pin is what the script step answered: script:<sha256>,words:<n>")
    return m.group(1), int(m.group(2))


def check_line(action_id: str, params: dict[str, Any]) -> str:
    """The pure checks of a line (no file read): '' or why."""
    try:
        if action_id == "speak":
            _model(params.get("model"))
            _voice(params.get("voice"))
            text = " ".join(str(params.get("text") or "").split())
            if not text:
                raise Refusal("text is what to say; it is empty")
            if len(text) > TEXT_MAX:
                raise Refusal(f"text is at most {TEXT_MAX} characters, got {len(text)} — the audio-brief task "
                              "speaks a longer script")
            out = str(params.get("output") or "").strip()
            if out and not out.lower().endswith(".wav"):
                raise Refusal("output is a NEW .wav")
        elif action_id in ("script", "dialogue"):
            _model(params.get("model"))
            _name(params.get("name"))
            hosts_of(params.get("hosts"), params.get("voices"))
            _seat(params.get("seat"), "")
            if action_id == "dialogue":
                _sha, words = _pin(params.get("pin"))
                if not 0 < words <= V.DIALOGUE_WORDS_MAX:
                    raise Refusal(f"the script is {words} words — 1 to {V.DIALOGUE_WORDS_MAX} a brief")
    except Refusal as e:
        return str(e)
    return ""


def _usd(words: int, model: str) -> float:
    return float(V.speech_usd(words, model, chars=words * 6) or 0.0)


def _minutes(words: int) -> str:
    secs = int(round(words / V.WORDS_PER_SECOND))
    return f"{secs // 60}:{secs % 60:02d}"


# --------------------------------------------------------------------------- #
#  the brief's folder
# --------------------------------------------------------------------------- #

def _walk(desk: str, parts: tuple[str, ...], *, make: bool) -> Path:
    """``<desk>/<parts…>``, each level a real folder (made when *make*)."""
    if not str(desk or "").strip():
        raise Refusal("no desk: the card passes --desk ${XLII_DESK}")
    walk = Path(os.path.normpath(os.path.expanduser(str(desk))))
    for part in parts:
        walk = walk / part
        if make:
            try:
                os.mkdir(walk, 0o755)
            except FileExistsError:
                pass
            except OSError as e:
                raise Refusal(f"cannot make {walk}: {clean(e, 120)}") from None
        try:
            st = os.lstat(walk)
        except FileNotFoundError:
            raise Refusal(f"no such folder: {walk}") from None
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise Refusal(f"refused: {walk} is not a real folder (a symlink or a file)")
    return walk


def brief_folder(desk: str, seat: str, name: str, *, make: bool = False) -> Path:
    """``<desk>/.xlii/agents/<seat>/brief/<name>/``."""
    return _walk(desk, (".xlii", "agents", seat, "brief", _name(name)), make=make)


def _read_script(path: Path) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise Refusal(f"no {SCRIPT} in {path.parent} — the script step writes it") from None
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise Refusal(f"{path} is not a plain file")
        data = fh.read(REPLY_MAX + 1)
    if len(data) > REPLY_MAX:
        raise Refusal(f"{path} is over {REPLY_MAX} bytes")
    return data


def _set_aside(path: Path) -> str:
    """An earlier ``script.txt`` renamed ``script-<n>.txt`` (the first free n)."""
    if not os.path.lexists(path):
        return ""
    if path.is_symlink() or not path.is_file():
        raise Refusal(f"refused: {path} is not a plain file")
    for n in range(1, 1000):
        aside = path.with_name(f"{path.stem}-{n}{path.suffix}")
        if not os.path.lexists(aside):
            os.rename(path, aside)
            return aside.name
    raise Refusal(f"{path.parent} holds 999 earlier scripts — name a new brief")


# --------------------------------------------------------------------------- #
#  the verbs
# --------------------------------------------------------------------------- #

def _key() -> str:
    key = V.engine_key("gemini")
    if not key:
        raise Refusal("no GEMINI_API_KEY here — store it: xlii auth set gig GEMINI_API_KEY (or this card's "
                      "set-key form). Nothing was sent.")
    _SECRETS.append(key)
    return key


def _live(what: str) -> None:
    from xlii.power import HouseDark, assert_live

    try:
        assert_live(what=what)
    except HouseDark as e:
        raise Refusal(f"{e} — nothing was sent") from None


def _speak_error(e: V.VoiceError) -> Refusal:
    text = clean(e, 400)
    if e.billed:
        return SentUnknown(f"{text} (Google answered, so the call may have been billed)")
    return Refusal(f"{text} — nothing was made")


def v_speak(a: Any) -> str:
    params = {"text": a.text, "voice": a.voice, "model": a.model, "output": a.output}
    why = check_line("speak", params)
    if why:
        raise Refusal(why)
    model, voice = _model(a.model), _voice(a.voice)
    dest = dest_file(a.output)
    _live("speech")
    key = _key()
    text = " ".join(str(a.text).split())
    try:
        V.speak(text, dest, engine="gemini", voice=voice, model=model, key=key)
    except V.VoiceError as e:
        raise _speak_error(e) from None
    words = len(text.split())
    return (f"spoke {dest} — {V.wav_seconds(dest):.1f} s, 24 kHz mono WAV, {dest.stat().st_size:,} bytes · "
            f"voice {voice} · {model} · ≈ ${_usd(words, model):.3f} (Google list price, read {V.PRICE_READ} — verify)")


def v_script(a: Any) -> str:
    reply = sys.stdin.read(REPLY_MAX + 1)
    if len(reply) > REPLY_MAX:
        raise Refusal(f"the script is over {REPLY_MAX} characters")
    hosts = hosts_of(a.hosts, a.voices)
    seat = _seat(a.seat, a.by)
    model = _model(a.model)
    lead: list[tuple[int, str]] = []                # a seat's "Here is the script:" before the first turn
    try:
        turns = V.parse_script(reply, list(hosts), lead=lead)
    except V.VoiceError as e:
        raise Refusal(f"the script: {e}") from None
    words = sum(len(w.split()) for _who, w in turns)
    if words > V.DIALOGUE_WORDS_MAX:
        raise Refusal(f"the script is {words} words — at most {V.DIALOGUE_WORDS_MAX} (about half an hour) a brief")
    said = {who for who, _w in turns}
    data = ("".join(f"{who}: {w}\n" for who, w in turns)).encode("utf-8")
    folder = brief_folder(a.desk, seat, a.name, make=True)
    if os.path.lexists(folder / BRIEF):
        raise Refusal(f"{folder / BRIEF} is already spoken — a brief is spoken once; name a new one")
    path = folder / SCRIPT
    note = ""
    if os.path.lexists(path) and (path.is_symlink() or not path.is_file()):
        raise Refusal(f"refused: {path} is not a plain file")
    if os.path.lexists(path) and _sha(_read_script(path)) == _sha(data):
        pass                                        # a resumed step: the same script is kept
    else:
        aside = _set_aside(path)
        note = f" (the earlier one kept as {aside})" if aside else ""
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
    alone = sorted(set(hosts) - said)
    lone = f" · only {', '.join(sorted(said))} speaks — {', '.join(alone)} has no turn" if alone else ""
    left = ""
    if lead:
        n, first = lead[0]
        where = f"line {n}" if len(lead) == 1 else f"{len(lead)} lines from line {n}"
        left = f" · not spoken, before the first turn: {where} ({clean(first, 60)!r})"
    return (f"{len(turns)} turns · {words} words · about {_minutes(words)} of speech · hosts "
            f"{', '.join(f'{h} ({v})' for h, v in hosts.items())} · ≈ ${_usd(words, model):.3f} on {model}{lone}"
            f"{left} · .xlii/agents/{seat}/brief/{a.name}/{SCRIPT}{note} · pin script:{_sha(data)},words:{words}")


def v_dialogue(a: Any) -> str:
    params = {"name": a.name, "hosts": a.hosts, "voices": a.voices, "seat": a.seat, "pin": a.pin, "model": a.model}
    why = check_line("dialogue", params)
    if why:
        raise Refusal(why)
    sha, words = _pin(a.pin)
    hosts = hosts_of(a.hosts, a.voices)
    seat = _seat(a.seat, a.by)
    model = _model(a.model)
    folder = brief_folder(a.desk, seat, a.name)
    data = _read_script(folder / SCRIPT)
    if _sha(data) != sha:
        raise Refusal(f"{folder / SCRIPT} changed since the script step checked it (sha256 {_sha(data)[:12]}…, "
                      f"pinned {sha[:12]}…) — nothing was sent")
    try:
        turns = V.parse_script(data.decode("utf-8"), list(hosts))
    except (UnicodeDecodeError, V.VoiceError) as e:
        raise Refusal(f"{folder / SCRIPT}: {clean(e, 200)}") from None
    if sum(len(w.split()) for _who, w in turns) != words:
        raise Refusal(f"{folder / SCRIPT} is not {words} words, as pinned — nothing was sent")
    dest = dest_file(str(folder / BRIEF))
    _live("speech")
    key = _key()
    try:
        V.dialogue(turns, dest, voices=hosts, model=model, key=key)
    except V.VoiceError as e:
        raise _speak_error(e) from None
    secs = V.wav_seconds(dest)
    return (f"spoke .xlii/agents/{seat}/brief/{a.name}/{BRIEF} — {int(secs) // 60}:{int(secs) % 60:02d} of speech, "
            f"24 kHz mono WAV, {dest.stat().st_size:,} bytes · {len(V.passes(turns))} pass(es) · hosts "
            f"{', '.join(f'{h} ({v})' for h, v in hosts.items())} · {model} · ≈ ${_usd(words, model):.3f} "
            f"(Google list price, read {V.PRICE_READ} — verify)")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- #
#  the door's hooks
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    return check_line(action_id, params)


def price_usd(action_id: str, params: dict[str, Any]) -> Optional[float]:
    """What one speak or dialogue line spends, in US dollars, from its own
    params: the words (the text's, or the pin's count) at a speaker's pace,
    at the model's list price. None for a line this card would refuse."""
    if action_id not in ("speak", "dialogue") or check_line(action_id, params):
        return None
    model = _model(params.get("model"))
    if action_id == "speak":
        return round(_usd(len(str(params.get("text") or "").split()), model), 4)
    return round(_usd(_pin(params.get("pin"))[1], model), 4)


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """What the face shows under a proposed speak or dialogue line: the price,
    the length, the model, the voices and the new file — from the line."""
    if action_id not in ("speak", "dialogue"):
        return ""
    why = check_line(action_id, params)
    if why:
        return f"preview refused: {why}"
    model = _model(params.get("model"))
    if action_id == "speak":
        text = " ".join(str(params.get("text") or "").split())
        words = len(text.split())
        more = len(text) - 600
        shown = '"' + clean(text[:600], 601).replace('"', '\\"') + '"' + (f" …{more} more" if more > 0 else "")
        return (f"speak ≈ ${_usd(words, model):.3f} (about {_minutes(words)} of speech, Google list price read "
                f"{V.PRICE_READ}) · {model} · voice {_voice(params.get('voice'))} · into NEW "
                f"{clean(params.get('output'), 160)} · text: {shown}")
    sha, words = _pin(params.get("pin"))
    hosts = hosts_of(params.get("hosts"), params.get("voices"))
    seat = _seat(params.get("seat"), "")
    name = _name(params.get("name"))
    n = -(-words // V.PASS_WORDS)
    return (f"dialogue ≈ ${_usd(words, model):.3f} (about {_minutes(words)} of speech from {words} words, "
            f"{n} pass{'es' if n != 1 else ''}; Google list price read {V.PRICE_READ}) · {model} · hosts "
            f"{', '.join(f'{h} ({v})' for h, v in hosts.items())} · the script .xlii/agents/{seat}/brief/{name}/"
            f"{SCRIPT} (sha256 {sha[:12]}…) · into NEW .xlii/agents/{seat}/brief/{name}/{BRIEF}")


def task_output(action_id: str, answer: str) -> Optional[str]:
    """The token a durable step keeps: the script step's pin. None for the rest."""
    if action_id != "script":
        return None
    m = re.search(r"pin (script:[0-9a-f]{64},words:[0-9]{1,6})$", str(answer or "").strip())
    return m.group(1) if m else ""


# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.gemini_speech", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    s = sub.add_parser("speak")
    s.add_argument("--text", required=True)
    s.add_argument("--output", required=True)
    s.add_argument("--voice", default=V.GEMINI_DEFAULT_VOICE)
    s.add_argument("--model", default=V.GEMINI_TTS_MODEL)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_speak)
    for verb, fn in (("script", v_script), ("dialogue", v_dialogue)):
        s = sub.add_parser(verb)
        s.add_argument("--desk", required=True)
        s.add_argument("--name", required=True)
        s.add_argument("--hosts", default=DEFAULT_HOSTS)
        s.add_argument("--voices", default=DEFAULT_VOICES)
        s.add_argument("--seat", default=DEFAULT_SEAT)
        s.add_argument("--model", default=V.GEMINI_TTS_MODEL)
        s.add_argument("--by", default="")
        if verb == "dialogue":
            s.add_argument("--pin", required=True)
        s.set_defaults(verb_fn=fn)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    """Run one verb; everything it prints is scrubbed of the key first."""
    out, err = io.StringIO(), io.StringIO()
    _SECRETS.clear()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = play(build_parser(), argv)
    sys.stdout.write(scrub(out.getvalue()))
    sys.stderr.write(scrub(err.getvalue()))
    return code


__all__ = ["DATA_PARAMS", "build_parser", "check_params", "hosts_of", "main", "preview_line", "price_usd",
           "task_output"]

if __name__ == "__main__":
    sys.exit(main())
