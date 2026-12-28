"""The film task after its first live run (2026-10-18): a durable task's values
are checked when it is posted, and a film can be made with no music.

The owner's first ``/tasks --durable film`` was posted with
``track=<silent.wav>`` — a placeholder, angle brackets and all. It was posted
and claimed, and step 1 found no such file. And the cut list refuses a silent
track, so a film with no music could not be made at all. Now a placeholder, a
file that is not there and a track/length pair not given once are refused at
post, naming the param with its own help, before any job file is written;
and ``length=`` makes a film with no track: the length split into even scenes,
pinned as ``track:none``, stitched with each take's own sound.

Fake media only (ffmpeg in tmp_path, the live tests skip without it); no
network, no grok call."""

from __future__ import annotations

import array
import contextlib
import io
import json
import os
import random
import shutil
import subprocess
import sys
import wave
from fractions import Fraction
from pathlib import Path

import pytest

from helpers import FakeConsole, make_agent, make_cfg
from xlii import film_cuts as fc
from xlii import instrument_run as ir
from xlii import job_runs as R
from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import cuts as cuts_script
from xlii.instrument_scripts import film
from xlii.instrument_scripts import film_stitch as fs
from xlii.instrument_scripts import grok_video as gv
from xlii.plugin import Plugin
from xlii.tasks.parse import bind_task_args, looks_like_placeholder, post_refusals
from xlii.tasks.store import _read_pipeline_toml, emit_pipeline_toml, load_stock_pipeline, pipeline_as_spec

MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64
FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
LIVE = pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg and ffprobe on PATH (CI has none)")
TRACK_HELP = load_stock_pipeline("film").params[1].help


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(d))
    for var in (R.JOB_ID_VAR, R.AGENT_VAR, "XLII_SEAT"):
        monkeypatch.delenv(var, raising=False)
    from xlii.roster import Roster, Seat, save_roster

    save_roster(Roster(seats={s: Seat(name=s, agent_desk=True) for s in ("scribe", "iris")}))
    return d


@pytest.fixture
def desk(tmp_path):
    root = tmp_path / "desk"
    (root / ".xlii").mkdir(parents=True)
    return root


def _post(desk: Path, *tokens: str) -> dict:
    pipe = load_stock_pipeline("film")
    args = bind_task_args(pipe.params, ["name=one", "brief=a fox walks into a bar", *tokens])
    return R.post(pipe, args, project_root=desk, xli_dir=desk / ".xlii", options={"yes": True})


def _refused(desk: Path, *tokens: str) -> str:
    with pytest.raises(R.JobRunError) as e:
        _post(desk, *tokens)
    assert R.list_records() == [] and not any(R.runs_root().glob("*")), "a refused post wrote a job file"
    return str(e.value)


# --------------------------------------------------------------------------- #
#  Fix 1: the values are checked when the task is posted
# --------------------------------------------------------------------------- #

def test_the_owners_placeholder_track_is_refused_at_post_naming_the_param_and_no_job_is_written(desk, cfg_dir):
    """source: live owner's first /tasks --durable film, 2026-10-18 (track=<silent.wav> was posted and claimed; step 1 failed: "audio is not a file this card opens … /home/user/.xlii/scratch/home/<silent.wav>")"""
    err = _refused(desk, "track=<silent.wav>")
    assert err == f"refused: track=<silent.wav> looks like a placeholder — give the real value (track: {TRACK_HELP})"


