"""The cut list of a film — pure functions over numbers (proposals/grok-film.md G0).

The audio is the film's timeline. dj's ``cuts`` verb
(``xlii/instrument_scripts/cuts.py``) runs the programs — ffmpeg decodes,
``aubio`` hears beats and onsets, ffmpeg's ``ebur128`` measures loudness and
``silencedetect`` finds pauses — and hands the numbers to this module, which
turns them into ``cuts.json``: one segment per scene, each a legal clip
length for grok-imagine (6–15 s by default). Nothing here runs a program or
touches a file, so every rule is tested on numbers alone.

**The beat grid** (``beat_grid``). aubio's beats are not a grid: it drops a
beat, doubles one, or falls into half time and slips by half a beat (a
174 bpm track heard at 88.96 with 1.5-beat gaps, review 2026-10-15). The
unit is the median gap, halved when ``HALF_SLIPS`` gaps sit on 1.5, 2.5 …
of it (no dropped or doubled beat makes those; a half-time slip does);
then every reported beat is placed on that unit counted from the last one
kept — a gap of ``r`` units fills ``r − 1`` beats in between, a gap that
rounds to none is a doubled beat and is dropped. Each kept beat stays where
aubio heard it, so a slowly drifting tempo is followed, and an error never
carries past the next beat.

**The bar phase and the section changes** (``music_sections``). aubio's
first beat lands on any beat of the bar, so the bar lines are
``grid[o::meter]`` for the phase ``o`` (0 … meter−1) whose section changes
are strongest: for each phase the bar lines are tested (below), and the
phase whose changes carry the most summed loudness jump wins (ties go to
the earliest phase). That jump is the MEAN over one beat each side (at
least ``EDGE_WINDOW_S``, two of ebur128's 400 ms windows): it peaks on the
edge of the step, where a bar's median is flat across it. The edge of a
silent intro or outro (a reading under ``SILENT_LUFS`` within a beat of
it) does not vote. Each change then moves to the beat within ±meter/2
beats where that mean jump is largest, when it is at least ``MOVE_RATIO``
times the bar line's — a section that starts on a pickup is cut on the
pickup. ebur128 stamps each reading at the end of its 400 ms window;
readings are placed at the window's middle.

A bar line is a section change when the median of ffmpeg's momentary
loudness (M, LUFS, floored at −70, the filter's first 0.4 s skipped) over
the bar after it differs from the bar before by at least ``SECTION_LU``
(1.5 LU), or by ``SECTION_LU_WITH_ONSETS`` (1.0 LU) while the onset rate
over two bars doubles or halves (``ONSET_MIN`` onsets in the busier
window). Medians, so a one-beat fill does not read as a section. Of two
changes closer than ``min_s`` seconds only the stronger stays — a shorter
section could not be its own scene anyway.

**Where the music starts and stops.** A first beat at least ``min_s`` into
the track is a cut ("the music starts", on the first onset up to two beats
before it); the end of the last beat is one when at least ``min_s`` of
silence follows ("the music ends").

**Music, or not.** A steady grid (``beat_grid_ok``) and at least
``ONSET_MIN_COUNT`` onsets at ``ONSET_MIN_RATE`` a second are music; a held
tone has a beat tracker's beats and no onsets, and is cut into equal parts
(``fixed``). **Auto mode** (``choose_mode``): speech when pauses (silences
of at least 0.3 s under −35 dBFS, away from the very start and end) cover
at least ``SPEECH_SILENCE_SHARE`` (10 %) of the audio — narration breathes,
a song rarely stops.

**The legal-length rule** (``segments``). The list covers ``[0, duration]``
exactly — no gap, no overlap — in whole milliseconds (``min_s`` and
``max_s`` too). A segment under ``min_s`` merges with a neighbour (the
shorter one whose merge stays within ``max_s``; the final tail merges
backward). A segment over ``max_s`` splits at the snap point (a bar line, a
pause) nearest its middle that leaves both sides legal; one too long for a
single split to leave two legal sides gives up a legal piece at its start —
or, when none fits there (a silent intro), at its end — at the snap point
nearest an equal share, and the rest is cut again; with no snap point that
fits it splits into equal pieces, its ``why`` saying "no beat or pause fit;
even split". Audio shorter than ``min_s`` is one segment flagged ``short``:
the film task decides what to do with it.

**A film with no track** (``even_cut_list``, 2026-10-18: "not all videos will
be music videos"). With no audio to hear, the cuts come from the film's
length alone: the scene count nearest ``EVEN_SCENE_S`` (10 s) a scene that
keeps every scene legal, the length shared out as evenly as it goes — in
whole seconds when the length is whole seconds (a render is whole seconds:
none is paid past its scene), else in milliseconds. Mode ``even``, source
``no track``; a length under ``min_s`` holds no scene and is refused.
"""

from __future__ import annotations

import bisect
import heapq
import math
import re
import statistics
from typing import Any, Iterable, Optional, Sequence

