"""The stitch (proposals/grok-film.md G2): the grok-video card's ``stitch``
lays the approved takes end to end over the original audio into ONE new file
in the production folder, each clip cut to its segment of the cut list, the
film as long as the audio. CI has no ffmpeg: the argv is built by pure
functions and spied; a fake runner stands in for the programs; the live
tests run only where ffmpeg is installed. Nothing here reaches x.ai."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import wave
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

import xlii.plugin as plugin_mod
from xlii import film_cuts
from xlii.instrument_scripts import film_stitch as fs
from xlii.instrument_scripts import grok_video as gv

MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64
FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
LIVE = pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg and ffprobe on PATH (CI has none)")


def _cuts(*lengths: float, duration: float | None = None) -> dict:
    segs, t = [], 0.0
    for n in lengths:
        segs.append({"start": round(t, 3), "end": round(t + n, 3), "label": "", "why": ""})
        t += n
    return {"version": 1, "source": "song.mp3", "duration": round(duration if duration is not None else t, 3),
            "mode": "music", "tempo": None, "meter": 4, "segments": segs}


@pytest.fixture
def film(tmp_path):
    """A production folder with three takes, the track and its cut list, the
    way G3 will lay it out."""
    folder = tmp_path / "desk" / ".xlii" / "agents" / "iris" / "film" / "one"
    (folder / "renders").mkdir(parents=True)
    for name in ("a", "b", "c"):
        (folder / "renders" / f"{name}.mp4").write_bytes(MP4 + name.encode())
    (folder / "song.mp3").write_bytes(b"ID3 the owner's track")
    (folder / "cuts.json").write_text(json.dumps(_cuts(2.5, 3, 3)))
    return folder


def _desk(film: Path) -> Path:
    return film.parents[4]


def _run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = gv.main(argv)
    return code, out.getvalue().strip(), err.getvalue().strip()


def _stitch(film: Path, *extra: str, clips: str = "renders/a.mp4,renders/b.mp4,renders/c.mp4",
            output: str = "film.mp4", cuts: str = "cuts.json", audio: str = "song.mp3") -> list[str]:
    argv = ["stitch", str(film), "--desk", str(_desk(film)), f"--audio={audio}", "--output", output]
    if clips:
        argv.append(f"--clips={clips}")
    if cuts:
        argv.append(f"--cuts={cuts}")
    return argv + list(extra)


def _wav(path: Path, seconds: float, rate: int = 8000) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x01\x00" * round(seconds * rate))


def _private(folder: Path) -> list[Path]:
    return [p for p in folder.rglob(".stitch-*")]


class FakeTools:
    """ffprobe and ffmpeg as the stitch asks them, with no program run: every
    argv is kept; a decode writes a WAV of ``audio_s``; the pipeline (the
    chunks and the encode) writes an MP4 (``made``) whose video probes as
    ``packets`` frames (the planned count unless told otherwise)."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.pipelines: list[tuple[list[str], list[list[str]]]] = []
        self.audio_s = 8.5
        self.packets: int | None = None
        self.format_name = "mp3"
        self.sizes = [(640, 360, "24/1", 3.0), (642, 360, "24/1", 3.0), (640, 360, "30/1", 4.0)]
        self.during_encode = None
        self.made = MP4 + b"the film"
        self.x264 = True

    def encodes(self) -> list[list[str]]:
        return [final for final, _parts in self.pipelines]

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess:
        self.calls.append(list(argv))
        out = ""
        if os.path.basename(argv[0]) == "ffprobe":
            asked = argv[argv.index("-show_entries") + 1]
            if asked.startswith("stream=nb_read_packets"):
                frames = self.packets if self.packets is not None else round(Fraction(str(self.audio_s)) * 24)
                out = json.dumps({"streams": [{"nb_read_packets": str(frames), "duration": f"{frames / 24:.6f}"}]})
            elif asked.startswith("stream=codec_type"):
                out = json.dumps({"streams": [{"codec_type": "audio"}],
                                  "format": {"format_name": self.format_name, "duration": str(self.audio_s)}})
            else:
                i = int(Path(argv[-1]).stem.split("-")[1])
                w, h, rate, secs = self.sizes[i % len(self.sizes)]
                out = json.dumps({"streams": [{"width": w, "height": h, "avg_frame_rate": rate, "r_frame_rate": rate,
                                               "duration": str(secs)}], "format": {"duration": str(secs + 1)}})
        elif "-encoders" in argv:
            out = " V....D libx264              libx264 H.264\n" if self.x264 else ""
        elif argv[-1].endswith(".wav"):
            _wav(Path(argv[-1]), self.audio_s)
        return subprocess.CompletedProcess(argv, 0, out, "")

    def pipeline(self, final: list[str], parts: list[list[str]], work: Path, what=None) -> None:
        self.pipelines.append((list(final), [list(p) for p in parts]))
        if self.during_encode:
            self.during_encode()
        Path(final[-1]).write_bytes(self.made)


@pytest.fixture
def tools(monkeypatch):
    fake = FakeTools()
    monkeypatch.setattr(fs, "_run", fake)
    monkeypatch.setattr(fs, "run_pipeline", fake.pipeline)
    real = shutil.which
    monkeypatch.setattr(fs.shutil, "which",
                        lambda name, *a, **k: f"/usr/bin/{name}" if name in ("ffmpeg", "ffprobe") else real(name, *a, **k))
    return fake


def _clip(name: str, w: int = 640, h: int = 360, fps: str = "24/1", secs: float = 3.0) -> fs.Clip:
    return fs.Clip(Path(name), w, h, Fraction(fps), secs)


def _graphs(plan: fs.Plan, size: int | None = None) -> list[str]:
    return [fs.chunk_graph(plan, ch) for ch in fs.chunks(plan, size)]


# --------------------------------------------------------------------------- #
#  the card
# --------------------------------------------------------------------------- #

def test_stitch_is_an_act_on_iris_grok_video_card_that_spends_nothing():
    """source: spec proposals/grok-film.md G2 (the stitch: concat of N clips plus an audio track into a new file)"""
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["grok-video"] == []
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    m = parse_manifest(Plugin(id="grok-video").read_raw())
    st = m.get_action("stitch")
    assert st.risk == "act" and not m.needs_plan(st) and st.timeout > fs.DEADLINE_S
    assert st.params["output"].kind == "dest" and st.params["folder"].kind == "folder"
    assert st.params["crossfade"].kind == "number" and m.transport["limits"]["crossfade"] == fs.CROSSFADE_MAX_S
    assert st.argv[:7] == ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.grok_video", "stitch", "${folder}",
                           "--desk", "${XLII_DESK}"]


def test_iris_charter_names_the_stitch_after_every_scene_is_approved():
    """source: spec proposals/grok-film.md G2 (Iris: the pictures … the stitch)"""
    from xlii.stock_seats import STOCK_SEATS

    assert "stitch the takes with the original audio when every scene is approved" in STOCK_SEATS["iris"].role


def test_the_door_checks_a_proposed_stitch_line_without_reading_a_file():
    """source: invariant a card's check_params reads no file and refuses a line the script would refuse"""
    ok = {"folder": ".xlii/agents/iris/film/one", "clips": "a.mp4", "audio": "song.mp3", "output": "f.mp4"}
    assert gv.check_params("stitch", ok) == ""
    assert "name the clips once" in gv.check_params("stitch", {**ok, "scenes": "s.json"})
    assert "name the clips once" in gv.check_params("stitch", {**ok, "clips": ""})
    assert "crossfade is seconds, 0 (hard cuts) to 2" in gv.check_params("stitch", {**ok, "crossfade": "3"})
    assert "crossfade is seconds" in gv.check_params("stitch", {**ok, "crossfade": "nan"})
    assert "production folder" in gv.check_params("stitch", {**ok, "folder": "/tmp/x"})


# --------------------------------------------------------------------------- #
#  the plan and the graphs, spied
# --------------------------------------------------------------------------- #