def test_the_tasks_line_refuses_the_placeholder_before_it_asks_to_post(tmp_path, cfg_dir, monkeypatch):
    """source: live owner's first /tasks --durable film, 2026-10-18 (the refusal comes before the post's y/N and the runner)"""
    import xlii.tools as tools
    from xlii.repl_cmds import register_all
    from xlii.repl_cmds.tasks import _tasks_handler
    from xlii.repl_state import REPLState

    register_all()                                   # /play is a slash command the task's steps name

    asked: list[str] = []
    monkeypatch.setattr(tools, "_confirm", lambda p="": asked.append(p) or "y")
    monkeypatch.setattr(R, "spawn_runner", lambda jid: pytest.fail("a runner started for a refused post"))
    agent = make_agent(tmp_path, cfg=make_cfg())
    (tmp_path / ".xlii").mkdir(parents=True, exist_ok=True)
    st = REPLState(console=FakeConsole(), agent=agent, project=agent.project, cfg=agent.cfg, pool=agent.pool)
    _tasks_handler('/tasks --durable film name=fox track=<silent.wav> brief="a fox"', st.as_context_dict())
    assert "/tasks film: refused: track=<silent.wav> looks like a placeholder — give the real value (track: " \
        in st.console.text
    assert asked == [] and R.list_records() == []


def test_a_track_that_is_not_on_this_box_is_refused_at_post_with_the_path_it_was_read_as(desk, cfg_dir):
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "refuse a value that is not an existing regular file the owner can read, with the param's name and help")"""
    err = _refused(desk, "track=music/song.mp3")
    assert err.startswith(f"refused: track=music/song.mp3 is not a file on this box ({desk / 'music/song.mp3'}) — "
                          "track: your audio file on this box")
    (desk / "music").mkdir()
    err = _refused(desk, "track=music")
    assert err.startswith(f"refused: track=music is a folder, not a file ({desk / 'music'})")


def test_a_real_track_posts_as_before_and_runs_as_the_full_path_it_names(desk, cfg_dir, monkeypatch, tmp_path):
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "a real track posts as before"; a relative path resolves against the desk the step runs in, ~ is expanded)"""
    (desk / "music").mkdir()
    song = desk / "music" / "song.mp3"
    song.write_bytes(b"ID3")
    rec = _post(desk, "track=music/song.mp3")
    assert rec["state"] == R.QUEUED and rec["run"]["args"]["track"] == str(song)
    home = tmp_path / "home"
    (home / "Music").mkdir(parents=True)
    (home / "Music" / "song.mp3").write_bytes(b"ID3")
    monkeypatch.setenv("HOME", str(home))
    rec = _post(desk, "track=~/Music/song.mp3", "name=two")
    assert rec["run"]["args"]["track"] == str(home / "Music" / "song.mp3")


def test_track_and_length_are_one_or_the_other_at_post(desk, cfg_dir):
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "if both or neither are given, refuse at post with a clear line")"""
    song = desk / "song.mp3"
    song.write_bytes(b"ID3")
    both = _refused(desk, f"track={song}", "length=30")
    assert both.startswith("refused: track= and length= are one or the other — give one of them (track: ")
    neither = _refused(desk)
    # productions P4: a script and a footage folder joined the group (2026-10-24)
    assert neither.startswith("refused: give track= or length= or script= or footage= — one of them "
                              "(track: your audio file")
    assert "; length: seconds, the whole film's length when it has no track" in neither
    assert _post(desk, "length=30")["run"]["args"]["length"] == "30"


def test_a_placeholder_in_any_param_is_refused_and_a_briefs_own_dots_are_not(desk, cfg_dir):
    """source: invariant a value that is a placeholder never posts; a brief's own words ("and then...") are the owner's"""
    assert _refused(desk, "length=…").startswith("refused: length=… looks like a placeholder")
    assert _refused(desk, "length=abc").startswith("refused: length=abc is not a number above zero — length: ")
    pipe = load_stock_pipeline("film")
    for tokens in (["name=…", "brief=x", "length=30"], ["name=one", "brief=<what the film is>", "length=30"],
                   ["name=<name>", "brief=x", "length=30"], ["name=one", "brief=...", "length=30"]):
        refused, _args = post_refusals(pipe, bind_task_args(pipe.params, tokens), base=str(desk))
        assert len(refused) == 1 and "looks like a placeholder" in refused[0], tokens
    ok = bind_task_args(pipe.params, ["name=one", "brief=a fox walks in... and then <3 it leaves", "length=30"])
    assert post_refusals(pipe, ok, base=str(desk))[0] == []
    assert looks_like_placeholder("/home/me/<you>/song.mp3", "file")
    assert not looks_like_placeholder("/home/me/Best Of/song.mp3", "file")


def test_a_file_that_is_there_posts_whatever_its_name_looks_like(desk, cfg_dir):
    """source: invariant a file that is on the box is a real value (an album folder named "Best Of..." is not a placeholder)"""
    album = desk / "Best Of..."
    album.mkdir()
    (album / "song.mp3").write_bytes(b"ID3")
    assert _post(desk, "track=Best Of.../song.mp3")["run"]["args"]["track"] == str(album / "song.mp3")


def test_the_houses_run_line_copied_as_it_is_never_posts(desk, cfg_dir):
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "a brain may copy that literally, so the post-time refusal is the guard")"""
    from xlii.house_view import task_run_line

    pipe = load_stock_pipeline("film")
    line = task_run_line(pipe)
    assert line == "/tasks --durable film name=… brief=… (track=… or length=… or script=… or footage=…)"
    refused, _args = post_refusals(pipe, bind_task_args(pipe.params, ["name=…", "brief=…", "track=…"]),
                                   base=str(desk))
    assert [r.split(" looks", 1)[0] for r in refused] == ["refused: name=…", "refused: track=…", "refused: brief=…"]


