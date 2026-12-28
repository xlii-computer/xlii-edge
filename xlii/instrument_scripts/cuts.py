"""The cut list verb — the ``cutlist`` stock card (xlii/stock_plugins/cutlist.md).

``cuts <audio> <dest cuts.json> [--mode auto|music|speech] [--min 6] [--max 15] [--meter 4]
[--engine grok-video|gemini-video [--model …]]`` turns a track into a film's cut
list (proposals/grok-film.md G0): one segment per scene, each a length the
film's renderer can cover, from start to end with no gap. ``--engine`` (the
film task's, google-ecosphere G1) takes the range from the renderer's model
(``film_engines``: grok-imagine 6–15 s, Veo 4–8 s); without it 6–15 s.

``cuts <dest cuts.json> --length <seconds>`` is a film with no track
(2026-10-18): no audio is read and no program runs — the length is split into
even scenes (``xlii.film_cuts.even_cut_list``), the same cuts.json shape,
mode ``even``. ``--script <file>`` is a narrated piece with no audio yet (productions
P4): the script read at a narrator's pace and cut at sentence ends
(``film_cuts.scripted_cut_list``), mode ``scripted``, no program run.
``--footage <folder>`` is a film of the owner's own clips: one segment per
clip by name, as long as ffprobe reads it (``film_cuts.footage_cut_list``),
mode ``footage``. Give exactly one of the audio, the length, the script and
the footage.

1. ffprobe reads the format (only through ``MEDIA_FORMATS``' demuxers:
   ``-format_whitelist``) and the declared length; a format that reads
   other files (an ffconcat list, an IMF or HLS playlist named .mp3), no
   audio stream, or a declared
   length over ``MAX_SECONDS`` (30 minutes), is refused before anything is
   decoded. A file that declares no length (a piped webm) goes on.
2. ffmpeg decodes it through the demuxer ffprobe named (``-nostdin -n
   -protocol_whitelist file -format_whitelist … -f <demuxer>``, mono,
   44.1 kHz, up to one second past the cap) to a WAV in a private temp
   folder — the desk's aubio reads WAV only. The decoded length is the
   length: over the cap (a header that lied), under ``MIN_DECODED_S`` or
   silent is refused. The folder is removed when the verb ends, whatever
   happened — SIGTERM included.
3. One ffmpeg pass over that WAV runs ``ebur128`` (momentary loudness, every
   100 ms) and ``silencedetect`` (pauses: ``SILENCE_NOISE`` for at least
   ``SILENCE_MIN_S``), read from its stderr.
4. ``auto`` picks speech or music by the share of pauses
   (``xlii.film_cuts.choose_mode``); ``--mode`` overrides it.
5. Music: ``aubio tempo``, ``aubio beat`` and ``aubio onset`` (seconds, one
   per line). Speech needs no aubio.
6. ``xlii.film_cuts`` builds the list; it is written as a NEW ASCII JSON
   file (``write_new``: never over anything, never the input), and with
   ``--seat`` (the door passes the playing seat) only inside that seat's own
   area.

Every program runs in its own process group with what is left of one
``DEADLINE_S`` budget, and is killed with its group on a timeout or a
SIGTERM. Paths reach the programs absolute, so a file named ``concat:…`` is
a file.

The answer is one line: the mode, the segment count, the total length and the
tempo for music. Nothing here plays, changes or moves the audio.
"""

from __future__ import annotations

import argparse
import array
import contextlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any, Optional

from xlii import film_cuts
from xlii.instrument_scripts import Parser, Refusal, dest_file, input_file, play, whole, write_new