__all__ = [
    "MAX_S", "METER", "MIN_S", "SCHEMA_VERSION", "SECTION_LU", "SECTION_LU_WITH_ONSETS", "SPEECH_SILENCE_SHARE",
    "bars_from_beats", "beat_grid", "beat_grid_ok", "beat_unit", "choose_mode", "cut_list", "even_cut_list",
    "even_lengths", "fixed_cut_list", "music_cut_list", "music_sections", "pause_points", "read_cut_list", "section_candidates", "section_changes",
    "segments", "speech_cut_list",
]

SCHEMA_VERSION = 1
MIN_S = 6.0                      # grok-imagine's shortest film scene (owner 2026-10-15: "6 to 15")
MAX_S = 15.0                     # and its longest
METER = 4                        # beats to the bar, 4/4 assumed (the owner can say otherwise)

SECTION_LU = 1.5                 # a bar-to-bar jump in median momentary loudness that is a section change
SECTION_LU_WITH_ONSETS = 1.0     # a smaller jump that counts when the onset rate doubles or halves with it
ONSET_RATIO = 2.0                # "doubles or halves"
ONSET_MIN = 4                    # onsets the busier two-bar window needs before its rate means anything
LOUDNESS_FLOOR = -70.0           # LUFS: EBU R128's absolute gate; the filter says -120.7 for "no signal yet"
LOUDNESS_WARMUP = 0.4            # s: the momentary window is 400 ms, the first samples are not a reading
MIN_SAMPLES = 3                  # loudness samples a window needs (ebur128 writes one per 100 ms)

SPEECH_SILENCE_SHARE = 0.10      # auto: pauses covering this share of the audio make it speech
EDGE_S = 0.05                    # a silence this close to the start or end is the edge, not a pause
GRID_MIN_BEATS = 8               # a steady beat grid needs at least this many beats …
GRID_MAX_ERR = 0.12              # … whose gaps are this near whole beats, on average (random times: 0.25)
HALF_SLIPS = 2                   # gaps on 1.5, 2.5 … units that make the unit half of the median gap
HALF_SLIP_TOL = 0.15             # how near the half a gap must sit, in units
SILENT_LUFS = -50.0              # a reading this quiet is silence: a change beside it does not vote on the phase
EDGE_WINDOW_S = 0.8              # the shortest window that locates an edge: two of ebur128's 400 ms windows
MOVE_RATIO = 1.2                 # a change leaves its bar line for a beat whose mean jump is this much larger
ONSET_MIN_COUNT = 8              # music has at least this many onsets …
ONSET_MIN_RATE = 0.2             # … and at least this many a second (a held tone has none)

EVEN_WHY = "no beat or pause fit; even split"
EVEN_SCENE_S = 10.0              # a film with no track: scenes of about this long (2026-10-18)
NO_TRACK = "no track"            # the source of a cut list made from a length alone


def _ms(x: float) -> int:
    return int(round(float(x) * 1000))


def _finite(values: Iterable[Any]) -> list[float]:
    out = []
    for v in values:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(f):
            out.append(f)
    return out


def _clean_beats(beats: Sequence[float]) -> list[float]:
    return [m / 1000 for m in sorted({_ms(b) for b in _finite(beats) if b >= 0})]


# --------------------------------------------------------------------------- #
#  beats, the grid, bars
# --------------------------------------------------------------------------- #

def bars_from_beats(beats: Sequence[float], meter: int = METER, phase: int = 0) -> list[float]:
    """Bar-start times: every *meter*-th beat from beat *phase*, beats sorted,
    de-duplicated to the millisecond, negatives dropped."""
    if int(meter) < 1:
        raise ValueError(f"meter is a whole number of beats, at least 1, got {meter!r}")
    if not 0 <= int(phase) < int(meter):
        raise ValueError(f"phase is 0 to meter-1, got {phase!r}")
    return _clean_beats(beats)[int(phase):: int(meter)]


def _slips(gaps: Sequence[float], unit: float) -> int:
    """Gaps that sit on an odd half of *unit* past one (1.5, 2.5 …): a
    tracker in half time that slipped by a beat — no dropped or doubled beat
    makes one."""
    return sum(1 for g in gaps if g / unit >= 1.25 and abs(g / unit - math.floor(g / unit) - 0.5) < HALF_SLIP_TOL)


def beat_unit(beats: Sequence[float]) -> Optional[float]:
    """The beat period in seconds: the median gap, or half of it when at
    least ``HALF_SLIPS`` gaps sit on 1.5, 2.5 … of it (a half-time tracker
    that slips by half a beat); None with fewer than two beats."""
    clean = _clean_beats(beats)
    gaps = [b - a for a, b in zip(clean, clean[1:]) if b > a]
    if not gaps:
        return None
    unit = statistics.median(gaps)
    return unit / 2 if _slips(gaps, unit) >= HALF_SLIPS else unit


def beat_grid(beats: Sequence[float]) -> list[float]:
    """aubio's beats as a grid of one point per beat (module docstring): a
    dropped beat filled in, a doubled one dropped, a half-time slip read at
    the true unit."""
    clean = _clean_beats(beats)
    unit = beat_unit(clean)
    if unit is None or unit <= 0:
        return clean
    grid = [clean[0]]
    for b in clean[1:]:
        last = grid[-1]
        r = round((b - last) / unit)
        if r < 1:
            continue                                    # a doubled beat
        step = (b - last) / r
        grid.extend(round(last + step * j, 3) for j in range(1, r))
        grid.append(b)
    return grid