def test_a_task_declares_file_and_number_kinds_and_one_of_groups_and_the_maker_keeps_them(tmp_path):
    """source: shape"""
    path = tmp_path / "t.toml"
    path.write_text('name = "t"\none_of = [["a", "b"]]\n[params.a]\nkind = "file"\n[params.b]\nkind = "number"\n'
                    '[[step]]\nrun = "echo {{a}}{{b}}"\n')
    pipe = _read_pipeline_toml(path, "t")
    assert [(p.name, p.kind) for p in pipe.params] == [("a", "file"), ("b", "number")] and pipe.one_of == [["a", "b"]]
    path.write_text(emit_pipeline_toml(pipeline_as_spec(pipe)))
    again = _read_pipeline_toml(path, "t")
    assert [(p.name, p.kind) for p in again.params] == [("a", "file"), ("b", "number")]
    assert again.one_of == [["a", "b"]]
    from xlii.tasks.model import TaskParseError

    for bad, why in (('[params.a]\nkind = "path"\n', "kind must be one of"),
                     ('one_of = [["a", "c"]]\n[params.a]\n[params.c2]\n', "names no declared param"),
                     ('one_of = [["a", "b"]]\n[params.a]\nrequired = true\n[params.b]\n', "is optional")):
        path.write_text(f'name = "t"\n{bad}[[step]]\nrun = "echo"\n')
        with pytest.raises(TaskParseError, match=why):
            _read_pipeline_toml(path, "t")


# --------------------------------------------------------------------------- #
#  Fix 2: the cut list of a film with no track
# --------------------------------------------------------------------------- #

