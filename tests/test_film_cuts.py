"""grok-film G0 — dj's cut list (proposals/grok-film.md): the audio drives the
cuts, every scene a legal grok-imagine length, the list covering the audio
exactly. The rules are pure functions over numbers (xlii/film_cuts.py), so
they are tested here without ffmpeg or aubio; the script that runs those
programs (xlii/instrument_scripts/cuts.py) is checked with spies and with
stand-in programs, and for real where ffmpeg and aubio are installed (never
on CI's runner, never on the owner's files: the live tests make their own
tracks). The review of 2026-10-15 (bar phase, half time, a silent intro, a
header that lies, the deadline) is pinned here as numbers."""

from __future__ import annotations

import array
import json
import math
import os
import random
import shutil
import signal
import subprocess
import sys
import time
import wave
from pathlib import Path

import pytest

import xlii
import xlii.plugin as plugin_mod
from xlii import film_cuts as fc
from xlii import instrument_run as ir
from xlii.instrument_scripts import cuts as cuts_script
from xlii.plugin import Plugin, parse_frontmatter
from xlii.plugin_manifest import parse_manifest
from xlii.project_paths import xlii_user_root
from xlii.stock_seats import STOCK_SEATS

BPM = 126.16
BEAT = 60.0 / BPM
BAR = 4 * BEAT


def _beats(duration: float, first: float = 0.0, bpm: float = BPM) -> list[float]:
    out, t, beat = [], first, 60.0 / bpm
    while t < duration:
        out.append(round(t, 4))
        t += beat
    return out


def _loudness(duration: float, jump_at: float, before: float = -24.4, after: float = -20.5) -> list[tuple[float, float]]:
    """Momentary loudness, one sample per 100 ms, a step at *jump_at* (sharp, no window)."""
    return [(round(k / 10, 1), before if k / 10 < jump_at else after) for k in range(1, int(duration * 10) + 1)]


def _ebur(level, duration: float) -> list[tuple[float, float]]:
    """What ffmpeg's ebur128 says of a track whose level (dB) is *level(t)*:
    one reading per 100 ms, stamped at the END of its 400 ms window, the
    window's mean energy."""
    out = []
    for k in range(1, int(round(duration * 10)) + 1):
        t = k / 10
        energy = [10 ** (level(t - 0.4 + 0.01 * i) / 10) for i in range(40)]
        out.append((round(t, 1), 10 * math.log10(sum(energy) / len(energy))))
    return out


def _song(bpm: float, meter: int, seconds: float, *, section_bars: int = 8, intro: float = 0.0,
          outro: float = 0.0) -> dict:
    """A track's numbers: true beats from *intro*, a section every
    *section_bars* bars alternating −24 / −16 LUFS, silence before and after."""
    beat = 60.0 / bpm
    bar = beat * meter
    end = seconds - outro
    true = [round(intro + k * beat, 4) for k in range(int((end - intro) / beat) + 1) if intro + k * beat < end - 1e-9]
    span = section_bars * bar
    changes = [intro + k * span for k in range(1, 999) if intro + k * span < end - 1e-9]

    def level(t: float) -> float:
        if t < intro or t >= end:
            return -120.0
        return -24.0 if int((t - intro) / span) % 2 == 0 else -16.0

    return {"true": true, "changes": changes, "loudness": _ebur(level, seconds), "beat": beat, "bar": bar,
            "intro": intro, "end": end}


def _covers(segs: list[dict], duration: float) -> None:
    assert segs[0]["start"] == 0.0 and segs[-1]["end"] == round(duration, 3)
    for a, b in zip(segs, segs[1:]):
        assert a["end"] == b["start"]                       # no gap, no overlap
    for s in segs:
        assert s["end"] > s["start"]


def _legal(segs: list[dict], lo: float = 6.0, hi: float = 15.0) -> None:
    lo, hi = fc._ms(lo), fc._ms(hi)                         # the rule counts whole milliseconds
    for s in segs:
        assert lo <= fc._ms(s["end"]) - fc._ms(s["start"]) <= hi, s


def _near(t: float, grid: list[float], tol: float = 0.0011) -> bool:
    return any(abs(t - g) <= tol for g in grid)


def _cuts(doc: dict) -> list[float]:
    return [s["start"] for s in doc["segments"][1:]]


# --- the proposal's gate, as numbers ---------------------------------------------------------


def test_pendulum_like_beats_cut_on_bar_lines_all_legal_covering_the_clip():
    """source: spec proposals/grok-film.md G0 gate "the Pendulum clip gives bar-aligned 6–15 s segments covering it exactly" """
    beats = _beats(30.0)
    bars = fc.bars_from_beats(beats, 4)
    doc = fc.music_cut_list("pendulum.mp3", 30.0, beats, beats, _loudness(30.0, bars[4]), tempo=BPM)
    segs = doc["segments"]
    _covers(segs, 30.0)
    _legal(segs)
    for s in segs[1:]:
        assert _near(s["start"], bars), s                    # every cut on a bar line
    assert segs[1]["start"] == bars[4] and segs[1]["why"] == "section change at bar 5 (+3.9 LU)"
    assert doc["mode"] == "music" and doc["tempo"] == BPM and doc["meter"] == 4 and doc["version"] == 1
    assert [s["label"] for s in segs] == ["bars 1–4 · section 1", "bars 5–10 · section 2", "bars 11–16 · section 2"]
    assert set(doc) == {"version", "source", "duration", "mode", "tempo", "meter", "segments"}
    assert all(set(s) == {"start", "end", "label", "why"} for s in segs)


def test_a_speech_track_cuts_in_the_middle_of_its_pauses():
    """source: spec proposals/grok-film.md G0 gate "a speech sample gives pause-aligned segments" """
    rnd = random.Random(7)
    silences, t = [], 0.0
    while t < 58:
        t += rnd.uniform(1.5, 5.0)                          # a sentence
        silences.append((round(t, 3), round(t + 0.5, 3)))   # then a breath
        t += 0.5
    duration = 60.0
    doc = fc.speech_cut_list("talk.wav", duration, silences)
    segs = doc["segments"]
    _covers(segs, duration)
    _legal(segs)
    pauses = fc.pause_points(silences, duration)
    for s in segs[1:]:
        assert _near(s["start"], pauses), s
        assert s["why"].startswith("pause at ")
    assert doc["mode"] == "speech" and doc["tempo"] is None
    assert {s["label"] for s in segs} == {"pause-to-pause"}


def test_three_second_phrases_merge_into_legal_lengths():
    """source: spec proposals/grok-film.md G0 gate "a crafted file of 3-second phrases merges into legal lengths" """
    silences = [(3.0 * k - 0.2, 3.0 * k + 0.2) for k in range(1, 10)]     # a pause every 3 s over 30 s
    doc = fc.speech_cut_list("phrases.wav", 30.0, silences)
    segs = doc["segments"]
    _covers(segs, 30.0)
    _legal(segs)
    assert [(s["start"], s["end"]) for s in segs] == [(0.0, 6.0), (6.0, 12.0), (12.0, 18.0), (18.0, 24.0), (24.0, 30.0)]
    assert all("merged a piece under 6 s" in s["why"] for s in segs)
    # the bare rule says the same over plain cut points
    plain = fc.segments(30.0, [3.0 * k for k in range(1, 10)], 6, 15, [3.0 * k for k in range(1, 10)])
    assert [(s["start"], s["end"]) for s in plain] == [(s["start"], s["end"]) for s in segs]


