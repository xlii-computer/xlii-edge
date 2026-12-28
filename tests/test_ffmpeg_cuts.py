"""The ffmpeg card's cuts (owner 2026-10-11): every verb writes a NEW file — a
copy — and never touches its source; the DJ cuts clips into its own folder
and may re-cut its own clips."""

from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import pytest

import xlii.plugin as plugin_mod
from xlii import instrument_run as ir
from xlii.plugin import Plugin
from xlii.plugin_manifest import parse_manifest
from xlii.stock_seats import STOCK_SEATS

OWNER = "owner 2026-10-11"


def _card():
    return parse_manifest(Plugin(id="ffmpeg").read_raw())


def test_every_writing_verb_makes_a_new_file_and_ffmpeg_never_overwrites():
    """source: owner 2026-10-11 "it never overwrites the orginal source file. its always a copy … just not original stuff. ever. period." """
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["ffmpeg"] == []
    m = _card()
    assert {"probe", "clip", "fade", "normalize", "extract-audio", "convert", "thumbnail"} <= set(m.action_ids)
    for a in m.actions:
        if a.id == "probe":
            continue
        assert a.params["output"].kind == "dest", a.id                 # the door's new-file rule applies
        assert "-n" in a.argv and "-y" not in a.argv, a.id               # and ffmpeg itself refuses to overwrite
        assert a.params["input"].kind == "file", a.id


def _spy(monkeypatch):
    """Stand in for ffmpeg: nothing runs, every argv is recorded — and the door
    finds the program whether or not this machine has it (CI's runner has not)."""
    ran: list = []
    real_which = ir.shutil.which
    monkeypatch.setattr(ir.shutil, "which",
                        lambda name, *a, **k: f"/usr/bin/{name}" if name in ("ffmpeg", "ffprobe") else real_which(name, *a, **k))
    monkeypatch.setattr(ir.subprocess, "run", lambda argv, **k: ran.append(argv) or subprocess.CompletedProcess(argv, 0, "", ""))
    return ran


def test_the_door_refuses_an_output_that_is_the_source_or_any_existing_file(monkeypatch, tmp_path):
    """source: owner 2026-10-11 "it never overwrites the orginal source file. its always a copy … just not original stuff. ever. period." """
    ran = _spy(monkeypatch)
    m = _card()
    song = tmp_path / "song.mp3"
    song.write_bytes(b"ID3 original")
    other = tmp_path / "other.mp3"
    other.write_bytes(b"ID3 another original")
    for out in (str(song), str(other), str(tmp_path / "." / "song.mp3")):
        code, _b, err = ir.run_instrument_action(m, m.get_action("clip"),
                                                 {"input": str(song), "start": "3:38", "end": "4:20", "output": out},
                                                 desk=str(tmp_path), seat="dj")
        assert code == 1 and ("is the input" in err or "already exists" in err), out
    code, _b, err = ir.run_instrument_action(m, m.get_action("convert"), {"input": str(song), "output": str(song)},
                                             desk=str(tmp_path), seat="dj")
    assert code == 1 and "is the input" in err
    assert ran == [] and song.read_bytes() == b"ID3 original" and other.read_bytes() == b"ID3 another original"


def test_a_seats_own_clips_folder_is_made_and_nowhere_else(monkeypatch, tmp_path):
    """source: invariant the door makes a missing folder only inside the playing seat's own area on the desk"""
    ran = _spy(monkeypatch)
    m = _card()
    song = tmp_path / "song.mp3"
    song.write_bytes(b"ID3")
    params = {"input": str(song), "start": "3:38", "end": "4:20", "output": ".xlii/agents/dj/clips/song-3m38-4m20.mp3"}
    code, _b, err = ir.run_instrument_action(m, m.get_action("clip"), params, desk=str(tmp_path), seat="dj")
    assert (code, err) == (0, "") and (tmp_path / ".xlii" / "agents" / "dj" / "clips").is_dir()
    assert ran[-1][-1] == str(tmp_path / ".xlii" / "agents" / "dj" / "clips" / "song-3m38-4m20.mp3")
    for seat, out in (("dj", "elsewhere/x.mp3"), ("dj", ".xlii/agents/iris/x.mp3"), ("owner", ".xlii/agents/owner/x.mp3"),
                      ("dj", ".xlii/agents/dj/../iris/x.mp3")):
        code, _b, err = ir.run_instrument_action(m, m.get_action("clip"), {**params, "output": out},
                                                 desk=str(tmp_path), seat=seat)
        # iris's area is refused by name before the folder is looked for (seal fix 2026-10-16)
        why = "iris's own area" if "iris" in out else "no such folder to write into"
        assert code == 1 and why in err, (seat, out, err)
    assert not (tmp_path / "elsewhere").exists() and not (tmp_path / ".xlii" / "agents" / "iris").exists()