MAX_SECONDS = 1800                 # 30 minutes: the longest track the verb decodes
DEADLINE_S = 840                   # the whole verb, every program in it, under the card's 900 s door
MIN_DECODED_S = 0.5                # less decoded audio than this is not a track (an ELF named .mp3: 0.1 s)
SILENT_PEAK = 32                   # a loudest sample at or under this (about -60 dBFS) is no sound
MIN_LIMIT_S = 0.5                  # --min / --max bounds, in seconds
MAX_LIMIT_S = 60.0
SAMPLE_RATE = 44100
SILENCE_NOISE = "-35dB"            # silencedetect: quieter than this …
SILENCE_MIN_S = 0.3                # … for at least this long is a pause (tuned for speech)
# demuxers that open other files (a list, a playlist, a manifest, a script): never a track
REFERENCE_FORMATS = frozenset({"concat", "hls", "applehttp", "dash", "image2", "tee", "imf", "webm_dash_manifest",
                               "sbg", "vapoursynth", "avisynth"})
# the demuxers a track is read through — ffprobe and ffmpeg get them as -format_whitelist,
# so a file that probes as anything else (an IMF playlist named .mp3) is never opened by it
MEDIA_FORMATS = ("mp3", "wav", "flac", "ogg", "mov", "matroska", "aac", "aiff", "asf", "avi")
FORMAT_WHITELIST = ",".join(MEDIA_FORMATS)
MEDIA_SUFFIXES = frozenset({".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma",
                            ".aif", ".aiff", ".mp4", ".m4v", ".mkv", ".webm", ".mov", ".avi"})

_FLOAT = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_EBUR = re.compile(r"\bt:\s*(-?[\d.]+)\s.*?\bM:\s*(-?[\d.]+|-?inf|nan)", re.I)
_SIL_START = re.compile(r"silence_start:\s*(-?[\d.]+(?:[eE][-+]?\d+)?)")
_SIL_END = re.compile(r"silence_end:\s*(-?[\d.]+(?:[eE][-+]?\d+)?)")
_BPM = re.compile(r"(\d+(?:\.\d+)?)\s*bpm", re.I)


# --------------------------------------------------------------------------- #
#  the programs' words → numbers (pure)
# --------------------------------------------------------------------------- #

def parse_times(text: str) -> list[float]:
    """aubio's beat / onset answer: one time in seconds per line (a tab after it)."""
    out = []
    for line in (text or "").splitlines():
        m = _FLOAT.match(line.strip())
        if m:
            out.append(float(m.group(0)))
    return out


def parse_tempo(text: str) -> Optional[float]:
    """aubio tempo's answer, ``126.16 bpm``; None when it heard none."""
    m = _BPM.search(text or "")
    if not m:
        return None
    bpm = float(m.group(1))
    return bpm if bpm > 0 else None


def parse_loudness(stderr: str) -> list[tuple[float, float]]:
    """ebur128's per-100 ms lines → ``[(t, M)]``; a summary line is not a sample."""
    out = []
    for line in (stderr or "").splitlines():
        m = _EBUR.search(line)
        if not m:
            continue
        try:
            t, val = float(m.group(1)), float(m.group(2))
        except ValueError:
            continue
        out.append((t, val if math.isfinite(val) else film_cuts.LOUDNESS_FLOOR))
    return out


def parse_silences(stderr: str, duration: float) -> list[tuple[float, float]]:
    """silencedetect's start / end pairs → ``[(start, end)]``; a silence still
    open at the end of the file ends there."""
    out: list[tuple[float, float]] = []
    start: Optional[float] = None
    for line in (stderr or "").splitlines():
        s = _SIL_START.search(line)
        if s:
            start = max(0.0, float(s.group(1)))
            continue
        e = _SIL_END.search(line)
        if e and start is not None:
            out.append((start, min(float(e.group(1)), duration)))
            start = None
    if start is not None and start < duration:
        out.append((start, duration))
    return out


# --------------------------------------------------------------------------- #
#  the programs
# --------------------------------------------------------------------------- #

_deadline: Optional[float] = None       # time.monotonic() by which the whole verb is done