# --- the bar phase and the beat grid (review 2026-10-15, H1) ---------------------------------


@pytest.mark.parametrize("phase", [1, 2, 3])
def test_a_first_beat_heard_mid_bar_still_cuts_on_the_true_bar_lines(phase):
    """source: live review of feat/grok-film-g0 2026-10-15 (c90: aubio's first beat was beat 3 of the bar and every cut landed one beat early)"""
    song = _song(120.0, 4, 90.0, section_bars=8)
    beats = song["true"][phase:]                                     # aubio locks on mid-bar
    doc = fc.music_cut_list("song.wav", 90.0, beats, song["true"], song["loudness"], tempo=120.0)
    tol = 0.1 * song["beat"]
    cuts = _cuts(doc)
    for change in song["changes"]:
        assert any(abs(c - change) <= tol for c in cuts), (phase, change, cuts)
    bar_lines = [k * song["bar"] for k in range(46)]
    for c in cuts:                                                   # the splits too: on true bar lines
        assert any(abs(c - b) <= tol for b in bar_lines), (phase, c)
    whys = [s["why"] for s in doc["segments"] if s["why"].startswith("section change")]
    assert whys[0] == "section change at bar 9 (+8.0 LU)"            # 8 bars in: the song's own bar 9
    _covers(doc["segments"], 90.0)
    _legal(doc["segments"])


def test_a_dropped_and_a_doubled_beat_keep_the_grid_aligned():
    """source: live review of feat/grok-film-g0 2026-10-15 (at 174 bpm the bar grid drifted where aubio dropped or doubled a beat)"""
    song = _song(120.0, 4, 90.0, section_bars=8)
    true = song["true"]
    beats = [b for i, b in enumerate(true) if i != 50] + [round(true[70] + 0.31 * song["beat"], 4)]
    grid = fc.beat_grid(beats)
    assert len(grid) == len(true) and max(abs(g - t) for g, t in zip(grid, true)) < 0.002
    doc = fc.music_cut_list("song.wav", 90.0, beats, true, song["loudness"], tempo=120.0)
    tol = 0.1 * song["beat"]
    for c in _cuts(doc):
        assert any(abs(c - k * song["bar"]) <= tol for k in range(46)), c
    for change in song["changes"]:
        assert any(abs(c - change) <= tol for c in _cuts(doc)), change


def test_a_tracker_in_half_time_that_slips_is_read_at_the_true_tempo():
    """source: live review of feat/grok-film-g0 2026-10-15 (c174: aubio said 88.96 bpm with gaps of 1.5 of its beat)"""
    song = _song(174.0, 4, 120.0, section_bars=16)
    true = song["true"]
    beats = true[0:101:2] + true[103:201:2] + true[204::2]           # every other beat, slipping twice
    assert abs(fc.beat_unit(beats) - song["beat"]) < 0.002
    grid = fc.beat_grid(beats)
    assert max(abs(g - t) for g, t in zip(grid, true[: len(grid)])) < 0.002
    doc = fc.music_cut_list("c174.wav", 120.0, beats, true, song["loudness"], tempo=88.96)
    assert abs(doc["tempo"] - 174.0) < 0.5
    tol = 0.1 * song["beat"]
    for change in song["changes"]:
        assert any(abs(c - change) <= tol for c in _cuts(doc)), change


def test_a_change_off_the_bar_line_moves_to_its_beat():
    """source: spec the review fold-in brief 2026-10-15 "snap each detected change to the beat within ±meter/2 beats with the largest jump" """
    beat = 0.5
    true = [k * beat for k in range(180)]

    def level(t: float) -> float:
        return -16.0 if 33.5 <= t < 57.5 else -24.0                  # sections start on beat 4 (a pickup)
    phase, changes = fc.music_sections(true, _ebur(level, 90.0), true, 4)
    assert sorted(true[k] for k, _ in changes) == [33.5, 57.5]


def test_a_breakdown_two_bars_long_at_60_bpm_keeps_both_cuts():
    """source: live review of feat/grok-film-g0 2026-10-15 (the gap rule counted bars: two changes 8 s apart at 60 bpm, the second dropped)"""
    true = [float(k) for k in range(80)]                             # 60 bpm, a 4 s bar

    def level(t: float) -> float:
        return -32.0 if 36.0 <= t < 44.0 else -20.0
    doc = fc.music_cut_list("slow.wav", 80.0, true, true, _ebur(level, 80.0), tempo=60.0)
    starts = {s["start"]: s for s in doc["segments"]}
    assert 36.0 in starts and 44.0 in starts and starts[36.0]["end"] == 44.0
    assert starts[36.0]["why"].startswith("section change") and starts[44.0]["why"].startswith("section change")


def test_a_silent_intro_and_outro_are_cuts_of_their_own():
    """source: live review of feat/grok-film-g0 2026-10-15 (intro.wav: 25 s of silence got an even split that ignored the bar lines)"""
    song = _song(126.0, 4, 180.0, section_bars=16, intro=25.0, outro=25.0)
    beats = song["true"][1:]                                         # aubio hears the first beat late
    doc = fc.music_cut_list("intro.wav", 180.0, beats, song["true"], song["loudness"], tempo=126.0)
    segs = doc["segments"]
    _covers(segs, 180.0)
    _legal(segs)
    starts = {s["start"]: s for s in segs}
    assert 25.0 in starts and starts[25.0]["why"] == "the music starts"
    end = round(song["true"][-1] + song["beat"], 3)
    assert any(abs(t - end) < 0.002 and s["why"].startswith("the music ends") for t, s in starts.items())
    assert {s["label"] for s in segs if s["end"] <= 25.0} == {"before the music"}
    assert {s["label"] for s in segs if s["start"] >= end - 0.002} == {"after the music"}
    tol = 0.1 * song["beat"]
    for change in song["changes"]:
        if change <= song["end"] - 6:                                # one inside the last 6 s merges into the end
            assert any(abs(c - change) <= tol for c in _cuts(doc)), change
    music = [s for s in segs if 25.0 <= s["start"] < end - 0.01]
    for s in music[1:]:
        assert any(abs(s["start"] - (25.0 + k * song["bar"])) <= tol for k in range(80)), s


# --- the legal-length rule's corners ----------------------------------------------------------


def test_forty_seconds_with_nothing_to_cut_on_split_evenly_and_say_so():
    """source: spec the G0 build brief 2026-10-15 "if no snap point makes both sides legal, splits at an even time and records why" """
    segs = fc.segments(40.0, [], 6, 15, [])
    _covers(segs, 40.0)
    _legal(segs)
    assert len(segs) == 3 and [s["end"] for s in segs] == [13.333, 26.666, 40.0]
    assert segs[0]["why"] == f"the start of the audio; {fc.EVEN_WHY}"
    assert [s["why"] for s in segs[1:]] == [fc.EVEN_WHY, fc.EVEN_WHY] == ["no beat or pause fit; even split"] * 2


def test_a_split_prefers_the_snap_point_nearest_the_middle():
    """source: spec proposals/grok-film.md "one over 15 s splits at the nearest beat or pause" """
    segs = fc.segments(20.0, [], 6, 15, [2.0, 7.0, 9.5, 12.0, 18.0], snap_name="pause")
    assert [(s["start"], s["end"]) for s in segs] == [(0.0, 9.5), (9.5, 20.0)]
    assert segs[1]["why"] == "split at the pause nearest the middle of 20.0 s (over 15 s)"
    # no snap point leaves both sides legal: 2 and 18 would leave a 2-second side
    segs = fc.segments(20.0, [], 6, 15, [2.0, 18.0])
    assert [s["end"] for s in segs] == [10.0, 20.0] and segs[1]["why"] == fc.EVEN_WHY