def test_a_length_splits_into_even_legal_scenes():
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "length 30 → 3×10 s, length 50 → legal pieces that sum to 50, each within min/max, and a length too short for one legal clip is refused")"""
    assert fc.even_lengths(30) == [10000, 10000, 10000]
    fifty = fc.even_lengths(50)
    assert sum(fifty) == 50000 and all(6000 <= x <= 15000 for x in fifty)
    assert fc.even_lengths(47) == [9000, 9000, 9000, 10000, 10000]     # whole seconds: no render past its scene
    assert fc.even_lengths(6) == [6000] and fc.even_lengths(7.5) == [7500]
    with pytest.raises(ValueError, match="a film of 5 s holds no scene: the shortest is 6 s"):
        fc.even_lengths(5)
    doc = fc.even_cut_list(30)
    assert doc["mode"] == "even" and doc["source"] == "no track" and doc["duration"] == 30.0
    assert [s["label"] for s in doc["segments"]] == ["part 1 of 3", "part 2 of 3", "part 3 of 3"]
    assert doc["segments"][0]["why"] == "the start of the film; even split of 30 s into 3, no track"
    assert fc.read_cut_list(doc) == (30.0, [(0.0, 10.0), (10.0, 20.0), (20.0, 30.0)])
    film.parse_cuts(json.dumps(doc).encode())                              # the film card reads it


@pytest.mark.parametrize("seed", range(4))
def test_any_length_is_covered_exactly_by_legal_scenes_differing_by_one_unit(seed):
    """source: property every length from min to 30 minutes splits into scenes within min..max that sum to it exactly"""
    rng = random.Random(seed)
    for _ in range(300):
        lo = rng.choice([6.0, 5.0, 4.5, 6.25])
        hi = max(2 * lo, rng.choice([15.0, 12.0, 20.0]))
        length = round(rng.uniform(lo, 1800.0), rng.choice([0, 3]))
        pieces = fc.even_lengths(length, lo, hi)
        assert sum(pieces) == round(length * 1000)
        assert all(round(lo * 1000) <= p <= round(hi * 1000) for p in pieces), (length, lo, hi, pieces)
        assert max(pieces) - min(pieces) <= (1000 if length == int(length) and lo == int(lo) and hi == int(hi) else 1)


def test_the_cut_list_script_writes_a_length_cut_list_and_runs_no_program(monkeypatch, tmp_path, capsys):
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "the script gets a mode … that splits N seconds into equal scenes … needs no audio file")"""
    monkeypatch.setattr(cuts_script, "_run", lambda argv: pytest.fail(f"a program ran: {argv}"))
    monkeypatch.setattr(cuts_script.shutil, "which", lambda name, *a, **k: None)
    dest = tmp_path / "cuts.json"
    assert cuts_script.main(["cuts", str(dest), "--length", "30"]) == 0
    assert capsys.readouterr().out.strip() == f"wrote {dest} — even · 3 segments · 30.0 s · no track"
    assert json.loads(dest.read_text()) == fc.even_cut_list(30)
    for argv, why in ((["cuts", str(tmp_path / "a.json"), "--length", "5"], "holds no scene"),
                      (["cuts", str(tmp_path / "song.mp3"), str(tmp_path / "b.json"), "--length", "30"],
                       "give one of the audio, --length, --script or --footage, not the audio and --length"),
                      (["cuts", str(tmp_path / "c.json"), "--length", "30", "--mode", "music"],
                       "--mode music is how a track is heard"),
                      (["cuts", str(tmp_path / "d.json")], "or --footage <folder> for a film with no track"),
                      (["cuts", str(tmp_path / "e.json"), "--length", "1801"], "at most 1800")):
        assert cuts_script.main(argv) != 0
        assert why in capsys.readouterr().err, argv
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cuts.json"]


def test_the_cutlist_card_plays_a_length_with_no_audio_element(monkeypatch, tmp_path):
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "one task where the cuts step's command takes either form"): the unset param's argv element is dropped"""
    ran: list = []
    monkeypatch.setattr(ir.subprocess, "run",
                        lambda argv, **k: ran.append(argv) or subprocess.CompletedProcess(argv, 0, "wrote", ""))
    m = Plugin(id="cutlist").manifest()
    out = tmp_path / ".xlii" / "agents" / "dj" / "film" / "cuts.json"
    code, _b, err = ir.run_instrument_action(m, m.get_action("cuts"),
                                             {"audio": "", "length": "30", "output": str(out)},
                                             desk=str(tmp_path), seat="dj")
    assert (code, err) == (0, "")
    assert ran[-1][4:] == ["cuts", str(out), "--mode", "auto", "--meter", "4",
                           "--length=30", "--seat", "dj", "--desk", str(tmp_path)]


# --------------------------------------------------------------------------- #
#  Fix 2: gather and the pin
# --------------------------------------------------------------------------- #

def _house(tmp_path: Path, doc: dict) -> tuple[Path, Path]:
    desk = tmp_path / "desk"
    home = desk / ".xlii" / "agents" / "house" / "film" / "one"
    home.mkdir(parents=True)
    (home / "cuts.json").write_text(json.dumps(doc))
    return desk, home