def _tool(name: str, why: str) -> str:
    path = shutil.which(name)
    if not path:
        raise Refusal(f"{name} is not on PATH — {why}")
    return path


def _child_env() -> dict[str, str]:
    # aubio is a Python program of the system's: xlii's own interpreter settings stay out of it
    return {k: v for k, v in os.environ.items() if not k.startswith("PYTHON") and k != "VIRTUAL_ENV"}


def _remaining() -> float:
    left = (_deadline if _deadline is not None else time.monotonic() + DEADLINE_S) - time.monotonic()
    if left <= 0:
        raise Refusal(f"the cut list ran past its {DEADLINE_S} s budget")
    return left


def _kill(proc: Any) -> None:
    """The child and everything it started: its own process group, killed and reaped."""
    with contextlib.suppress(OSError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(Exception):
        proc.communicate(timeout=5)


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    """One program, in its own process group, inside what is left of the
    verb's deadline; a timeout, a SIGTERM or any failure kills the group."""
    timeout = _remaining()
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,  # noqa: S603 — a list
                                stdin=subprocess.DEVNULL, text=True, errors="replace", env=_child_env(),
                                start_new_session=True)
    except OSError as e:
        raise Refusal(f"cannot run {argv[0]}: {e}") from None
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill(proc)
        raise Refusal(f"{os.path.basename(argv[0])} ran past the cut list's {DEADLINE_S} s budget") from None
    except BaseException:
        _kill(proc)
        raise
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def _last_line(text: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1][:200] if lines else "no reason given"


def demuxer_of(format_name: Any, what: str) -> str:
    """The allowed demuxer a probed ``format_name`` names (``mov`` for
    ``mov,mp4,m4a,3gp,3g2,mj2``), else refused — what ffmpeg is then told
    to read it as (``-f``)."""
    names = [n for n in str(format_name or "").split(",") if n]
    bad = set(names) & REFERENCE_FORMATS
    if bad:
        raise Refusal(f"{what} is a {'/'.join(sorted(bad))} list, not a track")
    for n in names:
        if n in MEDIA_FORMATS:
            return n
    raise Refusal(f"{what} is a {'/'.join(names) or 'unknown'} file; a track is one of {', '.join(MEDIA_FORMATS)}")


def probe_length(ffprobe: str, src: Path) -> tuple[Optional[float], str]:
    """The source's declared length in seconds (None when it declares none,
    a piped webm) and the demuxer it is read through. No audio stream, a
    format off ``MEDIA_FORMATS``, or a declared length over the cap, is
    refused before anything is decoded; the decoded length is the one that
    counts (``decode``)."""
    cp = _run([ffprobe, "-v", "error", "-protocol_whitelist", "file", "-format_whitelist", FORMAT_WHITELIST,
               "-select_streams", "a",
               "-show_entries", "stream=codec_type:format=duration,format_name", "-of", "json", str(src)])
    if cp.returncode != 0 and "not on whitelist" in (cp.stderr or ""):
        raise Refusal(f"{_name(src)} is not in a format the cut list reads ({FORMAT_WHITELIST.replace(',', ', ')})")
    if cp.returncode != 0:
        raise Refusal(f"ffprobe cannot read {_name(src)}: {_last_line(cp.stderr)}")
    try:
        data = json.loads(cp.stdout or "{}")
    except json.JSONDecodeError:
        raise Refusal(f"ffprobe answered no JSON for {_name(src)}") from None
    # a concat list or a playlist named .mp3 reads OTHER files: only the file named is heard
    demuxer = demuxer_of((data.get("format") or {}).get("format_name"), _name(src))
    if not any(s.get("codec_type") == "audio" for s in data.get("streams") or []):
        raise Refusal(f"{_name(src)} has no audio stream")
    try:
        length = float((data.get("format") or {}).get("duration"))
    except (TypeError, ValueError):
        return None, demuxer
    if not math.isfinite(length) or length <= 0:
        return None, demuxer
    if length > MAX_SECONDS:
        raise Refusal(f"{_name(src)} is {length / 60:.1f} minutes, over the {MAX_SECONDS // 60}-minute cap — "
                      "clip it first (ffmpeg clip)")
    return length, demuxer


