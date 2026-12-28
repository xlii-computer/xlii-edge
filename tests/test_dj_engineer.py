"""dj as audio engineer (owner 2026-10-12, proposals/instruments.md P1
follow-up): the tags card reads here, and writes through mutagen on the
owner's approve (tests/test_tags_write.py — an ffmpeg remux had lost Serato
cues, ratings, MusicBrainz ids and M4A atoms);
``detach: true`` opens xwax and REAPER for the owner without waiting on them;
REAPER opens only a project or an audio file. Nothing here launches a GUI:
Popen and PATH are stood in for, and the real-ffmpeg test skips where ffmpeg
is missing (CI)."""

from __future__ import annotations

import math
import re
import shutil
import struct
import subprocess
import threading
import wave
from pathlib import Path

import pytest

import xlii.plugin as plugin_mod
from xlii import instrument_run as ir
from xlii.instrument_scripts import tags as tags_script
from xlii.instruments import _frontmatter
from xlii.plugin import Plugin, _lint_style
from xlii.plugin_manifest import parse_manifest
from xlii.stock_seats import STOCK_SEATS

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")


def _card(pid: str):
    return parse_manifest(Plugin(id=pid).read_raw())


# --- the lint -------------------------------------------------------------------------------


def test_the_three_cards_lint_clean():
    """source: owner 2026-10-12 "we can stub in the reaper and use the xwax to help with organization if thats what its for. and some folks like it." """
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["tags"] == [] and findings["xwax"] == [] and findings["reaper"] == []


def _xwax_meta() -> dict:
    return _frontmatter(Plugin(id="xwax").read_raw())


def test_the_lint_refuses_detach_beside_a_dest_and_off_an_argv_transport():
    """source: invariant a detached program is never waited on, so nothing it writes can be checked"""
    raw = Plugin(id="xwax").read_raw()
    meta = _xwax_meta()
    meta["actions"][0]["params"]["output"] = {"required": True, "kind": "dest", "description": "x"}
    assert any("no dest (output) beside detach" in p for p in _lint_style(meta, parse_manifest(raw)))
    meta = _xwax_meta()
    meta["transport"] = {"kind": "tcp"}
    meta["actions"][0]["send"] = "x"
    assert any("detach opens a program from an argv line" in p for p in _lint_style(meta, parse_manifest(raw)))
    meta = _xwax_meta()
    meta["actions"][0]["detach"] = "yes"
    assert any("detach is true or false" in p for p in _lint_style(meta, parse_manifest(raw)))


def test_the_lint_refuses_plan_on_an_observe_action_and_a_bad_accept():
    """source: invariant a look never needs the owner's approve; a file filter is a list of suffixes"""
    raw = Plugin(id="xwax").read_raw()
    meta = _xwax_meta()
    meta["actions"][0]["risk"] = "observe"
    meta["actions"][0]["plan"] = True
    assert any("plan on an observe action" in p for p in _lint_style(meta, parse_manifest(raw)))
    meta = _frontmatter(Plugin(id="reaper").read_raw())
    meta["actions"][0]["params"]["path"]["accept"] = ["rpp"]
    assert any("accept is a list of suffixes" in p for p in _lint_style(meta, None))
    meta = _xwax_meta()
    meta["actions"][0]["params"]["crate"]["accept"] = [".wav"]
    assert any("accept is for a kind: file or path param" in p for p in _lint_style(meta, None))


def test_a_per_action_plan_gates_that_action_alone():
    """source: spec proposals/instruments.md P2 (plan: true — a seat proposes, the owner's approve runs)"""
    import yaml

    meta = _frontmatter(Plugin(id="reaper").read_raw())
    meta["actions"].append({"id": "look", "description": "x", "risk": "observe", "argv": ["reaper", "-h"]})
    meta["actions"][0]["plan"] = True
    m = parse_manifest("---\n" + yaml.safe_dump(meta) + "---\n")
    assert m.plan is False and m.needs_plan(m.get_action("open")) and not m.needs_plan(m.get_action("look"))
    for pid, expect in (("tags", {"read": False, "set": True, "batch-set": True, "undo": True}),
                        ("reaper", {"open": False}), ("xwax", {"open": False})):
        card = _card(pid)
        assert {a.id: card.needs_plan(a) for a in card.actions} == expect, pid


def test_tags_writes_only_through_the_frame_level_editor_never_a_remux():
    """source: live review of feat/dj-engineer 2026-10-12 (an ffmpeg -map 0 -c copy tag write dropped Serato GEOB, POPM, UFID, RVA2, ID3v1 and M4A tmpo/rtng/freeform atoms)"""
    m = _card("tags")
    assert m.action_ids == ["read", "set", "batch-set", "undo"] and m.plan is False
    parser = tags_script.build_parser()
    verbs = next(a for a in parser._actions if a.dest == "verb").choices
    assert set(verbs) == {"read", "set", "batch-set", "undo"}
    source = Path(tags_script.__file__).read_text()
    assert '"-map"' not in source and "os.replace(" not in source
    # the one rename is the verified copy into place beside its backup — never the owner's file
    assert set(re.findall(r"os\.rename\((\w+),", source)) == {"tmp"}
    raw = Plugin(id="tags").read_raw()
    for phrase in ("GEOB", "POPM", "UFID", "tmpo", "mutagen"):
        assert phrase in raw, phrase