def beat_grid_ok(beats: Sequence[float]) -> bool:
    """A steady grid: at least ``GRID_MIN_BEATS`` beats whose gaps sit, on
    average, within ``GRID_MAX_ERR`` of a whole number of beats — random
    times do not (their mean is a quarter), a dropped or doubled beat now
    and then does."""
    clean = _clean_beats(beats)
    unit = beat_unit(clean)
    if len(clean) < GRID_MIN_BEATS or not unit:
        return False
    gaps = [b - a for a, b in zip(clean, clean[1:])]
    return statistics.fmean(abs(g / unit - max(1, round(g / unit))) for g in gaps) <= GRID_MAX_ERR


def tempo_from_beats(beats: Sequence[float]) -> Optional[float]:
    """Beats per minute from the grid's median gap, or None."""
    grid = beat_grid(beats)
    if len(grid) < 2:
        return None
    gap = statistics.median(b - a for a, b in zip(grid, grid[1:]))
    return round(60.0 / gap, 2) if gap > 0 else None


def is_music(beats: Sequence[float], onsets: Sequence[float], duration: float) -> bool:
    """A steady beat grid and enough onsets (module docstring)."""
    ons = _finite(onsets)
    return (beat_grid_ok(beats) and len(ons) >= ONSET_MIN_COUNT
            and duration > 0 and len(ons) / duration >= ONSET_MIN_RATE)


# --------------------------------------------------------------------------- #
#  loudness windows
# --------------------------------------------------------------------------- #

class _Loudness:
    """The loudness series, sorted, floored, warm-up dropped, for window reads."""

    def __init__(self, series: Sequence[tuple[float, float]]):
        pts = []
        for t, m in series:
            try:
                t, m = float(t), float(m)
            except (TypeError, ValueError):
                continue
            if math.isfinite(t) and t >= LOUDNESS_WARMUP:
                # ebur128 stamps a reading at the END of its 400 ms window: placed at
                # the window's middle, a change is heard where it happens, not 0.2 s late
                pts.append((t - LOUDNESS_WARMUP / 2, max(m, LOUDNESS_FLOOR) if math.isfinite(m) else LOUDNESS_FLOOR))
        pts.sort()
        self.t = [p[0] for p in pts]
        self.m = [p[1] for p in pts]
        self.end = self.t[-1] if self.t else 0.0

    def window(self, a: float, b: float) -> list[float]:
        return self.m[bisect.bisect_left(self.t, a):bisect.bisect_left(self.t, b)]

    def jump(self, t: float, width: float, how: str = "median") -> Optional[float]:
        before, after = self.window(t - width, t), self.window(t, t + width)
        if len(before) < MIN_SAMPLES or len(after) < MIN_SAMPLES:
            return None
        f = statistics.median if how == "median" else statistics.fmean
        return f(after) - f(before)


def _rate(onsets: Sequence[float], a: float, b: float, end: float) -> tuple[int, float]:
    span = min(b, end) - max(a, 0.0)
    count = bisect.bisect_left(onsets, b) - bisect.bisect_left(onsets, a)
    return count, (count / span if span > 0 else 0.0)


def _keep_strongest(found: list[tuple[float, int, float]], gap_s: float) -> list[tuple[float, int, float]]:
    """Of ``(time, index, jump)`` candidates closer than *gap_s*, the strongest stays."""
    kept: list[tuple[float, int, float]] = []
    for c in sorted(found, key=lambda c: (-abs(c[2]), c[0])):
        if all(abs(c[0] - k[0]) >= gap_s for k in kept):
            kept.append(c)
    return sorted(kept)


def section_changes(loudness_series: Sequence[tuple[float, float]], onsets: Sequence[float],
                    bars: Sequence[float], *, gap_s: float = MIN_S) -> list[tuple[int, float]]:
    """``(bar index, loudness jump in LU)`` for every bar line where the
    music changes section — the module docstring has the rule. Bar index 0
    is never one: the start of the music is its own cut."""
    loud = loudness_series if isinstance(loudness_series, _Loudness) else _Loudness(loudness_series)
    bars = sorted(set(_finite(bars)))
    if len(bars) < 2 or not loud.t:
        return []
    bar = statistics.median(b - a for a, b in zip(bars, bars[1:]))
    if bar <= 0:
        return []
    ons = sorted(_finite(onsets))
    found: list[tuple[float, int, float]] = []
    for i in range(1, len(bars)):
        t = bars[i]
        jump = loud.jump(t, bar)
        if jump is None:
            continue
        n_before, r_before = _rate(ons, t - 2 * bar, t, loud.end)
        n_after, r_after = _rate(ons, t, t + 2 * bar, loud.end)
        onset_shift = (max(n_before, n_after) >= ONSET_MIN
                       and (r_after >= ONSET_RATIO * r_before or r_before >= ONSET_RATIO * r_after))
        if abs(jump) >= SECTION_LU or (abs(jump) >= SECTION_LU_WITH_ONSETS and onset_shift):
            found.append((t, i, round(jump, 2)))
    return [(i, jump) for _t, i, jump in _keep_strongest(found, gap_s)]