def decode(ffmpeg: str, src: Path, wav: Path, demuxer: str = "") -> float:
    """The source as a mono 44.1 kHz 16-bit WAV at *wav*; its length by its
    samples. Decoding runs one second past the cap, so a file that declares
    a short length and holds a long one is caught by what it decodes to."""
    forced = ["-f", demuxer] if demuxer else []
    cp = _run([ffmpeg, "-nostdin", "-n", "-hide_banner", "-loglevel", "error",
               "-protocol_whitelist", "file", "-format_whitelist", FORMAT_WHITELIST, *forced, "-i", str(src),
               "-t", str(MAX_SECONDS + 1), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le",
               str(wav)])
    if cp.returncode != 0 or not wav.is_file():
        raise Refusal(f"ffmpeg cannot decode {_name(src)}: {_last_line(cp.stderr)}")
    try:
        with wave.open(str(wav), "rb") as w:
            frames, rate, width = w.getnframes(), w.getframerate(), w.getsampwidth()
            peak = lo = hi = 0
            while True:
                chunk = w.readframes(1 << 16)
                if not chunk:
                    break
                if width == 2:
                    samples = array.array("h", chunk[: len(chunk) - len(chunk) % 2])
                    if sys.byteorder == "big":
                        samples.byteswap()
                    if samples:
                        lo, hi = min(lo, min(samples)), max(hi, max(samples))
    except (wave.Error, EOFError, OSError) as e:
        raise Refusal(f"the decoded audio of {_name(src)} does not read: {e}") from None
    length = frames / rate if rate > 0 else 0.0
    if length < MIN_DECODED_S:
        raise Refusal(f"{_name(src)} decoded to {length:.2f} s of audio — not a track")
    if length > MAX_SECONDS:
        raise Refusal(f"{_name(src)} decodes to over {MAX_SECONDS // 60} minutes, over the cap — "
                      "clip it first (ffmpeg clip)")
    peak = max(abs(lo), abs(hi))
    if width == 2 and (peak <= SILENT_PEAK or hi - lo <= SILENT_PEAK):
        raise Refusal(f"{_name(src)} has no sound in it (its loudest sample is {peak} of 32767)")
    return length


def listen(ffmpeg: str, wav: Path, duration: float) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """One ffmpeg pass: momentary loudness (ebur128) and pauses (silencedetect)."""
    cp = _run([ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-protocol_whitelist", "file", "-i", str(wav),
               "-af", f"ebur128,silencedetect=noise={SILENCE_NOISE}:d={SILENCE_MIN_S}", "-f", "null", "-"])
    if cp.returncode != 0:
        raise Refusal(f"ffmpeg could not measure the audio: {_last_line(cp.stderr)}")
    return parse_loudness(cp.stderr), parse_silences(cp.stderr, duration)


def hear_beats(aubio: str, wav: Path) -> tuple[Optional[float], list[float], list[float]]:
    """aubio's tempo, beats and onsets for *wav*."""
    found = []
    for verb in ("tempo", "beat", "onset"):
        cp = _run([aubio, verb, str(wav)])
        if cp.returncode != 0:
            raise Refusal(f"aubio {verb} failed: {_last_line(cp.stderr)}")
        found.append(cp.stdout)
    return parse_tempo(found[0]), parse_times(found[1]), parse_times(found[2])


# --------------------------------------------------------------------------- #
#  the verb
# --------------------------------------------------------------------------- #

def _name(p: Path) -> str:
    """A file name fit for a line and for JSON: an undecodable byte or a
    control character becomes U+FFFD."""
    name = "".join(c if c.isprintable() and not 0xD800 <= ord(c) <= 0xDFFF else "\ufffd" for c in p.name)
    return name[:200]