def _film(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = film.main(argv)
    return code, out.getvalue().strip(), err.getvalue().strip()


def test_with_no_track_the_pin_says_so_and_every_later_verb_holds_the_job_to_it(tmp_path):
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "with no track, the pin must still cover the cut list … the no-track case explicit in the pin, never a missing file passed as fine")"""
    desk, home = _house(tmp_path, fc.even_cut_list(30))
    base = ["--desk", str(desk), "--name", "one"]
    code, out, err = _film(["gather", *base, f"--cuts={home / 'cuts.json'}"])
    assert code == 0, err
    pin = film.task_output("gather", out)
    sha = film._sha((home / "cuts.json").read_bytes())
    assert pin == f"cuts:{sha},track:none" and out.startswith("no track: each take keeps its own sound")
    assert not (home / "audio").exists()
    code, out, err = _film(["cuts", *base, "--pin", pin])
    assert code == 0 and out.startswith("3 scenes · 30.000 s, no track (each take keeps its own sound)"), err
    folder = desk / ".xlii" / "agents" / "iris" / "film" / "one"
    (folder / "renders").mkdir()
    reply = {"scenes": [{"index": n, "start": 10.0 * (n - 1), "end": 10.0 * n, "duration": 10, "prompt": "p",
                         "refs": []} for n in (1, 2, 3)]}
    sys_stdin = sys.stdin
    sys.stdin = io.StringIO(json.dumps(reply))
    try:
        code, out, err = _film(["scenes", *base, "--pin", pin])
    finally:
        sys.stdin = sys_stdin
    assert code == 0, err
    scenes = film.task_output("scenes", out)
    code, out, err = _film(["check", *base, "--pin", pin, "--scenes", scenes])
    assert code == 0 and "the cut list and the scenes are the ones checked, no track" in out, err
    for rid in ("r1", "r2", "r3"):
        (folder / "renders" / f"{rid}.mp4").write_bytes(MP4)
    code, out, err = _film(["stage", *base, "--pin", pin, "--takes", json.dumps(["r1", "r2", "r3"])])
    assert code == 0, err
    assert film.task_output("stage", out) == "clips"
    assert sorted(p.name for p in (folder / "stitch").iterdir()) == ["cuts.json", "takes.json"]


def test_a_no_track_pin_refuses_a_tampered_cut_list_and_a_track_that_turned_up(tmp_path):
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "the no-track pin and check accept the length cut list and still refuse a tampered one")"""
    desk, home = _house(tmp_path, fc.even_cut_list(30))
    base = ["--desk", str(desk), "--name", "one"]
    _code, out, _err = _film(["gather", *base, f"--cuts={home / 'cuts.json'}"])
    pin = film.task_output("gather", out)
    tampered = fc.even_cut_list(45)
    (home / "cuts.json").unlink()
    (home / "cuts.json").write_text(json.dumps(tampered))
    code, _out, err = _film(["cuts", *base, "--pin", pin])
    assert code != 0 and "the cut list changed since it was checked" in err
    (home / "cuts.json").unlink()
    (home / "cuts.json").write_text(json.dumps(fc.even_cut_list(30)))
    assert _film(["cuts", *base, "--pin", pin])[0] == 0
    (home / "audio").mkdir()
    (home / "audio" / "planted.mp3").write_bytes(b"ID3")
    with pytest.raises(Refusal, match="checked with no track, and the house's audio/ now holds 1 file"):
        film.pinned_track(home, pin)
    with pytest.raises(Refusal, match=r"track:<sha256> \(or track:none\)"):
        film.pinned_track(home, "cuts:abc,track:")


def test_gather_holds_a_track_to_a_heard_cut_list_and_no_track_to_a_length(tmp_path):
    """source: invariant a film is cut to its track, or split from a length — a list of one never runs as the other"""
    desk, home = _house(tmp_path, {**fc.even_cut_list(30), "mode": "music", "source": "song.mp3"})
    base = ["--desk", str(desk), "--name", "one", f"--cuts={home / 'cuts.json'}"]
    code, _out, err = _film(["gather", *base])
    assert code != 0 and "no track was given, and the cut list was cut to one (mode music)" in err
    (home / "cuts.json").unlink()
    (home / "cuts.json").write_text(json.dumps(fc.even_cut_list(30)))
    song = tmp_path / "song.mp3"
    song.write_bytes(b"ID3")
    code, _out, err = _film(["gather", *base, f"--track={song}"])
    assert code != 0 and "the cut list is a film with no track (mode even)" in err
    assert not (home / "audio").exists()