def test_a_long_stretch_with_snap_points_only_near_its_end_peels_from_the_end():
    """source: live review of feat/grok-film-g0 2026-10-15 (a silent intro: no left peel fits, the bar lines are all at the end)"""
    segs = fc.segments(40.0, [], 6, 15, [30.0, 34.0, 37.0], snap_name="bar line")
    _covers(segs, 40.0)
    _legal(segs)
    assert [s["end"] for s in segs] == [15.0, 30.0, 40.0]
    assert segs[2]["why"] == "split at the bar line nearest 3 equal parts of 40.0 s (over 15 s)"


def test_audio_shorter_than_the_minimum_is_one_flagged_segment():
    """source: spec the G0 build brief 2026-10-15 "audio shorter than min → one segment, flagged short: true (the film task decides)" """
    segs = fc.segments(4.2, [1.0, 2.0], 6, 15, [1.0])
    assert segs == [{"start": 0.0, "end": 4.2, "short": True,
                     "why": "the audio is 4.2 s, under the 6 s minimum: one segment"}]
    doc = fc.speech_cut_list("blip.wav", 4.2, [(1.0, 1.5)])
    assert doc["segments"][0]["short"] is True and len(doc["segments"]) == 1


def test_audio_of_exactly_a_legal_length_is_one_segment():
    """source: spec the G0 build brief 2026-10-15 "audio of exactly a legal length → one segment" """
    for duration in (6.0, 10.0, 15.0):
        segs = fc.segments(duration, [], 6, 15, [3.0])
        assert segs == [{"start": 0.0, "end": duration, "why": "the start of the audio"}]
    segs = fc.segments(15.0, [3.0], 6, 15, [3.0])                   # a short head folds back in
    assert [(s["start"], s["end"]) for s in segs] == [(0.0, 15.0)]


def test_a_short_tail_merges_backward():
    """source: spec the G0 build brief 2026-10-15 "The final short tail merges backward" """
    segs = fc.segments(23.0, [10.0, 20.0], 6, 15, [10.0, 20.0])
    assert [(s["start"], s["end"]) for s in segs] == [(0.0, 10.0), (10.0, 23.0)]


def test_lengths_that_cannot_all_be_legal_or_are_not_numbers_are_refused():
    """source: invariant max under twice min leaves lengths no cut can make legal (11 s with 6–10); an infinite track has no list"""
    with pytest.raises(ValueError, match="at least twice"):
        fc.segments(11.0, [], 6, 10, [])
    for bad in (0.0, -3.0, math.inf, math.nan):
        with pytest.raises(ValueError):
            fc.segments(bad, [], 6, 15, [])


def test_thirty_minutes_of_half_second_scenes_runs_without_recursion():
    """source: live review of feat/grok-film-g0 2026-10-15 (1799 s at meter 1 with 0.5–1 s scenes raised RecursionError)"""
    beats = _beats(1799.0)
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(150)
    try:
        doc = fc.music_cut_list("long.wav", 1799.0, beats, beats, _loudness(1799.0, 900.0), meter=1,
                                min_s=0.5, max_s=1.0)
        even = fc.segments(1799.0, [], 0.5, 1.0, [])
    finally:
        sys.setrecursionlimit(limit)
    _covers(doc["segments"], 1799.0)
    _legal(doc["segments"], 0.5, 1.0)
    _covers(even, 1799.0)
    _legal(even, 0.5, 1.0)