def section_candidates(loudness_series: Sequence[tuple[float, float]], onsets: Sequence[float],
                       bars: Sequence[float], *, gap_s: float = MIN_S) -> list[int]:
    """The bar indices where a section changes (``section_changes`` without the jumps)."""
    return [i for i, _ in section_changes(loudness_series, onsets, bars, gap_s=gap_s)]


def music_sections(grid: Sequence[float], loudness_series: Sequence[tuple[float, float]],
                   onsets: Sequence[float], meter: int = METER, *,
                   gap_s: float = MIN_S) -> tuple[int, list[tuple[int, float]]]:
    """``(phase, [(grid index, jump)])``: the bar phase whose section changes
    are strongest, and each change moved to its strongest beat within
    ±meter/2 beats (module docstring)."""
    grid = list(grid)
    meter = int(meter)
    loud = _Loudness(loudness_series)
    if len(grid) < 2 or not loud.t:
        return 0, []
    beat = statistics.median(b - a for a, b in zip(grid, grid[1:]))
    width = max(beat, EDGE_WINDOW_S)        # a beat each side (at least 0.8 s): the edge of a step, not a bar's average

    def mean_jump(k: int) -> float:
        j = loud.jump(grid[k], width, "mean")
        return abs(j) if j is not None else 0.0

    def vote(k: int) -> float:
        # the edge of a silent intro or outro is not a section of the music: it does not vote
        t = grid[k]
        quiet = min(loud.window(t - width, t + width), default=LOUDNESS_FLOOR)
        return mean_jump(k) if quiet > SILENT_LUFS else 0.0

    best: Optional[tuple[float, int, list[tuple[int, float]]]] = None
    for o in range(min(meter, len(grid))):
        changes = section_changes(loud, onsets, grid[o::meter], gap_s=gap_s)
        found = [(o + i * meter, jump) for i, jump in changes]
        score = sum(vote(k) for k, _ in found)
        if best is None or score > best[0] + 1e-9:
            best = (score, o, found)
    assert best is not None
    _score, phase, found = best
    reach = meter // 2
    moved: list[tuple[float, int, float]] = []
    for k, jump in found:
        near = range(max(1, k - reach), min(len(grid) - 1, k + reach) + 1)
        q = max(near, key=lambda n: (round(mean_jump(n), 6), -abs(n - k)))
        if mean_jump(q) < MOVE_RATIO * mean_jump(k):
            q = k                               # the bar line holds unless a beat beside it is clearly stronger
        moved.append((grid[q], q, loud.jump(grid[q], beat * meter) or jump))     # reported as detected: a bar each side
    return phase, [(q, round(j, 2)) for _t, q, j in _keep_strongest(moved, gap_s)]


# --------------------------------------------------------------------------- #
#  pauses and the mode
# --------------------------------------------------------------------------- #

