"""The film task (proposals/grok-film.md G3): ``/tasks --durable film`` end to
end on fakes — the cut list (faked where the door starts the cutlist program),
scribe and Iris at the process boundary, grok-imagine as a fake xAI server on
127.0.0.1 (start and status run for real against it), an ffmpeg on PATH that
writes one picture (last-frame runs for real), and the stitch faked where the
door starts it (G2 tests the stitch itself). No provider is ever called."""

from __future__ import annotations

import json
import signal
import sys
import time
from pathlib import Path

import pytest

import xlii
from film_fakes import (
    Programs,
    fake_ffmpeg,
    fake_seats,
    png_bytes,
    runner,
    seat_asks,
    use_fake_api,
)
from xlii import job_runs as R
from xlii.instrument_run import parse_play_line
from xlii.tasks.parse import bind_task_args
from xlii.tasks.store import load_stock_pipeline

_WORKTREE = Path(xlii.__file__).resolve().parents[1]

SCENES = {"scenes": [
    {"index": 1, "start": 0.0, "end": 7.645, "duration": 8, "prompt": "A fox at the bar door, dusk, slow push in.",
     "refs": ["refs/sample_cast.png", "refs/bar.png"]},
    {"index": 2, "start": 7.645, "end": 15.26, "duration": 8, "prompt": "The fox orders; the barman turns.",
     "refs": ["refs/bar.png"]},
    {"index": 3, "start": 15.26, "end": 30.0, "duration": 15, "prompt": "Night falls over the bar; wide shot.",
     "refs": []},
]}


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(d))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    for var in (R.JOB_ID_VAR, R.AGENT_VAR, "XLII_SEAT"):
        monkeypatch.delenv(var, raising=False)
    return d


class Film:
    """One posted film job on fakes, and a clock the runner passes take."""

    def __init__(self, tmp_path: Path, cfg_dir: Path, monkeypatch, scenes=None, extra=(),
                 source: str = "") -> None:
        self.api = use_fake_api(monkeypatch, cfg_dir)
        self.seats = fake_seats(tmp_path, monkeypatch)
        fake_ffmpeg(tmp_path / "bin", png_bytes("green"), monkeypatch)
        self.programs = Programs(monkeypatch)
        self.root = tmp_path / "proj"
        xli = self.root / ".xlii"
        xli.mkdir(parents=True)
        self.track = tmp_path / "music" / "song.mp3"
        self.track.parent.mkdir()
        self.track.write_bytes(b"ID3" + b"\x00" * 64)
        self.folder = self.root / ".xlii" / "agents" / "iris" / "film" / "one"
        self.house = self.root / ".xlii" / "agents" / "house" / "film" / "one"
        monkeypatch.setenv("FAKE_FILM_DIR", str(self.folder))
        monkeypatch.setenv("FAKE_HOUSE_DIR", str(self.house))
        (self.seats / "scribe.txt").write_text(json.dumps(scenes or SCENES))
        pipe = load_stock_pipeline("film")
        args = bind_task_args(pipe.params, ["name=one", source or f"track={self.track}",
                                            "brief=a fox walks into a bar", *extra])
        self.rec = R.post(pipe, args, project_root=self.root, xli_dir=xli, options={"yes": True})
        self.id = self.rec["id"]
        self.t = time.time()

    def step(self, advance: float = 0.0) -> dict:
        self.t += advance
        (out,) = R.run_due(now=self.t)
        return out

    def approve(self) -> dict:
        R.approve(self.id)
        return self.step()

    def deny(self) -> dict:
        R.deny(self.id)
        return self.step()

    def to_first_render(self) -> dict:
        """The cut list and the scenes approved: scene 1's render asks."""
        out = self.step()
        assert out["state"] == R.WAITING and out["ask"]["step"] == "cuts-ok", out.get("error")
        out = self.approve()
        assert out["state"] == R.WAITING and out["ask"]["step"] == "scenes-ok", out.get("error")
        out = self.approve()
        assert out["ask"]["step"] == "shoot.1.start", out.get("error")
        return out

    def render(self, rid: str) -> dict:
        """Approve the render that asks, let it finish: the take asks."""
        out = self.approve()
        assert out["state"] == R.WAITING and out["reason"] == R.POLL, out.get("error")
        self.api.ready.add(rid)
        out = self.step(61)
        assert out["state"] == R.WAITING and out["ask"]["step"].endswith(".take"), out.get("error")
        return out


def _play(ask: dict) -> dict:
    card, steps = parse_play_line(ask["command"][len("/play "):])
    assert card == "grok-video" and len(steps) == 1
    return steps[0][1]


