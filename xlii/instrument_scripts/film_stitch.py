"""The stitch — the ``grok-video`` card's ``stitch`` verb (proposals/grok-film.md G2).

``python -m xlii.instrument_scripts.grok_video stitch <folder> --desk <desk>
(--clips a.mp4,b.mp4 | --scenes stitch.json) --audio track.mp3 [--cuts cuts.json]
--output film.mp4 [--crossfade 0]`` lays the takes end to end, in order, over
the original audio, into ONE new file in the production folder. Every name
is read relative to the folder (an absolute one must be inside it); nothing
outside the folder is read and nothing in it is changed.

**Before any program runs:** the folder is G1's (``grok_video.production_folder``:
``<desk>/.xlii/agents/iris/film/<name>/``, no symlink from ``.xlii`` down);
each clip, the audio, the cut list and the scenes manifest are real files
inside it, reached by a path with no symlink on it and linked nowhere else
(one name, ``st_nlink`` 1); each clip is an MP4 by its bytes (``ftyp``); the
audio is named as an audio or video file; the output is a NEW ``.mp4`` in the
folder that is none of the inputs; with ``--cuts`` there is one clip per
segment. Then each checked input is hard-linked into a private ``.stitch-*``
folder beside the output (copied from an ``O_NOFOLLOW`` descriptor where a
link cannot be made) and every program reads those names, so a file swapped
in the folder afterwards is never read.

**The programs**, each in its own process group (killed with it on a
timeout, a SIGTERM or a SIGHUP, and on Linux killed by the kernel if this
process dies first — ``PR_SET_PDEATHSIG``), inside one ``DEADLINE_S`` budget:

1. ffprobe reads the track only through the track demuxers
   (``cuts.MEDIA_FORMATS`` as ``-format_whitelist``: an IMF or HLS playlist
   named .mp3 is never opened), and each clip through ``-f mov``: its size,
   its frame rate (:func:`film_rate`), its picture's own length.
2. Free space for the decoded track and the film is checked (:func:`space_needed`).
3. ffmpeg decodes the track through the demuxer ffprobe named to a 48 kHz
   stereo 16-bit WAV in the private folder: its samples are the length ``T``.
   A cut list whose duration is not that length (within ``CUTS_TOLERANCE_S``)
   belongs to another track and is refused.
4. The picture is cut in chunks of ``CHUNK_CLIPS`` clips (:func:`chunks`), one
   ffmpeg per chunk (:func:`chunk_argv` / :func:`chunk_graph`), so no more
   than a chunk's decoders are ever open (300 clips at 720p in one graph took
   12.9 GB). Each clip is scaled into the first clip's size (letterboxed,
   never stretched), its frame rate, ``yuv420p``, and cut to its frames on a
   grid counted from the start of the film (:func:`plan_stitch`) — no
   boundary drifts more than half a frame from its segment's end, and a clip
   that is short holds its last frame; ``concat`` joins hard cuts; a
   crossfade mixes only the fade's frames (an alpha ``fade`` and ``overlay``),
   4:2:0 throughout (a chunk after the first carries the previous clip's tail
   in, so a fade across a chunk's edge is the same fade). Chunks hold fewer
   clips when the clips are larger than 720p (:func:`chunk_size`). Every chunk writes raw
   ``yuv420p`` frames into ONE pipe; the last holds the final frame or stops
   so the frames are exactly ``round(T × fps)``.
5. ONE encode (:func:`final_argv`) reads that pipe as raw video at the film's
   rate — every frame one frame long — and the WAV, and maps the sound from
   the track only. ``-n`` everywhere; ``-protocol_whitelist file`` on every
   file input (``pipe`` on the pipe); decoders capped by ``-max_pixels``.
6. ffprobe counts the film's video packets: exactly the planned frames and
   its video as long as the track within a frame, or nothing is published.

**A film with no track** (``--audio clips``, 2026-10-18): no track is read.
The film is as long as the cut list (or, without one, the clips end to end),
and its sound is each clip's own — grok-imagine takes can carry generated
audio. Each clip's first audio stream is decoded (``-f mov``, ``-map 0:a:0``,
48 kHz stereo, no longer than its slot needs) beside the picture's frame
grid, cut or padded with silence to its slot exactly (:func:`sound_layout`);
a clip with no audio stream is silence for its span. With a crossfade the
sound fades across each cut the way the picture does (the outgoing tail under
the incoming head, :func:`mix_sound`), so the film has one continuous audio
track of exactly its frames' length. The one encode then reads that WAV as it
would a decoded track.

The film is linked into place as a new file — a name that appeared
meanwhile is never replaced. The private folder goes when the verb ends, on
a refusal, past the deadline or on a signal too. The answer is one line: the
output, its length, the clip count and the drift from the cut list (the
largest |clip end − segment end|, in ms).
"""

from __future__ import annotations

import array
import contextlib
import errno
import json
import math
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Optional

from xlii import film_cuts
from xlii.instrument_scripts import Refusal, dest_file, write_new
from xlii.instrument_scripts import grok_video as gv
from xlii.instrument_scripts.cuts import FORMAT_WHITELIST, MEDIA_SUFFIXES, demuxer_of

DEADLINE_S = 1740                  # the whole verb, under the card's 1800 s door
MAX_CLIPS = 300                    # a 30-minute track cut into 6 s scenes
CHUNK_CLIPS = 8                    # clips decoded at once at 720p (≈ 70 MB each) …
CHUNK_PIXELS = CHUNK_CLIPS * 1280 * 720   # … fewer when they are larger: one 4K clip a chunk
DECODE_THREADS = "2"               # per clip decoder: memory, not speed
MAX_AUDIO_S = 1800                 # the cut list's cap: 30 minutes
MIN_AUDIO_S = 0.5
MAX_SIDE = 4096                    # the largest clip side the stitch takes (grok renders 720p)
MAX_PIXELS = 4096 * 2160           # the largest frame a decoder may make, mid-stream too (DCI 4K)
FPS_RANGE = (Fraction(1), Fraction(120))
STANDARD_RATES = (Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30),
                  Fraction(48), Fraction(50), Fraction(60000, 1001), Fraction(60))
RATE_SNAP = Fraction(1, 1000)      # a rate within 0.1 % of a standard one is that one
RATE_AGREE = Fraction(1, 100)      # r_frame_rate is trusted when avg_frame_rate is within 1 % of it
CROSSFADE_MAX_S = 2.0
CUTS_TOLERANCE_S = 0.1             # a cut list for this track is this near the decoded length
FILE_MAX = 1 << 20                 # a cut list or a scenes manifest is at most 1 MiB
WAV_RATE, WAV_CHANNELS = 48000, 2
WAV_BYTES_PER_S = WAV_RATE * WAV_CHANNELS * 2
FILM_BITS_PER_PIXEL = 0.4          # a generous ceiling for crf 18 at veryfast, for the free-space check
SPACE_MARGIN = 256 << 20
VIDEO_CODEC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
VIDEO_CODEC_FALLBACK = ["-c:v", "mpeg4", "-q:v", "3"]      # an ffmpeg built without libx264
AUDIO_CODEC = ["-c:a", "aac", "-b:a", "192k"]
PIX_FMT = "yuv420p"
OWN_SOUND = "clips"                # --audio clips: no track; each clip keeps its own sound
SAMPLE_BYTES = WAV_CHANNELS * 2    # one stereo 16-bit sample frame


@dataclass(frozen=True)
class Clip:
    """A clip as ffprobe read it: its picture's size, rate and length."""

    path: Path
    width: int
    height: int
    fps: Fraction
    duration: float