def test_n_clips_are_normalised_then_joined_by_the_concat_filter():
    """source: spec proposals/grok-film.md G2 (normalise each clip to one size, rate and pixel format; concat filter)"""
    plan = fs.plan_stitch([_clip("a"), _clip("b", 642), _clip("c", fps="30/1")], 9.0, None)
    (graph,) = _graphs(plan)
    chains = graph.split(";")
    assert len(chains) == 5
    for i in range(3):
        assert chains[i].startswith(f"[{i}:v:0]scale=640:360:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                                    "pad=640:360:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=24/1,format=yuv420p,")
        assert chains[i].endswith(f"setpts=PTS-STARTPTS,fps=24/1,format=yuv420p[v{i}]")
    assert chains[3] == "[v0][v1][v2]concat=n=3:v=1:a=0,setpts=N/(24/1)/TB[cat]"
    assert chains[4] == "[cat]trim=end_frame=216,setpts=PTS-STARTPTS,fps=24/1,format=yuv420p[vout]"   # 9.0 s × 24
    assert "xfade" not in graph


def test_the_first_clip_sets_the_size_rounded_to_even_and_the_rate():
    """source: spec proposals/grok-film.md G2 (take the first clip's resolution and frame rate)"""
    plan = fs.plan_stitch([_clip("a", 853, 481, "30000/1001"), _clip("b")], 6.0, None)
    assert (plan.width, plan.height, plan.fps) == (852, 480, Fraction(30000, 1001))
    assert "fps=30000/1001," in _graphs(plan)[0]


def test_the_rate_is_r_frame_rate_when_the_average_agrees_snapped_to_a_standard_rate():
    """source: live review of feat/grok-film-g2 2026-10-16 (M2: a clip with a short last frame averaged an odd rate)"""
    r = Fraction
    assert fs.film_rate(r(24), r(1903, 80)) == 24                       # avg 23.79: within 1 %, r wins
    assert fs.film_rate(r(24), r(24)) == 24                              # 24 is not snapped to 23.976
    assert fs.film_rate(r(2997, 100), None) == r(30000, 1001)            # 29.97 → NTSC
    assert fs.film_rate(r(90000), r(25)) == 25                           # r out of range: the average
    assert fs.film_rate(r(30), r(675, 26)) == 30                         # a variable-rate take: r is standard
    assert fs.film_rate(r(17), r(30)) == 30                              # they disagree, r is odd: the average
    assert fs.film_rate(r(1000), None) is None
    assert fs.film_rate(r(60), r(30)) == 30                              # they disagree, the average is standard
    assert fs.film_rate(r(25), r(24)) == 24
    assert fs.film_rate(r(12), r(12)) == 12                              # not near a standard rate: as it is


def test_the_audio_is_mapped_from_the_track_and_the_picture_from_the_pipe(tmp_path):
    """source: spec proposals/grok-film.md G2 (-map video from the concat, audio from the track)"""
    plan = fs.plan_stitch([_clip("a"), _clip("b"), _clip("c")], 8.5, [(0, 2.5), (2.5, 5.5), (5.5, 8.5)])
    argv = fs.final_argv("/usr/bin/ffmpeg", plan, tmp_path / "audio.wav", tmp_path / "out.mp4")
    maps = [argv[i + 1] for i, a in enumerate(argv) if a == "-map"]
    assert maps == ["0:v:0", "1:a:0"]                                    # input 1 is the track
    assert [argv[i + 1] for i, a in enumerate(argv) if a == "-i"] == ["pipe:0", str(tmp_path / "audio.wav")]
    i = argv.index("pipe:0")
    assert argv[i - 11:i - 2] == ["-protocol_whitelist", "pipe", "-f", "rawvideo", "-pixel_format", "yuv420p",
                                  "-video_size", "640x360", "-framerate"] and argv[i - 2] == "24/1"
    assert argv[argv.index(str(tmp_path / "audio.wav")) - 2] == "wav"
    assert "-shortest" not in argv and argv[-1] == str(tmp_path / "out.mp4") and argv[argv.index("-pix_fmt") + 1] == "yuv420p"


def test_every_clip_is_trimmed_or_held_to_its_segment_from_cuts_json():
    """source: spec proposals/grok-film.md G2 (each clip trimmed or padded to its segment's length)"""
    segs = [(0.0, 7.645), (7.645, 15.26), (15.26, 30.0)]               # dj's Pendulum list, ms-precise
    clips = [_clip("a", secs=8), _clip("b", secs=8), _clip("c", secs=15)]
    plan = fs.plan_stitch(clips, 30.0, segs)
    assert plan.bounds == (0, 183, 366, 720) and plan.keep == (183, 183, 354)
    assert plan.drift_ms is not None and plan.drift_ms <= 1000 / 24 / 2 + 1e-9       # within half a frame
    (graph,) = _graphs(plan)
    for i, keep in enumerate(plan.keep):                                 # a long clip is cut, a short one held
        assert f"tpad=stop_mode=clone:stop={keep},trim=end_frame={keep},setpts=PTS-STARTPTS,fps=24/1,format=yuv420p[v{i}]" \
            in graph
    held = fs.plan_stitch(clips, 31.0, segs)                             # audio past the list: the last frame held
    assert held.hold == 24 and "[cat]tpad=stop_mode=clone:stop=24,trim=end_frame=744," in _graphs(held)[0]


def test_boundaries_are_counted_from_the_start_so_rounding_never_accumulates():
    """source: property every boundary lands within half a frame of its segment end, however many segments"""
    segs, t = [], 0.0
    for i in range(40):
        n = 6.0 + (i % 7) * 0.333
        segs.append((round(t, 3), round(t + n, 3)))
        t += n
    plan = fs.plan_stitch([_clip(str(i)) for i in range(40)], segs[-1][1], segs)
    assert plan.drift_ms <= 1000 / 24 / 2 + 1e-6
    assert sum(b - a for a, b in zip(plan.bounds, plan.bounds[1:])) == plan.total


def test_clips_are_cut_in_chunks_whose_frames_add_up_to_the_film():
    """source: live review of feat/grok-film-g2 2026-10-16 (H1: 300 clips at 720p in one graph: ffmpeg OOM-killed at 12.9 GB)"""
    segs = [(i * 6.0, (i + 1) * 6.0) for i in range(300)]
    plan = fs.plan_stitch([_clip(str(i), 1280, 720, secs=6) for i in range(300)], 1800.0, segs)
    parts = fs.chunks(plan)
    assert len(parts) == 300 // fs.CHUNK_CLIPS + (300 % fs.CHUNK_CLIPS > 0)
    assert all(p.last - p.first + 1 <= fs.CHUNK_CLIPS for p in parts)
    assert sum(p.frames + p.hold for p in parts) == plan.total == 43200
    argv = fs.chunk_argv("ffmpeg", plan, parts[1], [Path(f"/w/clip-{i:03d}.mp4") for i in range(300)])
    assert argv.count("-i") == fs.CHUNK_CLIPS and argv[-5:] == ["-fps_mode", "passthrough", "-f", "rawvideo",
                                                               "-pix_fmt", "yuv420p", "pipe:1"][-5:]
    short = fs.plan_stitch([_clip(str(i), secs=6) for i in range(20)], 30.0, None)    # the audio ends at clip 5
    cut = fs.chunks(short, 4)
    assert [(c.first, c.last) for c in cut] == [(0, 3), (4, 4)] and sum(c.frames for c in cut) == 720


def test_a_crossfade_mixes_only_the_fades_frames_and_each_scene_starts_on_its_cut():
    """source: spec proposals/grok-film.md G2 (optional crossfade= seconds, 0 = hard cuts)"""
    plan = fs.plan_stitch([_clip("a"), _clip("b"), _clip("c")], 8.5, [(0, 2.5), (2.5, 5.5), (5.5, 8.5)], 0.5)
    assert plan.xfade == 12 and plan.keep == (72, 84, 72)                # a tail of 0.5 s on all but the last
    (graph,) = _graphs(plan)
    fade = ("format=yuva420p,tpad=start=1:start_mode=clone,fade=t=in:alpha=1:nb_frames=13,"
            "trim=start_frame=1,setpts=N/(24/1)/TB,fps=24/1")
    for piece in ("[c0]split=2[c0b][c0t]", "[c0b]trim=end_frame=60,", "[c0t]trim=start_frame=60:end_frame=72,",
                  "[c1]split=3[c1h][c1b][c1t]", f"[c1h]trim=end_frame=12,setpts=PTS-STARTPTS,fps=24/1,format=yuv420p,{fade}[h1]",
                  "[t0][h1]overlay=format=yuv420,", "[c1b]trim=start_frame=12:end_frame=72,",
                  "[c2]split=2[c2h][c2b]", "[t1][h2]overlay=format=yuv420,",
                  "[b0][f1][b1][f2][b2]concat=n=5:v=1:a=0,setpts=N/(24/1)/TB[cat]"):
        assert piece in graph, piece
    assert graph.endswith("[cat]trim=end_frame=204,setpts=PTS-STARTPTS,fps=24/1,format=yuv420p[vout]")
    assert "xfade" not in graph and "blend" not in graph                 # 4:4:4 only / a per-pixel expression
    first, second = _graphs(plan, 1)[:2]                                 # one clip a chunk: the tail is carried in
    assert first.endswith("[b0]trim=end_frame=60,setpts=PTS-STARTPTS,fps=24/1,format=yuv420p[vout]")
    assert "trim=start_frame=60:end_frame=72,setpts" in second.split(";")[0] and second.endswith("[vout]")
    assert "[lead][h0]overlay=format=yuv420," in second and "[f0][b0]concat=n=2" in second
    with pytest.raises(fs.Refusal, match="not longer than the crossfade"):
        fs.plan_stitch([_clip("a"), _clip("b")], 2.0, [(0, 0.4), (0.4, 2.0)], 0.5)


def test_n_the_whitelists_and_a_decoder_cap_on_every_input(tmp_path):
    """source: spec proposals/grok-film.md G2 (ffmpeg with -protocol_whitelist file and -n)"""
    plan = fs.plan_stitch([_clip("a"), _clip("b")], 6.0, None, 0.5)
    clips = [tmp_path / "clip-000.mp4", tmp_path / "clip-001.mp4"]
    chunk = [fs.chunk_argv("ffmpeg", plan, ch, clips) for ch in fs.chunks(plan, 1)]
    decode = fs.decode_argv("ffmpeg", tmp_path / "track.mp3", tmp_path / "x.wav", "mp3")
    final = fs.final_argv("ffmpeg", plan, tmp_path / "x.wav", tmp_path / "o.mp4")
    for cmd in (*chunk, decode, final):
        assert "-n" in cmd and "-y" not in cmd and "-nostdin" in cmd
        for i, a in enumerate(cmd):
            if a == "-i" and cmd[i + 1] != "pipe:0":
                assert "-protocol_whitelist" in cmd[max(0, i - 6):i] and \
                    cmd[cmd.index("-protocol_whitelist", max(0, i - 6)) + 1] == "file", cmd
    for cmd in chunk:                                                    # a clip is read as an MP4, decoder capped
        for i, a in enumerate(cmd):
            if a == "-i":
                assert cmd[i - 10:i] == ["-threads", "2", "-reinit_filter", "0", "-max_pixels", str(fs.MAX_PIXELS),
                                         "-protocol_whitelist", "file", "-f", "mov"]
    assert decode[decode.index("-format_whitelist") + 1] == "mp3,wav,flac,ogg,mov,matroska,aac,aiff,asf,avi"
    assert decode[decode.index("-f") + 1] == "mp3"
    assert decode[decode.index("-ar") + 1] == "48000" and decode[decode.index("-ac") + 1] == "2"


# --------------------------------------------------------------------------- #
#  the verb, with the programs faked
# --------------------------------------------------------------------------- #

def test_the_film_is_written_in_the_private_folder_then_linked_into_place(film, tools):
    """source: spec proposals/grok-film.md G2 (write to a temp file in the folder, then link into place, never replace)"""
    code, out, err = _run(_stitch(film))
    assert code == 0, err
    (encode,) = tools.encodes()
    tmp = Path(encode[-1])
    assert tmp.parent.parent == film and tmp.parent.name.startswith(".stitch-") and tmp.name == "film.mp4"
    assert (film / "film.mp4").read_bytes() == tools.made
    assert _private(film) == []                                          # the private folder is gone
    assert out == ("stitched film.mp4 — 8.500 s (the audio 8.500 s, 204 frames) · 3 clips · 640x360 at 24 fps · "
                   "drift 0 ms vs the cut list")


def test_every_program_reads_the_checked_files_linked_into_the_private_folder(film, tools, monkeypatch):
    """source: live review of feat/grok-film-g2 2026-10-16 (L2: feed ffmpeg links to the checked inodes, never the folder's names)"""
    inodes = {os.stat(film / "renders" / f"{n}.mp4").st_ino for n in "abc"} | {os.stat(film / "song.mp3").st_ino}
    seen: set[int] = set()
    real = tools.__call__

    def spy(argv):
        named = argv[argv.index("-i") + 1] if "-i" in argv else argv[-1] if "-encoders" not in argv else ""
        if named:
            p = Path(named)
            assert p.parent.name.startswith(".stitch-"), argv
            if p.exists():
                seen.add(os.stat(p).st_ino)
        return real(argv)

    monkeypatch.setattr(fs, "_run", spy)
    code, _out, err = _run(_stitch(film))
    assert code == 0, err
    assert inodes <= seen
    (_final, parts), = tools.pipelines
    inputs = [Path(a[i + 1]) for a in parts for i, x in enumerate(a) if x == "-i"]
    assert inputs and all(p.parent.name.startswith(".stitch-") for p in inputs)
    assert all(os.stat(film / "renders" / f"{n}.mp4").st_nlink == 1 for n in "abc")   # the links went with it


def test_a_name_that_appears_during_the_encode_is_never_replaced(film, tools):
    """source: spec proposals/grok-film.md G2 (no input is ever overwritten; the output is a new file)"""
    tools.during_encode = lambda: (film / "film.mp4").write_bytes(b"someone else's")
    code, _out, err = _run(_stitch(film))
    assert code == 1 and "already exists" in err
    assert (film / "film.mp4").read_bytes() == b"someone else's"
    assert _private(film) == []


def test_the_clips_can_come_from_a_scenes_manifest_in_the_folder(film, tools, monkeypatch):
    """source: spec proposals/grok-film.md G2 (a scenes= manifest file in the folder listing them; what G3 will write)"""
    (film / "stitch.json").write_text(json.dumps({"scenes": [{"clip": "renders/c.mp4", "scene": 1},
                                                            {"clip": "renders/a.mp4"}, {"clip": "renders/b.mp4"}]}))
    probed: list[str] = []
    real = tools.__call__

    def spy(argv):
        if "-f" in argv and argv[argv.index("-f") + 1] == "mov" and "-count_packets" not in argv:
            probed.append(Path(argv[-1]).read_bytes()[-1:].decode())
        return real(argv)

    monkeypatch.setattr(fs, "_run", spy)
    code, _out, err = _run(_stitch(film, "--scenes=stitch.json", clips=""))
    assert code == 0, err
    assert probed == ["c", "a", "b"]                                     # in the manifest's order
    assert fs.manifest_names("# the takes\nrenders/a.mp4\n\nrenders/b.mp4\n", as_json=False) == \
        ["renders/a.mp4", "renders/b.mp4"]
    assert fs.manifest_names('["x.mp4", {"clip": "y.mp4"}]', as_json=True) == ["x.mp4", "y.mp4"]
    assert fs.manifest_names('{"clips": ["z.mp4"]}', as_json=True) == ["z.mp4"]


def _refused(film: Path, argv: list[str], why: str, tools: FakeTools) -> None:
    code, _out, err = _run(argv)
    assert code == 1 and why in err, err
    assert tools.calls == [] and tools.pipelines == [], tools.calls      # no program ran
    assert not (film / "film.mp4").exists()


def test_a_clip_outside_the_folder_a_symlink_or_not_an_mp4_is_refused_before_ffmpeg(film, tools, tmp_path):
    """source: spec proposals/grok-film.md G2 (every input inside the folder: realpath, no symlinks; clips checked as MP4)"""
    outside = tmp_path / "x.mp4"
    outside.write_bytes(MP4)
    (film / "renders" / "link.mp4").symlink_to(film / "renders" / "a.mp4")     # points inside: still refused
    (film / "via").symlink_to(film / "renders")
    (film / "renders" / "notes.mp4").write_bytes(b"not a movie")
    for clips, why in ((f"renders/a.mp4,{outside},renders/c.mp4", "outside the production folder"),
                       ("renders/a.mp4,../x.mp4,renders/c.mp4", "outside the production folder"),
                       ("renders/a.mp4,renders/link.mp4,renders/c.mp4", "is a symlink or goes through one"),
                       ("renders/a.mp4,via/b.mp4,renders/c.mp4", "is a symlink or goes through one"),
                       ("renders/a.mp4,renders/notes.mp4,renders/c.mp4", "is not an MP4"),
                       ("renders/a.mp4,renders/nope.mp4,renders/c.mp4", "no such clip")):
        _refused(film, _stitch(film, clips=clips), why, tools)


def test_a_hard_linked_input_is_refused_before_ffmpeg(film, tools, tmp_path):
    """source: live review of feat/grok-film-g2 2026-10-16 (L1: a hard link in the folder to a file outside read that file)"""
    secret = tmp_path / "secret.wav"
    secret.write_bytes(b"RIFF somebody else's")
    os.link(secret, film / "hard.wav")
    _refused(film, _stitch(film, audio="hard.wav"), "is hard-linked elsewhere (2 names)", tools)
    os.link(film / "renders" / "b.mp4", tmp_path / "b-again.mp4")
    _refused(film, _stitch(film), "is hard-linked elsewhere", tools)


def test_a_missing_or_outside_audio_is_refused_before_ffmpeg(film, tools, tmp_path):
    """source: spec proposals/grok-film.md G2 (audio: a file inside the folder; the folder holds everything the film needs)"""
    dj = _desk(film) / ".xlii" / "agents" / "dj" / "film"
    dj.mkdir(parents=True)
    (dj / "song.mp3").write_bytes(b"ID3")
    for audio, why in (("gone.mp3", "no such audio"), (str(dj / "song.mp3"), "outside the production folder"),
                       ("../../../dj/film/song.mp3", "outside the production folder"),
                       ("cuts.json", "not an audio or video file by its name")):
        _refused(film, _stitch(film, audio=audio), why, tools)


def test_an_audio_that_probes_as_a_playlist_or_an_unlisted_format_is_never_decoded(film, tools):
    """source: live review of feat/grok-film-g2 2026-10-16 (M1: an IMF playlist named song.mp3 read a file outside the folder)"""
    for name, why in (("imf", "is a imf list, not a track"), ("hls", "is a hls list, not a track"),
                      ("mpegts", "a track is one of mp3, wav")):
        tools.format_name, tools.calls = name, []
        code, _out, err = _run(_stitch(film))
        assert code == 1 and why in err, err
        assert not any(c[-1].endswith(".wav") for c in tools.calls) and tools.pipelines == []
        (probe,) = [c for c in tools.calls if os.path.basename(c[0]) == "ffprobe"]
        assert probe[probe.index("-format_whitelist") + 1] == "mp3,wav,flac,ogg,mov,matroska,aac,aiff,asf,avi"
    tools.format_name = "mov,mp4,m4a,3gp,3g2,mj2"
    code, _out, err = _run(_stitch(film))
    assert code == 0, err
    (decode,) = [c for c in tools.calls if c[-1].endswith(".wav")]
    assert decode[decode.index("-f") + 1] == "mov"                      # read as what it probed as, nothing else


def test_an_existing_output_or_one_outside_the_folder_is_refused_before_ffmpeg(film, tools, tmp_path):
    """source: spec proposals/grok-film.md G2 (output: a new .mp4 in the folder; no input is ever overwritten)"""
    (film / "film.mp4").write_bytes(b"an earlier cut")
    code, _out, err = _run(_stitch(film))
    assert code == 1 and "already exists" in err and tools.calls == []
    assert (film / "film.mp4").read_bytes() == b"an earlier cut"
    (film / "film.mp4").unlink()
    for output, why in (("renders/a.mp4", "never writes over the input"), (str(tmp_path / "f.mp4"), "outside"),
                        ("film.mov", "a new .mp4"), ("nowhere/film.mp4", "no such folder")):
        _refused(film, _stitch(film, output=output), why, tools)


def test_a_stitch_run_again_keeps_the_film_it_made_from_the_same_inputs(film, tools):
    """source: live review of feat/grok-film-g3, 2026-10-16 (M2: a stitch killed between its publish and the job's checkpoint ran again and refused its own film; a sidecar of the inputs' hashes lets it keep that film)"""
    code, out, err = _run(_stitch(film))
    assert code == 0, err
    side = json.loads((film / "film.mp4.stitch.json").read_text())
    assert [n for n, _sha in side["inputs"]] == ["renders/a.mp4", "renders/b.mp4", "renders/c.mp4", "song.mp3",
                                                  "cuts.json"]
    assert side["answer"] == out and side["crossfade"] == 0.0
    calls = len(tools.calls)
    assert _run(_stitch(film)) == (0, out, "")                          # kept, nothing run again
    assert len(tools.calls) == calls
    code, _o, err = _run(_stitch(film, "--crossfade", "0.5"))         # another stitch of the same takes
    assert code == 1 and "already exists" in err
    (film / "renders" / "b.mp4").unlink()
    (film / "renders" / "b.mp4").write_bytes(MP4 + b"another take")
    code, _o, err = _run(_stitch(film))
    assert code == 1 and "already exists" in err
    assert (film / "film.mp4").read_bytes() == tools.made


def test_a_clip_count_that_is_not_the_cut_lists_is_refused_before_ffmpeg(film, tools):
    """source: spec proposals/grok-film.md G2 (each clip trimmed or padded to its segment's length)"""
    _refused(film, _stitch(film, clips="renders/a.mp4,renders/b.mp4"), "2 clips for 3 segments", tools)
    (film / "gappy.json").write_text(json.dumps({**_cuts(2.5, 3, 3), "segments": [
        {"start": 0, "end": 2.5}, {"start": 3.0, "end": 5.5}, {"start": 5.5, "end": 8.5}]}))
    _refused(film, _stitch(film, cuts="gappy.json"), "not where the one before it ends", tools)


def test_a_cut_list_that_is_not_one_this_reads_is_a_refusal_not_a_crash(film, tools):
    """source: live review of feat/grok-film-g2 2026-10-16 (L5: deep nesting, a 5000-digit number, version true)"""
    docs = {"deep.json": ("[" * 100000 + "]" * 100000, "not JSON this reads"),
            "digits.json": ('{"version":1,"duration":' + "1" * 5000 + ',"segments":[]}', "not JSON this reads"),
            "big.json": ('{"version":1,"duration":1' + "0" * 400 + ',"segments":[{"start":0,"end":4}]}',
                         "duration is not a number of seconds"),
            "true.json": (json.dumps({**_cuts(2.5, 3, 3), "version": True}), "version 'True'"),
            "float.json": (json.dumps({**_cuts(2.5, 3, 3), "version": 1.0}), "version '1.0'")}
    for name, (text, why) in docs.items():
        (film / name).write_text(text)
        _refused(film, _stitch(film, cuts=name), why, tools)


def test_a_manifest_outside_the_folder_or_naming_a_clip_outside_is_refused(film, tools, tmp_path):
    """source: spec proposals/grok-film.md G2 (a manifest naming a file outside the folder is refused)"""
    (tmp_path / "stitch.txt").write_text("renders/a.mp4\n")
    _refused(film, _stitch(film, f"--scenes={tmp_path / 'stitch.txt'}", clips=""), "outside the production folder",
             tools)
    (film / "stitch.txt").write_text(f"renders/a.mp4\n{tmp_path / 'x.mp4'}\nrenders/c.mp4\n")
    _refused(film, _stitch(film, "--scenes=stitch.txt", clips=""), "outside the production folder", tools)
    _refused(film, _stitch(film, "--scenes=stitch.txt"), "name the clips once", tools)


def test_too_little_free_space_is_refused_before_anything_is_decoded(film, tools, monkeypatch):
    """source: live review of feat/grok-film-g2 2026-10-16 (H1: mind disk space in .stitch-*; refuse with a clear message)"""
    monkeypatch.setattr(fs.shutil, "disk_usage", lambda p: SimpleNamespace(total=10 << 30, used=10 << 30, free=100 << 20))
    code, _out, err = _run(_stitch(film))
    assert code == 1 and "the stitch needs about" in err and "GB is free there" in err
    assert not any(c[-1].endswith(".wav") for c in tools.calls) and _private(film) == []
    assert fs.space_needed(1800, (1280, 720, Fraction(24))) < 6 << 30


def test_a_cut_list_of_another_track_is_refused_and_nothing_is_left(film, tools):
    """source: invariant a cut list is for the track it was cut from: its duration is the decoded length"""
    tools.audio_s = 9.5
    code, _out, err = _run(_stitch(film))
    assert code == 1 and "a cut list of another track" in err and tools.pipelines == []
    assert _private(film) == [] and not (film / "film.mp4").exists()


def test_a_film_that_is_not_exactly_the_planned_frames_is_not_published(film, tools):
    """source: live review of feat/grok-film-g2 2026-10-16 (M4: count the video's frames, not the container's length)"""
    tools.packets = 203
    code, _out, err = _run(_stitch(film))
    assert code == 1 and "came out 203 frames" in err and "not the audio's 204" in err
    assert not (film / "film.mp4").exists() and _private(film) == []
    (probe,) = [c for c in tools.calls if "-count_packets" in c]
    assert probe[probe.index("-select_streams") + 1] == "v:0"


def test_without_a_cut_list_a_clip_is_as_long_as_its_picture_not_its_file(monkeypatch):
    """source: live review of feat/grok-film-g2 2026-10-16 (M5: a take with 6 s of audio over 3 s of picture)"""
    answer = {"streams": [{"width": 320, "height": 180, "avg_frame_rate": "24/1", "r_frame_rate": "24/1",
                           "duration": "3.000000"}], "format": {"duration": "6.000000"}}
    monkeypatch.setattr(fs, "_run", lambda argv: subprocess.CompletedProcess(argv, 0, json.dumps(answer), ""))
    assert fs.probe_clip("ffprobe", Path("/w/clip-000.mp4"), "a.mp4").duration == 3.0
    del answer["streams"][0]["duration"]
    answer["streams"][0]["nb_frames"] = "60"
    assert fs.probe_clip("ffprobe", Path("/w/clip-000.mp4"), "a.mp4").duration == 2.5


def test_read_cut_list_takes_g0s_shape_and_names_what_is_wrong():
    """source: spec proposals/grok-film.md G0 (cuts.json {version, source, duration, mode, tempo, meter, segments})"""
    doc = film_cuts.cut_list("s.mp3", 13.0, "music", [{"start": 0.0, "end": 6.5, "label": "", "why": ""},
                                                      {"start": 6.5, "end": 13.0, "label": "", "why": ""}])
    assert film_cuts.read_cut_list(doc) == (13.0, [(0.0, 6.5), (6.5, 13.0)])
    for bad, why in (({**doc, "version": 2}, "version '2'"), ({**doc, "duration": 14.0}, "not at the duration"),
                     ({**doc, "segments": []}, "no segments"), ({**doc, "duration": "13"}, "not a number"),
                     ({**doc, "segments": [{"start": 0.0, "end": 0.0}]}, "not after its start"), ([], "not a JSON object"),
                     ({**doc, "version": True}, "version 'True'"), ({**doc, "duration": 10 ** 400}, "not a number")):
        with pytest.raises(ValueError, match=why):
            film_cuts.read_cut_list(bad)


def test_the_door_plays_stitch_for_iris_and_drops_the_unset_params(monkeypatch, film, tools):
    """source: spec proposals/grok-film.md G2 (Iris owns the film and its folder: plan false, act)"""
    import xlii.instrument_run as ir
    from xlii.plugin import Plugin
    from xlii.plugin_call import invoke_action

    real = subprocess.run
    seen: list[list[str]] = []

    def run(argv, **kw):
        if list(argv[1:4]) == ["-P", "-m", "xlii.instrument_scripts.grok_video"]:
            seen.append(list(argv))
            code, out, err = _run(list(argv[4:]))
            return subprocess.CompletedProcess(argv, code, out, err)
        return real(argv, **kw)

    monkeypatch.setattr(ir.subprocess, "run", run)
    params = {"folder": ".xlii/agents/iris/film/one", "clips": "renders/a.mp4,renders/b.mp4,renders/c.mp4",
              "audio": "song.mp3", "output": ".xlii/agents/iris/film/one/film.mp4"}
    res = invoke_action("grok-video", Plugin(id="grok-video").read_raw(), "stitch", params, seat="iris",
                        desk=str(_desk(film)))
    assert res.ok, res.error
    (argv,) = seen
    assert not any(a.startswith(("--cuts=", "--scenes=")) for a in argv) and "--crossfade" in argv
    assert (film / "film.mp4").read_bytes() == tools.made


# --------------------------------------------------------------------------- #
#  signals — real processes, fake programs
# --------------------------------------------------------------------------- #

def _fake_programs(tmp_path: Path) -> tuple[Path, Path]:
    """ffprobe and ffmpeg as scripts on PATH: a chunk and the encode each
    write their pid and wait (the encode reads its pipe first)."""
    bin_dir, pids = tmp_path / "bin", tmp_path / "pids"
    bin_dir.mkdir()
    pids.mkdir()
    (bin_dir / "ffprobe").write_text(f"""#!{sys.executable}
import json, sys
a = sys.argv
asked = a[a.index("-show_entries") + 1]
if asked.startswith("stream=codec_type"):
    print(json.dumps({{"streams": [{{"codec_type": "audio"}}], "format": {{"format_name": "mp3"}}}}))
else:
    print(json.dumps({{"streams": [{{"width": 640, "height": 360, "avg_frame_rate": "24/1", "duration": "3.0"}}],
                      "format": {{"duration": "3.0"}}}}))
""")
    (bin_dir / "ffmpeg").write_text(f"""#!{sys.executable}
import os, sys, time, wave
out = sys.argv[-1]
if "-encoders" in sys.argv:
    sys.exit(0)
if out.endswith(".wav"):
    with wave.open(out, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b"\\x01\\x00" * 68000)
    sys.exit(0)
role = "chunk" if out == "pipe:1" else "encode"
open(os.path.join({str(pids)!r}, role), "w").write(str(os.getpid()))
time.sleep(120)
""")
    for p in bin_dir.iterdir():
        p.chmod(0o755)
    return bin_dir, pids


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    with contextlib.suppress(OSError):
        with open(f"/proc/{pid}/status") as fh:
            if "State:\tZ" in fh.read():
                return False
    return True


@pytest.mark.parametrize("sig", ["SIGTERM", "SIGHUP", "SIGKILL"])
def test_a_signal_kills_every_ffmpeg_and_removes_the_private_folder(film, tmp_path, sig, monkeypatch):
    """source: spec proposals/grok-film.md G2 (children in a process group; the temp dir cleaned on SIGTERM)"""
    if sig == "SIGKILL" and not sys.platform.startswith("linux"):
        pytest.skip("PR_SET_PDEATHSIG is Linux's")
    bin_dir, pids = _fake_programs(tmp_path)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}
    argv = [sys.executable, "-P", "-m", "xlii.instrument_scripts.grok_video", *_stitch(film)]
    child = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 60
        while not all((pids / r).exists() and (pids / r).read_text() for r in ("chunk", "encode")):
            assert child.poll() is None and time.monotonic() < deadline, child.communicate()
            time.sleep(0.05)
        assert _private(film)                                            # mid-encode: the private folder
        ran = [int((pids / r).read_text()) for r in ("chunk", "encode")]
        child.send_signal(getattr(signal, sig))
        child.communicate(timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
    assert child.returncode != 0 and not (film / "film.mp4").exists()
    deadline = time.monotonic() + 10
    while any(_alive(p) for p in ran) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not any(_alive(p) for p in ran)                               # no ffmpeg outlives the stitch
    if sig != "SIGKILL":                                                 # a SIGKILL leaves no time to tidy
        assert _private(film) == []
        return
    (left,) = _private(film)                                             # its links make every input look shared
    assert left.name.startswith(f".stitch-{child.pid}-") and os.stat(film / "renders" / "a.mp4").st_nlink == 2
    fake = FakeTools()                                                   # the next stitch sweeps it and goes on
    monkeypatch.setattr(fs, "_run", fake)
    monkeypatch.setattr(fs, "run_pipeline", fake.pipeline)
    real = shutil.which
    monkeypatch.setattr(fs.shutil, "which", lambda n, *a, **k: f"/usr/bin/{n}" if n in ("ffmpeg", "ffprobe") else real(n))
    code, _out, err = _run(_stitch(film))
    assert code == 0, err
    assert _private(film) == [] and (film / "film.mp4").read_bytes() == fake.made


def _stamped(film: Path, pid: int, started: str | None) -> Path:
    d = film / f".stitch-{pid}-abc123"
    d.mkdir()
    if started is not None:
        (d / fs.STAMP).write_text(f"{pid} {started}\n")
    os.link(film / "renders" / "a.mp4", d / "clip-000.mp4")              # what a stitch's links look like
    return d


def test_a_stitch_running_in_the_folder_is_named_before_any_input_is_checked(film, tools):
    """source: live review of feat/grok-film-g2 2026-10-16 (re-review M2: a concurrent stitch read as "hard-linked elsewhere")"""
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        d = _stamped(film, other.pid, fs._started(other.pid))
        _refused(film, _stitch(film), f"another stitch is running in this folder (pid {other.pid})", tools)
        assert d.exists()
    finally:
        other.kill()
        other.wait()


def test_a_dead_stitchs_private_folder_is_swept_a_reused_pid_too(film, tools):
    """source: live review of feat/grok-film-g2 2026-10-16 (re-review M2: a SIGKILL leftover failed every later stitch)"""
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    _stamped(film, gone.pid, "1")                                         # a dead pid
    (film / "renders" / ".stitch-xyz").mkdir()                            # the build before pids were named
    reused = film / f".stitch-{os.getppid()}-zz9"                       # a live pid that started at another time
    reused.mkdir()
    (reused / fs.STAMP).write_text(f"{os.getppid()} 1\n")
    code, _out, err = _run(_stitch(film))
    assert code == 0, err
    assert _private(film) == [] and os.stat(film / "renders" / "a.mp4").st_nlink == 1


def test_the_private_folder_names_its_stitch_and_when_it_started(film, tools):
    """source: live review of feat/grok-film-g2 2026-10-16 (re-review M2: .stitch-<pid>-<rand> with a stamp)"""
    seen: list[tuple[str, str]] = []
    tools.during_encode = lambda: seen.extend((p.name, (p / fs.STAMP).read_text()) for p in _private(film))
    code, _out, err = _run(_stitch(film))
    assert code == 0, err
    ((name, stamp),) = seen
    assert name.startswith(f".stitch-{os.getpid()}-") and stamp.split() == [str(os.getpid()), fs._started(os.getpid())]


def test_a_copy_where_a_link_fails_needs_room_and_a_full_disk_is_a_refusal(tmp_path, monkeypatch):
    """source: live review of feat/grok-film-g2 2026-10-16 (re-review L3: free space before the EXDEV copy; ENOSPC plainly)"""
    import errno

    src = tmp_path / "a.mp4"
    src.write_bytes(MP4)
    work = tmp_path / "work"
    work.mkdir()

    def exdev(*a, **k):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(fs.os, "link", exdev)
    assert fs.take(work, src, os.stat(src), "c.mp4").read_bytes() == MP4      # copied
    monkeypatch.setattr(fs.shutil, "disk_usage", lambda p: SimpleNamespace(total=1, used=1, free=1 << 20))
    with pytest.raises(fs.Refusal, match="copying them needs about"):
        fs.take(work, src, os.stat(src), "d.mp4", room=10 << 30)
    monkeypatch.setattr(fs.shutil, "disk_usage", lambda p: SimpleNamespace(total=1, used=1, free=100 << 30))

    def full(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(fs.shutil, "copyfileobj", full)
    with pytest.raises(fs.Refusal, match="the disk filled while copying a.mp4"):
        fs.take(work, src, os.stat(src), "e.mp4")


def test_a_child_whose_parent_died_before_the_death_signal_was_armed_exits(monkeypatch):
    """source: live review of feat/grok-film-g2 2026-10-16 (re-review L4: check getppid after PR_SET_PDEATHSIG)"""
    armed: list[tuple] = []
    monkeypatch.setattr(fs, "_prctl", lambda *a: armed.append(a) or 0)
    setup = fs._child_setup()
    if setup is None:
        pytest.skip("PR_SET_PDEATHSIG is Linux's")
    monkeypatch.setattr(fs.os, "getppid", lambda: 1)

    def exit_(code):
        raise SystemExit(code)

    monkeypatch.setattr(fs.os, "_exit", exit_)
    with pytest.raises(SystemExit) as e:
        setup()
    assert e.value.code == 1 and armed == [(1, int(signal.SIGKILL))]


def test_4k_clips_are_taken_and_cut_one_at_a_time():
    """source: live review of feat/grok-film-g2 2026-10-16 (re-review L2: cover 3840x2160, the owner's own footage)"""
    assert fs.MAX_PIXELS >= 4096 * 2160
    assert fs.chunk_size([_clip("a", 1280, 720)]) == 8 and fs.chunk_size([_clip("a", 1920, 1080)]) == 3
    assert fs.chunk_size([_clip("a", 1280, 720), _clip("b", 3840, 2160)]) == 1


# --------------------------------------------------------------------------- #
#  live (ffmpeg on PATH; CI has none)
# --------------------------------------------------------------------------- #

def _ff(*args: str) -> None:
    cp = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-n", *args],
                        capture_output=True, text=True, timeout=120)
    assert cp.returncode == 0, cp.stderr


def _video(path: Path) -> tuple[int, float, str]:
    """The film's video: frames decoded, the stream's length, its pixel format."""
    cp = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                         "stream=nb_read_frames,duration,pix_fmt", "-of", "json", str(path)],
                        capture_output=True, text=True, timeout=120)
    s = json.loads(cp.stdout)["streams"][0]
    return int(s["nb_read_frames"]), float(s["duration"]), s["pix_fmt"]