# --------------------------------------------------------------------------- #
#  Fix 2: the stitch with each take's own sound
# --------------------------------------------------------------------------- #

def _plan(slots: list[int], xfade: int = 0, fps: int = 24) -> fs.Plan:
    bounds = [0]
    for s in slots:
        bounds.append(bounds[-1] + s)
    keep = tuple(s + xfade if i < len(slots) - 1 else s for i, s in enumerate(slots))
    return fs.Plan(fps=Fraction(fps), width=640, height=360, bounds=tuple(bounds), keep=keep, xfade=xfade,
                   total=bounds[-1], drift_ms=0.0)


def _pcm(samples: list[int]) -> bytes:
    """Stereo: every sample on both channels."""
    a = array.array("h", [v for s in samples for v in (s, s)])
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


def _mixed(pieces: list[bytes], plan: fs.Plan) -> list[int]:
    layout, total = fs.sound_layout(plan)
    chunks: list[bytes] = []
    assert fs.mix_sound(iter(pieces), layout, total, chunks.append) == total
    a = array.array("h")
    a.frombytes(b"".join(chunks))
    if sys.byteorder == "big":
        a.byteswap()
    assert len(a) == 2 * total
    return list(a[::2])


def test_each_clips_own_sound_fills_its_slot_exactly_and_a_soundless_clip_is_silence():
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "the film keeps each clip's OWN sound … if a clip has no audio stream, use silence for that span, so the film has one continuous audio track")"""
    plan = _plan([24, 48, 24])                                 # 1 s, 2 s, 1 s at 24 fps
    layout, total = fs.sound_layout(plan)
    assert layout == [(0, 48000, 0), (48000, 144000, 0), (144000, 192000, 0)] and total == 192000
    long_first = _pcm([100] * 60000)                           # longer than its slot: cut
    short_last = _pcm([300] * 1000)                            # shorter: padded with silence
    got = _mixed([long_first, b"", short_last], plan)
    assert got[:48000] == [100] * 48000
    assert got[48000:144000] == [0] * 96000                    # no sound of its own: silence there
    assert got[144000:145000] == [300] * 1000 and got[145000:] == [0] * 47000


def test_a_crossfade_mixes_the_sound_only_across_each_cut():
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "keep crossfade working"): the sound fades as the picture does, (k+1)/(m+1) of the incoming one"""
    plan = _plan([24, 24], xfade=6)                            # 0.25 s fades
    layout, total = fs.sound_layout(plan)
    assert layout == [(0, 48000, 12000), (48000, 96000, 0)] and total == 96000
    got = _mixed([_pcm([1000] * 60000), _pcm([-1000] * 48000)], plan)
    assert got[:48000] == [1000] * 48000                       # the first clip alone up to its cut
    fade = got[48000:60000]
    assert fade[0] == round(1000 * (1 - 1 / 12001) - 1000 / 12001) and fade[-1] < -990
    assert all(a >= b for a, b in zip(fade, fade[1:]))         # out under in, falling across the fade
    assert got[60000:] == [-1000] * 36000                      # the second alone after the fade