@dataclass(frozen=True)
class Plan:
    """The frame arithmetic of one stitch: everything counted in frames of
    the film's rate, so a boundary is a frame index, never a sum of floats."""

    fps: Fraction
    width: int
    height: int
    bounds: tuple[int, ...]        # the frame each clip starts at, then the film's last: N + 1 numbers
    keep: tuple[int, ...]          # frames taken from each clip (its slot, plus the crossfade's overlap)
    xfade: int                     # frames of each crossfade (0: hard cuts)
    total: int                     # frames of the film: round(audio length × fps)
    drift_ms: Optional[float]      # the largest |clip end − segment end|; None without a cut list

    def seconds(self, frames: int) -> float:
        return float(Fraction(frames) / self.fps)

    def slot(self, i: int) -> int:
        return self.bounds[i + 1] - self.bounds[i]

    @property
    def hold(self) -> int:
        """Frames the film's last frame is held so the picture lasts as long as the audio."""
        return max(0, self.total - self.bounds[-1])


@dataclass(frozen=True)
class Chunk:
    """Clips ``first``..``last`` cut in one ffmpeg: ``frames`` film frames from
    them (from ``bounds[first]``), then ``hold`` frames of the last one held;
    ``lead`` is the clip before, whose tail fades into ``first``."""

    first: int
    last: int
    lead: Optional[int]
    frames: int
    hold: int


# --------------------------------------------------------------------------- #
#  the plan and the graphs (pure)
# --------------------------------------------------------------------------- #

def _even(n: int) -> int:
    return max(2, n - n % 2)


def film_rate(r_rate: Optional[Fraction], avg_rate: Optional[Fraction]) -> Optional[Fraction]:
    """A clip's frame rate: ``r_frame_rate`` when it is in range and its
    average agrees within 1 % (a clip whose last frame is short has an odd
    average); else the average when it is itself a standard rate (r = 60
    over an average of 30 is a 30 fps clip); else r when it is standard (a
    variable-rate take's average is 25.96); else the average. Then a rate
    within 0.1 % of a standard one (23.976, 24, 25, 29.97, 30, 48, 50, 59.94,
    60) is the nearest of them."""
    def ok(x: Optional[Fraction]) -> bool:
        return x is not None and FPS_RANGE[0] <= x <= FPS_RANGE[1]

    def standard(x: Fraction) -> bool:
        return any(abs(x - std) <= std * RATE_SNAP for std in STANDARD_RATES)

    if ok(r_rate) and (avg_rate is None or abs(avg_rate - r_rate) <= r_rate * RATE_AGREE):
        rate = r_rate
    elif ok(avg_rate) and standard(avg_rate):
        rate = avg_rate
    elif ok(r_rate) and standard(r_rate):
        rate = r_rate
    elif ok(avg_rate):
        rate = avg_rate
    elif ok(r_rate):
        rate = r_rate
    else:
        return None
    near = min(STANDARD_RATES, key=lambda std: abs(rate - std))      # 24 is within 0.1 % of 23.976: the nearest
    if abs(rate - near) <= near * RATE_SNAP:
        return near
    return rate.limit_denominator(1001000)


def plan_stitch(clips: list[Clip], audio_s: float, segments: Optional[list[tuple[float, float]]],
                crossfade_s: float = 0.0) -> Plan:
    """The frames of a stitch. The first clip sets the size (rounded down to
    even, as yuv420p needs) and the rate. With a cut list each clip fills its
    segment: the boundaries are the segments' starts on the film's frame grid
    (``round(t × fps)``), so every cut lands within half a frame of the list
    and no rounding carries into the next. Without one each clip keeps its own
    length. A crossfade of ``d`` overlaps the next clip's first ``d`` with
    this one's tail: every clip but the last runs ``d`` past its boundary (a
    held frame when it has none), so each scene still STARTS on its cut."""
    if not clips:
        raise Refusal("no clips to stitch")
    first = clips[0]
    fps = first.fps
    n = len(clips)
    xf = 0
    if crossfade_s > 0 and n > 1:
        xf = max(1, round(Fraction(crossfade_s).limit_denominator(1000) * fps))
    if segments is not None:
        if len(segments) != n:
            raise Refusal(f"{n} clips for {len(segments)} segments — one clip per segment of the cut list")
        bounds = [0] + [round(Fraction(s).limit_denominator(1000) * fps) for s, _e in segments[1:]]
        bounds.append(round(Fraction(segments[-1][1]).limit_denominator(1000) * fps))
    else:
        bounds = [0]
        for i, c in enumerate(clips):
            own = max(1, round(Fraction(c.duration).limit_denominator(1000) * fps))
            bounds.append(bounds[-1] + (own - xf if i < n - 1 else own))
    keep = []
    for i in range(n):
        slot = bounds[i + 1] - bounds[i]
        if slot < 1 or slot <= xf:
            what = f"the crossfade ({float(Fraction(xf) / fps):.3f} s)" if xf else "a frame"
            raise Refusal(f"scene {i + 1} is {float(Fraction(max(slot, 0)) / fps):.3f} s, not longer than {what}")
        keep.append(slot + xf if i < n - 1 else slot)
    total = round(Fraction(audio_s).limit_denominator(100000) * fps)
    if total < 1:
        raise Refusal(f"the audio is {audio_s:.3f} s, shorter than one frame")
    drift = None
    if segments is not None:
        drift = max(abs(float(Fraction(bounds[i + 1]) / fps) - e) for i, (_s, e) in enumerate(segments)) * 1000
    return Plan(fps=fps, width=_even(first.width), height=_even(first.height), bounds=tuple(bounds),
                keep=tuple(keep), xfade=xf, total=total, drift_ms=drift)