def _corner_colours(path: Path) -> list[int]:
    """The film frame by frame: which of red, green, blue its top-left corner is."""
    cp = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0:v:0",
                         "-vf", "crop=24:24:4:4,scale=1:1", "-fps_mode", "passthrough", "-f", "rawvideo",
                         "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=120)
    assert cp.returncode == 0
    px = cp.stdout
    return [max(range(3), key=lambda c: px[i + c]) for i in range(0, len(px) - 2, 3)]


def _hashes(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.fixture
def live_film(tmp_path):
    """Three testsrc takes at slightly different sizes, rates and lengths
    (2/3/4 s), each marked in its corner by a colour, an 8.5 s sine track and a
    cut list of 2.5/3/3 s."""
    folder = tmp_path / "desk" / ".xlii" / "agents" / "iris" / "film" / "live"
    (folder / "renders").mkdir(parents=True)
    for name, size, rate, secs, colour in (("a", "640x360", 24, 2, "red"), ("b", "642x360", 24, 3, "lime"),
                                           ("c", "640x360", 30, 4, "blue")):
        _ff("-f", "lavfi", "-i", f"testsrc=s={size}:r={rate}:d={secs},drawbox=x=0:y=0:w=48:h=48:c={colour}:t=fill",
            "-pix_fmt", "yuv420p", str(folder / "renders" / f"{name}.mp4"))
    _ff("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8.5", str(folder / "song.wav"))
    (folder / "cuts.json").write_text(json.dumps(_cuts(2.5, 3, 3)))
    return folder


@LIVE
def test_live_three_takes_and_a_track_give_one_film_the_length_of_the_audio(live_film):
    """source: spec proposals/grok-film.md G2 gate "three fake clips and a track give one file whose length equals the audio's; no input is ever overwritten" """
    before = _hashes(live_film)
    code, out, err = _run(_stitch(live_film, audio="song.wav"))
    assert code == 0, err
    film = live_film / "film.mp4"
    frames, seconds, pix = _video(film)
    assert frames == 204 and abs(seconds - 8.5) <= 1 / 24 and pix == "yuv420p"     # 8.5 s at 24 fps, exactly
    colours = _corner_colours(film)
    assert len(colours) == 204
    cuts = [i for i in range(1, len(colours)) if colours[i] != colours[i - 1]]
    assert colours[0] == 0 and cuts == [60, 132], cuts                   # red, green, blue on 2.5 s and 5.5 s
    assert "drift 0 ms vs the cut list" in out
    after = _hashes(live_film)
    # no input changed; the film and its sidecar (what it was stitched from, G3 review M2) are new
    assert {k: v for k, v in after.items() if k not in ("film.mp4", "film.mp4" + fs.SIDECAR)} == before
    assert _private(live_film) == []


@LIVE
def test_live_hard_cuts_and_a_half_second_crossfade_both_make_a_valid_film(live_film):
    """source: spec proposals/grok-film.md G2 (crossfade 0 vs 0.5 produce valid files)"""
    for xf, name in (("0", "hard.mp4"), ("0.5", "soft.mp4")):
        code, _out, err = _run(_stitch(live_film, "--crossfade", xf, output=name, audio="song.wav"))
        assert code == 0, err
        frames, seconds, pix = _video(live_film / name)
        assert frames == 204 and abs(seconds - 8.5) <= 1 / 24 and pix == "yuv420p"
        cp = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
                             "-of", "json", str(live_film / name)], capture_output=True, text=True, timeout=60)
        streams = json.loads(cp.stdout)["streams"]
        assert [s["codec_type"] for s in streams] == ["video", "audio"]
        assert (streams[0]["width"], streams[0]["height"]) == (640, 360)
    assert (live_film / "hard.mp4").read_bytes() != (live_film / "soft.mp4").read_bytes()