def _seconds(raw: str) -> float:
    try:
        f = round(float(str(raw).strip()), 3)            # whole milliseconds, as the rule counts them
    except ValueError:
        raise argparse.ArgumentTypeError(f"seconds, got {raw!r}") from None
    if not (MIN_LIMIT_S <= f <= MAX_LIMIT_S):
        raise argparse.ArgumentTypeError(f"seconds between {MIN_LIMIT_S:g} and {MAX_LIMIT_S:g}, got {raw!r}")
    return f


def _confine(dest: Path, seat: str, desk: str) -> None:
    """A seat writes its cut list only inside its own area — on the desk
    (``<desk>/.xlii/agents/<seat>/``) or at home (``~/.xlii/agents/<seat>/``).
    The owner (and a run with no seat named) writes where the door allows."""
    seat = (seat or "").strip()
    if not seat or seat == "owner":
        return
    if not re.fullmatch(r"[a-z0-9_-]{1,64}", seat):
        raise Refusal(f"not a seat name: {seat!r}")
    from xlii.project_paths import xlii_user_root

    areas = [os.path.realpath(xlii_user_root() / "agents" / seat)]
    if desk:
        areas.insert(0, os.path.realpath(os.path.join(desk, ".xlii", "agents", seat)))
    real = os.path.realpath(dest.parent)
    if not any(real == a or real.startswith(a + os.sep) for a in areas):
        raise Refusal(f"{seat} writes its cut list only in its own area ({areas[0]}{os.sep}…), not {dest}")


def _on_term(signum: int, _frame: Any) -> None:
    raise SystemExit(128 + signum)          # unwinds through the finally that removes the decoded audio


def _length(raw: str) -> float:
    try:
        f = round(float(str(raw).strip()), 3)            # whole milliseconds
    except ValueError:
        raise argparse.ArgumentTypeError(f"seconds, got {raw!r}") from None
    if not (0 < f <= MAX_SECONDS):
        raise argparse.ArgumentTypeError(f"seconds above 0 and at most {MAX_SECONDS} (30 minutes), got {raw!r}")
    return f


def _opt_seconds(raw: str) -> Optional[float]:
    """``--min`` / ``--max``: seconds, or nothing (the engine's, else 6 and 15)."""
    return None if not str(raw).strip() else _seconds(raw)


def _range(args: argparse.Namespace) -> None:
    """``args.min`` / ``args.max`` as the cut list uses them. With ``--engine``
    (the film task's: the cut list follows its renderer, google-ecosphere
    G1) they are that engine's model's cut range (``film_engines.limits``:
    grok-imagine 6–15 s, Veo 4–8 s); a ``--min`` or ``--max`` given too may
    only narrow it. Without one, 6 and 15 unless given."""
    engine = str(getattr(args, "engine", "") or "").strip()
    model = str(getattr(args, "model", "") or "").strip()
    if not engine:
        if model:
            raise Refusal("--model is the engine's model: give --engine too (grok-video or gemini-video)")
        args.min = film_cuts.MIN_S if args.min is None else args.min
        args.max = film_cuts.MAX_S if args.max is None else args.max
        return
    from xlii.instrument_scripts.film_engines import limits

    lim = limits(engine, model)
    for name in ("min", "max"):
        given = getattr(args, name)
        if given is not None and not (lim.cut_min <= given <= lim.cut_max):
            raise Refusal(f"--{name} {given:g} is outside {lim.model}'s scenes ({lim.cut_min:g} to {lim.cut_max:g} s) "
                          f"on {engine}; leave it out and the cut list takes the engine's")
    args.min = lim.cut_min if args.min is None else args.min
    args.max = lim.cut_max if args.max is None else args.max