def test_fade_takes_only_seconds_so_nothing_else_reaches_the_filter(monkeypatch, tmp_path):
    """source: invariant a value inside an ffmpeg filter string is a checked number"""
    ran = _spy(monkeypatch)
    m = _card()
    clip = tmp_path / "clip.mp3"
    clip.write_bytes(b"ID3")
    for bad, why in (("1,amovie=/etc/passwd", "must be a number"), ("2;x", "must be a number"), ("90", "at most 60")):
        code, _b, err = ir.run_instrument_action(m, m.get_action("fade"),
                                                 {"input": str(clip), "fade_in": bad, "output": str(tmp_path / "f.mp3")})
        assert code == 1 and why in err, bad
    assert ran == []
    code, _b, err = ir.run_instrument_action(m, m.get_action("fade"),
                                             {"input": str(clip), "fade_in": "1.5", "output": str(tmp_path / "f.mp3")})
    assert (code, err) == (0, "") and "afade=t=in:d=1.5,areverse,afade=t=in:d=3,areverse" in ran[-1]


def _tone(path: Path, seconds: float = 3.0, rate: int = 8000) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
                               for i in range(int(seconds * rate))))


def _duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return float(json.loads(out)["format"]["duration"])


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg not installed")
def test_a_real_cut_is_a_new_file_and_the_source_is_untouched(tmp_path):
    """source: owner 2026-10-11 "it can recut its own artifacts. just not original stuff. ever. period." """
    m = _card()
    song = tmp_path / "song.wav"
    _tone(song)
    before = song.read_bytes()
    cut = ".xlii/agents/dj/clips/song-0m01-0m02.wav"
    code, _b, err = ir.run_instrument_action(m, m.get_action("clip"),
                                             {"input": str(song), "start": "0:01", "end": "0:02", "output": cut},
                                             desk=str(tmp_path), seat="dj", timeout=60)
    assert (code, err) == (0, "")
    made = tmp_path / cut
    assert abs(_duration(made) - 1.0) < 0.1 and song.read_bytes() == before
    # a clip of its own clip — always to a new name; the same name again is refused
    again = ".xlii/agents/dj/clips/song-half.wav"
    code, _b, err = ir.run_instrument_action(m, m.get_action("clip"),
                                             {"input": str(made), "start": "0:00", "end": "0:00.5", "output": again},
                                             desk=str(tmp_path), seat="dj", timeout=60)
    assert (code, err) == (0, "") and abs(_duration(tmp_path / again) - 0.5) < 0.1
    code, _b, err = ir.run_instrument_action(m, m.get_action("clip"),
                                             {"input": str(song), "start": "0:00", "end": "0:01", "output": cut},
                                             desk=str(tmp_path), seat="dj", timeout=60)
    assert code == 1 and "already exists" in err and song.read_bytes() == before


def test_the_dj_carries_the_cutter_and_never_touches_an_original():
    """source: owner 2026-10-11 "lets add some ffmpeg skills but it never overwrites the orginal source file. its always a copy" """
    from xlii.plugin import parse_frontmatter
    from xlii.seat_room import parse_loadout_plugins

    dj = STOCK_SEATS["dj"]
    meta, _ = parse_frontmatter(dj.persona_md)
    assert parse_loadout_plugins(meta)[:2] == ["mpv", "ffmpeg"]
    for phrase in ("plugin_call ffmpeg clip", "output=.xlii/agents/dj/clips/", "Every cut is a NEW file",
                   "the original is never touched, never overwritten, ever", "cut again from your own clips",
                   "never move, delete or overwrite a file"):
        assert phrase in dj.role, phrase


def test_the_lint_refuses_an_output_that_is_not_a_new_file_and_a_forced_overwrite():
    """source: owner 2026-10-11 "add the lint rule" (every card that writes declares its output a NEW file; the old ffmpeg card overwrote its source)"""
    from xlii.instruments import _frontmatter
    from xlii.plugin import _lint_style

    old = (Path(__file__).parent / "fixtures" / "ffmpeg-card-2026-10-10.md").read_text()
    problems = _lint_style(_frontmatter(old), parse_manifest(old))
    assert any("'convert': output names a file it writes — declare kind: dest" in p for p in problems)
    assert any("'thumbnail': output names a file it writes" in p for p in problems)
    new = Plugin(id="ffmpeg").read_raw()
    assert _lint_style(_frontmatter(new), parse_manifest(new)) == []          # fade_out is a number, not a file
    meta = _frontmatter(new)
    clip = next(a for a in meta["actions"] if a["id"] == "clip")
    clip["argv"] = ["ffmpeg", "-y", *clip["argv"][1:]]
    assert any("argv forces an overwrite (-y) beside a dest" in p for p in _lint_style(meta, parse_manifest(new)))
    for name in ("out", "dest", "destination", "save_as", "audio_output", "frame_dest"):
        bad = _frontmatter(new)
        bad["actions"][1]["params"][name] = {"required": True, "description": "x"}
        assert any(f"{name} names a file it writes" in p for p in _lint_style(bad, parse_manifest(new))), name