def _chroma_psnr(film: Path, clip: Path, frames: int) -> float:
    """The PSNR of the film's U and V planes against the first clip's, over
    its first *frames* (before any cut)."""
    cp = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(film), "-i", str(clip), "-filter_complex",
                         f"[0:v]trim=end_frame={frames}[a];[1:v]trim=end_frame={frames}[b];[a][b]psnr",
                         "-f", "null", "-"], capture_output=True, text=True, timeout=120)
    line = [ln for ln in cp.stderr.splitlines() if "PSNR" in ln][-1]
    vals = dict(kv.split(":") for kv in line.split("PSNR", 1)[1].split() if ":" in kv)
    return min(float(vals["u"]), float(vals["v"]))


@LIVE
def test_live_a_crossfade_keeps_the_picture_yuv420p_no_chroma_round_trip(tmp_path):
    """source: live review of feat/grok-film-g2 2026-10-16 (M3: xfade negotiated another format; keep the graph yuv420p)"""
    folder = tmp_path / "desk" / ".xlii" / "agents" / "iris" / "film" / "c"
    (folder / "renders").mkdir(parents=True)
    for i in range(3):
        _ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=3", "-c:v", "libx264", "-crf", "12",
            "-pix_fmt", "yuv420p", str(folder / "renders" / f"{i}.mp4"))
    _ff("-f", "lavfi", "-i", "sine=duration=8.5", str(folder / "song.wav"))
    (folder / "cuts.json").write_text(json.dumps(_cuts(2.5, 3, 3)))
    psnr = {}
    for xf, name in (("0", "hard.mp4"), ("0.5", "soft.mp4")):
        code, _out, err = _run(_stitch(folder, "--crossfade", xf, output=name, audio="song.wav",
                                       clips="renders/0.mp4,renders/1.mp4,renders/2.mp4"))
        assert code == 0, err
        psnr[xf] = _chroma_psnr(folder / name, folder / "renders" / "0.mp4", 48)
    assert psnr["0.5"] >= psnr["0"] - 0.5, psnr                          # the fade costs the chroma nothing