class _Tools:
    """ffprobe and ffmpeg for a film with no track, no program run: clip 2
    has no sound, the others a constant sample; the encode writes an MP4."""

    def __init__(self, frames: int) -> None:
        self.calls: list[list[str]] = []
        self.frames = frames
        self.final: list[str] = []

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess:
        self.calls.append(list(argv))
        out = ""
        name = os.path.basename(argv[0])
        if name == "ffprobe":
            asked = argv[argv.index("-show_entries") + 1]
            i = int(Path(argv[-1]).stem.split("-")[1]) if Path(argv[-1]).stem.startswith("clip-") else -1
            if asked.startswith("stream=nb_read_packets"):
                out = json.dumps({"streams": [{"nb_read_packets": str(self.frames),
                                               "duration": f"{self.frames / 24:.6f}"}]})
            elif asked == "stream=codec_type,index":
                out = json.dumps({"streams": [] if i == 1 else [{"codec_type": "audio", "index": 1}]})
            else:
                out = json.dumps({"streams": [{"width": 640, "height": 360, "avg_frame_rate": "24/1",
                                               "r_frame_rate": "24/1", "duration": "10.0"}]})
        elif "-encoders" in argv:
            out = " V....D libx264              libx264 H.264\n"
        elif argv[-1].endswith(".raw"):
            Path(argv[-1]).write_bytes(_pcm([7] * 480000))
        return subprocess.CompletedProcess(argv, 0, out, "")

    def pipeline(self, final: list[str], parts: list[list[str]], work: Path, what=None) -> None:
        self.final = list(final)
        with wave.open(final[final.index("wav") + 2], "rb") as w:
            self.sound = (w.getnchannels(), w.getframerate(), w.getnframes())
        Path(final[-1]).write_bytes(MP4 + b"film")


def test_the_stitch_with_no_track_reads_no_track_and_keeps_each_takes_sound(tmp_path, monkeypatch):
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "with no track, the takes are joined end to end and the film keeps each clip's OWN sound")"""
    folder = tmp_path / "desk" / ".xlii" / "agents" / "iris" / "film" / "one"
    (folder / "renders").mkdir(parents=True)
    (folder / "stitch").mkdir()
    for n in (1, 2, 3):
        (folder / "renders" / f"r{n}.mp4").write_bytes(MP4 + str(n).encode())
    (folder / "stitch" / "cuts.json").write_text(json.dumps(fc.even_cut_list(30)))
    tools = _Tools(720)
    monkeypatch.setattr(fs, "_run", tools)
    monkeypatch.setattr(fs, "run_pipeline", tools.pipeline)
    real = shutil.which
    monkeypatch.setattr(fs.shutil, "which",
                        lambda n, *a, **k: f"/usr/bin/{n}" if n in ("ffmpeg", "ffprobe") else real(n, *a, **k))
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = gv.main(["stitch", str(folder), "--desk", str(tmp_path / "desk"), "--audio=clips",
                        "--clips=renders/r1.mp4,renders/r2.mp4,renders/r3.mp4", "--cuts=stitch/cuts.json",
                        "--output", str(folder / "film.mp4")])
    assert code == 0, err.getvalue()
    answer = out.getvalue().strip()
    assert "30.000 s (each clip's own sound, 720 frames)" in answer
    assert "1 with no sound of its own (silence there)" in answer and "drift 0 ms" in answer
    sounds = [c for c in tools.calls if c[-1].endswith(".raw")]
    assert [c[c.index("-i") + 1].rsplit("/", 1)[-1] for c in sounds] == ["clip-000.mp4", "clip-002.mp4"]
    assert all(c[c.index("-map") + 1] == "0:a:0" and c[c.index("-f", c.index("-i")) + 1] == "s16le" for c in sounds)
    assert not [c for c in tools.calls if "-format_whitelist" in c]          # no track probed or decoded
    assert tools.sound == (2, 48000, 1440000)                                # 30 s of sound, stereo 48 kHz
    assert tools.final[tools.final.index("-map", tools.final.index("-map") + 1) + 1] == "1:a:0"
    side = json.loads((folder / ("film.mp4" + fs.SIDECAR)).read_text())
    assert side["sound"] == "clips" and [i[0] for i in side["inputs"]][-1] == "stitch/cuts.json"


def test_a_no_track_film_is_not_kept_for_a_stitch_over_a_track(tmp_path):
    """source: invariant a film stitched with the takes' own sound is never answered for a stitch over a track (the sidecar names the sound)"""
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "film.mp4").write_bytes(MP4)
    digest = {"inputs": [["renders/a.mp4", "x"]], "crossfade": 0.0}
    fs.write_sidecar(folder / "film.mp4", {**digest, "sound": "clips"}, gv._sha256(folder / "film.mp4"), "made")
    assert fs.kept_film(folder, "film.mp4", {**digest, "sound": "clips"}) == "made"
    assert fs.kept_film(folder, "film.mp4", digest) == ""