def _limits(args: argparse.Namespace, *, audio: bool = True) -> None:
    """The range checked. Audio keeps the rule that ``--max`` is at least twice
    ``--min`` (a beat or a pause can leave any remainder, and only that rule
    lets every one be cut legally); a length's even split needs only
    ``--max >= --min`` — it proves itself, or names the lengths that split
    (``film_cuts.even_lengths``, google-ecosphere G1)."""
    _range(args)
    if audio and round(args.max * 1000) < 2 * round(args.min * 1000):
        raise Refusal(f"--max ({args.max:g}) must be at least twice --min ({args.min:g}), or some lengths "
                      "cannot be cut legally")
    if round(args.max * 1000) < round(args.min * 1000):
        raise Refusal(f"--max ({args.max:g}) must be at least --min ({args.min:g})")
    if not (1 <= args.meter <= 12):
        raise Refusal(f"--meter is beats to the bar, 1 to 12, got {args.meter}")


def even(args: argparse.Namespace) -> str:
    """A film with no track: the length split into even scenes. No audio, no program."""
    if args.mode != "auto":
        raise Refusal(f"--mode {args.mode} is how a track is heard; a film cut from a length has no track")
    dest = Path(os.path.abspath(dest_file(args.dest)))
    if dest.suffix.lower() != ".json":
        raise Refusal(f"dest must end in .json: {args.dest}")
    _confine(dest, args.seat, args.desk)
    _limits(args, audio=False)
    try:
        doc = film_cuts.even_cut_list(args.length, meter=args.meter, min_s=args.min, max_s=args.max)
    except ValueError as e:
        raise Refusal(str(e)) from None
    payload = (json.dumps(doc, indent=2, ensure_ascii=True) + "\n").encode("ascii")
    write_new(dest, lambda fh: fh.write(payload))
    n = len(doc["segments"])
    return f"wrote {dest} — even · {n} segment{'s' if n != 1 else ''} · {doc['duration']:.1f} s · no track"


SCRIPT_MAX = 256 * 1024             # a narration script: at most 256 KiB of text
FOOTAGE_SUFFIXES = (".mp4", ".mov", ".m4v")   # what the stitch reads (``-f mov``)
FOOTAGE_MAX = 300                      # clips one film takes from a folder


def _new_json(args: argparse.Namespace) -> Path:
    dest = Path(os.path.abspath(dest_file(args.dest)))
    if dest.suffix.lower() != ".json":
        raise Refusal(f"dest must end in .json: {args.dest}")
    _confine(dest, args.seat, args.desk)
    return dest


def _write_doc(dest: Path, doc: dict) -> None:
    payload = (json.dumps(doc, indent=2, ensure_ascii=True) + "\n").encode("ascii")
    write_new(dest, lambda fh: fh.write(payload))


def scripted(args: argparse.Namespace) -> str:
    """A narrated piece with no audio yet (productions P4): the script read at
    a narrator's pace, cut at sentence ends. No audio, no program."""
    if args.mode != "auto":
        raise Refusal(f"--mode {args.mode} is how a track is heard; a film cut from a script has no track")
    src = Path(os.path.abspath(input_file(args.script)))
    if src.suffix.lower() not in (".txt", ".md", ""):
        raise Refusal(f"the script is a text file (.txt or .md): {_name(src)}")
    with open(src, "rb") as fh:
        raw = fh.read(SCRIPT_MAX + 1)
    if len(raw) > SCRIPT_MAX:
        raise Refusal(f"the script is over {SCRIPT_MAX // 1024} KiB")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refusal("the script is not UTF-8 text") from None
    dest = _new_json(args)
    _limits(args)
    try:
        doc = film_cuts.scripted_cut_list(text, meter=args.meter, min_s=args.min, max_s=args.max)
    except ValueError as e:
        raise Refusal(str(e)) from None
    _write_doc(dest, doc)
    n = len(doc["segments"])
    return (f"wrote {dest} — scripted · {n} segment{'s' if n != 1 else ''} · {doc['duration']:.1f} s · "
            "no track (read at a narrator's pace)")