@LIVE
def test_live_the_chunks_make_the_same_frames_whatever_their_size(live_film, tmp_path):
    """source: invariant cutting the film in chunks (the tail carried across a chunk's edge) changes no frame"""
    clips = [live_film / "renders" / f"{n}.mp4" for n in "abc"]
    infos = [fs.probe_clip("ffprobe", c, c.name) for c in clips]
    for xf in (0, 0.5):
        plan = fs.plan_stitch(infos, 8.5, [(0, 2.5), (2.5, 5.5), (5.5, 8.5)], xf)
        raw = {}
        for size in (1, 2, 8):
            data = b""
            for ch in fs.chunks(plan, size):
                cp = subprocess.run(fs.chunk_argv("ffmpeg", plan, ch, clips), capture_output=True, timeout=120)
                assert cp.returncode == 0, cp.stderr[-400:]
                data += cp.stdout
            raw[size] = data
        assert len(raw[8]) == 204 * 640 * 360 * 3 // 2
        assert raw[1] == raw[2] == raw[8], xf


@LIVE
@pytest.mark.parametrize("shape", ["one-frame fade", "one-frame scene", "scene of fade + 1"])
def test_live_a_one_frame_piece_keeps_its_frame_whatever_the_chunk_size(tmp_path, shape):
    """source: live review of feat/grok-film-g2 2026-10-16 (re-review M1: a 1-frame piece lost its frame in a chunk's concat)"""
    folder = tmp_path / "c"
    folder.mkdir()
    clips = []
    for i, c in enumerate(("red", "lime", "blue", "yellow")):
        clips.append(folder / f"{i}.mp4")
        _ff("-f", "lavfi", "-i", f"testsrc2=s=160x90:r=24:d=3,drawbox=w=16:h=16:c={c}:t=fill", "-pix_fmt", "yuv420p",
            str(clips[-1]))
    infos = [fs.probe_clip("ffprobe", c, c.name) for c in clips]
    segs, xf = {"one-frame fade": ([(0, 1.5), (1.5, 3.0), (3.0, 4.5), (4.5, 6.0)], 1 / 24),
                "one-frame scene": ([(0, 2.0), (2.0, 2.042), (2.042, 3.042), (3.042, 6.0)], 0),
                "scene of fade + 1": ([(0, 2.0), (2.0, 2.542), (2.542, 4.042), (4.042, 6.0)], 0.5)}[shape]
    plan = fs.plan_stitch(infos, 6.0, segs, xf)
    raw = {}
    for size in (1, 2, 8):
        data = b""
        for ch in fs.chunks(plan, size):
            cp = subprocess.run(fs.chunk_argv("ffmpeg", plan, ch, clips), capture_output=True, timeout=120)
            assert cp.returncode == 0, cp.stderr[-400:]
            data += cp.stdout
        raw[size] = data
    assert len(raw[8]) == 144 * 160 * 90 * 3 // 2
    assert raw[1] == raw[2] == raw[8]