def _interior(silences: Sequence[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    out = []
    for s, e in silences:
        s, e = max(0.0, float(s)), min(float(duration), float(e))
        if e <= s or s <= EDGE_S or e >= duration - EDGE_S:
            continue
        out.append((s, e))
    return sorted(out)


def pause_points(silences: Sequence[tuple[float, float]], duration: float) -> list[float]:
    """The middle of every pause — a silence away from the start and end."""
    return [round((s + e) / 2, 3) for s, e in _interior(silences, duration)]


def choose_mode(duration: float, silences: Sequence[tuple[float, float]]) -> str:
    """``speech`` when pauses cover at least ``SPEECH_SILENCE_SHARE`` of the
    audio, else ``music``."""
    if duration <= 0:
        return "music"
    quiet = sum(e - s for s, e in _interior(silences, duration))
    return "speech" if quiet / duration >= SPEECH_SILENCE_SHARE else "music"


# --------------------------------------------------------------------------- #
#  the legal-length rule
# --------------------------------------------------------------------------- #

def _fmt_s(ms: int) -> str:
    return f"{ms / 1000:.1f} s"


def _add_why(why: str, more: str) -> str:
    return why if more in why else f"{why}; {more}"


def _nearest(snaps: list[int], lo: float, hi: float, target: float) -> Optional[int]:
    """The snap point in ``[lo, hi]`` nearest *target* (a tie goes earlier)."""
    i, j = bisect.bisect_left(snaps, lo), bisect.bisect_right(snaps, hi) - 1
    if i > j:
        return None
    k = min(max(bisect.bisect_left(snaps, target), i), j)
    picks = [snaps[n] for n in (k - 1, k) if i <= n <= j]
    return min(picks, key=lambda q: (abs(q - target), q))


def _merge_shorts(segs: list[list[Any]], lo: int, hi: int, note: str) -> list[list[Any]]:
    """Merge every piece under *lo* into a neighbour, shortest first (a heap
    over a linked list: thousands of pauses stay quick)."""
    n = len(segs)
    prev = list(range(-1, n - 1))
    nxt = list(range(1, n + 1))
    nxt[-1] = -1
    alive = [True] * n
    heap = [(s[1] - s[0], i) for i, s in enumerate(segs) if s[1] - s[0] < lo]
    heapq.heapify(heap)
    count = n
    while heap and count > 1:
        length, i = heapq.heappop(heap)
        if not alive[i] or segs[i][1] - segs[i][0] != length:
            continue
        options = [j for j in (prev[i], nxt[i]) if j != -1]
        fits = [j for j in options if max(segs[i][1], segs[j][1]) - min(segs[i][0], segs[j][0]) <= hi]
        # the shorter neighbour that keeps the merge legal; a tie goes backward
        j = min(fits or options, key=lambda k: (segs[k][1] - segs[k][0], k))
        a, b = (j, i) if j == prev[i] else (i, j)
        segs[a] = [segs[a][0], segs[b][1], _add_why(segs[a][2], note)]
        alive[b] = False
        nxt[a] = nxt[b]
        if nxt[b] != -1:
            prev[nxt[b]] = a
        count -= 1
        if segs[a][1] - segs[a][0] < lo:
            heapq.heappush(heap, (segs[a][1] - segs[a][0], a))
    out, i = [], 0
    while i != -1:
        out.append(segs[i])
        i = nxt[i]
    return out


def segments(duration: float, cut_points: Sequence[float], min_s: float = MIN_S, max_s: float = MAX_S,
             snap_points: Sequence[float] = (), *, cut_whys: Optional[dict[float, str]] = None,
             snap_name: str = "snap point") -> list[dict[str, Any]]:
    """``[{start, end, why}]`` covering ``[0, duration]`` exactly, every
    segment within ``[min_s, max_s]`` — the legal-length rule (module
    docstring). Times, ``min_s`` and ``max_s`` are whole milliseconds, in
    seconds. ``why`` says which rule placed the cut the segment starts at
    (``cut_whys`` names a cut point's own rule; ``snap_name`` names what a
    split lands on). Raises ValueError for a duration that is not a positive
    finite number, and when no legal list can exist: ``max_s`` under twice
    ``min_s`` leaves lengths that cannot be cut legally."""
    for name, v in (("duration", duration), ("min", min_s), ("max", max_s)):
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            raise ValueError(f"{name} must be a finite number of seconds, got {v!r}")
    total, lo, hi = _ms(duration), _ms(min_s), _ms(max_s)
    if total <= 0:
        raise ValueError(f"duration must be above zero, got {duration!r}")
    if lo <= 0 or hi < 2 * lo:
        raise ValueError(f"max ({max_s}) must be at least twice min ({min_s}), and min above zero")
    if total < lo:
        return [{"start": 0.0, "end": total / 1000, "short": True,
                 "why": f"the audio is {_fmt_s(total)}, under the {lo / 1000:g} s minimum: one segment"}]
    whys = {_ms(k): str(v) for k, v in (cut_whys or {}).items()}
    cuts = sorted({_ms(c) for c in _finite(cut_points) if 0 < _ms(c) < total})
    snaps = sorted({_ms(s) for s in _finite(snap_points) if 0 < _ms(s) < total})
    bounds = [0, *cuts, total]
    segs: list[list[Any]] = [[a, b, "the start of the audio" if a == 0 else whys.get(a, "a cut point")]
                             for a, b in zip(bounds, bounds[1:])]
    segs = _merge_shorts(segs, lo, hi, f"merged a piece under {lo / 1000:g} s")

    max_txt = f"{hi / 1000:g} s"
    out: list[dict[str, Any]] = []
    for a0, b0, why0 in segs:
        stack = [(a0, b0, why0)]                         # left first; no recursion, however many pieces
        while stack:
            a, b, why = stack.pop()
            length = b - a
            if length <= hi:
                out.append({"start": a / 1000, "end": b / 1000, "why": why})
                continue
            # 1. one split that leaves both sides legal, nearest the middle
            p = _nearest(snaps, max(a + lo, b - hi), min(a + hi, b - lo), a + length / 2)
            if p is not None:
                note = f"split at the {snap_name} nearest the middle of {_fmt_s(length)} (over {max_txt})"
                stack += [(p, b, note), (a, p, why)]
                continue
            # 2. too long for that: a legal piece off the start, else off the end,
            #    at the snap point nearest an equal k-th; the rest is cut again
            k = math.ceil(length / hi)
            p = _nearest(snaps, a + lo, min(a + hi, b - lo), a + length / k)
            if p is not None:
                note = f"split at the {snap_name} nearest {k} equal parts of {_fmt_s(length)} (over {max_txt})"
                stack += [(p, b, note), (a, p, why)]
                continue
            p = _nearest(snaps, max(a + lo, b - hi), b - lo, b - length / k)
            if p is not None:
                note = f"split at the {snap_name} nearest {k} equal parts of {_fmt_s(length)} (over {max_txt})"
                stack += [(p, b, note), (a, p, why)]
                continue
            # 3. nothing to cut on: equal pieces
            edges = [a + (length * n) // k for n in range(k + 1)]
            pieces = [(x, y, _add_why(why, EVEN_WHY) if n == 0 else EVEN_WHY)
                      for n, (x, y) in enumerate(zip(edges, edges[1:]))]
            stack += reversed(pieces)
    return out


# --------------------------------------------------------------------------- #
#  the cut lists
# --------------------------------------------------------------------------- #

def _bar_label(start: float, end: float, lines: Sequence[int], offset: int = 0) -> str:
    """``bars 9–12`` for a segment, by the bar lines (whole ms) it starts after and ends after."""
    s, e = _ms(start), _ms(end)
    first = max(1, bisect.bisect_right(lines, s) + offset)
    last = max(first, bisect.bisect_left(lines, e) + offset)
    return f"bar {first}" if first == last else f"bars {first}–{last}"


def cut_list(source: str, duration: float, mode: str, segs: list[dict[str, Any]], *,
             tempo: Optional[float] = None, meter: int = METER) -> dict[str, Any]:
    """The ``cuts.json`` document: ``{version, source, duration, mode, tempo,
    meter, segments: [{start, end, label, why}]}``."""
    return {"version": SCHEMA_VERSION, "source": str(source), "duration": _ms(duration) / 1000, "mode": mode,
            "tempo": (round(float(tempo), 2) if tempo else None), "meter": int(meter), "segments": segs}


def _where(t: float, bars: Sequence[float], grid: Sequence[float], offset: int = 0) -> str:
    """``bar 9`` on a bar line, ``bar 9, beat 2`` off one."""
    lines = [_ms(b) for b in bars]
    k = bisect.bisect_right(lines, _ms(t))
    n = max(1, k + offset)
    if _ms(t) in lines:
        return f"bar {n}"
    start = bars[k - 1] if k >= 1 else t
    beat = 1 + sum(1 for g in grid if start <= g < t - 0.0005)
    return f"bar {n}, beat {beat}"


def music_cut_list(source: str, duration: float, beats: Sequence[float], onsets: Sequence[float],
                   loudness_series: Sequence[tuple[float, float]], *, tempo: Optional[float] = None,
                   meter: int = METER, min_s: float = MIN_S, max_s: float = MAX_S) -> dict[str, Any]:
    """Cuts on the beats where sections change, where the music starts and
    ends, bar lines for the legal-length rule. Audio that is not music by
    ``is_music`` gives the ``fixed`` list instead."""
    meter = int(meter)
    if not is_music(beats, onsets, duration):
        note = "no steady beat to cut on" if not beat_grid_ok(beats) else "too few onsets to be music"
        return fixed_cut_list(source, duration, min_s=min_s, max_s=max_s, meter=meter, note=note)
    grid = beat_grid(beats)
    unit = statistics.median(b - a for a, b in zip(grid, grid[1:]))
    phase, changes = music_sections(grid, loudness_series, onsets, meter, gap_s=min_s)
    bars = grid[phase::meter]
    ons = sorted(_finite(onsets))
    first, last = grid[0], grid[-1] + unit
    early = [o for o in ons if first - 2 * unit <= o <= first]
    start = early[0] if early else first
    # bars before the first one heard count when the music is already playing at 0 s
    # (aubio needs a beat or two to lock on): bar 17 is the song's bar 17
    offset = int(bars[0] / (unit * meter) + 0.05) if start < min_s and bars else 0
    whys = {grid[k]: f"section change at {_where(grid[k], bars, grid, offset)} ({jump:+.1f} LU)" for k, jump in changes}
    if start >= min_s:
        whys[start] = "the music starts"
    if duration - last >= min_s:
        whys[last] = "the music ends"
    segs = segments(duration, list(whys), min_s, max_s, bars, cut_whys=whys, snap_name="bar line")
    starts = sorted(_ms(t) for t, why in whys.items() if why.startswith("section change"))
    lines = [_ms(b) for b in bars]
    for seg in segs:
        if start >= min_s and _ms(seg["end"]) <= _ms(start):
            seg["label"] = "before the music"
        elif _ms(seg["start"]) >= _ms(last) and duration - last >= min_s:
            seg["label"] = "after the music"
        else:
            n = 1 + bisect.bisect_right(starts, _ms(seg["start"]))
            seg["label"] = f"{_bar_label(seg['start'], seg['end'], lines, offset)} · section {n}"
    grid_tempo = 60.0 / unit if unit > 0 else None
    if not tempo or (grid_tempo and abs(float(tempo) - grid_tempo) > 0.02 * grid_tempo):
        tempo = grid_tempo                               # aubio's own figure, unless it heard half time
    return cut_list(source, duration, "music", [_ordered(s) for s in segs], tempo=tempo, meter=meter)


def speech_cut_list(source: str, duration: float, silences: Sequence[tuple[float, float]], *,
                    meter: int = METER, min_s: float = MIN_S, max_s: float = MAX_S) -> dict[str, Any]:
    """Cuts at the middle of pauses, grouped into legal lengths."""
    pauses = pause_points(silences, duration)
    whys = {p: f"pause at {p:.1f} s" for p in pauses}
    segs = segments(duration, pauses, min_s, max_s, pauses, cut_whys=whys, snap_name="pause")
    for seg in segs:
        seg["label"] = "even split" if EVEN_WHY in seg["why"] else "pause-to-pause"
    return cut_list(source, duration, "speech", [_ordered(s) for s in segs], meter=meter)


def fixed_cut_list(source: str, duration: float, *, meter: int = METER, min_s: float = MIN_S,
                   max_s: float = MAX_S, note: str = "") -> dict[str, Any]:
    """Equal pieces, nothing heard to cut on."""
    segs = segments(duration, [], min_s, max_s, [])
    for n, seg in enumerate(segs, 1):
        seg["label"] = f"part {n}"
        if note and n == 1:
            seg["why"] = _add_why(seg["why"], note)
    return cut_list(source, duration, "fixed", [_ordered(s) for s in segs], meter=meter)


def even_lengths(duration: float, min_s: float = MIN_S, max_s: float = MAX_S,
                 scene_s: float = EVEN_SCENE_S) -> list[int]:
    """A film with no track (2026-10-18): *duration* seconds as scene lengths
    in whole milliseconds, as equal as they can be — the count nearest
    ``duration / scene_s`` that keeps every scene within ``[min_s, max_s]``,
    the pieces differing by one unit at most (the longer ones last). The unit
    is a whole second when the length and the limits are whole seconds, so a
    render (whole seconds) is never longer than its scene; else a millisecond.
    ValueError names a length too short for one legal scene, or one the limits
    cannot be split that way.

    The limits need only ``max >= min`` here (google-ecosphere G1): an even
    split proves itself — *duration* splits into scenes within the limits
    exactly when some count ``n`` has ``n × min <= duration <= n × max``. With
    ``max >= 2 × min`` every length from ``min`` up has one (the audio rule,
    :func:`segments`, still asks for it: a beat or a pause can leave any
    remainder); with a tighter range (Veo 2's 5–8 s) a length in a gap
    (9 s) is refused, naming the nearest lengths that split."""
    for name, v in (("length", duration), ("min", min_s), ("max", max_s), ("scene", scene_s)):
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            raise ValueError(f"{name} must be a finite number of seconds, got {v!r}")
    total, lo, hi = _ms(duration), _ms(min_s), _ms(max_s)
    if lo <= 0 or hi < lo:
        raise ValueError(f"max ({max_s:g}) must be at least min ({min_s:g}), and min above zero")
    if total < lo:
        raise ValueError(f"a film of {duration:g} s holds no scene: the shortest is {lo / 1000:g} s")
    fewest, most = -(-total // hi), total // lo
    if fewest > most:
        raise ValueError(f"a film of {duration:g} s cannot be split into scenes of {lo / 1000:g} to {hi / 1000:g} s "
                         f"— {most * hi / 1000:g} s or {(most + 1) * lo / 1000:g} s can")
    n = min(max(int(total / max(_ms(scene_s), 1) + 0.5), fewest), most)
    unit = 1000 if total % 1000 == 0 and lo % 1000 == 0 and hi % 1000 == 0 else 1
    base, extra = divmod(total // unit, n)
    return [(base + (1 if k >= n - extra else 0)) * unit for k in range(n)]


def even_cut_list(duration: float, *, meter: int = METER, min_s: float = MIN_S, max_s: float = MAX_S,
                  scene_s: float = EVEN_SCENE_S) -> dict[str, Any]:
    """The cut list of a film with no track: *duration* split into even
    scenes (:func:`even_lengths`), mode ``even``, source ``no track`` — the
    shape :func:`cut_list` writes, so every reader takes it unchanged."""
    lengths = even_lengths(duration, min_s, max_s, scene_s)
    n, at, segs = len(lengths), 0, []
    first = f"the start of the film; even split of {sum(lengths) / 1000:g} s into {n}, no track"
    for k, ms in enumerate(lengths, 1):
        segs.append({"start": at / 1000, "end": (at + ms) / 1000, "label": f"part {k} of {n}",
                     "why": first if k == 1 else "even split, no track"})
        at += ms
    return cut_list(NO_TRACK, at / 1000, "even", segs, meter=meter)


# --------------------------------------------------------------------------- #
#  productions P4: a script and the owner's footage drive the cuts
# --------------------------------------------------------------------------- #

WORDS_PER_S = 2.5                # a narrator's pace: 150 words a minute
SENTENCE_GAP_S = 0.3             # the breath after a sentence
SENTENCE_MIN_S = 1.0             # no sentence is said faster than this
SCRIPT = "script"                # the source of a cut list made from a script
FOOTAGE = "footage"              # … and of one made from the owner's clips
_SENTENCE = re.compile(r"[^.!?\n]+(?:[.!?]+[\"')\]]*|$)")
_WORD = re.compile(r"[\w'’-]+")
FOOTAGE_NAME = re.compile(r"[^A-Za-z0-9._-]")   # a clip's name as the production folder keeps it


def script_sentences(text: str) -> list[str]:
    """The script's sentences, in order: split on ``. ! ?`` and line ends;
    blank lines, headings marked ``#`` and a line of only punctuation say
    nothing and are dropped."""
    out: list[str] = []
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for m in _SENTENCE.finditer(line):
            s = " ".join(m.group(0).split())
            if _WORD.search(s):
                out.append(s)
    return out


def spoken_seconds(sentence: str) -> float:
    """How long a sentence takes to say at :data:`WORDS_PER_S`, its breath after."""
    words = len(_WORD.findall(sentence))
    return max(SENTENCE_MIN_S, words / WORDS_PER_S) + SENTENCE_GAP_S


def scripted_cut_list(text: str, *, meter: int = METER, min_s: float = MIN_S,
                      max_s: float = MAX_S) -> dict[str, Any]:
    """The cut list of a narrated piece with no audio yet (productions P4):
    the script read at a narrator's pace, the cuts at sentence ends, every
    segment legal by :func:`segments` (a long sentence is split evenly, short
    ones run together). Each segment's label is what is said over it. Mode
    ``scripted``, source ``script``; ValueError for a script that says nothing."""
    sentences = script_sentences(text)
    if not sentences:
        raise ValueError("the script holds no sentence to say")
    ends, at = [], 0
    for s in sentences:
        at += _ms(spoken_seconds(s))
        ends.append(at)
    total = ends[-1]
    if total < _ms(min_s):
        raise ValueError(f"the script takes {total / 1000:g} s to say — under the {min_s:g} s shortest scene")
    segs = segments(total / 1000, [e / 1000 for e in ends[:-1]], min_s, max_s,
                    snap_points=[e / 1000 for e in ends[:-1]],
                    cut_whys={e / 1000: "a sentence ends" for e in ends[:-1]}, snap_name="sentence end")
    out = []
    for seg in segs:
        a, b = _ms(seg["start"]), _ms(seg["end"])
        said = [s for s, e, start in zip(sentences, ends, [0, *ends[:-1]]) if start < b and e > a]
        label = " ".join(said)
        out.append({"start": seg["start"], "end": seg["end"],
                    "label": label if len(label) <= 160 else label[:159] + "…",
                    "why": "the start of the script" if a == 0 else seg["why"]})
    return cut_list(SCRIPT, total / 1000, "scripted", out, meter=meter)


def footage_cut_list(clips: Sequence[tuple[str, float]], *, meter: int = METER) -> dict[str, Any]:
    """The cut list of a film made from the owner's own clips (productions
    P4): one segment per clip, in the order given, each as long as the clip —
    the takes are the clips, so no render length applies. ValueError for no
    clip or a clip of no length."""
    if not clips:
        raise ValueError("the footage folder holds no clip")
    out, at = [], 0
    for n, (name, seconds) in enumerate(clips, 1):
        ms = _ms(seconds) if isinstance(seconds, (int, float)) and math.isfinite(seconds) else 0
        if ms <= 0:
            raise ValueError(f"{name} has no length")
        out.append({"start": at / 1000, "end": (at + ms) / 1000, "label": f"footage/{name}",
                    "why": "the start of the footage" if n == 1 else "the next clip"})
        at += ms
    return cut_list(FOOTAGE, at / 1000, "footage", out, meter=meter)


def _ordered(seg: dict[str, Any]) -> dict[str, Any]:
    out = {"start": seg["start"], "end": seg["end"], "label": seg.get("label", ""), "why": seg["why"]}
    if seg.get("short"):
        out["short"] = True
    return out


READ_TOLERANCE_S = 0.0005        # half a millisecond: the list counts whole ms


def read_cut_list(doc: Any) -> tuple[float, list[tuple[float, float]]]:
    """A ``cuts.json`` document read back (the stitch, grok-film G2): its
    duration and its segments as ``(start, end)`` seconds. The list must be
    the shape :func:`cut_list` writes — version 1, segments from 0 to the
    duration with no gap and no overlap, each one longer than nothing — or a
    ``ValueError`` names what is wrong (the owner may edit it by hand)."""
    if not isinstance(doc, dict):
        raise ValueError("the cut list is not a JSON object")
    version = doc.get("version")
    if type(version) is not int or version != SCHEMA_VERSION:       # True and 1.0 are not version 1
        raise ValueError(f"the cut list is version {str(version)[:20]!r}; this reads version {SCHEMA_VERSION}")

    def num(v: Any, what: str) -> float:
        try:
            ok = not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
            f = float(v) if ok else 0.0
        except (OverflowError, ValueError):
            ok = False                   # an integer too large for a float
        if not ok:
            raise ValueError(f"{what} is not a number of seconds: {str(v)[:20]!r}")
        return f

    duration = num(doc.get("duration"), "duration")
    if duration <= 0:
        raise ValueError(f"duration is {duration:g} s")
    raw = doc.get("segments")
    if not isinstance(raw, list) or not raw:
        raise ValueError("the cut list has no segments")
    out: list[tuple[float, float]] = []
    for i, seg in enumerate(raw, 1):
        if not isinstance(seg, dict):
            raise ValueError(f"segment {i} is not an object")
        start, end = num(seg.get("start"), f"segment {i} start"), num(seg.get("end"), f"segment {i} end")
        if end - start <= READ_TOLERANCE_S:
            raise ValueError(f"segment {i} ends at {end:g} s, not after its start {start:g} s")
        before = out[-1][1] if out else 0.0
        if abs(start - before) > READ_TOLERANCE_S:
            raise ValueError(f"segment {i} starts at {start:g} s, not where the one before it ends ({before:g} s)")
        out.append((start, end))
    if abs(out[-1][1] - duration) > READ_TOLERANCE_S:
        raise ValueError(f"the segments end at {out[-1][1]:g} s, not at the duration {duration:g} s")
    return duration, out