# --------------------------------------------------------------------------- #
#  live (ffmpeg on PATH; CI has none)
# --------------------------------------------------------------------------- #

def _ff(*args: str) -> None:
    cp = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-n", *args],
                        capture_output=True, text=True, timeout=120)
    assert cp.returncode == 0, cp.stderr


def _levels(path: Path, spans: list[tuple[float, float]]) -> list[float]:
    """The film's sound, mono: the mean absolute sample over each span (seconds)."""
    cp = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0:a:0",
                         "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], capture_output=True, timeout=120)
    assert cp.returncode == 0
    a = array.array("h")
    a.frombytes(cp.stdout[: len(cp.stdout) - len(cp.stdout) % 2])
    if sys.byteorder == "big":
        a.byteswap()
    out = []
    for s, e in spans:
        part = a[int(s * 8000):int(e * 8000)]
        out.append(sum(abs(x) for x in part) / max(1, len(part)))
    return out


def _streams(path: Path) -> list[dict]:
    cp = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json",
                         str(path)], capture_output=True, text=True, timeout=60)
    return json.loads(cp.stdout)["streams"]


@LIVE
@pytest.mark.parametrize("crossfade", ["0", "0.5"])
def test_live_a_film_with_no_track_keeps_each_takes_sound_and_silence_where_one_has_none(tmp_path, crossfade):
    """source: spec proposals/grok-film.md "The post-time check and a film with no music" (2026-10-18 brief: "the stitch with no audio keeps clips' own sound, and silence for a soundless clip")"""
    folder = tmp_path / "desk" / ".xlii" / "agents" / "iris" / "film" / "live"
    (folder / "renders").mkdir(parents=True)
    for name, secs, tone in (("a", 10, 440), ("b", 10, None), ("c", 10, 660)):
        sound = ["-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:duration={secs}"] if tone else []
        _ff("-f", "lavfi", "-i", f"testsrc=s=320x180:r=24:d={secs}", *sound, "-pix_fmt", "yuv420p",
            *(["-c:a", "aac", "-shortest"] if tone else []), str(folder / "renders" / f"{name}.mp4"))
    (folder / "cuts.json").write_text(json.dumps(fc.even_cut_list(30)))       # 3 × 10 s
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = gv.main(["stitch", str(folder), "--desk", str(tmp_path / "desk"), "--audio=clips",
                        "--clips=renders/a.mp4,renders/b.mp4,renders/c.mp4", "--cuts=cuts.json",
                        "--output", str(folder / "film.mp4"), "--crossfade", crossfade])
    assert code == 0, err.getvalue()
    assert "each clip's own sound, 720 frames" in out.getvalue() and "1 with no sound of its own" in out.getvalue()
    streams = _streams(folder / "film.mp4")
    assert [s["codec_type"] for s in streams] == ["video", "audio"]
    video, audio = float(streams[0]["duration"]), float(streams[1]["duration"])
    assert abs(video - 30.0) <= 1 / 24 and abs(audio - video) <= 0.05
    first, silent, last = _levels(folder / "film.mp4", [(0.6, 9.4), (10.6, 19.4), (20.6, 29.4)])
    assert first > 1000 and last > 1000 and silent < 5, (first, silent, last)


def test_the_stitch_line_for_a_film_with_no_track_is_what_stage_answers():
    """source: invariant the film task's stitch step reads stage's answer as its audio= (clips with no track)"""
    assert fs.OWN_SOUND == film.OWN_SOUND == "clips"
    pipe = load_stock_pipeline("film")
    stitch = next(s for s in pipe.steps if s.id == "stitch")
    assert "audio={{steps.stage.output}}" in stitch.body
    assert ir.TASK_VALUE.fullmatch("clips") and ir.TASK_VALUE.fullmatch("cuts:" + "a" * 64 + ",track:none")