@LIVE
def test_live_the_fade_is_the_mix_it_says_frame_by_frame(tmp_path):
    """source: live review of feat/grok-film-g2 2026-10-16 (re-review M3: the alpha fade keeps the weights (n+1)/(d+1))"""
    folder = tmp_path / "c"
    folder.mkdir()
    clips = [folder / "a.mp4", folder / "b.mp4"]
    for p, c in zip(clips, ("red", "blue")):
        _ff("-f", "lavfi", "-i", f"color={c}:s=64x64:r=24:d=3", "-pix_fmt", "yuv420p", str(p))
    infos = [fs.probe_clip("ffprobe", c, c.name) for c in clips]
    plan = fs.plan_stitch(infos, 4.0, [(0, 2.0), (2.0, 4.0)], 0.5)
    (ch,) = fs.chunks(plan)
    argv = fs.chunk_argv("ffmpeg", plan, ch, clips)
    graph = argv[argv.index("-filter_complex") + 1] + ",scale=1:1,format=rgb24[rgb]"
    argv[argv.index("-filter_complex") + 1] = graph.replace("[vout],scale", ",scale")
    argv[argv.index("[vout]")] = "[rgb]"
    argv[argv.index("yuv420p", argv.index("rawvideo"))] = "rgb24"
    cp = subprocess.run(argv, capture_output=True, timeout=60)
    assert cp.returncode == 0, cp.stderr[-400:]
    px = cp.stdout
    blue = [px[i * 3 + 2] for i in range(len(px) // 3)]
    assert len(blue) == 96 and blue[47] < 3 and blue[60] > 252           # red to the cut, blue after the fade
    for n in range(12):                                                  # frame n of the fade: (n + 1)/13 blue
        assert abs(blue[48 + n] - 255 * (n + 1) / 13) <= 3, (n, blue[48:60])


@LIVE
def test_live_mpeg4_without_libx264_has_every_frame(live_film, monkeypatch):
    """source: live review of feat/grok-film-g2 2026-10-16 (H2: mpeg4 always failed; libx264 came out 1–1.5 frames short)"""
    monkeypatch.setattr(fs, "_encoder", lambda ffmpeg: fs.VIDEO_CODEC_FALLBACK)
    for rate, name in ((24, "m24.mp4"), (25, "m25.mp4")):
        folder = live_film
        if rate == 25:
            for n in "abc":
                (folder / "renders" / f"{n}.mp4").unlink()
                _ff("-f", "lavfi", "-i", "testsrc=s=320x180:r=25:d=4", "-pix_fmt", "yuv420p",
                    str(folder / "renders" / f"{n}.mp4"))
        code, out, err = _run(_stitch(folder, output=name, audio="song.wav"))
        assert code == 0, err
        frames, seconds, _pix = _video(folder / name)
        assert frames == round(Fraction("8.5") * rate) and abs(seconds - 8.5) <= 1 / rate, (rate, frames, seconds)
        cp = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                             "-of", "csv=p=0", str(folder / name)], capture_output=True, text=True, timeout=60)
        assert cp.stdout.strip() == "mpeg4"