def footage(args: argparse.Namespace) -> str:
    """A film of the owner's own clips (productions P4): one segment per clip
    in the folder, by name, each as long as ffprobe reads it."""
    global _deadline
    if args.mode != "auto":
        raise Refusal(f"--mode {args.mode} is how a track is heard; a film cut from footage has no track")
    folder = Path(os.path.abspath(os.path.expanduser(str(args.footage))))
    if folder.is_symlink() or not folder.is_dir():
        raise Refusal(f"footage is a folder of clips: {args.footage}")
    clips = sorted((p for p in folder.iterdir()
                    if p.suffix.lower() in FOOTAGE_SUFFIXES and p.is_file() and not p.is_symlink()
                    and not p.name.startswith(".")), key=lambda p: p.name.lower())
    if not clips:
        raise Refusal(f"the footage folder holds no clip ({', '.join(FOOTAGE_SUFFIXES)})")
    if len(clips) > FOOTAGE_MAX:
        raise Refusal(f"the footage folder holds {len(clips)} clips; a film takes at most {FOOTAGE_MAX}")
    dest = _new_json(args)
    _limits(args)
    _deadline = time.monotonic() + DEADLINE_S
    ffprobe = _tool("ffprobe", "the footage's lengths are read through ffprobe")
    lengths = []
    for clip in clips:
        seconds, _demuxer = probe_length(ffprobe, clip)
        if not seconds:
            raise Refusal(f"{_name(clip)} declares no length")
        lengths.append((film_cuts.FOOTAGE_NAME.sub("-", clip.stem).strip("-._")[:80] + clip.suffix.lower(),
                        seconds))
    try:
        doc = film_cuts.footage_cut_list(lengths, meter=args.meter)
    except ValueError as e:
        raise Refusal(str(e)) from None
    _write_doc(dest, doc)
    n = len(doc["segments"])
    return f"wrote {dest} — footage · {n} clip{'s' if n != 1 else ''} · {doc['duration']:.1f} s · no track"