# --- detach: the door opens a program and does not wait on it --------------------------------


class _FakeProc:
    def __init__(self, argv, **kwargs):
        self.argv, self.kwargs, self.pid = argv, kwargs, 4242
        self.waited_on: list[str] = []
        self.release = threading.Event()

    def wait(self, timeout=None):
        self.waited_on.append(threading.current_thread().name)
        self.release.wait(5)
        return 0


def _spy_popen(monkeypatch, programs=("xwax", "reaper")):
    started: list[_FakeProc] = []
    real_which = ir.shutil.which
    monkeypatch.setattr(ir.shutil, "which",
                        lambda name, *a, **k: f"/usr/bin/{name}" if name in programs else real_which(name, *a, **k))

    def popen(argv, **kwargs):
        proc = _FakeProc(argv, **kwargs)
        started.append(proc)
        return proc

    monkeypatch.setattr(ir.subprocess, "Popen", popen)
    monkeypatch.setattr(ir.subprocess, "run", lambda *a, **k: pytest.fail("a detached action is never run and waited on"))
    return started


def test_a_detached_action_opens_in_its_own_session_and_is_reaped_off_the_turn(monkeypatch, tmp_path):
    """source: owner 2026-10-10 "if xlii crashes. why should any program it opened crash with it?" """
    started = _spy_popen(monkeypatch)
    m = _card("xwax")
    crate = tmp_path / "Crate"
    crate.mkdir()
    code, body, err = ir.run_instrument_action(m, m.get_action("open"), {"crate": str(crate)}, desk=str(tmp_path))
    assert (code, body, err) == (0, "opened xwax (pid 4242)", "")
    proc = started[-1]
    kw = proc.kwargs
    assert kw["start_new_session"] is True
    assert kw["stdin"] is subprocess.DEVNULL and kw["stdout"] is subprocess.DEVNULL and kw["stderr"] is subprocess.DEVNULL
    for _ in range(100):                        # the reaper thread calls wait; the door already answered
        if proc.waited_on:
            break
        threading.Event().wait(0.01)
    assert proc.waited_on == ["xlii-reap-xwax"]
    reaper = next(t for t in threading.enumerate() if t.name == "xlii-reap-xwax")
    assert reaper.daemon
    proc.release.set()


def test_xwax_opens_one_crate_or_two_and_an_unset_second_crate_leaves_nothing(monkeypatch, tmp_path):
    """source: live xwax 1.10 -h on this desk 2026-10-12 ("-l, --crate <path>", "--alsa <device>")"""
    started = _spy_popen(monkeypatch)
    m = _card("xwax")
    a, b = tmp_path / "House", tmp_path / "Disco"
    a.mkdir()
    b.mkdir()
    ir.run_instrument_action(m, m.get_action("open"), {"crate": str(a)}, desk=str(tmp_path))
    assert started[-1].argv == ["xwax", "-l", str(a), "--alsa", "default"]
    ir.run_instrument_action(m, m.get_action("open"), {"crate": str(a), "crate2": str(b), "device": "plughw:0"},
                             desk=str(tmp_path))
    assert started[-1].argv == ["xwax", "-l", str(a), "-l", str(b), "--alsa", "plughw:0"]
    for p in started:
        p.release.set()
    n = len(started)
    code, _b, err = ir.run_instrument_action(m, m.get_action("open"), {"crate": str(a), "crate2": str(tmp_path / "Disko")},
                                             desk=str(tmp_path))
    assert code == 1 and "no such folder" in err and len(started) == n          # every door check still applies
    monkeypatch.setattr(ir.shutil, "which", lambda name, *a, **k: None)
    code, _b, err = ir.run_instrument_action(m, m.get_action("open"), {"crate": str(a)}, desk=str(tmp_path))
    assert code == 1 and "'xwax' is not on PATH" in err and len(started) == n


def test_reaper_opens_a_project_or_an_audio_file_detached(monkeypatch, tmp_path):
    """source: spec REAPER command line (-nosplash <project.rpp | media file>)"""
    started = _spy_popen(monkeypatch)
    m = _card("reaper")
    assert m.action_ids == ["open"]
    rpp = tmp_path / ".xlii" / "agents" / "dj" / "sessions" / "set.rpp"
    rpp.parent.mkdir(parents=True)
    rpp.write_text("<REAPER_PROJECT\n>\n")
    song = tmp_path / "Song.AIFF"
    song.write_bytes(b"FORM")
    for target in (rpp, song):
        # dj opens its own session (a door caller that names no seat is sealed: seal review 2026-10-16 H2)
        code, body, _e = ir.run_instrument_action(m, m.get_action("open"), {"path": str(target)}, desk=str(tmp_path),
                                                  seat="dj")
        assert code == 0 and body == "opened reaper (pid 4242)"
        assert started[-1].argv == ["reaper", "-nosplash", str(target)]
        started[-1].release.set()