@LIVE
def test_live_an_imf_playlist_named_mp3_is_never_opened(tmp_path):
    """source: live review of feat/grok-film-g2 2026-10-16 (M1: an IMF playlist as audio= read a file outside the folder)"""
    folder = tmp_path / "desk" / ".xlii" / "agents" / "iris" / "film" / "imf"
    (folder / "renders").mkdir(parents=True)
    for i, c in enumerate(("red", "blue")):
        _ff("-f", "lavfi", "-i", f"color={c}:s=320x180:r=24:d=2", "-pix_fmt", "yuv420p",
            str(folder / "renders" / f"{i}.mp4"))
    secret = tmp_path / "secret.mxf"                                    # outside the folder; never opened
    u = lambda n: f"urn:uuid:00000000-0000-4000-8000-{n:012d}"            # noqa: E731
    (folder / "song.mp3").write_text(
        '<?xml version="1.0" encoding="UTF-8"?><CompositionPlaylist xmlns="http://www.smpte-ra.org/schemas/2067-3/2016" '
        'xmlns:cc="http://www.smpte-ra.org/schemas/2067-2/2016" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<Id>{u(1)}</Id><ContentTitle>x</ContentTitle><EditRate>24 1</EditRate><SegmentList><Segment><Id>{u(2)}</Id>"
        f"<SequenceList><cc:MainAudioSequence><Id>{u(3)}</Id><TrackId>{u(4)}</TrackId><ResourceList>"
        f'<Resource xsi:type="TrackFileResourceType"><Id>{u(5)}</Id><EditRate>48000 1</EditRate>'
        f"<IntrinsicDuration>144000</IntrinsicDuration><TrackFileId>{u(6)}</TrackFileId></Resource></ResourceList>"
        "</cc:MainAudioSequence></SequenceList></Segment></SegmentList></CompositionPlaylist>\n")
    (folder / "ASSETMAP.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?><AssetMap xmlns="http://www.smpte-ra.org/schemas/429-9/2007/AM">'
        f"<Id>{u(7)}</Id><AssetList><Asset><Id>{u(6)}</Id><ChunkList><Chunk><Path>{os.path.relpath(secret, folder)}"
        "</Path></Chunk></ChunkList></Asset></AssetList></AssetMap>\n")
    code, _out, err = _run(_stitch(folder, clips="renders/0.mp4,renders/1.mp4", cuts=""))
    assert code == 1 and "audio song.mp3 is not in a format the stitch reads" in err, err
    assert not (folder / "film.mp4").exists()