def chunk_size(clips: list[Clip]) -> int:
    """Clips a chunk decodes at once: ``CHUNK_CLIPS`` at 720p, fewer for
    larger clips (``CHUNK_PIXELS`` in all), at least one."""
    biggest = max((c.width * c.height for c in clips), default=1)
    return max(1, min(CHUNK_CLIPS, CHUNK_PIXELS // max(1, biggest)))


def chunks(plan: Plan, size: Optional[int] = None) -> list[Chunk]:
    """The clips in runs of *size*, each run the film's frames from its first
    clip's boundary up to the next run's (or the film's end: a clip that
    starts after the audio ends is not read); the last run holds the final
    frame for :attr:`Plan.hold`. The frames add up to ``plan.total``."""
    size = max(1, size or CHUNK_CLIPS)
    n = len(plan.keep)
    out: list[Chunk] = []
    for i0 in range(0, n, size):
        start = plan.bounds[i0]
        if start >= plan.total:
            break
        i1 = min(n, i0 + size) - 1
        while i1 > i0 and plan.bounds[i1] >= plan.total:
            i1 -= 1
        end = min(plan.bounds[i1 + 1], plan.total)
        lead = i0 - 1 if i0 > 0 and plan.xfade else None
        out.append(Chunk(first=i0, last=i1, lead=lead, frames=end - start, hold=plan.hold if i1 == n - 1 else 0))
    return out


def _fps_text(fps: Fraction) -> str:
    return f"{fps.numerator}/{fps.denominator}"


def _secs(plan: Plan, frames: int) -> str:
    return f"{plan.seconds(frames):.6f}".rstrip("0").rstrip(".") or "0"


def fade_in_chain(frames: int, fps: Fraction) -> str:
    """The incoming clip's head made the fade's top layer: ``yuva420p``, one
    frame cloned in front so the alpha ramp ``fade`` draws over
    ``frames + 1`` frames starts above zero, that frame dropped again — the
    fade's frame ``n`` is ``(n + 1)/(frames + 1)`` of the incoming clip over
    the outgoing one (``overlay``), every frame a true mix, the incoming clip
    whole on the frame after it. C paths only, 4:2:0 throughout. The frames
    are renumbered after the trim and end on ``fps`` (alpha kept): with the
    trim's own timestamps the fade's last frame was dropped and ``overlay``
    repeated the one before it."""
    return (f"format=yuva420p,tpad=start=1:start_mode=clone,fade=t=in:alpha=1:nb_frames={frames + 1},"
            f"trim=start_frame=1,setpts=N/({fps.numerator}/{fps.denominator})/TB,fps={_fps_text(fps)}")


def chunk_graph(plan: Plan, chunk: Chunk) -> str:
    """ffmpeg's ``-filter_complex`` for one chunk: each input normalised —
    scaled into the film's size (letterboxed), the film's rate, ``yuv420p`` —
    held and cut to its frames; then cut to the chunk's frames, the last frame
    held as asked, as ``[vout]``. Hard cuts: the clips by ``concat``. A
    crossfade: each clip is split into its head (the fade in), its body and
    its tail (the fade out, past its cut); a fade is the head laid over the
    tail before it with a rising alpha (:func:`fade_in_chain`, ``overlay``), and
    fades and bodies are concatenated — only the fade's frames are mixed,
    nothing leaves 4:2:0 (``xfade`` takes only full-chroma formats: every
    frame through it went 4:2:0 → 4:4:4 → 4:2:0), and every filter on the way
    has a C path (``blend``'s per-pixel expression made a 2 s fade cost 4×
    the cut). The concatenation is renumbered at once (``setpts=N/…``): a
    one-frame piece lost its frame without it. The lead input (the previous
    chunk's last clip) gives only its tail. ``trim`` leaves a frame rate
    unknown, so every chain ends on ``fps`` and ``format`` again."""
    w, h, rate = plan.width, plan.height, _fps_text(plan.fps)
    tail = f"setpts=PTS-STARTPTS,fps={rate},format={PIX_FMT}"
    d = plan.xfade

    def cut(a: int, b: int) -> str:
        return f"trim=start_frame={a}:end_frame={b}" if a else f"trim=end_frame={b}"

    def norm(inp: int, keep: int, label: str, start: int = 0) -> str:
        return (f"[{inp}:v:0]scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={rate},format={PIX_FMT},"
                f"tpad=stop_mode=clone:stop={keep},{cut(start, keep)},{tail}[{label}]")

    parts: list[str] = []
    base = 0
    if chunk.lead is not None:
        slot = plan.slot(chunk.lead)
        parts.append(norm(0, slot + d, "lead", start=slot))
        base = 1
    clips = list(range(chunk.first, chunk.last + 1))
    pieces: list[str] = []
    if not d:
        for j, i in enumerate(clips):
            parts.append(norm(base + j, plan.keep[i], f"v{j}"))
            pieces.append(f"v{j}")
    else:
        before = "lead" if chunk.lead is not None else None
        for j, i in enumerate(clips):
            slot = plan.slot(i)
            fade_in, fade_out = before is not None, j < len(clips) - 1 and i < len(plan.keep) - 1
            parts.append(norm(base + j, plan.keep[i], f"c{j}"))
            names = (["h"] if fade_in else []) + ["b"] + (["t"] if fade_out else [])
            if len(names) > 1:
                parts.append(f"[c{j}]split={len(names)}" + "".join(f"[c{j}{x}]" for x in names))
            src = {x: (f"c{j}{x}" if len(names) > 1 else f"c{j}") for x in names}
            if fade_in:
                parts.append(f"[{src['h']}]{cut(0, d)},{tail},{fade_in_chain(d, plan.fps)}[h{j}]")
                parts.append(f"[{before}][h{j}]overlay=format=yuv420,{tail}[f{j}]")
                pieces.append(f"f{j}")
            parts.append(f"[{src['b']}]{cut(d if fade_in else 0, slot)},{tail}[b{j}]")
            pieces.append(f"b{j}")
            if fade_out:
                parts.append(f"[{src['t']}]{cut(slot, slot + d)},{tail}[t{j}]")
            before = f"t{j}" if fade_out else None
    if len(pieces) > 1:
        # concat drops a one-frame piece's frame on the way out unless the frames are renumbered at once
        parts.append("".join(f"[{x}]" for x in pieces) + f"concat=n={len(pieces)}:v=1:a=0,"
                     f"setpts=N/({plan.fps.numerator}/{plan.fps.denominator})/TB[cat]")
        cur = "cat"
    else:
        cur = pieces[0]
    hold = f"tpad=stop_mode=clone:stop={chunk.hold}," if chunk.hold else ""
    parts.append(f"[{cur}]{hold}trim=end_frame={chunk.frames + chunk.hold},{tail}[vout]")
    return ";".join(parts)


def chunk_argv(ffmpeg: str, plan: Plan, chunk: Chunk, clips: list[Path]) -> list[str]:
    """One chunk: its clips (and the lead) through the mov demuxer with a
    modest decoder each, raw ``yuv420p`` frames on stdout, every frame as
    the graph made it (``-fps_mode passthrough``). ``-reinit_filter 0``: a
    clip whose size changes mid-stream goes on through the same graph (the
    scale takes it) — rebuilt, the graph's trims and holds started over and
    a 30-frame cut gave 51 frames."""
    argv = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-n"]
    ids = ([chunk.lead] if chunk.lead is not None else []) + list(range(chunk.first, chunk.last + 1))
    for i in ids:
        argv += ["-threads", DECODE_THREADS, "-reinit_filter", "0", "-max_pixels", str(MAX_PIXELS),
                 "-protocol_whitelist", "file", "-f", "mov", "-i", str(clips[i])]
    argv += ["-filter_complex", chunk_graph(plan, chunk), "-map", "[vout]", "-fps_mode", "passthrough",
             "-f", "rawvideo", "-pix_fmt", PIX_FMT, "pipe:1"]
    return argv


def final_argv(ffmpeg: str, plan: Plan, wav: Path, out: Path, video_codec: Optional[list[str]] = None) -> list[str]:
    """The one encode: the chunks' raw frames from stdin at the film's rate
    (each frame exactly one frame long) and the decoded track; the picture
    from the pipe, the sound from the track only."""
    return [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-n",
            "-protocol_whitelist", "pipe", "-f", "rawvideo", "-pixel_format", PIX_FMT,
            "-video_size", f"{plan.width}x{plan.height}", "-framerate", _fps_text(plan.fps), "-i", "pipe:0",
            "-protocol_whitelist", "file", "-f", "wav", "-i", str(wav),
            "-map", "0:v:0", "-map", "1:a:0", "-fps_mode", "passthrough",
            *(video_codec or VIDEO_CODEC), "-pix_fmt", PIX_FMT, *AUDIO_CODEC,
            "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart", "-f", "mp4", str(out)]


def decode_argv(ffmpeg: str, audio: Path, wav: Path, demuxer: str) -> list[str]:
    """The track, read only through *demuxer*, as 48 kHz stereo 16-bit PCM
    in a WAV, one second past the cap so a header that lies is caught by
    what decodes."""
    return [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-n", "-protocol_whitelist", "file",
            "-format_whitelist", FORMAT_WHITELIST, "-f", demuxer, "-i", str(audio), "-map", "0:a:0",
            "-t", str(MAX_AUDIO_S + 1), "-vn", "-sn", "-dn", "-ac", str(WAV_CHANNELS), "-ar", str(WAV_RATE),
            "-c:a", "pcm_s16le", "-f", "wav", str(wav)]


def sound_argv(ffmpeg: str, clip: Path, out: Path, seconds: float) -> list[str]:
    """A clip's own sound (a film with no track): its first audio stream,
    through the mov demuxer, as raw 48 kHz stereo 16-bit PCM, no longer than
    *seconds* (its slot and the crossfade past it)."""
    return [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-n", "-threads", DECODE_THREADS,
            "-protocol_whitelist", "file", "-f", "mov", "-i", str(clip), "-map", "0:a:0",
            "-t", f"{seconds:.6f}", "-vn", "-sn", "-dn", "-ac", str(WAV_CHANNELS), "-ar", str(WAV_RATE),
            "-c:a", "pcm_s16le", "-f", "s16le", str(out)]


def _sample(plan: Plan, frames: int) -> int:
    """The sample a film frame starts on, at ``WAV_RATE``: counted from 0, never summed."""
    return round(Fraction(frames) * WAV_RATE / plan.fps)


def sound_layout(plan: Plan) -> tuple[list[tuple[int, int, int]], int]:
    """Where each clip's own sound goes (a film with no track): per clip that
    starts before the film ends, ``(start, end, tail)`` in samples — its slot
    on the film's frame grid, and the samples it runs past its end under the
    next clip's head when there is a crossfade (none on the last) — and the
    film's samples in all, ``plan.total`` frames' worth."""
    total = _sample(plan, plan.total)
    out = []
    n = len(plan.keep)
    for i in range(n):
        start = _sample(plan, plan.bounds[i])
        if start >= total:
            break
        end = _sample(plan, plan.bounds[i + 1])
        tail = _sample(plan, plan.bounds[i + 1] + plan.xfade) - end if i < n - 1 and plan.xfade else 0
        out.append((start, end, tail))
    return out, total


def _pcm(data: bytes) -> "array.array[int]":
    a = array.array("h")
    a.frombytes(data[: len(data) - len(data) % 2])
    if sys.byteorder == "big":
        a.byteswap()
    return a


def _bytes(a: "array.array[int]") -> bytes:
    if sys.byteorder == "big":
        a = a[:]
        a.byteswap()
    return a.tobytes()


def crossfade_pcm(out_tail: bytes, in_head: bytes) -> bytes:
    """The outgoing clip's tail under the incoming clip's head, interleaved
    stereo 16-bit: sample ``k`` of ``m`` is ``(k + 1)/(m + 1)`` of the
    incoming one, as the picture's fade mixes its frames."""
    a, b = _pcm(out_tail), _pcm(in_head)
    m = min(len(a), len(b)) // WAV_CHANNELS
    mixed = array.array("h", bytes(2 * m * WAV_CHANNELS))
    for k in range(m):
        r = (k + 1) / (m + 1)
        for c in range(WAV_CHANNELS):
            j = k * WAV_CHANNELS + c
            mixed[j] = max(-32768, min(32767, round(a[j] * (1 - r) + b[j] * r)))
    return _bytes(mixed)


def mix_sound(pieces: Any, layout: list[tuple[int, int, int]], total: int, write: Callable[[bytes], None]) -> int:
    """The film's one audio track from each clip's own sound, written in
    order through *write* (a film with no track). *pieces* gives each clip's
    raw samples in layout order (``b""`` for a clip with no sound: silence);
    each is cut, or padded with silence, to its slot and tail exactly. A tail
    is mixed under the next clip's head (:func:`crossfade_pcm`); the film ends
    on *total* samples, silence held after the last clip if the picture is
    held. Answers the samples written — *total*, always."""
    written = 0
    tail = b""

    def put(chunk: bytes) -> None:
        nonlocal written
        room = (total - written) * SAMPLE_BYTES
        if room <= 0 or not chunk:
            return
        chunk = chunk[:room]
        write(chunk)
        written += len(chunk) // SAMPLE_BYTES

    for (start, end, more), data in zip(layout, pieces):
        need = (end - start + more) * SAMPLE_BYTES
        data = bytes(data or b"")[:need].ljust(need, b"\0")
        lead = len(tail)
        put(crossfade_pcm(tail, data[:lead]) if lead else b"")
        put(data[lead:(end - start) * SAMPLE_BYTES])
        tail = data[(end - start) * SAMPLE_BYTES:]
    if tail:
        put(tail)
    while written < total:
        put(bytes(min(total - written, 1 << 16) * SAMPLE_BYTES))
    return written


def space_needed(seconds: float, plan_like: tuple[int, int, Fraction]) -> int:
    """Bytes the private folder may need: the decoded track and the film (at
    a generous bits-per-pixel ceiling), twice over, plus a margin."""
    w, h, fps = plan_like
    film = w * h * float(fps) * FILM_BITS_PER_PIXEL / 8
    return int(seconds * (WAV_BYTES_PER_S + film) * 2) + SPACE_MARGIN


# --------------------------------------------------------------------------- #
#  the programs
# --------------------------------------------------------------------------- #

_deadline: Optional[float] = None
_prctl: Any = None


def _child_setup() -> Optional[Callable[[], None]]:
    """A ``preexec_fn`` that asks Linux to SIGKILL the child when this process
    dies (``PR_SET_PDEATHSIG``), resolved here in the parent; None elsewhere."""
    global _prctl
    if not hasattr(os, "fork") or not os.uname().sysname == "Linux":
        return None
    if _prctl is None:
        try:
            import ctypes

            _prctl = ctypes.CDLL(None, use_errno=True).prctl
        except (OSError, AttributeError):
            _prctl = False
    if not _prctl:
        return None
    prctl, parent = _prctl, os.getpid()

    def setup() -> None:
        prctl(1, int(signal.SIGKILL))           # PR_SET_PDEATHSIG
        if os.getppid() != parent:              # the parent died before the death signal was armed
            os._exit(1)

    return setup


def _remaining() -> float:
    left = (_deadline if _deadline is not None else time.monotonic() + DEADLINE_S) - time.monotonic()
    if left <= 0:
        raise Refusal(f"the stitch ran past its {DEADLINE_S} s budget")
    return left


def _kill(proc: Any) -> None:
    with contextlib.suppress(OSError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(Exception):
        proc.wait(timeout=5)


def _spawn(argv: list[str], **kw: Any) -> subprocess.Popen:
    try:
        return subprocess.Popen(argv, start_new_session=True, preexec_fn=_child_setup(), **kw)  # noqa: S603, PLW1509
    except OSError as e:
        raise Refusal(f"cannot run {os.path.basename(argv[0])}: {e}") from None


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    """One program in its own process group, inside what is left of the
    deadline; a timeout, a signal or any failure kills the group."""
    timeout = _remaining()
    proc = _spawn(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True,
                  errors="replace")
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill(proc)
        raise Refusal(f"{os.path.basename(argv[0])} ran past the stitch's {DEADLINE_S} s budget") from None
    except BaseException:
        _kill(proc)
        raise
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def _last_line(text: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return gv.clean(lines[-1], 200) if lines else "no reason given"


def _log_line(path: Path) -> str:
    try:
        return _last_line(path.read_text(encoding="utf-8", errors="replace")[-4000:])
    except OSError:
        return "no reason given"


def _wait(proc: subprocess.Popen, what: str) -> int:
    try:
        return proc.wait(timeout=_remaining())
    except subprocess.TimeoutExpired:
        raise Refusal(f"{what} ran past the stitch's {DEADLINE_S} s budget") from None


def run_pipeline(final: list[str], parts: list[list[str]], work: Path, what: Optional[list[str]] = None) -> None:
    """The encode reading a pipe, and each chunk in turn writing into it —
    one chunk's decoders open at a time; stderr of each into the private
    folder. Any failure, timeout or signal kills every group."""
    procs: list[subprocess.Popen] = []
    try:
        with open(work / "encode.log", "wb") as log:
            enc = _spawn(final, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)
        procs.append(enc)
        for j, argv in enumerate(parts):
            with open(work / f"chunk-{j:03d}.log", "wb") as log:
                ch = _spawn(argv, stdin=subprocess.DEVNULL, stdout=enc.stdin, stderr=log)
            procs.append(ch)
            code = _wait(ch, f"ffmpeg (chunk {j + 1} of {len(parts)})")
            if enc.poll() is not None:
                raise Refusal(f"ffmpeg could not encode the film: {_log_line(work / 'encode.log')}")
            if code != 0:
                raise Refusal(f"ffmpeg could not cut {what[j] if what else f'chunk {j + 1}'} "
                              f"({_log_line(work / f'chunk-{j:03d}.log')}) — nothing was made")
        assert enc.stdin is not None
        enc.stdin.close()
        if _wait(enc, "ffmpeg (the encode)") != 0:
            raise Refusal(f"ffmpeg could not encode the film: {_log_line(work / 'encode.log')}")
    except BaseException:
        for p in procs:
            if p.poll() is None:
                _kill(p)
        raise
    finally:
        for p in procs:
            if p.stdin:
                with contextlib.suppress(OSError):
                    p.stdin.close()


def _probe_json(argv: list[str], what: str) -> dict[str, Any]:
    cp = _run(argv)
    if cp.returncode != 0 and "not on whitelist" in (cp.stderr or ""):
        raise Refusal(f"{what} is not in a format the stitch reads ({FORMAT_WHITELIST.replace(',', ', ')})")
    if cp.returncode != 0:
        raise Refusal(f"ffprobe cannot read {what}: {_last_line(cp.stderr)}")
    try:
        data = json.loads(cp.stdout or "{}")
    except json.JSONDecodeError:
        raise Refusal(f"ffprobe answered no JSON for {what}") from None
    return data if isinstance(data, dict) else {}


def _seconds(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f > 0 else None


def probe_audio(ffprobe: str, audio: Path, name: str) -> tuple[str, Optional[float]]:
    """The demuxer the track is read through (refused unless it is one of
    the track demuxers) and its declared length, if any."""
    data = _probe_json([ffprobe, "-v", "error", "-protocol_whitelist", "file", "-format_whitelist", FORMAT_WHITELIST,
                        "-show_entries", "stream=codec_type:format=format_name,duration", "-of", "json", str(audio)],
                       f"audio {name}")
    fmt = data.get("format") or {}
    demuxer = demuxer_of(fmt.get("format_name"), f"audio {name}")
    if not any(s.get("codec_type") == "audio" for s in data.get("streams") or []):
        raise Refusal(f"audio {name} has no audio stream")
    return demuxer, _seconds(fmt.get("duration"))


def _rate(text: Any) -> Optional[Fraction]:
    try:
        r = Fraction(str(text or ""))
    except (ValueError, ZeroDivisionError):
        return None
    return r if r > 0 else None


def probe_clip(ffprobe: str, path: Path, name: str) -> Clip:
    """A clip's picture: size, rate (:func:`film_rate`) and length — the
    video stream's own (a take that carries audio may be longer as a file),
    else its frame count over the rate, else the container's."""
    data = _probe_json([ffprobe, "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-select_streams", "v:0",
                        "-show_entries",
                        "stream=width,height,avg_frame_rate,r_frame_rate,duration,nb_frames:format=duration",
                        "-of", "json", str(path)], f"clip {name}")
    streams = data.get("streams") or []
    if not streams:
        raise Refusal(f"clip {name} has no picture")
    s = streams[0]
    try:
        w, h = int(s.get("width") or 0), int(s.get("height") or 0)
    except (TypeError, ValueError):
        w = h = 0
    if not (2 <= w <= MAX_SIDE and 2 <= h <= MAX_SIDE) or w * h > MAX_PIXELS:
        raise Refusal(f"clip {name} is {w}x{h}; the stitch takes 2 to {MAX_SIDE} pixels a side and "
                      f"{MAX_PIXELS:,} pixels a frame at most (4096x2160)")
    fps = film_rate(_rate(s.get("r_frame_rate")), _rate(s.get("avg_frame_rate")))
    if fps is None:
        raise Refusal(f"clip {name} has no frame rate the stitch takes (1 to 120 fps)")
    duration = _seconds(s.get("duration"))
    if duration is None:
        try:
            frames = int(s.get("nb_frames") or 0)
        except (TypeError, ValueError):
            frames = 0
        duration = float(Fraction(frames) / fps) if frames > 0 else _seconds((data.get("format") or {}).get("duration"))
    if duration is None:
        raise Refusal(f"clip {name} declares no length")
    return Clip(path=path, width=w, height=h, fps=fps, duration=duration)


def probe_sound(ffprobe: str, path: Path, name: str) -> bool:
    """Whether a clip carries an audio stream (a film with no track keeps it)."""
    data = _probe_json([ffprobe, "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-select_streams", "a",
                        "-show_entries", "stream=codec_type,index", "-of", "json", str(path)], f"clip {name}")
    return any(s.get("codec_type") == "audio" for s in data.get("streams") or [])


def own_sound(ffmpeg: str, plan: Plan, taken: list[Path], sounds: list[bool], work: Path, names: list[str]) -> Path:
    """The film's audio from each clip's own sound, as a WAV in the private
    folder (:func:`sound_layout`, :func:`mix_sound`): one ffmpeg per clip
    that has sound, its samples read and removed before the next — a clip
    with none is silence there."""
    layout, total = sound_layout(plan)
    wav = work / "audio.wav"

    def pieces() -> Any:
        for i, (start, end, more) in enumerate(layout):
            if not sounds[i]:
                yield b""
                continue
            raw = work / f"sound-{i:03d}.raw"
            cp = _run(sound_argv(ffmpeg, taken[i], raw, (end - start + more) / WAV_RATE + 0.05))
            if cp.returncode != 0:
                raise Refusal(f"ffmpeg cannot read the sound of clip {gv.clean(names[i], 120)}: "
                              f"{_last_line(cp.stderr)} — nothing was made")
            try:
                data = raw.read_bytes()
            except OSError:
                raise Refusal(f"ffmpeg wrote no sound for clip {gv.clean(names[i], 120)} — nothing was made") from None
            with contextlib.suppress(OSError):
                raw.unlink()
            yield data

    try:
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(WAV_CHANNELS)
            w.setsampwidth(2)
            w.setframerate(WAV_RATE)
            mix_sound(pieces(), layout, total, w.writeframes)
    except (wave.Error, OSError) as e:
        raise Refusal(f"cannot write the film's sound in {work}: {gv.clean(e, 120)}") from None
    return wav


def decode(ffmpeg: str, audio: Path, wav: Path, demuxer: str, name: str) -> float:
    """The track decoded to *wav*; its length by its samples."""
    cp = _run(decode_argv(ffmpeg, audio, wav, demuxer))
    if cp.returncode != 0 or not wav.is_file():
        raise Refusal(f"ffmpeg cannot decode the audio {name}: {_last_line(cp.stderr)}")
    try:
        with wave.open(str(wav), "rb") as w:
            frames, rate = w.getnframes(), w.getframerate()
    except (wave.Error, EOFError, OSError) as e:
        raise Refusal(f"the decoded audio of {name} does not read: {gv.clean(e, 120)}") from None
    length = frames / rate if rate > 0 else 0.0
    if length < MIN_AUDIO_S:
        raise Refusal(f"the audio {name} decodes to {length:.2f} s — not a track")
    if length > MAX_AUDIO_S:
        raise Refusal(f"the audio {name} decodes to over {MAX_AUDIO_S // 60} minutes, over the cap")
    return length


def _encoder(ffmpeg: str) -> list[str]:
    cp = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-encoders"])
    return VIDEO_CODEC if cp.returncode == 0 and " libx264 " in (cp.stdout or "") else VIDEO_CODEC_FALLBACK


def probe_film(ffprobe: str, path: Path) -> tuple[int, Optional[float]]:
    """The film's video packets, counted, and its video stream's length."""
    data = _probe_json([ffprobe, "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-count_packets",
                        "-select_streams", "v:0", "-show_entries", "stream=nb_read_packets,duration", "-of", "json",
                        str(path)], "the stitched film")
    streams = data.get("streams") or [{}]
    try:
        packets = int(streams[0].get("nb_read_packets") or 0)
    except (TypeError, ValueError):
        packets = 0
    return packets, _seconds(streams[0].get("duration"))


# --------------------------------------------------------------------------- #
#  the names — every one inside the folder, no symlink on the way, one link
# --------------------------------------------------------------------------- #

def _rel(folder: Path, p: Path, raw: str, what: str) -> tuple[str, ...]:
    rel = os.path.relpath(os.path.normpath(os.path.abspath(p)), os.path.normpath(os.path.abspath(folder)))
    parts = Path(rel).parts
    if not parts or rel == os.curdir or parts[0] == os.pardir:
        raise Refusal(f"{what} {gv.clean(raw, 120)} is outside the production folder {folder} "
                      "(name it inside the folder)")
    return parts


def plain_stat(folder: Path, raw: Any, what: str) -> tuple[Path, os.stat_result]:
    """*raw* (relative to the folder, or absolute inside it) as the real path
    of a regular file in the folder and its stat: every step to it a real
    folder or file — a symlink anywhere on the way is refused by name, even
    one that points back inside — and the file named nowhere else (one hard
    link: a link to a file outside the folder is that file)."""
    name = str(raw or "").strip()
    if not name:
        raise Refusal(f"{what} is empty")
    p = gv.inside(folder, name, what=what)
    walk = Path(os.path.realpath(folder))
    st = None
    for part in _rel(folder, p, name, what):
        walk = walk / part
        try:
            st = os.lstat(walk)
        except FileNotFoundError:
            raise Refusal(f"no such {what} in the production folder: {gv.clean(name, 120)}") from None
        if stat.S_ISLNK(st.st_mode):
            raise Refusal(f"refused: {what} {gv.clean(name, 120)} is a symlink or goes through one — "
                          "the stitch reads only real files in the production folder")
    if st is None or not stat.S_ISREG(st.st_mode):
        raise Refusal(f"{what} {gv.clean(name, 120)} is not a file")
    if st.st_nlink != 1:
        raise Refusal(f"refused: {what} {gv.clean(name, 120)} is hard-linked elsewhere ({st.st_nlink} names) — "
                      "the stitch reads only files that live in the production folder alone")
    return walk, st


def plain_file(folder: Path, raw: Any, what: str) -> Path:
    return plain_stat(folder, raw, what)[0]


def output_file(folder: Path, raw: Any, inputs: list[Path]) -> Path:
    """The output: a NEW ``.mp4`` in the folder, in a real folder there,
    none of the inputs, nothing that exists."""
    name = str(raw or "").strip()
    if not name:
        raise Refusal("output is a new .mp4 in the production folder")
    p = gv.inside(folder, name, what="output")
    parts = _rel(folder, p, name, "output")
    if not parts[-1].lower().endswith(".mp4") or parts[-1].startswith("."):
        raise Refusal(f"output is a new .mp4 in the production folder, got {gv.clean(name, 120)}")
    walk = Path(os.path.realpath(folder))
    for part in parts[:-1]:
        walk = walk / part
        try:
            st = os.lstat(walk)
        except FileNotFoundError:
            raise Refusal(f"no such folder to write into: {walk}") from None
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise Refusal(f"refused: {walk} is not a real folder in the production folder (a symlink or a file)")
    return Path(os.path.abspath(dest_file(str(walk / parts[-1]), *inputs)))


def take(work: Path, src: Path, checked: os.stat_result, name: str, room: int = 0) -> Path:
    """*src* — the file checked as *checked* — under *name* in the private
    folder: a hard link (the same inode, whatever the folder's name for it
    becomes), or, where a link cannot be made, a copy read from an
    ``O_NOFOLLOW`` descriptor — only when the disk has *room* (the inputs
    still to copy) to spare; a full disk is a refusal, not a traceback; a
    file that is no longer the one checked is refused."""
    dst = work / name
    try:
        os.link(src, dst, follow_symlinks=False)
        st = os.lstat(dst)
        if (st.st_dev, st.st_ino) != (checked.st_dev, checked.st_ino):
            raise Refusal(f"{src.name} changed while the stitch read it; nothing was made")
        return dst
    except OSError as e:
        if e.errno not in (errno.EXDEV, errno.EPERM, errno.EMLINK, errno.ENOTSUP, errno.EOPNOTSUPP):
            raise Refusal(f"cannot take {src.name} into {work}: {gv.clean(e, 120)}") from None
    try:
        fd = os.open(src, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as e:
        raise Refusal(f"cannot read {src.name}: {gv.clean(e, 120)}") from None
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if (st.st_dev, st.st_ino) != (checked.st_dev, checked.st_ino) or not stat.S_ISREG(st.st_mode):
            raise Refusal(f"{src.name} changed while the stitch read it; nothing was made")
        free = shutil.disk_usage(work).free
        if free < max(room, st.st_size) + SPACE_MARGIN:
            raise Refusal(f"the inputs cannot be linked here and copying them needs about "
                          f"{(max(room, st.st_size) + SPACE_MARGIN) / 1e9:.1f} GB; {free / 1e9:.1f} GB is free")
        try:
            with open(dst, "xb") as out:
                shutil.copyfileobj(fh, out, 1 << 20)
        except OSError as e:
            if e.errno == errno.ENOSPC:
                raise Refusal(f"the disk filled while copying {src.name}; nothing was made") from None
            raise Refusal(f"cannot copy {src.name}: {gv.clean(e, 120)}") from None
    return dst


STAMP = "stitch.pid"
_PRIVATE = re.compile(r"\.stitch-(\d+)-[A-Za-z0-9_]+")


def _started(pid: int) -> Optional[str]:
    """A process's start time (``/proc/<pid>/stat`` field 22), or None when
    there is no such process."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as fh:
            return fh.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def _running(pid: int, started: Optional[str]) -> bool:
    """Whether *pid* is the process that made a private folder: alive, and
    started when its stamp says (a reused pid is a different process)."""
    if not os.path.isdir("/proc"):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            return True
        return True
    now = _started(pid)
    return now is not None and (started is None or now == started)


def sweep(folder: Path) -> int:
    """Before anything is checked: a private ``.stitch-<pid>-*`` folder left
    in the production folder by a stitch that is gone (SIGKILL, a crash) is
    removed — its links would make every input look hard-linked elsewhere;
    one whose stitch is still running is a refusal. A private folder with no
    pid in its name was left by the stitch before pids were named (no stitch
    of that build runs beside this one) and is removed. Answers how many
    were removed."""
    removed = 0
    for d in sorted(folder.rglob(".stitch-*")):
        try:
            st = os.lstat(d)
        except OSError:
            continue
        if not stat.S_ISDIR(st.st_mode):
            continue
        m = _PRIVATE.fullmatch(d.name)
        if m is not None:
            pid = int(m.group(1))
            try:
                stamp = (d / STAMP).read_text(encoding="ascii").split()
            except OSError:
                stamp = []
            started = stamp[1] if len(stamp) == 2 and stamp[0] == str(pid) else None
            if pid == os.getpid() or _running(pid, started):
                raise Refusal(f"another stitch is running in this folder (pid {pid}) — try again when it is done")
        shutil.rmtree(d, ignore_errors=True)
        removed += 1
    return removed


def private_folder(parent: Path) -> Path:
    """``.stitch-<pid>-<random>`` beside the output, stamped with this
    process's pid and start time so a later stitch can tell it from a live one."""
    try:
        work = Path(tempfile.mkdtemp(prefix=f".stitch-{os.getpid()}-", dir=str(parent)))
        (work / STAMP).write_text(f"{os.getpid()} {_started(os.getpid()) or ''}".strip() + "\n", encoding="ascii")
    except OSError as e:
        raise Refusal(f"cannot write under {parent}: {gv.clean(e, 120)}") from None
    return work


def _read_small(path: Path, what: str) -> str:
    try:
        with open(path, "rb", opener=lambda p, f: os.open(p, f | getattr(os, "O_NOFOLLOW", 0))) as fh:
            data = fh.read(FILE_MAX + 1)
    except OSError as e:
        raise Refusal(f"{what} does not read: {gv.clean(e, 120)}") from None
    if len(data) > FILE_MAX:
        raise Refusal(f"{what} is over {FILE_MAX >> 20} MiB")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise Refusal(f"{what} is not UTF-8 text") from None


def _json(text: str, what: str) -> Any:
    """``json.loads`` whose every failure is a refusal: bad syntax, nesting
    too deep, an integer over the digit limit."""
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise Refusal(f"{what} is not JSON ({e.msg}, line {e.lineno})") from None
    except (RecursionError, ValueError, OverflowError) as e:
        raise Refusal(f"{what} is not JSON this reads ({type(e).__name__})") from None


def manifest_names(text: str, *, as_json: bool) -> list[str]:
    """The clips a scenes manifest lists, in order. JSON: a list of names, or
    of objects with a ``clip`` (a scene list where each approved take records
    its clip), or ``{"clips": […]}`` / ``{"scenes": […]}`` of either. Text:
    one name per line; blank lines and ``#`` lines skipped."""
    if not as_json:
        return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    data = _json(text, "scenes")
    if isinstance(data, dict):
        data = data.get("clips", data.get("scenes"))
    if not isinstance(data, list):
        raise Refusal('scenes: a JSON list of clips, or {"clips": […]} / {"scenes": […]}')
    out = []
    for i, item in enumerate(data, 1):
        clip = item.get("clip") if isinstance(item, dict) else item
        if not isinstance(clip, str) or not clip.strip():
            raise Refusal(f"scenes: entry {i} names no clip")
        out.append(clip.strip())
    return out


def clip_names(folder: Path, clips: Any, scenes: Any) -> tuple[list[str], Optional[Path]]:
    """The clips in order — from ``clips=`` (comma-separated) or the
    ``scenes=`` manifest in the folder, exactly one of the two."""
    listed, manifest = gv.ref_names(clips), str(scenes or "").strip()
    if bool(listed) == bool(manifest):
        raise Refusal("name the clips once: clips=a.mp4,b.mp4 or scenes=<a manifest in the folder>")
    path = None
    if manifest:
        path = plain_file(folder, manifest, "scenes")
        listed = manifest_names(_read_small(path, f"scenes {path.name}"), as_json=path.suffix.lower() == ".json")
    if not listed:
        raise Refusal("the scenes manifest lists no clips")
    if len(listed) > MAX_CLIPS:
        raise Refusal(f"{len(listed)} clips; the stitch takes at most {MAX_CLIPS}")
    return listed, path


def read_cuts(folder: Path, raw: Any) -> tuple[Optional[Path], Optional[float], Optional[list[tuple[float, float]]]]:
    if not str(raw or "").strip():
        return None, None, None
    path = plain_file(folder, raw, "cuts")
    doc = _json(_read_small(path, f"cuts {path.name}"), f"cuts: {path.name}")
    try:
        duration, segments = film_cuts.read_cut_list(doc)
    except (ValueError, OverflowError, RecursionError) as e:
        raise Refusal(f"cuts: {gv.clean(e, 200)}") from None
    return path, duration, segments


def crossfade_seconds(raw: Any) -> float:
    text = str(raw if raw not in (None, "") else "0").strip()
    try:
        d = float(text)
    except ValueError:
        d = float("nan")
    if not math.isfinite(d) or not 0 <= d <= CROSSFADE_MAX_S:
        raise Refusal(f"crossfade is seconds, 0 (hard cuts) to {CROSSFADE_MAX_S:g}, got {gv.clean(text, 20)!r}")
    return d


# --------------------------------------------------------------------------- #
#  the verb
# --------------------------------------------------------------------------- #

def _on_signal(signum: int, _frame: Any) -> None:
    raise SystemExit(128 + signum)          # unwinds through the finally that removes the private folder


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise Refusal(f"{name} is not on PATH — install it (the ffmpeg package) for the stitch")
    return path


def v_stitch(a: Any) -> str:
    global _deadline
    _deadline = time.monotonic() + DEADLINE_S
    folder = gv.production_folder(a.folder, a.desk)
    sweep(folder)
    crossfade = crossfade_seconds(a.crossfade)
    names, manifest = clip_names(folder, a.clips, a.scenes)
    clips = [plain_stat(folder, n, "clip") for n in names]
    for n, (c, _st) in zip(names, clips):
        if not gv._is_mp4(c):
            raise Refusal(f"clip {gv.clean(n, 120)} is not an MP4")
    clip_sound = str(a.audio or "").strip() == OWN_SOUND       # no track: each clip keeps its own sound
    audio: Optional[Path] = None
    audio_st: Optional[os.stat_result] = None
    if not clip_sound:
        audio, audio_st = plain_stat(folder, a.audio, "audio")
        if audio.suffix.lower() not in MEDIA_SUFFIXES:
            raise Refusal(f"audio {audio.name} is not an audio or video file by its name "
                          f"({', '.join(sorted(MEDIA_SUFFIXES))}), or {OWN_SOUND} for a film with no track")
    cuts_path, cuts_duration, segments = read_cuts(folder, a.cuts)
    if segments is not None and len(segments) != len(clips):
        raise Refusal(f"{len(clips)} clips for {len(segments)} segments in {cuts_path.name if cuts_path else 'cuts'} "
                      "— one clip per segment, in order")
    if clip_sound and cuts_duration is not None and not (MIN_AUDIO_S <= cuts_duration <= MAX_AUDIO_S):
        raise Refusal(f"the cut list is {cuts_duration:.3f} s; a film is {MIN_AUDIO_S:g} s to "
                      f"{MAX_AUDIO_S // 60} minutes")
    inputs = [*(c for c, _st in clips), *(p for p in (audio, cuts_path, manifest) if p is not None)]
    digest = input_digest(folder, inputs, crossfade)
    if clip_sound:
        digest["sound"] = OWN_SOUND
    kept = kept_film(folder, a.output, digest)
    if kept:
        return kept
    out = output_file(folder, a.output, inputs)
    ffmpeg, ffprobe = _tool("ffmpeg"), _tool("ffprobe")

    old: dict[int, Any] = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, getattr(signal, "SIGHUP", None)):
            if sig is not None:
                old[sig] = signal.signal(sig, _on_signal)
    work: Optional[Path] = None
    try:
        work = private_folder(out.parent)
        room = sum(st.st_size for _c, st in clips) + (audio_st.st_size if audio_st is not None else 0)
        taken = [take(work, c, st, f"clip-{i:03d}.mp4", room) for i, (c, st) in enumerate(clips)]
        declared: Optional[float] = None
        if audio is not None and audio_st is not None:
            track = take(work, audio, audio_st, "track" + audio.suffix.lower(), room)
            demuxer, declared = probe_audio(ffprobe, track, audio.name)
        infos = [probe_clip(ffprobe, t, n) for n, t in zip(names, taken)]
        first = infos[0]
        estimate = min(MAX_AUDIO_S + 1, max(x for x in (declared or 0, cuts_duration or 0,
                                                       sum(c.duration for c in infos)) if x is not None))
        need, free = space_needed(estimate, (first.width, first.height, first.fps)), shutil.disk_usage(work).free
        if free < need:
            raise Refusal(f"the stitch needs about {need / 1e9:.1f} GB free beside {out.name} (the decoded "
                          f"{'sound' if clip_sound else 'track'} and the film); {free / 1e9:.1f} GB is free there")
        if clip_sound:
            # no track: the film is the cut list's length, or the clips end to end
            length = cuts_duration if cuts_duration is not None else _clips_length(infos, crossfade)
            plan = plan_stitch(infos, length, segments, crossfade)
            sounds = [probe_sound(ffprobe, t, n) for n, t in zip(names, taken)]
            wav = own_sound(ffmpeg, plan, taken, sounds, work, names)
        else:
            assert audio is not None
            sounds = []
            wav = work / "audio.wav"
            length = decode(ffmpeg, track, wav, demuxer, audio.name)
            if cuts_duration is not None and abs(cuts_duration - length) > CUTS_TOLERANCE_S:
                raise Refusal(f"the cut list is {cuts_duration:.3f} s and the audio {length:.3f} s — "
                              "a cut list of another track")
            plan = plan_stitch(infos, length, segments, crossfade)
        made = work / "film.mp4"
        runs = chunks(plan, chunk_size(infos))
        parts = [chunk_argv(ffmpeg, plan, ch, taken) for ch in runs]
        what = [f"clip {c.first + 1}" if c.first == c.last else f"clips {c.first + 1}–{c.last + 1}" for c in runs]
        run_pipeline(final_argv(ffmpeg, plan, wav, made, _encoder(ffmpeg)), parts, work, what)
        if not made.is_file():
            raise Refusal("ffmpeg wrote no film")
        packets, video_s = probe_film(ffprobe, made)
        frame = plan.seconds(1)
        if packets != plan.total or video_s is None or abs(video_s - length) > frame + 0.001:
            got = f"{video_s:.3f} s" if video_s is not None else "no length"
            raise Refusal(f"the stitch came out {packets} frames ({got}), not the audio's {plan.total} "
                          f"({length:.3f} s); nothing published")
        shown = os.path.relpath(out, os.path.realpath(folder))
        answer = stitched_line(shown, video_s, length, plan, clips,
                               silent=sounds.count(False) if clip_sound else None)
        # the sidecar first, then the film: a stitch killed between the two
        # leaves a sidecar with no film, which the next one sets aside
        write_sidecar(out, digest, gv._sha256(made), answer)
        if not gv._publish(made, out):
            raise Refusal(f"dest already exists, pick a new name: {out}")
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
        for sig, handler in old.items():
            signal.signal(sig, handler)
    return answer


SIDECAR = ".stitch.json"       # film.mp4 → film.mp4.stitch.json: what it was stitched from


def _clips_length(infos: list[Clip], crossfade: float) -> float:
    """A film with no track and no cut list: the clips end to end at their
    own lengths (less each crossfade's overlap), in seconds."""
    plan = plan_stitch(infos, 1.0, None, crossfade)
    length = plan.seconds(plan.bounds[-1])
    if not (MIN_AUDIO_S <= length <= MAX_AUDIO_S):
        raise Refusal(f"the clips end to end are {length:.3f} s; a film is {MIN_AUDIO_S:g} s to "
                      f"{MAX_AUDIO_S // 60} minutes")
    return length


def input_digest(folder: Path, inputs: list[Path], crossfade: float) -> dict:
    """What a film is made of (grok-film G3 review M2): each input's name in
    the folder and its sha256, in order, and the crossfade."""
    home = os.path.realpath(folder)
    return {"inputs": [[os.path.relpath(os.path.realpath(p), home), gv._sha256(Path(os.path.realpath(p)))]
                       for p in inputs],
            "crossfade": crossfade}


def kept_film(folder: Path, raw: Any, digest: dict) -> str:
    """The answer of a film already stitched from exactly these inputs — the
    output there, a plain file, its sidecar naming these inputs' hashes, the
    crossfade and the film's own hash — else ''. A stitch killed after it
    published runs again on resume and keeps that film instead of refusing
    the name. (Whoever can write the folder could write both; Iris, who can,
    also sends the film — she gains nothing she does not already have.)"""
    name = str(raw or "").strip()
    try:
        out = gv.inside(folder, name, what="output")
    except Refusal:
        return ""
    side = out.with_name(out.name + SIDECAR)
    try:
        if out.is_symlink() or side.is_symlink() or not out.is_file() or not side.is_file():
            return ""
        if os.stat(out).st_nlink != 1:
            return ""
        rec = json.loads(side.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(rec, dict) or rec.get("inputs") != digest["inputs"] or rec.get("crossfade") != digest["crossfade"]:
        return ""
    if rec.get("sound") != digest.get("sound"):          # the clips' own sound, or the track's
        return ""
    if rec.get("film_sha256") != gv._sha256(out) or not isinstance(rec.get("answer"), str):
        return ""
    return rec["answer"]


def write_sidecar(out: Path, digest: dict, film_sha: str, answer: str) -> None:
    side = out.with_name(out.name + SIDECAR)
    if os.path.lexists(side):
        gv.set_aside(side)
    data = json.dumps({**digest, "film_sha256": film_sha, "answer": answer}, indent=1, sort_keys=True) + "\n"
    try:
        write_new(side, lambda fh: fh.write(data.encode("utf-8")))
    except Refusal:
        pass                     # the film is still published; a resume then refuses its name


def stitched_line(shown: str, video_s: float, length: float, plan: Any, clips: list,
                  silent: Optional[int] = None) -> str:
    """The stitch's answer. *silent* is None over a track, else (no track)
    how many clips had no sound of their own."""
    head = (f"{video_s:.3f} s (the audio {length:.3f} s, {plan.total} frames)" if silent is None else
            f"{video_s:.3f} s (each clip's own sound, {plan.total} frames)")
    parts_ = [head,
              f"{len(clips)} clip{'s' if len(clips) != 1 else ''}",
              f"{plan.width}x{plan.height} at {float(plan.fps):g} fps"]
    if plan.xfade:
        parts_.append(f"crossfades {plan.seconds(plan.xfade):.3f} s")
    if silent:
        parts_.append(f"{silent} with no sound of {'their' if silent != 1 else 'its'} own (silence there)")
    if plan.hold:
        parts_.append(f"last frame held {plan.seconds(plan.hold):.3f} s")
    parts_.append(f"drift {plan.drift_ms:.0f} ms vs the cut list" if plan.drift_ms is not None
                  else "no cut list (each clip at its own length)")
    return f"stitched {shown} — " + " · ".join(parts_)


def add_parser(sub: Any) -> None:
    """``stitch`` on grok_video's parser."""
    s = sub.add_parser("stitch")
    s.add_argument("folder")
    s.add_argument("--desk", required=True)
    s.add_argument("--clips", default="")
    s.add_argument("--scenes", default="")
    s.add_argument("--audio", required=True)
    s.add_argument("--cuts", default="")
    s.add_argument("--output", required=True)
    s.add_argument("--crossfade", default="0")
    s.set_defaults(verb_fn=v_stitch)


__all__ = ["OWN_SOUND", "Chunk", "Clip", "Plan", "add_parser", "chunk_argv", "chunk_graph", "chunk_size", "chunks",
           "crossfade_pcm", "decode_argv", "fade_in_chain", "film_rate", "final_argv", "manifest_names", "mix_sound",
           "own_sound", "plan_stitch", "probe_sound", "run_pipeline", "sound_argv", "sound_layout", "space_needed",
           "v_stitch"]