def test_reaper_open_refuses_a_script_and_a_url(monkeypatch, tmp_path):
    """source: live review of feat/dj-engineer 2026-10-12 (REAPER runs a .lua / .eel / .py handed to it as a ReaScript, with no approval)"""
    started = _spy_popen(monkeypatch)
    m = _card("reaper")
    for name in ("evil.lua", "evil.py", "evil.eel", "notes.txt"):
        (tmp_path / name).write_text("x")
        code, _b, err = ir.run_instrument_action(m, m.get_action("open"), {"path": str(tmp_path / name)},
                                                 desk=str(tmp_path))
        assert code == 1 and "is not a file this card opens" in err, name
    for url in ("https://example.com/set.rpp", "sftp://nas/music/a.wav"):
        code, _b, err = ir.run_instrument_action(m, m.get_action("open"), {"path": url}, desk=str(tmp_path))
        assert code == 1 and "a URL is not a file this card opens" in err, url
    code, _b, err = ir.run_instrument_action(m, m.get_action("open"), {"path": f"file://{tmp_path}/evil.lua"},
                                             desk=str(tmp_path))
    assert code == 1 and "is not a file this card opens" in err
    assert started == []


# --- tags against real audio ------------------------------------------------------------------


def _tone(path: Path, seconds: float = 1.0, rate: int = 8000, freq: int = 440) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / rate)))
                               for i in range(int(seconds * rate))))


def _encodable() -> str:
    """The first of mp3 · flac · m4a this ffmpeg can encode."""
    for ext, encoder in ((".mp3", "libmp3lame"), (".flac", "flac"), (".m4a", "aac")):
        out = subprocess.run(["ffmpeg", "-hide_banner", "-h", f"encoder={encoder}"], capture_output=True, text=True)
        if f"Encoder {encoder}" in out.stdout:
            return ext
    pytest.skip("this ffmpeg encodes none of mp3, flac, aac")
    return ""


def _song(folder: Path, name: str, *, title: str = "Old Title", artist: str = "Old Artist", freq: int = 440) -> Path:
    wav = folder / f".{name}.wav"
    _tone(wav, freq=freq)
    dest = folder / f"{name}{_encodable()}"
    subprocess.run(["ffmpeg", "-v", "error", "-n", "-i", str(wav), "-metadata", f"title={title}",
                    "-metadata", f"artist={artist}", "-metadata", "comment=keep me", str(dest)], check=True)
    wav.unlink()
    return dest


def _call(*args, capsys) -> tuple[int, str, str]:
    code = tags_script.main([str(a) for a in args])
    out, err = capsys.readouterr()
    return code, out.strip(), err.strip()


@needs_ffmpeg
def test_read_lists_every_tag_and_leaves_the_file_as_it_was(tmp_path):
    """source: owner 2026-10-12 "i want to be able to edit tags and do batch things also" (the read half, built now)"""
    song = _song(tmp_path, "song")
    before = song.read_bytes()
    m = _card("tags")
    code, body, err = ir.run_instrument_action(m, m.get_action("read"), {"file": str(song)}, desk=str(tmp_path),
                                               seat="dj", timeout=60)
    assert (code, err) == (0, ""), body
    lines = body.strip().splitlines()
    assert lines[0] == f"file: {song}" and "title: Old Title" in lines and "artist: Old Artist" in lines
    assert "comment: keep me" in lines and song.read_bytes() == before


@needs_ffmpeg
def test_read_refuses_a_file_that_is_not_audio(tmp_path, capsys):
    """source: invariant the tags card reads audio files only"""
    text = tmp_path / "notes.txt"
    text.write_text("hello")
    fake = tmp_path / "fake.mp3"
    fake.write_bytes(b"not an mp3 at all")
    code, _o, err = _call("read", text, capsys=capsys)
    assert code == 1 and "not an audio file" in err
    code, _o, err = _call("read", fake, capsys=capsys)
    assert code == 1 and "ffprobe cannot read" in err


# --- the dj -----------------------------------------------------------------------------------


def test_the_dj_carries_the_engineer_cards_and_its_charter_keeps_the_limits():
    """source: owner 2026-10-12 "i want to be able to edit tags and do batch things also" """
    from xlii.plugin import parse_frontmatter
    from xlii.seat_room import parse_loadout_plugins

    dj = STOCK_SEATS["dj"]
    meta, _ = parse_frontmatter(dj.persona_md)
    assert parse_loadout_plugins(meta)[:5] == ["mpv", "ffmpeg", "tags", "xwax", "reaper"]   # cutlist: tests/test_film_cuts.py
    for phrase in ("ENGINEER.", "plugin_call tags read", "propose_play",
                   "plugin_call xwax open", "crates the owner names", "plugin_call reaper open",
                   "project .rpp or audio file", "CUTS.", "Every cut is a NEW file",
                   "never move, delete or overwrite a file"):
        assert phrase in dj.role, phrase
    assert dj.role.count("exception") == 1 and "the one exception is a tag edit the owner approved" in dj.role