@LIVE
@pytest.mark.parametrize("grown", ["640x360", "5000x2400"])
def test_live_a_clip_that_changes_size_mid_stream_keeps_its_frames(tmp_path, grown):
    """source: live review of feat/grok-film-g2 2026-10-16 (L4: a 320x180 header over 8192x8192 frames; a rebuilt graph re-cut a clip)"""
    folder = tmp_path / "desk" / ".xlii" / "agents" / "iris" / "film" / "grow"
    (folder / "renders").mkdir(parents=True)
    part1, part2 = tmp_path / "p1.h264", tmp_path / "p2.h264"
    _ff("-f", "lavfi", "-i", "color=red:s=320x180:r=24:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "h264",
        str(part1))
    _ff("-f", "lavfi", "-i", f"color=lime:s={grown}:r=24:d=0.5", "-c:v", "libx264", "-preset", "ultrafast",
        "-pix_fmt", "yuv420p", "-f", "h264", str(part2))
    both = tmp_path / "both.h264"
    both.write_bytes(part1.read_bytes() + part2.read_bytes())
    _ff("-r", "24", "-f", "h264", "-i", str(both), "-c", "copy", str(folder / "renders" / "a.mp4"))
    _ff("-f", "lavfi", "-i", "color=blue:s=320x180:r=24:d=3", "-pix_fmt", "yuv420p", str(folder / "renders" / "b.mp4"))
    _ff("-f", "lavfi", "-i", "sine=duration=4", str(folder / "song.wav"))
    (folder / "cuts.json").write_text(json.dumps(_cuts(1.5, 2.5)))
    code, out, err = _run(_stitch(folder, clips="renders/a.mp4,renders/b.mp4", audio="song.wav"))
    assert code == 0, err
    frames, _seconds, _pix = _video(folder / "film.mp4")
    assert frames == 96 and "320x180" in out
    colours = _corner_colours(folder / "film.mp4")
    assert [i for i in range(1, 96) if colours[i] != colours[i - 1]][-1] == 36        # blue on the cut at 1.5 s
    if grown == "640x360":                                               # under the cap: decoded and scaled in
        assert colours[24:36] == [1] * 12
    else:                                                                # over it: never decoded, red held
        assert colours[24:36] == [0] * 12