@pytest.mark.parametrize("seed", range(40))
def test_any_input_covers_exactly_and_every_segment_is_legal(seed):
    """source: property for any duration, cuts and snap points: coverage is exact and every segment is in [min, max] in whole ms, except the one flagged short"""
    rnd = random.Random(seed)
    for _ in range(25):
        lo = rnd.choice([2.0, 4.0, 6.0, 6.0004, 5.9996, 6.0])
        hi = rnd.choice([2 * lo + 0.0004, 15.0 if lo <= 7.4 else 2 * lo + 0.0004, 3 * lo, 15.0003])
        if fc._ms(hi) < 2 * fc._ms(lo):
            hi = 2 * lo + 0.001
        duration = max(0.2, round(rnd.uniform(0.2, 400.0), rnd.choice([0, 1, 3, 5])))
        cuts = [rnd.uniform(-5, duration + 5) for _ in range(rnd.randint(0, 40))]
        snaps = [rnd.uniform(0, duration) for _ in range(rnd.randint(0, 120))] + rnd.sample(cuts, k=len(cuts) // 2)
        segs = fc.segments(duration, cuts, lo, hi, snaps)
        _covers(segs, fc._ms(duration) / 1000)
        if fc._ms(duration) < fc._ms(lo):
            assert len(segs) == 1 and segs[0]["short"] is True
        else:
            _legal(segs, lo, hi)
            assert not any(s.get("short") for s in segs)
        assert all(s["why"] for s in segs)


@pytest.mark.parametrize("seed", range(12))
def test_any_beat_track_covers_exactly_on_meter_3_or_4_with_odd_limits(seed):
    """source: property beat-derived snap points (dropped and doubled beats, jitter) at meter 3 or 4 and limits off the millisecond still cover exactly and stay legal"""
    rnd = random.Random(1000 + seed)
    bpm, meter = rnd.uniform(70, 180), rnd.choice([3, 4])
    duration = round(rnd.uniform(20, 240), rnd.choice([1, 3, 4]))
    lo, hi = rnd.choice([(6.0004, 15.0003), (5.9996, 12.0), (4.2501, 9.75)])
    beat = 60 / bpm
    first = rnd.uniform(0, 2)
    beats = [first + k * beat + rnd.uniform(-0.01, 0.01) for k in range(int((duration - first) / beat))]
    beats = [b for b in beats if rnd.random() > 0.02] + [rnd.uniform(0, duration) for _ in range(3)]
    steps = sorted(rnd.uniform(0, duration) for _ in range(rnd.randint(0, 6)))
    loud = [(k / 10, -24.0 + 6 * (sum(1 for s in steps if s < k / 10) % 2)) for k in range(1, int(duration * 10))]
    doc = fc.music_cut_list("x.wav", duration, beats, beats, loud, meter=meter, min_s=lo, max_s=hi)
    _covers(doc["segments"], fc._ms(duration) / 1000)
    _legal(doc["segments"], lo, hi)


# --- bars, sections, the mode ----------------------------------------------------------------


def test_bars_are_every_meterth_beat_from_the_phase():
    """source: spec proposals/grok-film.md "bar lines from the beats (4/4 assumed; the owner can say otherwise)" """
    beats = [1.934, 2.405, 2.877, 3.371, 3.842, 4.31, 4.79, 5.27, 5.741]
    assert fc.bars_from_beats(beats, 4) == [1.934, 3.842, 5.741]
    assert fc.bars_from_beats(beats, 4, phase=1) == [2.405, 4.31]
    assert fc.bars_from_beats(beats, 3) == [1.934, 3.371, 4.79]
    assert fc.bars_from_beats([3.0, -1.0, 1.0, 1.0, 2.0], 2) == [1.0, 3.0]
    with pytest.raises(ValueError):
        fc.bars_from_beats(beats, 0)


def test_a_section_is_a_loudness_step_on_a_bar_line_and_a_fill_is_not():
    """source: spec proposals/grok-film.md "section changes from the loudness curve (ebur128) and onset density" """
    beats = _beats(30.0)
    bars = fc.bars_from_beats(beats)
    assert fc.section_candidates(_loudness(30.0, bars[6]), beats, bars) == [6]
    # a fill: a quarter-bar drop inside bar 9 moves the median of no bar
    fill = [(t, -32.0 if bars[8] + BAR / 2 <= t < bars[8] + 3 * BAR / 4 else m) for t, m in _loudness(30.0, 99)]
    assert fc.section_candidates(fill, beats, bars) == []
    # a step of 1.2 LU alone is not enough; with the onsets doubling it is
    soft = _loudness(30.0, bars[6], -24.0, -22.8)
    assert fc.section_candidates(soft, beats, bars) == []
    eighths = beats[: 6 * 4] + sorted(set(beats[6 * 4:]) | {round(b + BEAT / 2, 4) for b in beats[6 * 4:]})
    assert fc.section_candidates(soft, eighths, bars) == [6]
    # two steps closer than the shortest scene keep only the stronger
    two = [(t, -24.0 if t < bars[5] else (-22.0 if t < bars[6] else -18.0)) for t, _ in _loudness(30.0, 99)]
    assert fc.section_changes(two, beats, bars) == [(6, 4.0)]


def test_auto_reads_speech_from_its_pauses_and_music_from_none():
    """source: spec the G0 build brief 2026-10-15 "auto: a speech/music heuristic … the share of silence. Keep it simple and documented" """
    talk = [(k * 4.0, k * 4.0 + 0.6) for k in range(1, 15)]           # 0.6 s of every 4 s: 15 %
    assert fc.choose_mode(60.0, talk) == "speech"
    assert fc.choose_mode(60.0, talk[:5]) == "music"                    # 5 %
    # silence at the very start and end is the edges of a song, not pauses
    assert fc.choose_mode(30.0, [(0.0, 4.0), (26.0, 30.0)]) == "music"
    assert fc.pause_points([(0.0, 4.0), (10.0, 11.0), (26.0, 30.0)], 30.0) == [10.5]


def test_music_with_no_steady_beat_or_no_onsets_is_cut_into_equal_parts():
    """source: live review of feat/grok-film-g0 2026-10-15 (a pure sine has a beat tracker's beats and one onset, and was cut as music)"""
    rnd = random.Random(3)
    wobble = sorted(rnd.uniform(0, 40) for _ in range(30))
    assert not fc.beat_grid_ok(wobble) and fc.beat_grid_ok(_beats(40.0))
    doc = fc.music_cut_list("ambient.wav", 40.0, wobble, wobble, _loudness(40.0, 99), tempo=91.0)
    assert doc["mode"] == "fixed" and doc["tempo"] is None
    assert [s["label"] for s in doc["segments"]] == ["part 1", "part 2", "part 3"]
    assert "no steady beat to cut on" in doc["segments"][0]["why"]
    sine = fc.music_cut_list("sine.wav", 40.0, _beats(40.0, bpm=93.26), [0.02], _loudness(40.0, 99), tempo=93.26)
    assert sine["mode"] == "fixed" and "too few onsets to be music" in sine["segments"][0]["why"]


# --- the programs' words --------------------------------------------------------------------


def test_the_programs_answers_parse_into_numbers():
    """source: live aubio 0.4.9 and ffmpeg ebur128 / silencedetect on dj's Pendulum clip copy, 2026-10-15"""
    assert cuts_script.parse_times("1.934286\t\n2.405692\t\n\nnoise\n") == [1.934286, 2.405692]
    assert cuts_script.parse_tempo("126.16 bpm\n") == 126.16 and cuts_script.parse_tempo("") is None
    ebur = (
        "[Parsed_ebur128_0 @ 0x7f] t: 0.0999773  TARGET:-23 LUFS    M:-120.7 S:-120.7     I: -70.0 LUFS       LRA:   0.0 LU\n"
        "[Parsed_ebur128_0 @ 0x7f] t: 15.099977  TARGET:-23 LUFS    M: -24.2 S: -24.8     I: -24.4 LUFS       LRA:   0.4 LU\n"
        "[Parsed_ebur128_0 @ 0x7f] Summary:\n\n  Integrated loudness:\n    I:         -23.4 LUFS\n"
    )
    assert cuts_script.parse_loudness(ebur) == [(0.0999773, -120.7), (15.099977, -24.2)]
    sil = ("[silencedetect @ 0x5] silence_start: 3.2\n"
           "[silencedetect @ 0x5] silence_end: 3.9 | silence_duration: 0.7\n"
           "[silencedetect @ 0x5] silence_start: 28.75\n")
    assert cuts_script.parse_silences(sil, 30.0) == [(3.2, 3.9), (28.75, 30.0)]


# --- the script, with the programs stood in for -----------------------------------------------


def _write_wav(path: Path, seconds: float, rate: int = 1000, amp: int = 1000) -> None:
    n = int(seconds * rate)
    samples = array.array("h", [amp, -amp]) * (n // 2) + array.array("h", [amp] * (n % 2))
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())


class _Programs:
    """ffprobe, ffmpeg and aubio as spies: every argv and Popen keyword is
    kept; the decode writes a WAV of *decoded* seconds where ffmpeg was told
    to (ffprobe declares *declared*, or nothing)."""

    def __init__(self, monkeypatch, *, length: float = 30.0, declared="same", aubio: bool = True, fail: str = "",
                 amp: int = 1000, format_name: str = "mp3"):
        self.calls: list[list[str]] = []
        self.kws: list[dict] = []
        self.wav_dirs: list[Path] = []
        self.length, self.fail, self.amp, self.format_name = length, fail, amp, format_name
        self.declared = length if declared == "same" else declared
        have = {"ffmpeg", "ffprobe"} | ({"aubio"} if aubio else set())
        monkeypatch.setattr(cuts_script.shutil, "which", lambda n, *a, **k: f"/usr/bin/{n}" if n in have else None)
        programs = self

        class _Proc:
            pid = 2 ** 31 - 2                      # no such process: a kill finds nothing to kill

            def __init__(self, argv, **kw):
                programs.calls.append(list(argv))
                programs.kws.append(kw)
                self.argv, self.returncode = list(argv), None

            def communicate(self, timeout=None):
                cp = programs.respond(self.argv)
                self.returncode = cp.returncode
                return cp.stdout, cp.stderr

        monkeypatch.setattr(cuts_script.subprocess, "Popen", _Proc)

    def respond(self, argv):
        name = os.path.basename(argv[0])
        if name == "ffprobe":
            fmt = {"format_name": self.format_name}
            if self.declared is not None:
                fmt["duration"] = f"{self.declared:.6f}"
            body = {"streams": [{"codec_type": "audio"}], "format": fmt}
            return subprocess.CompletedProcess(argv, 0, json.dumps(body), "")
        if name == "ffmpeg" and "-af" not in argv:
            out = Path(argv[-1])
            self.wav_dirs.append(out.parent)
            assert (out.parent.stat().st_mode & 0o777) == 0o700
            _write_wav(out, self.length, rate=100 if self.length > 100 else 1000, amp=self.amp)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if name == "ffmpeg":
            lines = "".join(f"[Parsed_ebur128_0 @ 0x1] t: {k / 10:.1f} TARGET:-23 LUFS M: -24.0 S: -24.0 I: -24 LUFS\n"
                            for k in range(1, int(self.length * 10)))
            return subprocess.CompletedProcess(argv, 0, "", lines)
        if name == "aubio":
            if self.fail == "aubio":
                return subprocess.CompletedProcess(argv, 1, "", "aubio: cannot open")
            verb = argv[1]
            if verb == "tempo":
                return subprocess.CompletedProcess(argv, 0, "120.00 bpm\n", "")
            ticks = "".join(f"{k * 0.5:.6f}\t\n" for k in range(int(self.length * 2)))
            return subprocess.CompletedProcess(argv, 0, ticks, "")
        raise AssertionError(argv)

    def named(self, name: str) -> list[list[str]]:
        return [c for c in self.calls if os.path.basename(c[0]) == name]


def _track(tmp_path: Path, name: str = "song.mp3") -> Path:
    p = tmp_path / name
    p.write_bytes(b"ID3 not really")
    return p


def test_the_script_decodes_to_a_private_wav_hears_it_and_writes_a_new_list(monkeypatch, tmp_path, capsys):
    """source: spec the G0 build brief 2026-10-15 "decodes to a temp WAV in a private temp dir (ffmpeg -nostdin -n, mono, 44.1 kHz, a duration cap)" """
    monkeypatch.setenv("PYTHONPATH", "/somewhere/xlii")
    progs = _Programs(monkeypatch)
    song, dest = _track(tmp_path), tmp_path / "cuts.json"
    assert cuts_script.main(["cuts", str(song), str(dest), "--mode", "music"]) == 0
    line = capsys.readouterr().out.strip()
    assert line == f"wrote {dest} — music · 3 segments · 30.0 s · 120 bpm"
    decode = progs.named("ffmpeg")[0]
    for flag in ("-nostdin", "-n"):
        assert flag in decode
    assert decode[decode.index("-ac") + 1] == "1" and decode[decode.index("-ar") + 1] == "44100"
    assert decode[decode.index("-t") + 1] == "1801" and decode[decode.index("-i") + 1] == str(song)
    assert decode[decode.index("-protocol_whitelist") + 1] == "file" and "-y" not in decode
    wav = decode[-1]
    assert Path(wav).parent.name.startswith("xlii-cuts-") and not Path(wav).parent.exists()   # removed after
    listen = progs.named("ffmpeg")[1]
    assert listen[listen.index("-i") + 1] == wav and "ebur128,silencedetect=noise=-35dB:d=0.3" in listen
    assert listen[listen.index("-protocol_whitelist") + 1] == "file"
    assert [c[1:] for c in progs.named("aubio")] == [["tempo", wav], ["beat", wav], ["onset", wav]]
    assert all("PYTHONPATH" not in kw["env"] for kw in progs.kws)   # the system's aubio, not xlii's interpreter
    assert all(kw["start_new_session"] is True for kw in progs.kws)  # each in its own process group
    doc = json.loads(dest.read_text())
    assert doc["mode"] == "music" and doc["source"] == "song.mp3" and doc["duration"] == 30.0
    _covers(doc["segments"], 30.0)
    _legal(doc["segments"])
    assert song.read_bytes() == b"ID3 not really"


def test_the_decoded_length_counts_and_a_header_that_lies_is_refused(monkeypatch, tmp_path, capsys):
    """source: live review of feat/grok-film-g0 2026-10-15 (liar.mp3: ffprobe said 63.5 s, it decoded to the 1800 s cap and was cut)"""
    _Programs(monkeypatch, length=1801.0, declared=63.5)
    dest = tmp_path / "cuts.json"
    assert cuts_script.main(["cuts", str(_track(tmp_path)), str(dest), "--mode", "speech"]) == 1
    assert "decodes to over 30 minutes" in capsys.readouterr().err and not dest.exists()
    progs = _Programs(monkeypatch, length=40.0, declared=63.5)
    assert cuts_script.main(["cuts", str(_track(tmp_path, "b.mp3")), str(dest), "--mode", "speech"]) == 0
    assert json.loads(dest.read_text())["duration"] == 40.0          # what it decodes to, not what it says
    assert all(not d.exists() for d in progs.wav_dirs)


def test_a_track_that_declares_no_length_is_decoded_and_measured(monkeypatch, tmp_path, capsys):
    """source: live review of feat/grok-film-g0 2026-10-15 (a piped webm has no duration in its header and was refused)"""
    _Programs(monkeypatch, length=20.0, declared=None, format_name="matroska,webm")
    dest = tmp_path / "cuts.json"
    assert cuts_script.main(["cuts", str(_track(tmp_path, "piped.webm")), str(dest), "--mode", "speech"]) == 0
    assert json.loads(dest.read_text())["duration"] == 20.0


def test_what_decodes_to_almost_nothing_or_to_silence_is_refused(monkeypatch, tmp_path, capsys):
    """source: live review of feat/grok-film-g0 2026-10-15 (an ELF named .mp3 decoded to 0.1 s and got a cut list)"""
    _Programs(monkeypatch, length=0.12)
    assert cuts_script.main(["cuts", str(_track(tmp_path, "pe.mp3")), str(tmp_path / "a.json")]) == 1
    assert "decoded to 0.12 s of audio — not a track" in capsys.readouterr().err
    _Programs(monkeypatch, length=20.0, amp=3)
    assert cuts_script.main(["cuts", str(_track(tmp_path, "sil.wav")), str(tmp_path / "b.json")]) == 1
    assert "has no sound in it" in capsys.readouterr().err
    assert not (tmp_path / "a.json").exists() and not (tmp_path / "b.json").exists()


def test_a_list_format_that_reads_other_files_is_refused_before_decoding(monkeypatch, tmp_path, capsys):
    """source: live review of feat/grok-film-g0 2026-10-15 (an ffconcat list named .mp3 was decoded through to the file it names)"""
    progs = _Programs(monkeypatch, format_name="concat")
    assert cuts_script.main(["cuts", str(_track(tmp_path, "concat2.mp3")), str(tmp_path / "a.json")]) == 1
    assert "is a concat list, not a track" in capsys.readouterr().err
    assert [os.path.basename(c[0]) for c in progs.calls] == ["ffprobe"]


def test_paths_reach_the_programs_absolute(monkeypatch, tmp_path, capsys):
    """source: live review of feat/grok-film-g0 2026-10-15 (a file named concat:a|b.mp3, given relative, reads as a protocol)"""
    progs = _Programs(monkeypatch)
    _track(tmp_path, "concat:a|b.mp3")
    monkeypatch.chdir(tmp_path)
    assert cuts_script.main(["cuts", "concat:a|b.mp3", "out.json", "--mode", "speech"]) == 0
    probe, decode = progs.named("ffprobe")[0], progs.named("ffmpeg")[0]
    assert probe[-1] == str(tmp_path / "concat:a|b.mp3") and decode[decode.index("-i") + 1] == probe[-1]
    assert (tmp_path / "out.json").exists()


def test_a_name_that_is_not_utf8_writes_ascii_json(monkeypatch, tmp_path, capsys):
    """source: live review of feat/grok-film-g0 2026-10-15 (a file named bad\\xffname.mp3 crashed the JSON write with UnicodeEncodeError)"""
    _Programs(monkeypatch)
    raw = os.fsdecode(os.fsencode(str(tmp_path)) + b"/bad\xffname.mp3")
    Path(raw).write_bytes(b"ID3")
    dest = tmp_path / "cuts.json"
    assert cuts_script.main(["cuts", raw, str(dest), "--mode", "speech"]) == 0
    data = dest.read_bytes()
    assert data.isascii() and json.loads(data)["source"] == "bad�name.mp3"


def test_the_script_refuses_an_existing_dest_before_anything_runs(monkeypatch, tmp_path, capsys):
    """source: invariant a card verb only ever writes a NEW file, never over one"""
    progs = _Programs(monkeypatch)
    song, dest = _track(tmp_path), tmp_path / "cuts.json"
    dest.write_text("{\"mine\": true}")
    assert cuts_script.main(["cuts", str(song), str(dest)]) == 1
    assert "already exists" in capsys.readouterr().err
    assert cuts_script.main(["cuts", str(song), str(song)]) == 1
    assert "never writes over the input" in capsys.readouterr().err
    assert cuts_script.main(["cuts", str(song), str(tmp_path / "cuts.txt")]) == 1
    assert "must end in .json" in capsys.readouterr().err
    assert progs.calls == [] and dest.read_text() == "{\"mine\": true}"


def test_the_script_refuses_a_track_over_the_cap_before_decoding(monkeypatch, tmp_path, capsys):
    """source: spec the G0 build brief 2026-10-15 "a duration cap e.g. 30 min" """
    progs = _Programs(monkeypatch, length=1800.5)
    assert cuts_script.main(["cuts", str(_track(tmp_path)), str(tmp_path / "cuts.json")]) == 1
    assert "over the 30-minute cap" in capsys.readouterr().err
    assert [os.path.basename(c[0]) for c in progs.calls] == ["ffprobe"] and not (tmp_path / "cuts.json").exists()


def test_the_script_refuses_what_it_should_not_read_or_cannot_cut(monkeypatch, tmp_path, capsys):
    """source: invariant ffmpeg reads only a local media file named by its suffix: a playlist can make it fetch"""
    progs = _Programs(monkeypatch)
    m3u = _track(tmp_path, "list.m3u8")
    assert cuts_script.main(["cuts", str(m3u), str(tmp_path / "a.json")]) == 1
    assert "not an audio or video file" in capsys.readouterr().err
    song = _track(tmp_path)
    assert cuts_script.main(["cuts", str(song), str(tmp_path / "a.json"), "--min", "6", "--max", "10"]) == 1
    assert "at least twice" in capsys.readouterr().err
    assert cuts_script.main(["cuts", str(song), str(tmp_path / "a.json"), "--meter", "0"]) == 1
    assert progs.calls == []


def test_limits_are_whole_milliseconds_checked_before_any_program(monkeypatch, tmp_path, capsys):
    """source: live review of feat/grok-film-g0 2026-10-15 (--min 0.0001 and --min -5 passed; 6.0006 / 12.001 failed only after the decode)"""
    progs = _Programs(monkeypatch)
    song = _track(tmp_path)
    for bad in (["--min", "0.0001", "--max", "0.0002"], ["--min", "-5"], ["--max", "61"]):
        assert cuts_script.main(["cuts", str(song), str(tmp_path / "a.json"), *bad]) == 1
        assert "seconds between 0.5 and 60" in capsys.readouterr().err
    assert cuts_script.main(["cuts", str(song), str(tmp_path / "a.json"), "--min", "6.0006", "--max", "12.001"]) == 1
    assert "at least twice" in capsys.readouterr().err and progs.calls == []
    assert cuts_script.main(["cuts", str(song), str(tmp_path / "a.json"), "--min", "6.0004", "--max", "12.0003",
                             "--mode", "speech"]) == 0


def test_a_seat_writes_its_cut_list_only_in_its_own_area(monkeypatch, tmp_path, capsys):
    """source: live review of feat/grok-film-g0 2026-10-15 (the door let dj write /tmp/j.json and another seat's area on the desk)"""
    progs = _Programs(monkeypatch)
    desk = tmp_path / "desk"
    own = desk / ".xlii" / "agents" / "dj" / "film"
    own.mkdir(parents=True)
    (desk / ".xlii" / "agents" / "iris").mkdir()
    (tmp_path / "elsewhere").mkdir()
    song = _track(tmp_path)
    base = ["cuts", str(song)]
    for out in (tmp_path / "elsewhere" / "a.json", desk / ".xlii" / "agents" / "iris" / "a.json"):
        assert cuts_script.main([*base, str(out), "--seat", "dj", "--desk", str(desk)]) == 1
        assert "writes its cut list only in its own area" in capsys.readouterr().err
    assert progs.calls == []
    assert cuts_script.main([*base, str(own / "cuts.json"), "--seat", "dj", "--desk", str(desk), "--mode", "speech"]) == 0
    home = xlii_user_root() / "agents" / "dj" / "film"
    home.mkdir(parents=True, exist_ok=True)
    assert cuts_script.main([*base, str(home / "cuts-test.json"), "--seat", "dj", "--mode", "speech"]) == 0
    assert cuts_script.main([*base, str(tmp_path / "elsewhere" / "b.json"), "--seat", "owner", "--mode", "speech"]) == 0


def test_speech_needs_no_aubio_and_music_without_it_is_a_reason(monkeypatch, tmp_path, capsys):
    """source: spec proposals/grok-film.md "Speech or narration (ffmpeg): pauses from silencedetect" """
    progs = _Programs(monkeypatch, aubio=False)
    song = _track(tmp_path)
    assert cuts_script.main(["cuts", str(song), str(tmp_path / "a.json"), "--mode", "speech"]) == 0
    assert "speech" in capsys.readouterr().out and progs.named("aubio") == []
    assert cuts_script.main(["cuts", str(song), str(tmp_path / "b.json"), "--mode", "music"]) == 1
    assert "aubio is not on PATH" in capsys.readouterr().err
    calls = len(progs.calls)
    # auto hears no pauses (music) and has no aubio: the reason, after the decode, and the WAV still removed
    assert cuts_script.main(["cuts", str(song), str(tmp_path / "c.json")]) == 1
    assert "aubio is not on PATH" in capsys.readouterr().err and len(progs.calls) > calls
    assert all(not d.exists() for d in progs.wav_dirs) and not (tmp_path / "c.json").exists()


def test_a_failing_program_leaves_no_wav_and_no_list(monkeypatch, tmp_path, capsys):
    """source: invariant the decoded audio lives only for the verb; a failure writes nothing"""
    progs = _Programs(monkeypatch, fail="aubio")
    dest = tmp_path / "cuts.json"
    assert cuts_script.main(["cuts", str(_track(tmp_path)), str(dest), "--mode", "music"]) == 1
    assert "aubio tempo failed" in capsys.readouterr().err
    assert progs.wav_dirs and all(not d.exists() for d in progs.wav_dirs) and not dest.exists()


# --- the deadline and SIGTERM, with stand-in programs that really run -------------------------


def _stand_ins(tmp_path: Path) -> tuple[dict, Path, Path]:
    """A PATH whose ffprobe, ffmpeg and aubio are small shell scripts: the
    decode copies a 3 s tone, and aubio writes its pid and sleeps."""
    bin_dir, temp = tmp_path / "bin", tmp_path / "tmp"
    bin_dir.mkdir()
    temp.mkdir()
    tone = tmp_path / "tone.wav"
    _write_wav(tone, 3.0, rate=8000, amp=4000)
    pidfile = tmp_path / "aubio.pid"
    scripts = {
        "ffprobe": "#!/bin/sh\nprintf '%s' '{\"streams\":[{\"codec_type\":\"audio\"}],"
                   "\"format\":{\"duration\":\"3.0\",\"format_name\":\"wav\"}}'\n",
        "ffmpeg": f"#!/bin/sh\ncase \"$*\" in *-af*) exit 0;; esac\nfor a; do last=$a; done\ncp '{tone}' \"$last\"\n",
        "aubio": f"#!/bin/sh\necho $$ > '{pidfile}'\nexec sleep 30\n",
    }
    for name, body in scripts.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin", "TMPDIR": str(temp)}
    return env, temp, pidfile


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


@pytest.mark.skipif(not shutil.which("sh"), reason="no /bin/sh")
def test_a_program_past_the_deadline_is_killed_and_leaves_no_wav(monkeypatch, tmp_path, capsys):
    """source: live review of feat/grok-film-g0 2026-10-15 (one 300 s timeout per program, four programs: the door's 900 s killed the script and left the WAV)"""
    env, temp, pidfile = _stand_ins(tmp_path)
    monkeypatch.setenv("PATH", env["PATH"])
    monkeypatch.setattr(cuts_script.tempfile, "tempdir", str(temp))
    monkeypatch.setattr(cuts_script, "DEADLINE_S", 2)
    song = _track(tmp_path, "song.wav")
    started = time.monotonic()
    assert cuts_script.main(["cuts", str(song), str(tmp_path / "a.json"), "--mode", "music"]) == 1
    assert time.monotonic() - started < 15
    assert "ran past the cut list's 2 s budget" in capsys.readouterr().err
    assert list(temp.iterdir()) == [] and not (tmp_path / "a.json").exists()
    assert _gone(int(pidfile.read_text()))


@pytest.mark.skipif(not shutil.which("sh"), reason="no /bin/sh")
def test_sigterm_removes_the_wav_and_kills_the_program(tmp_path):
    """source: live review of feat/grok-film-g0 2026-10-15 (a SIGTERM from the door skipped the finally: the decoded WAV stayed in /tmp)"""
    env, temp, pidfile = _stand_ins(tmp_path)
    env["PYTHONPATH"] = str(Path(xlii.__file__).resolve().parent.parent)
    song = _track(tmp_path, "song.wav")
    proc = subprocess.Popen([sys.executable, "-m", "xlii.instrument_scripts.cuts", "cuts", str(song),
                             str(tmp_path / "a.json"), "--mode", "music"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 30
    while not pidfile.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pidfile.exists() and any(temp.iterdir())                   # aubio is running on the decoded WAV
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=20) == 128 + signal.SIGTERM
    assert list(temp.iterdir()) == []
    assert _gone(int(pidfile.read_text()))


# --- the card and the dj --------------------------------------------------------------------


def _card():
    return parse_manifest(Plugin(id="cutlist").read_raw())


def test_the_cutlist_card_lints_clean_and_acts_without_a_plan():
    """source: spec the G0 build brief 2026-10-15 "it writes a new file, so act, not plan (it spends nothing), output interpret, dest kind dest" """
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["cutlist"] == []
    m = _card()
    a = m.get_action("cuts")
    assert m.action_ids == ["cuts"] and m.is_instrument and not m.needs_plan(a)
    assert a.risk == "act" and a.output == "interpret"
    assert a.params["output"].kind == "dest" and a.params["audio"].kind == "file"
    assert ".m3u8" not in a.params["audio"].accept and ".mp3" in a.params["audio"].accept
    assert set(a.params["audio"].accept) == cuts_script.MEDIA_SUFFIXES
    assert a.params["mode"].enum == ["auto", "music", "speech"]
    assert a.argv[:4] == ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.cuts", "cuts"]
    assert a.argv[-4:] == ["--seat", "${XLII_SEAT}", "--desk", "${XLII_DESK}"]
    assert a.timeout == 900 and cuts_script.DEADLINE_S < a.timeout


def test_the_door_plays_the_script_into_the_djs_own_film_folder(monkeypatch, tmp_path):
    """source: spec the G0 build brief 2026-10-15 "output=.xlii/agents/dj/film/cuts.json — the cut list scribe writes scenes from" """
    ran: list = []
    monkeypatch.setattr(ir.subprocess, "run", lambda argv, **k: ran.append(argv) or subprocess.CompletedProcess(argv, 0, "wrote", ""))
    m = _card()
    song = _track(tmp_path)
    code, _b, err = ir.run_instrument_action(m, m.get_action("cuts"),
                                             {"audio": str(song), "output": ".xlii/agents/dj/film/cuts.json"},
                                             desk=str(tmp_path), seat="dj")
    assert (code, err) == (0, "")
    film = tmp_path / ".xlii" / "agents" / "dj" / "film"
    assert film.is_dir()
    assert ran[-1][1:] == ["-P", "-m", "xlii.instrument_scripts.cuts", "cuts", str(song), str(film / "cuts.json"),
                           "--mode", "auto", "--meter", "4",
                           "--seat", "dj", "--desk", str(tmp_path)]
    for bad, why in (({"mode": "loud"}, "not in"), ({"max": "90"}, "at most 60"), ({"min": "6;x"}, "must be a number")):
        code, _b, err = ir.run_instrument_action(m, m.get_action("cuts"),
                                                 {"audio": str(song), "output": str(tmp_path / "x.json"), **bad},
                                                 desk=str(tmp_path), seat="dj")
        assert code == 1 and why in err, bad
    code, _b, err = ir.run_instrument_action(m, m.get_action("cuts"),
                                             {"audio": str(_track(tmp_path, "a.m3u8")), "output": str(tmp_path / "y.json")},
                                             desk=str(tmp_path), seat="dj")
    assert code == 1 and len(ran) == 1


def test_the_dj_carries_the_cut_list_and_its_charter_names_it():
    """source: spec proposals/grok-film.md "dj | the audio: trims the owner's track if asked, writes cuts.json" """
    from xlii.seat_room import parse_loadout_plugins

    dj = STOCK_SEATS["dj"]
    meta, _ = parse_frontmatter(dj.persona_md)
    assert "cutlist" in parse_loadout_plugins(meta)
    assert ("plugin_call cutlist cuts audio=<track> output=.xlii/agents/dj/film/cuts.json — "
            "the cut list scribe writes scenes from.") in dj.role


# --- for real -------------------------------------------------------------------------------

HAVE_TOOLS = bool(shutil.which("ffmpeg") and shutil.which("ffprobe") and shutil.which("aubio"))
needs_tools = pytest.mark.skipif(not HAVE_TOOLS, reason="ffmpeg, ffprobe or aubio not installed")


def _click_track(path: Path, seconds: float, bpm: float = 120.0, rate: int = 22050) -> None:
    """A click every beat — a 50 ms noise burst, louder on every fourth —
    over a quiet 220 Hz pad: aubio's tracker loses its place in digital
    silence between clicks (live, 2026-10-15: 84.57 bpm without the pad,
    120.13 with it)."""
    _section_track(path, seconds, bpm, sections=False, pad=0.05, accent=(0.9, 0.5), rate=rate)


def _section_track(path: Path, seconds: float, bpm: float, *, meter: int = 4, rate: int = 22050,
                   section_bars: int = 16, intro: float = 0.0, outro: float = 0.0, sections: bool = True,
                   pad: "float | None" = None, accent: tuple = (0.5, 0.25)) -> None:
    """The review's generator (2026-10-15): clicks on every beat over a
    220 Hz pad; every other *section_bars* bars louder (pad ×3, clicks ×1.8);
    silence before *intro* and after ``seconds - outro``."""
    beat = 60.0 / bpm
    n = int(seconds * rate)
    rnd = random.Random(1)
    buf = [0.0] * n
    music_end = seconds - outro
    span = beat * meter * section_bars
    for i in range(int(intro * rate), int(music_end * rate)):
        t = i / rate - intro
        loud = sections and int(t / span) % 2 == 1
        g = pad if pad is not None else (0.15 if loud else 0.05)
        buf[i] = g * math.sin(2 * math.pi * 220 * i / rate)
    k = 0
    while intro + k * beat < music_end:
        start = int((intro + k * beat) * rate)
        loud = 1.8 if sections and int(k * beat / span) % 2 == 1 else 1.0
        amp = (accent[0] if k % meter == 0 else accent[1]) * loud
        for i in range(min(int(0.05 * rate), n - start)):
            buf[start + i] += amp * (rnd.random() * 2 - 1) * math.exp(-60 * i / rate)
        k += 1
    samples = array.array("h", (max(-32767, min(32767, int(v * 30000))) for v in buf))
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())


@needs_tools
def test_a_real_click_track_is_cut_on_its_bar_lines(tmp_path, capsys):
    """source: live aubio 0.4.9 + ffmpeg on the desk, 2026-10-15 (a generated 120 bpm click track; never the owner's files)"""
    track, dest = tmp_path / "click.wav", tmp_path / "cuts.json"
    _click_track(track, 40.0)
    assert cuts_script.main(["cuts", str(track), str(dest)]) == 0          # auto: no pauses, so music
    assert " — music · " in capsys.readouterr().out
    doc = json.loads(dest.read_text())
    segs = doc["segments"]
    _covers(segs, 40.0)
    _legal(segs)
    assert abs(doc["tempo"] - 120.0) < 2.0
    cuts = [s["start"] for s in segs[1:]]
    assert cuts
    for t in cuts:                                   # on a click …
        assert abs(t / 0.5 - round(t / 0.5)) * 0.5 < 0.08, t
    for a, b in zip(cuts, cuts[1:]):                 # … and whole bars (2 s at 120 bpm) apart
        assert abs((b - a) / 2.0 - round((b - a) / 2.0)) * 2.0 < 0.08, (a, b)


@needs_tools
@pytest.mark.parametrize("bpm,changes", [
    (90.0, [42.667, 85.333, 128.0, 170.667]),
    (174.0, [22.069, 44.138, 66.207, 88.276, 110.345, 132.414, 154.483]),
])
def test_the_reviews_section_tracks_cut_on_their_true_changes(tmp_path, capsys, bpm, changes):
    """source: live review of feat/grok-film-g0 2026-10-15 (c90: cuts one beat early at 42.0/84.65/127.33/170.0; c174: aubio at 88.96 bpm, the grid drifting)"""
    track, dest = tmp_path / f"c{int(bpm)}.wav", tmp_path / "cuts.json"
    _section_track(track, 180.0, bpm)
    assert cuts_script.main(["cuts", str(track), str(dest)]) == 0
    doc = json.loads(dest.read_text())
    _covers(doc["segments"], 180.0)
    _legal(doc["segments"])
    assert abs(doc["tempo"] - bpm) < 2.0
    tol = 0.1 * 60.0 / bpm
    cuts = _cuts(doc)
    for change in changes:
        assert any(abs(c - change) <= tol for c in cuts), (change, cuts)


@needs_tools
def test_a_real_silent_intro_and_outro_are_cut_where_the_music_starts_and_ends(tmp_path, capsys):
    """source: live review of feat/grok-film-g0 2026-10-15 (intro.wav: 25 s of silence each side at 126 bpm)"""
    track, dest = tmp_path / "intro.wav", tmp_path / "cuts.json"
    _section_track(track, 180.0, 126.0, intro=25.0, outro=25.0)
    assert cuts_script.main(["cuts", str(track), str(dest)]) == 0
    doc = json.loads(dest.read_text())
    segs = doc["segments"]
    _covers(segs, 180.0)
    _legal(segs)
    starts = {s["why"].split(";")[0]: s["start"] for s in segs}
    assert abs(starts["the music starts"] - 25.0) < 0.05
    assert 155.0 <= starts["the music ends"] <= 156.0
    bar = 4 * 60.0 / 126.0
    for change in (25.0 + 16 * bar, 25.0 + 32 * bar, 25.0 + 48 * bar, 25.0 + 64 * bar):
        assert any(abs(c - change) <= 0.1 * 60 / 126.0 for c in _cuts(doc)), change


def test_a_track_is_read_only_through_the_track_demuxers(monkeypatch, tmp_path, capsys):
    """source: live review of feat/grok-film-g2 2026-10-16 (M1: an IMF playlist named .mp3 opened a file outside; G0 had the same hole)"""
    whitelist = "mp3,wav,flac,ogg,mov,matroska,aac,aiff,asf,avi"
    for name, why in (("imf", "is a imf list, not a track"), ("webm_dash_manifest", "list, not a track"),
                      ("mpegts", "a track is one of mp3, wav")):
        progs = _Programs(monkeypatch, format_name=name)
        assert cuts_script.main(["cuts", str(_track(tmp_path)), str(tmp_path / "c.json"), "--mode", "speech"]) == 1
        assert why in capsys.readouterr().err
        assert progs.named("ffmpeg") == [] and not (tmp_path / "c.json").exists()
        (probe,) = progs.named("ffprobe")
        assert probe[probe.index("-format_whitelist") + 1] == whitelist
    progs = _Programs(monkeypatch, format_name="mov,mp4,m4a,3gp,3g2,mj2")
    assert cuts_script.main(["cuts", str(_track(tmp_path, "a.m4a")), str(tmp_path / "c.json"), "--mode", "speech"]) == 0
    decode = progs.named("ffmpeg")[0]
    assert decode[decode.index("-format_whitelist") + 1] == whitelist and decode[decode.index("-f") + 1] == "mov"


# the owner's track formats as ffprobe names them (review-g2b t_fmt.py, 2026-10-16): m4a aac/alac, m4v, mov,
# ac3-in-mp4 → mov,…; adts → aac; ogg vorbis/opus/flac, .opus, .oga → ogg; webm, mkv (flac, wavpack) →
# matroska,webm; wma → asf; aiff/aif → aiff; wav (s16, s24, f32, rf64, mp3-in-wav) → wav; mp3; avi; flac
OWNER_FORMATS = {"mov,mp4,m4a,3gp,3g2,mj2": "mov", "aac": "aac", "ogg": "ogg", "matroska,webm": "matroska",
                 "asf": "asf", "aiff": "aiff", "wav": "wav", "mp3": "mp3", "avi": "avi", "flac": "flac"}


def test_the_track_formats_the_owner_keeps_are_read_and_lists_and_streams_are_not():
    """source: live review of feat/grok-film-g2 2026-10-16 (re-review L5: pin the shared MEDIA_FORMATS allow-list)"""
    for probed, demuxer in OWNER_FORMATS.items():
        assert cuts_script.demuxer_of(probed, "t") == demuxer
    assert set(OWNER_FORMATS.values()) == set(cuts_script.MEDIA_FORMATS)
    # imf, hls, dash and concat open other files (an IMF playlist named .mp3 read one outside the folder);
    # mpegts — aac in a transport stream — is refused too: it is how HLS segments and broadcast captures
    # arrive, not a file the owner keeps a track in, and its demuxer is a large surface for no track
    for probed, why in (("imf", "list, not a track"), ("hls", "list, not a track"), ("dash", "list, not a track"),
                        ("concat", "list, not a track"), ("mpegts", "a track is one of")):
        with pytest.raises(cuts_script.Refusal, match=why):
            cuts_script.demuxer_of(probed, "t")