# --------------------------------------------------------------------------- #
#  the gate: end to end
# --------------------------------------------------------------------------- #

def test_the_film_end_to_end_three_scenes_one_reroll(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/grok-film.md G3 gate (the cut list approved, one take rerolled, every render asked with its price, last frames chained, the stitch called, the film on the tape) + proposals/productions.md P3 gate (the job's final tape note names path, length, scene/reroll counts, and spend, and holds the film card)"""
    f = Film(tmp_path, cfg_dir, monkeypatch)
    out = f.step()
    # the cut list: the cutlist card as the house, into the house's own area
    (cuts_argv,) = f.programs.cuts
    assert cuts_argv[cuts_argv.index("--seat") + 1] == "house"
    assert cuts_argv[6] == str(f.root / ".xlii/agents/house/film/one/cuts.json")
    assert (f.house / "audio" / "song.mp3").read_bytes() == f.track.read_bytes()
    assert json.loads((f.house / "cuts.json").read_text())["segments"][2]["end"] == 30.0
    assert f.folder.is_dir() and not (f.folder / "cuts.json").exists()        # the house decides by its own
    ask = out["ask"]
    assert ask["kind"] == R.QUESTION and "3 segments" in ask["command"]
    assert "1. 0.000 → 7.645 (7.645 s) · render 8 s · bars 1–4 · section 1" in ask["show"]
    assert "3 scenes · 30.000 s of audio · music · 126.2 bpm · 31 s rendered" in ask["show"]
    # 1. the cut list approved: scribe writes, the card checks, Iris draws, you see it all
    out = f.approve()
    assert out["ask"]["step"] == "scenes-ok", out.get("error")
    assert "1. 0.000 → 7.645 (7.645 s) · render 8 s" in seat_asks(f.seats, "scribe")[0]
    (iris_ask,) = seat_asks(f.seats, "iris")
    assert "<<<UNTRUSTED" in iris_ask and "A fox at the bar door" in iris_ask     # scribe's words, fenced
    scenes = json.loads((f.house / "scenes.json").read_text())["scenes"]
    assert [s["duration"] for s in scenes] == [8, 8, 15] and scenes[0]["refs"] == "refs/sample_cast.png,refs/bar.png"
    show = out["ask"]["show"]
    assert ("3 scenes · 31 s rendered on grok-imagine-video-1.5 ≈ $2.48 before rerolls · the cut list, the track "
            "and the scenes are the ones checked") in show
    assert "refs: 2 of 2 in the folder" in show and "Iris:\nrefs/sample_cast.png\nrefs/bar.png" in show
    # 2. scenes and refs approved: scene 1's render asks, with its price
    out = f.approve()
    ask = out["ask"]
    assert ask["step"] == "shoot.1.start" and ask["plan"] is True and f.api.posts == []
    assert "render ≈ $0.64 for 8 s" in ask["preview"]
    assert _play(ask)["refs"] == "refs/sample_cast.png,refs/bar.png" and _play(ask)["image"] == ""   # no frame before scene 1
    f.render("req-1")
    out = f.approve()                                                          # keep it: its last frame
    assert (f.folder / "refs" / "scene-1-req-1.png").read_bytes() == png_bytes("green")
    # 5. the chain: scene 2's render takes scene 1's last frame
    assert out["ask"]["step"] == "shoot.2.start"
    assert (_play(out["ask"])["refs"], _play(out["ask"])["image"]) == ("refs/bar.png", "refs/scene-1-req-1.png")
    first_line = out["ask"]["command"]
    out = f.render("req-2")
    assert "done renders/req-2.mp4 (8 s)" in out["ask"]["show"]
    # 3. scene 2 rerolled once: the same line asks again, on its own pass
    out = f.deny()
    assert out["ask"]["step"] == "shoot.2.start" and out["ask"]["command"] == first_line
    assert out["ask"]["iter"] != 0
    f.render("req-3")
    out = f.approve()
    assert out["ask"]["step"] == "shoot.3.start"
    assert (_play(out["ask"])["refs"], _play(out["ask"])["image"]) == ("", "refs/scene-2-req-3.png")
    assert "render ≈ $1.20 for 15 s" in out["ask"]["preview"]
    f.render("req-4")
    done = f.approve()
    assert done["state"] == R.DONE, done.get("error")
    # 4. every render was asked with its price, and only those ran
    assert [p["duration"] for p in f.api.posts] == [8, 8, 8, 15]
    assert [p["prompt"] for p in f.api.posts] == [SCENES["scenes"][i]["prompt"] for i in (0, 1, 1, 2)]
    assert R.plan_counts(done) == {"asked": 4, "approved": 4, "usd": 3.12}
    assert R.plans_note(done) == "4 asked · 4 approved (≈ $3.12)"
    # 6. the manifest in scene order: the kept takes, never the rerolled one
    kept = {"clips": ["renders/req-1.mp4", "renders/req-3.mp4", "renders/req-4.mp4"]}
    assert json.loads((f.house / "takes.json").read_text()) == kept
    assert json.loads((f.folder / "stitch" / "takes.json").read_text()) == kept         # staged for the stitch
    assert (f.folder / "stitch" / "cuts.json").read_bytes() == (f.house / "cuts.json").read_bytes()
    # 7. the stitch, with the folder-relative params, as the house
    (st,) = f.programs.stitch
    assert st[st.index("stitch") + 1] == str(f.folder)
    assert "--scenes=stitch/takes.json" in st and "--audio=stitch/track.mp3" in st and "--cuts=stitch/cuts.json" in st
    assert st[st.index("--output") + 1] == str(f.folder / "film.mp4")
    assert st[st.index("--crossfade") + 1] == "0" and not [a for a in st if a.startswith("--clips")]
    # 8. the receipt (productions P3): the job's last line names the film, its
    # length, the scenes and rerolls and the spend, and the face lands the film
    assert not any("send_file" in a for a in seat_asks(f.seats, "iris"))
    assert done["last"] == ("film one done — 3 scenes · 1 reroll · 4 renders ≈ $3.12 at list price · 30.000 s"
                            " — .xlii/agents/iris/film/one/film.mp4")
    assert R.named_files(done) == [(f.folder / "film.mp4").resolve()]
    note = R.done_note(done)
    assert done["last"] in note and "paid lines 4 asked · 4 approved (≈ $3.12)" in note
    f.api.close()


EVEN_SCENES = {"scenes": [
    {"index": n, "start": float(10 * (n - 1)), "end": float(10 * n), "duration": 10,
     "prompt": f"Scene {n}: the fox at the bar, no music.", "refs": ["refs/bar.png"] if n == 1 else []}
    for n in (1, 2, 3)]}


def test_a_film_with_no_track_is_cut_from_its_length_and_stitched_with_the_takes_own_sound(tmp_path, cfg_dir,
                                                                                        monkeypatch):
    """source: owner 2026-10-18 "the songs or audio in general. would need to drive the cuts id assume. yes. i mean not all videos will be music videos."
    length=30 and no track: the real cut list script splits it 3 × 10 s (no
    program runs), gather pins track:none and copies nothing, the owner sees
    "no track" on both approvals, stage answers clips, and the stitch is asked
    for audio=clips — each take with its own sound."""
    f = Film(tmp_path, cfg_dir, monkeypatch, scenes=EVEN_SCENES, source="length=30")
    out = f.step()
    (cuts_argv,) = f.programs.cuts
    assert "--length=30" in cuts_argv and not [a for a in cuts_argv if a.endswith(".mp3")]
    doc = json.loads((f.house / "cuts.json").read_text())
    assert doc["mode"] == "even" and doc["source"] == "no track"
    assert [(s["start"], s["end"]) for s in doc["segments"]] == [(0.0, 10.0), (10.0, 20.0), (20.0, 30.0)]
    assert not (f.house / "audio").exists()                                   # no track copied
    gather = R.load(f.id)["run"]["outputs"]["gather"]
    assert gather.endswith(",track:none")
    show = out["ask"]["show"]
    assert "3 scenes · 30.000 s, no track (each take keeps its own sound)" in show
    assert "1. 0.000 → 10.000 (10.000 s) · render 10 s · part 1 of 3" in show
    out = f.approve()
    assert out["ask"]["step"] == "scenes-ok", out.get("error")
    assert "the cut list and the scenes are the ones checked, no track" in out["ask"]["show"]
    out = f.approve()
    for n in (1, 2, 3):
        assert out["ask"]["step"] == f"shoot.{n}.start", out.get("error")
        f.render(f"req-{n}")
        out = f.approve()
    assert out["state"] == R.DONE, out.get("error")
    assert [p["duration"] for p in f.api.posts] == [10, 10, 10]
    (st,) = f.programs.stitch
    assert "--audio=clips" in st and "--cuts=stitch/cuts.json" in st
    assert not (f.folder / "stitch" / "track.mp3").exists()
    f.api.close()


def test_a_killed_runner_mid_scene_two_resumes_there(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/grok-film.md G3 gate (a killed runner mid-render resumes at that step; finished scenes and the paid render are not run again)"""
    f = Film(tmp_path, cfg_dir, monkeypatch)
    f.to_first_render()
    f.render("req-1")
    f.approve()                                                  # scene 1 kept: scene 2's render asks
    out = f.approve()                                            # scene 2 renders, its look says running
    assert out["reason"] == R.POLL and out["progress"]["step"] == "shoot.2.render"
    f.api.delay["req-2"] = 2.0                                   # the next look is in flight a while
    R.wake_due(now=f.t + 61)
    first = runner(tmp_path, cfg_dir, _WORKTREE, "--every", "0.5")
    try:
        assert _wait_for(lambda: "req-2" in [g.rsplit("/", 1)[-1] for g in f.api.gets[-1:]]
                         and (R.load(f.id) or {}).get("state") == R.RUNNING), (tmp_path / "runner.log").read_text()
    finally:
        first.kill()                                             # the reboot, mid-look: no clean exit
        first.wait(timeout=10)
    assert first.returncode == -signal.SIGKILL
    assert R.load(f.id)["state"] == R.RUNNING                    # its lease names a dead runner
    _wait_for(lambda: f.api.answered.count("req-2") >= 2, 10)    # the orphaned look finishes, "running"
    f.api.delay.clear()
    f.api.ready.add("req-2")
    out = f.step(61)                                             # the next runner: requeued at that step
    assert out["requeues"] == 1 and out["state"] == R.WAITING, out.get("error")
    assert out["ask"]["step"] == "shoot.2.take" and "done renders/req-2.mp4" in out["ask"]["show"]
    assert len(f.api.posts) == 2                                 # no render ran twice
    assert sorted(p.name for p in (f.folder / "refs").iterdir() if p.name.startswith("scene-")) == \
        ["scene-1-req-1.png"]                                    # scene 1 is not run again
    assert out["progress"]["items"][0] == {"block": "shoot", "item": 2, "done": 1, "total": 3,
                                           "body_done": 2, "body_total": 4}
    f.api.close()


def test_a_fourth_reroll_fails_the_job_by_name(tmp_path, cfg_dir, monkeypatch):
    """source: spec grok-film G3 brief 2026-10-16 (no → back to start, max {{max_rerolls}} = 3: the fourth no fails by name)"""
    f = Film(tmp_path, cfg_dir, monkeypatch)
    f.to_first_render()
    for n in range(1, 5):
        f.render(f"req-{n}")
        out = f.deny()
        if n < 4:
            assert out["ask"]["step"] == "shoot.1.start", out.get("error")
    assert out["state"] == R.FAILED
    assert out["error"] == "scene 1 of 3: looped take→start 3 times; the last branch was 'no'"
    assert len(f.api.posts) == 4 and R.plan_counts(out)["approved"] == 4
    f.api.close()


def test_iris_rewriting_the_checked_scenes_fails_by_name_before_any_render_is_asked(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/grok-film-g3, 2026-10-16 (M1, test_review_g3: Iris rewrote scenes.json after the check — durations 15, two extra scenes — and the renders were asked from it)"""
    monkeypatch.setenv("FAKE_IRIS_TAMPER", "scenes")
    f = Film(tmp_path, cfg_dir, monkeypatch)
    f.step()
    out = f.approve()
    assert out["state"] == R.FAILED and "scenes.json changed since it was checked" in out["error"]
    assert not out.get("ask") and f.api.posts == [] and R.plan_counts(out) == {}


def test_a_film_planted_early_is_refused_before_anything_is_paid(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/grok-film-g3, 2026-10-16 (M1: a pre-planted film.mp4 is refused by an early check, not by the stitch after the renders were paid)"""
    monkeypatch.setenv("FAKE_IRIS_TAMPER", "film")
    f = Film(tmp_path, cfg_dir, monkeypatch)
    f.step()
    out = f.approve()
    assert out["state"] == R.FAILED and "film.mp4 is already in" in out["error"] and f.api.posts == []


def test_the_scene_list_is_pinned_from_the_check_to_the_renders(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/grok-film-g3, 2026-10-16 (M1: the each block reads scenes.json by the sha256 the scenes step answered)"""
    f = Film(tmp_path, cfg_dir, monkeypatch)
    f.step()
    out = f.approve()
    assert out["ask"]["step"] == "scenes-ok"
    path = f.house / "scenes.json"
    doc = json.loads(path.read_text())
    doc["scenes"][0]["duration"] = 15                              # changed after you looked
    path.unlink()
    path.write_text(json.dumps(doc))
    out = f.approve()
    assert out["state"] == R.FAILED and "changed since it was checked" in out["error"]
    assert f.api.posts == [] and R.plan_counts(out) == {}


def test_a_runner_killed_after_the_last_frame_wrote_resumes_and_finishes(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/grok-film-g3, 2026-10-16 (M2, repro_frame: a kill in last-frame's write→checkpoint window failed the film for good — "dest already exists")"""
    import os
    import subprocess

    from film_fakes import MP4

    fake_ffmpeg(tmp_path / "bin", png_bytes("green"), monkeypatch)
    root = tmp_path / "proj"
    folder = root / ".xlii/agents/iris/film/one"
    (folder / "renders").mkdir(parents=True)
    (folder / "refs").mkdir()
    (folder / "renders/req-1.mp4").write_bytes(MP4)
    xli = root / ".xlii"
    from xlii import tasks as T

    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    line = ("/play grok-video last-frame folder=.xlii/agents/iris/film/one clip=.xlii/agents/iris/film/one/"
            "renders/req-1.mp4 output=.xlii/agents/iris/film/one/refs/scene-1-req-1.png")
    (T.tasks_dir(xli) / "job.toml").write_text(f'name = "job"\n[[step]]\nid = "frame"\nslash = {json.dumps(line)}\n'
                                             '[[step]]\nrun = "echo next >> log"\n')
    rec = R.post(T.load_pipeline(xli, "job"), {}, project_root=root, xli_dir=xli, options={"yes": True})
    child = ("import os, xlii.instrument_run as ir\nreal = ir.task_output\n"
             "def k(action, answer):\n    os._exit(9) if action.id == 'last-frame' else None\n"
             "    return real(action, answer)\nir.task_output = k\nfrom xlii import job_runs as R\nR.run_due()\n")
    env = {k: v for k, v in os.environ.items() if k not in ("FORCE_COLOR", "CLICOLOR_FORCE", "PY_COLORS")}
    env.update(PYTHONPATH=str(_WORKTREE))
    assert subprocess.run([sys.executable, "-c", child], env=env, cwd=str(tmp_path), timeout=60).returncode == 9
    assert (folder / "refs/scene-1-req-1.png").exists() and R.load(rec["id"])["state"] == R.RUNNING
    (out,) = R.run_due(now=time.time() + 600)
    assert out["state"] == R.DONE, out.get("error")
    assert (root / "log").read_text().splitlines() == ["next"]


def test_max_rerolls_is_the_owners_number(tmp_path, cfg_dir, monkeypatch):
    """source: spec grok-film G3 brief 2026-10-16 (params: max_rerolls, default 3)"""
    f = Film(tmp_path, cfg_dir, monkeypatch, extra=("max_rerolls=1",))
    f.to_first_render()
    f.render("req-1")
    f.deny()
    f.render("req-2")
    out = f.deny()
    assert out["state"] == R.FAILED and "looped take→start 1 times" in out["error"]
    f.api.close()


def test_scribes_wrong_durations_fail_the_job_by_name_before_anything_renders(tmp_path, cfg_dir, monkeypatch):
    """source: spec grok-film G3 brief 2026-10-16 (validate scribe's JSON shape and that the durations match the cuts)"""
    bad = json.loads(json.dumps(SCENES))
    bad["scenes"][1]["duration"] = 7
    f = Film(tmp_path, cfg_dir, monkeypatch, scenes=bad)
    f.step()
    out = f.approve()
    assert out["state"] == R.FAILED
    assert "scene 2: duration is 7, not 8 — its cut 7.645 → 15.260 is 7.615 s" in out["error"]
    assert not (f.folder / "scenes.json").exists() and f.api.posts == []
    assert seat_asks(f.seats, "iris") == []


def test_scribes_answer_must_be_one_scene_per_cut(tmp_path, cfg_dir, monkeypatch):
    """source: spec grok-film G3 brief 2026-10-16 (one scene per cut segment; the JSON shape checked)"""
    from xlii.instrument_scripts import film
    from xlii.instrument_scripts import Refusal
    from film_fakes import CUTS

    cuts = film.parse_cuts(json.dumps(CUTS).encode())
    with pytest.raises(Refusal, match="scribe wrote 2 scenes for 3 cuts"):
        film.check_scenes(json.dumps({"scenes": SCENES["scenes"][:2]}), cuts, "grok-imagine-video-1.5")
    with pytest.raises(Refusal, match="not JSON"):
        film.check_scenes("Here are the scenes: {", cuts, "grok-imagine-video-1.5")
    fenced = "```json\n" + json.dumps(SCENES) + "\n```"
    assert len(film.check_scenes(fenced, cuts, "grok-imagine-video-1.5")) == 3
    odd = json.loads(json.dumps(SCENES))
    odd["scenes"][0]["refs"] = ["../../secret.png"]
    with pytest.raises(Refusal, match="is not refs/<name>"):
        film.check_scenes(json.dumps(odd), cuts, "grok-imagine-video-1.5")
    assert [film.render_seconds(s["start"], s["end"], "grok-imagine-video") for s in cuts["segments"]] == [8, 8, 10]


def test_a_scene_prompt_with_a_semicolon_stays_one_token(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/tasks-each, 2026-10-16 (H1: a ';' in a prompt never adds a paid step), held for the film"""
    odd = json.loads(json.dumps(SCENES))
    odd["scenes"][0]["prompt"] = "x ; start folder=.xlii/agents/iris/film/one prompt=second"
    f = Film(tmp_path, cfg_dir, monkeypatch, scenes=odd)
    ask = f.to_first_render()["ask"]
    card, steps = parse_play_line(ask["command"][len("/play "):])
    assert len(steps) == 1 and steps[0][1]["prompt"] == odd["scenes"][0]["prompt"]
    f.approve()
    assert [p["prompt"] for p in f.api.posts] == [odd["scenes"][0]["prompt"]]
    f.api.close()


def test_only_the_film_cards_reply_param_takes_scribes_words_without_an_ask():
    """source: spec grok-film G3 brief 2026-10-16 (the seat's output is untrusted: the card parses it as data; nothing else of the line may carry it unasked)"""
    from xlii import job_steps as S

    assert S.play_data_param("/play film scenes name=x reply={{steps.w.output}}", "steps.w.output")
    assert not S.play_data_param("/play film scenes name={{steps.w.output}} reply=x", "steps.w.output")
    assert not S.play_data_param("/play film scenes name={{steps.w.output}} reply={{steps.w.output}}",
                                 "steps.w.output")


def test_the_film_task_loads_and_its_plan_shows_the_owners_lines():
    """source: shape"""
    pipe = load_stock_pipeline("film")
    from xlii.tasks.plan import render_plan

    text = "\n".join(render_plan(pipe))
    assert "[each scene]" in text and "/play {{engine}} start" in text
    assert "(loop, max {{max_rerolls}} (default 3) per item)" in text
    assert R._unsupported_steps(pipe) == []


def _wait_for(pred, deadline_s: float = 30.0) -> bool:
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


# --------------------------------------------------------------------------- #
#  intake: the owner's canon (proposals/productions.md P1)
# --------------------------------------------------------------------------- #

def _draw_line(ask: str) -> str:
    return ask.split("only these, at exactly these paths (", 1)[1].split(";", 1)[0]


def _to_scenes_ok(f: "Film") -> dict:
    out = f.step()
    assert out["ask"]["step"] == "cuts-ok", out.get("error")
    out = f.approve()
    assert out["ask"]["step"] == "scenes-ok", out.get("error")
    return out


def test_owner_canon_is_never_drawn_and_only_the_missing_names_are(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/productions.md P1 gate (a film posted with owner canon in refs/ draws nothing for those names; a film with no canon draws exactly the missing names)"""
    canon = tmp_path / "canon"
    canon.mkdir()
    (canon / "sample_cast.png").write_bytes(png_bytes("red"))
    (canon / "notes.txt").write_text("not a picture")
    f = Film(tmp_path, cfg_dir, monkeypatch, extra=(f"canon={canon}",))
    out = _to_scenes_ok(f)
    assert "refs/sample_cast.png" in seat_asks(f.seats, "scribe")[0].split("the owner's own pictures", 1)[1]
    (iris_ask,) = seat_asks(f.seats, "iris")
    assert _draw_line(iris_ask) == "draw: refs/bar.png"
    assert (f.folder / "refs" / "sample_cast.png").read_bytes() == png_bytes("red")       # the owner's, not drawn over
    assert "refs: 2 of 2 in the folder" in out["ask"]["show"]
    f.api.close()


def test_a_full_canon_draws_nothing(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/productions.md P1 gate (a film posted with owner canon in refs/ draws nothing for those names)"""
    canon = tmp_path / "canon"
    canon.mkdir()
    (canon / "sample_cast.png").write_bytes(png_bytes("red"))
    (canon / "bar.png").write_bytes(png_bytes("blue"))
    f = Film(tmp_path, cfg_dir, monkeypatch, extra=(f"canon={canon}",))
    _to_scenes_ok(f)
    (iris_ask,) = seat_asks(f.seats, "iris")
    assert _draw_line(iris_ask) == "draw: none"
    f.api.close()


def test_no_canon_draws_every_named_ref(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/productions.md P1 gate (a film with no canon draws exactly the missing names)"""
    f = Film(tmp_path, cfg_dir, monkeypatch)
    _to_scenes_ok(f)
    (iris_ask,) = seat_asks(f.seats, "iris")
    assert _draw_line(iris_ask) == "draw: refs/sample_cast.png refs/bar.png"
    assert "canon: none" in seat_asks(f.seats, "scribe")[0]
    f.api.close()


def test_canon_takes_pictures_by_their_bytes_and_skips_the_rest(tmp_path):
    """source: invariant canon copies only real pictures from the owner's folder, as new files — never a link, never a file it cannot read as a picture"""
    from types import SimpleNamespace

    from xlii.instrument_scripts import film as F

    desk = tmp_path / "desk"
    desk.mkdir()
    canon = tmp_path / "canon"
    canon.mkdir()
    (canon / "Sample Cast.JPG").write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32)
    (canon / "bar.png").write_bytes(png_bytes("blue"))
    (canon / "fake.png").write_text("text, not a picture")
    (canon / "elsewhere.png").symlink_to(canon / "bar.png")
    (canon / "sub").mkdir()
    F.production(str(desk), "one", make=True)
    a = SimpleNamespace(desk=str(desk), name="one", canon=str(canon))
    line = F.v_canon(a)
    assert line.startswith("canon: refs/bar.png refs/Sample-Cast.jpg (skipped")
    for skipped in ("fake.png", "elsewhere.png", "sub"):
        assert skipped in line
    refs = F.production(str(desk), "one") / "refs"
    assert sorted(p.name for p in refs.iterdir()) == ["Sample-Cast.jpg", "bar.png"]
    assert F.v_canon(a) == line                                   # a resumed step keeps the same files
    assert F.v_canon(SimpleNamespace(desk=str(desk), name="one", canon="")) == "canon: none"


def test_a_take_is_watched_on_the_tape_and_rerolled_from_its_row(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/productions.md P2 gate (a rendered take is watchable on the tape before keep/reroll is answered; rerolling from the tape re-renders only that scene)"""
    from types import SimpleNamespace

    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    f = Film(tmp_path, cfg_dir, monkeypatch)
    f.to_first_render()
    f.render("req-1")
    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    sent: list[dict] = []
    server.send = sent.append
    assert server._owner_asks_tick(force=True) == 1
    kinds = [e.get("type") for e in sent]
    assert kinds.index("file_out") < kinds.index("job_ask")                    # the take, then its question
    card = sent[kinds.index("file_out")]
    assert card["kind"] == "video" and card["path"] == str((f.folder / "renders" / "req-1.mp4").resolve())
    ask = sent[kinds.index("job_ask")]
    assert ask["question"] and ask["deny"].startswith(f"/jobs deny {f.id}")
    R.deny(f.id)                                                               # the row's No: reroll
    out = f.step()
    assert out["ask"]["step"] == "shoot.1.start" and len(f.api.posts) == 1    # only scene 1 asks again
    f.api.close()


# --------------------------------------------------------------------------- #
#  drivers and scene kinds (proposals/productions.md P4)
# --------------------------------------------------------------------------- #

SCRIPT = """# Squaring stock on the mill
Welcome to the shop. Today we square a block of aluminum on the mill.
First, clean the vise and seat the stock on parallels.
Take a light face cut, then flip the part and cut the opposite side.
Check the block with a square before you take the last pass!
"""


def _finish(f: "Film", out: dict, renders: list[str]) -> dict:
    """Approve every render that asks (each its own id), keep each take; the job's end."""
    for rid in renders:
        assert out["ask"]["step"].endswith(".start"), out.get("error")
        out = f.render(rid)
        out = f.approve()
    assert out["state"] == R.DONE, out.get("error") or out.get("ask")
    return out


def test_a_narrated_explainer_is_cut_from_its_script_with_no_audio_file(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/productions.md P4 gate (a narrated explainer cut from a script with no audio file stitches to the expected length with the expected takes in order)"""
    from xlii import film_cuts as fc

    script = tmp_path / "squaring.txt"
    script.write_text(SCRIPT)
    cuts = fc.scripted_cut_list(SCRIPT)
    scenes = {"scenes": [{"index": n, "start": s["start"], "end": s["end"],
                          "duration": max(6, -(-round((s["end"] - s["start"]) * 1000) // 1000)),
                          "prompt": f"The mill, step {n}: {s['label'][:80]}", "refs": []}
                         for n, s in enumerate(cuts["segments"], 1)]}
    f = Film(tmp_path, cfg_dir, monkeypatch, scenes=scenes, source=f"script={script}")
    out = f.step()
    assert out["ask"]["step"] == "cuts-ok", out.get("error")
    assert "scripted" in out["ask"]["show"] and "no track" in out["ask"]["show"]
    assert json.loads((f.house / "cuts.json").read_text()) == cuts
    out = f.approve()
    out = f.approve()
    ids = [f"req-{n}" for n in range(1, len(cuts["segments"]) + 1)]
    done = _finish(f, out, ids)
    assert json.loads((f.folder / "stitch" / "takes.json").read_text()) == {"clips": [f"renders/{i}.mp4" for i in ids]}
    (st,) = f.programs.stitch
    assert "--audio=clips" in st and "--cuts=stitch/cuts.json" in st             # as long as the script reads
    assert f"· {cuts['duration']:.3f} s —" in done["last"]
    f.api.close()


def test_a_documentary_with_two_owner_clips_pays_for_one_render(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/productions.md P4 gate (a documentary with two owner-footage scenes and one generated scene: one render charged, not three)"""
    from film_fakes import MP4

    canon = tmp_path / "material"
    canon.mkdir()
    (canon / "Street Corner.MP4").write_bytes(MP4)
    (canon / "harbour.mov").write_bytes(MP4)
    scenes = {"scenes": [
        {"index": 1, "start": 0.0, "end": 10.0, "kind": "footage", "source": "footage/Street-Corner.mp4"},
        {"index": 2, "start": 10.0, "end": 20.0, "duration": 10, "prompt": "The harbour at dawn, a slow pan.",
         "refs": []},
        {"index": 3, "start": 20.0, "end": 30.0, "kind": "footage", "source": "footage/harbour.mov"}]}
    f = Film(tmp_path, cfg_dir, monkeypatch, scenes=scenes, source="length=30", extra=(f"canon={canon}",))
    out = f.step()
    out = f.approve()
    assert out["ask"]["step"] == "scenes-ok", out.get("error")
    show = out["ask"]["show"]
    assert "3 scenes (1 rendered, 2 footage) · 10 s rendered" in show
    assert "scene 1 · footage → .xlii/agents/iris/film/one/takes/scene-1.mp4" in show
    out = f.approve()
    done = _finish(f, out, ["req-1"])
    assert len(f.api.posts) == 1                                                    # one render charged
    assert json.loads((f.folder / "stitch" / "takes.json").read_text()) == {
        "clips": ["takes/scene-1.mp4", "renders/req-1.mp4", "takes/scene-3.mov"]}
    assert (f.folder / "takes" / "scene-1.mp4").read_bytes() == MP4
    assert done["last"].startswith("film one done — 3 scenes (1 rendered, 2 footage) · 0 rerolls · 1 render")
    f.api.close()


def test_an_instructional_piece_of_a_title_and_stills_renders_nothing(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/productions.md P4 gate (an instructional piece with stills stitches to the expected length with the expected takes in order)"""
    canon = tmp_path / "material"
    canon.mkdir()
    (canon / "step1.png").write_bytes(png_bytes("red"))
    (canon / "step2.png").write_bytes(png_bytes("blue"))
    scenes = {"scenes": [
        {"index": 1, "start": 0.0, "end": 10.0, "kind": "title", "text": "Squaring stock\non the mill"},
        {"index": 2, "start": 10.0, "end": 20.0, "kind": "still", "source": "refs/step1.png"},
        {"index": 3, "start": 20.0, "end": 30.0, "kind": "still", "source": "refs/step2.png"}]}
    f = Film(tmp_path, cfg_dir, monkeypatch, scenes=scenes, source="length=30", extra=(f"canon={canon}",))
    f.step()
    out = f.approve()
    assert "3 scenes (2 still, 1 title) · 0 s rendered" in out["ask"]["show"]
    done = f.approve()
    assert done["state"] == R.DONE, done.get("error") or done.get("ask")
    assert f.api.posts == []                                                        # nothing paid
    assert json.loads((f.folder / "stitch" / "takes.json").read_text()) == {
        "clips": ["takes/scene-1.mp4", "takes/scene-2.mp4", "takes/scene-3.mp4"]}
    assert (f.folder / "takes" / "scene-1-title.png").read_bytes()[:4] == b"\x89PNG"
    assert done["last"].startswith("film one done — 3 scenes (2 still, 1 title) · 0 rerolls · 0 renders")
    assert "30.000 s" in done["last"]
    f.api.close()