def cuts(args: argparse.Namespace) -> str:
    global _deadline
    given = [name for name, v in (("the audio", str(args.file or "").strip()), ("--length", args.length),
                                  ("--script", str(args.script or "").strip()),
                                  ("--footage", str(args.footage or "").strip())) if v]
    if len(given) > 1:
        raise Refusal(f"give one of the audio, --length, --script or --footage, not {' and '.join(given)}: a film "
                      "is cut to its track, split from a length, read from a script, or made of its clips")
    if str(args.script or "").strip():
        return scripted(args)
    if str(args.footage or "").strip():
        return footage(args)
    if args.length is not None:
        return even(args)
    if not str(args.file or "").strip():
        raise Refusal("give the audio file to cut, or --length <seconds>, --script <file> or --footage <folder> "
                      "for a film with no track")
    _deadline = time.monotonic() + DEADLINE_S
    src = Path(os.path.abspath(input_file(args.file)))     # absolute: a name like concat:… is never a protocol
    if src.suffix.lower() not in MEDIA_SUFFIXES:
        raise Refusal(f"not an audio or video file by its name: {_name(src)} "
                      f"({', '.join(sorted(MEDIA_SUFFIXES))})")
    dest = Path(os.path.abspath(dest_file(args.dest, src)))
    if dest.suffix.lower() != ".json":
        raise Refusal(f"dest must end in .json: {args.dest}")
    _confine(dest, args.seat, args.desk)
    _limits(args)
    ffmpeg = _tool("ffmpeg", "the cut list decodes and measures through ffmpeg")
    ffprobe = _tool("ffprobe", "the cut list reads the length through ffprobe")
    aubio_why = "music cuts hear beats through aubio (apt install aubio-tools), or say --mode speech"
    aubio = _tool("aubio", aubio_why) if args.mode == "music" else shutil.which("aubio")

    old_term = None
    if threading.current_thread() is threading.main_thread():
        old_term = signal.signal(signal.SIGTERM, _on_term)
    work: Optional[Path] = None
    try:
        _declared, demuxer = probe_length(ffprobe, src)
        work = Path(tempfile.mkdtemp(prefix="xlii-cuts-"))   # 0700: the decoded audio is nobody else's
        wav = work / "audio.wav"
        duration = decode(ffmpeg, src, wav, demuxer)
        loudness, silences = listen(ffmpeg, wav, duration)
        mode = args.mode if args.mode != "auto" else film_cuts.choose_mode(duration, silences)
        common: dict[str, Any] = {"meter": args.meter, "min_s": args.min, "max_s": args.max}
        if mode == "speech":
            doc = film_cuts.speech_cut_list(_name(src), duration, silences, **common)
        else:
            if not aubio:
                raise Refusal(f"aubio is not on PATH — {aubio_why}")
            tempo, beats, onsets = hear_beats(aubio, wav)
            doc = film_cuts.music_cut_list(_name(src), duration, beats, onsets, loudness, tempo=tempo, **common)
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
        if old_term is not None:
            signal.signal(signal.SIGTERM, old_term)

    payload = (json.dumps(doc, indent=2, ensure_ascii=True) + "\n").encode("ascii")
    write_new(dest, lambda fh: fh.write(payload))
    n = len(doc["segments"])
    parts = [doc["mode"], f"{n} segment{'s' if n != 1 else ''}", f"{doc['duration']:.1f} s"]
    if doc.get("tempo"):
        parts.append(f"{doc['tempo']:g} bpm")
    if doc["segments"] and doc["segments"][0].get("short"):
        parts.append(f"shorter than {args.min:g} s")
    return f"wrote {dest} — " + " · ".join(parts)


def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's check of a cuts line, pure ('' when it passes): an engine and
    its model the film can render on, and a ``min``/``max`` inside the
    engine's range — so a film posted with ``model=`` off its ``engine=`` is
    refused when it is posted (``job_steps.posted_play_refusals``)."""
    if action_id != "cuts":
        return ""
    ns = argparse.Namespace(engine=str(params.get("engine") or ""), model=str(params.get("model") or ""),
                            min=None, max=None)
    try:
        for name in ("min", "max"):
            raw = str(params.get(name) or "").strip()
            if raw:
                setattr(ns, name, _seconds(raw))
        _range(ns)
    except (Refusal, argparse.ArgumentTypeError) as e:
        return str(e)
    return ""


def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.cuts",
               description="A film's cut list from its audio; writes one new cuts.json.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)
    s = sub.add_parser("cuts", help="cuts.json from an audio or video file, or from --length alone")
    s.add_argument("file", nargs="?", default="", help="the track (left out with --length)")
    s.add_argument("dest")
    s.add_argument("--length", type=_length, default=None,
                   help="seconds: a film with no track, split into even scenes (no audio read)")
    s.add_argument("--script", default="", help="a narration script (.txt/.md): cut at sentence ends by pace")
    s.add_argument("--footage", default="", help="a folder of the owner's clips: one segment per clip")
    s.add_argument("--mode", choices=("auto", "music", "speech"), default="auto")
    s.add_argument("--min", type=_opt_seconds, default=None)
    s.add_argument("--max", type=_opt_seconds, default=None)
    s.add_argument("--meter", type=whole, default=film_cuts.METER)
    s.add_argument("--engine", default="", help="the film's renderer (grok-video, gemini-video): its scene range")
    s.add_argument("--model", default="", help="the engine's model (its default when left out)")
    s.add_argument("--seat", default="", help="the seat playing: its cut list stays in its own area")
    s.add_argument("--desk", default="", help="the desk the seat plays from")
    s.set_defaults(verb_fn=cuts)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
