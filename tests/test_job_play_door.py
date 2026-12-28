"""The durable ``/play`` door (proposals/grok-film.md G3, proposals/durable-jobs.md
decision 8): the one slash line a durable job runs. An observe or act line plays
headless as the house; a plan line (a paid render) waits on the owner with the
exact line and the card's code-rendered price, and only the owner's yes plays
it, once, as the owner's own ``/play``. Every render is faked: a fake card, or
the grok-video card against a fake xAI server on 127.0.0.1."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from film_fakes import fake_seats, png_bytes, use_fake_api
from xlii import job_runs as R
from xlii import job_steps as S
from xlii import tasks as T


def _act_card(log: Path) -> str:
    """An act action (not plan) that logs who played it, the job and its value."""
    py = json.dumps(sys.executable)
    code = json.dumps(f"import os, sys; open({str(log)!r}, 'a').write("
                      "' '.join([sys.argv[1], os.environ.get('XLII_JOB_ID', '-'), sys.argv[2]]) + '\\n');"
                      " print('poked ' + sys.argv[2])")
    return f"""---
id: fake-act
name: Fake act
style: instrument
description: an act for tests
effect: local-system
trust: subscription
risk: act
probe: {{binary: python3}}
transport: {{kind: argv}}
actions:
  - id: poke
    description: poke
    risk: act
    argv: [{py}, "-c", {code}, "${{XLII_SEAT}}", "${{what}}"]
    params:
      what: {{required: true}}
---
"""


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(d))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    for var in (R.JOB_ID_VAR, R.AGENT_VAR, "XLII_SEAT"):
        monkeypatch.delenv(var, raising=False)
    plugins = d / "plugins"
    plugins.mkdir()
    monkeypatch.setattr("xlii.plugin.PLUGINS_DIR", plugins)
    (plugins / "fake-act.md").write_text(_act_card(tmp_path / "poked.txt"))
    return d


def _project(tmp_path: Path, toml: str) -> tuple[Path, Path]:
    root = tmp_path / "proj"
    xli = root / ".xlii"
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / "job.toml").write_text(toml)
    return root, xli


def _post(tmp_path: Path, toml: str, args=None) -> dict:
    root, xli = _project(tmp_path, toml)
    return R.post(T.load_pipeline(xli, "job"), args or {}, project_root=root, xli_dir=xli,
                  options={"yes": True})


def _lines(path: Path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


def _film(tmp_path: Path) -> Path:
    folder = tmp_path / "proj" / ".xlii" / "agents" / "iris" / "film" / "one"
    (folder / "refs").mkdir(parents=True)
    (folder / "refs" / "sample_cast.png").write_bytes(png_bytes())
    return folder


RENDER = ("/play grok-video start folder=.xlii/agents/iris/film/one prompt='a fox crosses the bar' "
          "duration=12 refs=refs/sample_cast.png")


def _render_toml(extra: str = "") -> str:
    return f'name = "job"\n[[step]]\nid = "render"\nslash = {json.dumps(RENDER)}\n{extra}'


# --------------------------------------------------------------------------- #
#  observe and act lines: the house, headless
# --------------------------------------------------------------------------- #

def test_an_act_line_plays_headless_as_the_house(tmp_path, cfg_dir):
    """source: spec grok-film G3 brief 2026-10-16 (a /play of an observe or act action that is not plan runs headless as the house, through the instrument door)"""
    rec = _post(tmp_path, 'name = "job"\n[params.w]\nrequired = true\n'
                          '[[step]]\nid = "poke"\nslash = "/play fake-act poke what={{w}}"\n', args={"w": "a b"})
    (out,) = R.run_due()
    assert out["state"] == R.DONE, out.get("error")
    assert _lines(tmp_path / "poked.txt") == [f"house {rec['id']} a b"]      # the house, inside this job
    assert out["last"] == "poked a b"
    assert "ask" not in [h["event"] for h in out["history"]]


def test_a_stitch_or_a_cut_list_in_a_job_never_runs_as_the_owner(tmp_path, cfg_dir, monkeypatch):
    """source: invariant only an owner-approved plan line plays as the owner; every other durable /play plays as the house"""
    seen: list[tuple] = []

    def spy(card, raw, action_id, params, **kw):
        seen.append((card, action_id, kw.get("seat"), kw.get("owner_approved")))
        from xlii.plugin_call import ActionResult

        return ActionResult(plugin_id=card, action_id=action_id, mode="raw", code=200, body="ok",
                            user_text="ok", model_text="ok")

    monkeypatch.setattr("xlii.plugin_call.invoke_action", spy)
    _post(tmp_path, 'name = "job"\n[[step]]\nslash = "/play fake-act poke what=x"\n')
    (out,) = R.run_due()
    assert out["state"] == R.DONE and seen == [("fake-act", "poke", "house", False)]


# --------------------------------------------------------------------------- #
#  plan lines: the owner's yes, with the price
# --------------------------------------------------------------------------- #

def test_a_plan_line_waits_on_the_owner_with_the_line_and_its_price(tmp_path, cfg_dir, monkeypatch):
    """source: spec grok-film G3 brief 2026-10-16 (a /play of a plan action goes waiting/owner with the exact filled line and the code-rendered proposal_preview, e.g. ≈ $ for N s)"""
    api = use_fake_api(monkeypatch, cfg_dir)
    _film(tmp_path)
    rec = _post(tmp_path, _render_toml())
    (out,) = R.run_due()
    assert out["state"] == R.WAITING and out["reason"] == R.OWNER
    ask = out["ask"]
    assert ask["plan"] is True and ask["kind"] == "slash" and ask["step"] == "render"
    assert ask["command"] == RENDER
    assert "≈ $0.96 for 12 s" in ask["preview"] and "refs (1): refs/sample_cast.png" in ask["preview"]
    assert ask["reason"] == "the owner's line (grok-video.start) — asked every time"
    assert api.posts == []                                                   # nothing spent
    text = R.render_record(out)
    assert "- what it spends: render ≈ $0.96 for 12 s" in text
    assert "≈ $0.96 for 12 s" in R.ask_line(out)
    from xlii.serve_face.jobs_mixin import owner_ask_event

    assert "≈ $0.96 for 12 s" in owner_ask_event(out)["preview"]
    assert R.plan_counts(R.load(rec["id"])) == {"asked": 1}
    api.close()


def test_approve_plays_the_paid_line_once_as_the_owners_own(tmp_path, cfg_dir, monkeypatch):
    """source: spec grok-film G3 brief 2026-10-16 (on approval the runner runs it via the door with owner_approved=True as if the owner typed it, once)"""
    api = use_fake_api(monkeypatch, cfg_dir)
    folder = _film(tmp_path)
    rec = _post(tmp_path, _render_toml('[[step]]\nid = "after"\nrun = "echo {{steps.render.output}} >> log"\n'))
    R.run_due()
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.DONE, out.get("error")
    assert len(api.posts) == 1 and api.posts[0]["prompt"] == "a fox crosses the bar"
    assert api.posts[0]["duration"] == 12
    record = json.loads((folder / "renders" / "req-1.json").read_text())
    assert record["by"] == "owner"                                           # the owner's own /play
    assert _lines(tmp_path / "proj" / "log") == ["req-1"]                    # the request id, code's word
    assert R.plan_counts(out) == {"asked": 1, "approved": 1, "usd": 0.96}
    assert R.plans_note(out) == "1 asked · 1 approved (≈ $0.96)"
    assert "- paid lines (the owner's): 1 asked · 1 approved (≈ $0.96)" in R.render_record(out)
    assert R.run_due() == [] and len(api.posts) == 1
    api.close()


def test_the_owners_no_takes_the_no_edge_and_without_one_ends_the_job_by_name(tmp_path, cfg_dir, monkeypatch):
    """source: spec grok-film G3 brief 2026-10-16 (deny of a paid /play line is the no branch)"""
    api = use_fake_api(monkeypatch, cfg_dir)
    _film(tmp_path)
    rec = _post(tmp_path, _render_toml(
        '[[step]]\nid = "more"\nrun = "echo more >> log"\n'
        '[[step]]\nid = "declined"\nrun = "echo declined >> log"\n'
        '[[edge]]\nfrom = "render"\nwhen = { branch = "no" }\nto = "declined"\n'))
    R.run_due()
    R.deny(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.DONE and _lines(tmp_path / "proj" / "log") == ["declined"]
    assert R.plan_counts(out) == {"asked": 1, "declined": 1} and api.posts == []
    (tmp_path / "proj" / "log").unlink()
    rec = _post(tmp_path, _render_toml('[[step]]\nid = "more"\nrun = "echo more >> log"\n'))
    R.run_due()
    R.deny(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.FAILED and out["error"] == f"the owner said no: {RENDER}"
    assert not (tmp_path / "proj" / "log").exists() and api.posts == []
    api.close()


def test_a_paid_lines_edge_is_only_the_owners_no(tmp_path, cfg_dir):
    """source: invariant a yes plays the line; only the owner's no is a branch of a paid /play step"""
    _film(tmp_path)
    with pytest.raises(T.TaskParseError, match="a paid /play line's branch is no"):
        _post(tmp_path, _render_toml('[[step]]\nid = "x"\nrun = "true"\n'
                                     '[[edge]]\nfrom = "render"\nwhen = { branch = "yes" }\nto = "x"\n'))


def test_an_approval_is_bound_to_the_exact_line(tmp_path, cfg_dir, monkeypatch):
    """source: spec grok-film G3 brief 2026-10-16 (the approval binds to the exact line's sha: a changed line asks again)"""
    api = use_fake_api(monkeypatch, cfg_dir)
    _film(tmp_path)
    rec = _post(tmp_path, _render_toml())
    R.run_due()
    out = R.approve(rec["id"])
    gate = R._OwnerGate(out["approvals"], out["history"])
    assert gate.plan("render", RENDER, "why", "") == ("yes", None)
    verdict, ask = gate.plan("render", RENDER.replace("duration=12", "duration=13"), "why", "≈ $1.04")
    assert verdict is None and ask["command"].endswith("duration=13 refs=refs/sample_cast.png")
    assert gate.plan("render", RENDER, "why", "", iteration=1)[0] is None   # another pass of a loop
    assert gate.plan("other", RENDER, "why", "")[0] is None                 # another step
    api.close()


def test_a_render_line_may_not_carry_two_actions(tmp_path, cfg_dir):
    """source: spec grok-film G3 brief 2026-10-16 (single_plan_refusal: one previewed plan step per line; a durable /play is one action)"""
    from xlii.repl_cmds import register_all
    from xlii.repl_cmds.tasks import _tasks_handler

    register_all()
    _film(tmp_path)
    two = RENDER + " ; status folder=.xlii/agents/iris/film/one request=x"
    assert S.play_step_refusal(two) == "a durable /play step is one action (no ';'): one line, one approval"
    rec = _post(tmp_path, f'name = "job"\n[[step]]\nslash = {json.dumps(two)}\n')
    (out,) = R.run_due()
    assert out["state"] == R.FAILED and "a durable /play step is one action" in out["error"]
    from helpers import FakeConsole
    from types import SimpleNamespace

    con = FakeConsole()
    root = tmp_path / "proj"
    _tasks_handler("/tasks --durable job --yes",
                   {"console": con, "project": SimpleNamespace(project_root=root, xli_dir=root / ".xlii")})
    assert "a durable /play step is one action" in con.text
    assert [r["id"] for r in R.list_records()] == [rec["id"]]                # nothing new posted


def test_other_slash_commands_stay_refused_in_a_durable_job(tmp_path, cfg_dir):
    """source: spec grok-film G3 brief 2026-10-16 (other slash commands stay refused in durable jobs)"""
    _post(tmp_path, 'name = "job"\n[[step]]\nslash = "/help"\n')
    (out,) = R.run_due()
    assert out["state"] == R.FAILED and R.J0_STEP_KINDS_NOTE in out["error"] and out["error"].endswith(": 1")


def test_a_player_card_and_a_detached_program_are_not_durable_play_steps(tmp_path, cfg_dir):
    """source: invariant a job runner never starts or drives the owner's player and never opens a program for the owner"""
    assert "a job runner never starts or drives a player" in S.play_step_refusal("/play mpv pause")


def test_a_play_line_naming_no_card_or_no_action_does_not_load(tmp_path, cfg_dir):
    """source: spec grok-film G3 brief 2026-10-16 (durable /play lines are validated at load: a known card, a known action)"""
    for line, why in (("/play no-such-card go", "no-such-card is not an instrument card here"),
                      ("/play fake-act shove", "fake-act has no action shove"),
                      ("/play fake-act {{a}} what=x", "the action is written out, not templated"),
                      ("/play {{c}} poke", "the card {{c}} names a param with no enum")):
        with pytest.raises(T.TaskParseError, match=re.escape(why)):
            _post(tmp_path, f'name = "job"\n[params.a]\ndefault = "x"\n[params.c]\ndefault = "x"\n'
                            f'[[step]]\nslash = {json.dumps(line)}\n')


# --------------------------------------------------------------------------- #
#  strangers' values and who may answer
# --------------------------------------------------------------------------- #

def test_a_seats_words_in_a_play_line_ask_unless_they_fill_a_data_param(tmp_path, cfg_dir, monkeypatch):
    """source: spec durable-jobs decision 8 + G3 (a stranger's value in a /play line gates it, except in a param a shipped script declares data)"""
    seat_dir = fake_seats(tmp_path, monkeypatch, seats=("scribe",))
    (seat_dir / "scribe.txt").write_text("x; rm -rf ~")
    _post(tmp_path, 'name = "job"\n[[step]]\nid = "w"\nseat = "scribe"\nask = "Say."\n'
                    '[[step]]\nslash = "/play fake-act poke what={{steps.w.output}}"\n')
    (out,) = R.run_due()
    assert out["state"] == R.WAITING and out["ask"]["reason"] == \
        "reads seat scribe's words (untrusted): {{steps.w.output}}"
    assert not (tmp_path / "poked.txt").exists()
    assert not S.play_data_param("/play fake-act poke what={{steps.w.output}}", "steps.w.output")


def test_a_data_param_is_declared_by_its_shipped_script_never_on_a_plan_action():
    """source: live review of feat/grok-film-g3, 2026-10-16 (L1: data params are the script's DATA_PARAMS; the card's flag must match; never on a plan action)"""
    from types import SimpleNamespace

    from xlii.plugin import _lint_action_flags
    from xlii.plugin_manifest import parse_manifest
    from xlii.plugin import Plugin

    def lint(aid: str, argv: list[str], params: dict, **flags) -> list[str]:
        return _lint_action_flags({"argv": argv, "params": params, **flags}, aid, kind="argv",
                                  card_risk="act", dests=[])

    film = ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "scenes"]
    assert lint("scenes", film, {"reply": {"required": True, "data": True}}, stdin="reply") == []
    assert [e for e in lint("scenes", film, {"reply": {"required": True}}, stdin="reply") if "DATA_PARAMS" in e]
    assert [e for e in lint("cuts", film, {"name": {"data": True}}) if "DATA_PARAMS" in e]       # not declared
    assert [e for e in lint("scenes", ["python3", "${reply}"], {"reply": {"data": True}}) if "data is for" in e]
    assert [e for e in lint("scenes", film, {"reply": {"data": True, "kind": "file"}}) if "data is for" in e]
    assert [e for e in lint("scenes", film, {"reply": {"data": True}}, plan=True) if "plan action" in e]
    assert [e for e in lint("scenes", film, {"reply": {"data": "yes"}}) if "true or false" in e]
    assert [e for e in lint("scenes", [*film, "${reply}"], {"reply": {"data": True}}, stdin="reply")
            if "also in its argv" in e]
    manifest = parse_manifest(Plugin(id="film").read_raw())
    assert S.data_params_refusal("film", manifest, manifest.get_action("scenes")) == ""
    fake = SimpleNamespace(id="scenes", argv=film, params={"reply": SimpleNamespace(data=False, kind="")})
    assert "are not its script's DATA_PARAMS" in S.data_params_refusal("film", manifest, fake)


def test_a_seat_a_step_or_an_agent_cannot_approve_a_paid_line(tmp_path, cfg_dir, monkeypatch):
    """source: owner 2026-10-15 "Only the owner can approve: never a seat, never a durable step" (J3 refusals hold for a paid /play)"""
    api = use_fake_api(monkeypatch, cfg_dir)
    _film(tmp_path)
    rec = _post(tmp_path, _render_toml())
    R.run_due()
    for var, value in ((R.JOB_ID_VAR, "d-000000000000"), (R.AGENT_VAR, "iris"), ("XLII_SEAT", "iris")):
        monkeypatch.setenv(var, value)
        with pytest.raises(R.JobRunError):
            R.approve(rec["id"])
        monkeypatch.delenv(var)
    path = R.runs_root() / f"{rec['id']}.json"
    data = json.loads(path.read_text())
    data["approvals"] = [{"step": "render", "sha": R.command_sha(RENDER), "request": "r-forged00"}]
    data["history"].append({"event": "approved", "request": "r-forged00"})
    data["state"], data["ask"], data["reason"] = R.QUEUED, None, None
    path.write_text(json.dumps(data))
    (out,) = R.run_due()
    assert out["state"] == R.WAITING and api.posts == []                      # a forged yes is ignored
    api.close()


# --------------------------------------------------------------------------- #
#  the loop's max from a param, and what a step keeps
# --------------------------------------------------------------------------- #

_REROLL = """name = "job"
[params.tries]
default = "2"
[[step]]
id = "draft"
run = "echo d >> log"
[[step]]
id = "check"
owner = { ask = "Good?", show = "draft" }
[[edge]]
from = "check"
when = { branch = "no" }
to = "draft"
max = "{{tries}}"
"""


def test_a_loops_max_may_be_a_param_bound_when_the_job_is_posted(tmp_path, cfg_dir):
    """source: spec grok-film G3 brief 2026-10-16 (the film's no → start loop runs at most {{max_rerolls}} times)"""
    rec = _post(tmp_path, _REROLL, args={"tries": "1"})
    R.run_due()
    R.deny(rec["id"])
    R.run_due()
    R.deny(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.FAILED and out["error"] == "looped check→draft 1 times; the last branch was 'no'"
    with pytest.raises(R.JobRunError, match=re.escape("tries is a loop's max: a whole number 1 to 20 (got '50')")):
        _post(tmp_path, _REROLL, args={"tries": "50"})
    with pytest.raises(T.TaskParseError, match="needs a default of 1 to 20"):
        _post(tmp_path, _REROLL.replace('default = "2"', 'default = "x"'))
    _root, xli = _project(tmp_path, _REROLL)
    from xlii.tasks.store import emit_pipeline_toml, pipeline_as_spec

    assert 'max = "{{tries}}"' in emit_pipeline_toml(pipeline_as_spec(T.load_pipeline(xli, "job")))


def test_what_a_render_step_keeps_is_the_request_id_and_the_frames_path():
    """source: spec grok-film G3 brief 2026-10-16 (the wait step polls with the request id start answered; last-frame's picture is the next scene's ref)"""
    from xlii.instrument_scripts import grok_video as gv

    started = ("started req-7 — 8 s, 1 ref(s), grok-imagine-video-1.5, ≈ $0.64 for 8 s (xAI list price …); "
               "record renders/req-7.json; poll with status request=req-7")
    assert gv.task_output("start", started) == "req-7"
    assert gv.task_output("start", "started req-7 but not recorded: disk full") == ""
    framed = "last frame of req-7.mp4 → /d/.xlii/agents/iris/film/one/refs/scene-1-req-7.png (8x6, 99 bytes); a ref"
    assert gv.task_output("last-frame", framed) == "refs/scene-1-req-7.png"
    assert gv.task_output("status", "done renders/req-7.mp4 (8 s)") is None


# --------------------------------------------------------------------------- #
#  review fold (2026-10-16)
# --------------------------------------------------------------------------- #

def _kill_after_the_post(tmp_path: Path, cfg_dir: Path) -> int:
    """A runner in its own process that dies the moment the paid line's answer
    is back — after the POST, before the step's checkpoint (review repro_kill)."""
    import os
    import subprocess

    import xlii

    child = ("import os, xlii.instrument_run as ir\n"
             "ir.task_output = lambda *a, **k: os._exit(9)\n"
             "from xlii import job_runs as R\nR.run_due()\n")
    env = {k: v for k, v in os.environ.items() if k not in ("FORCE_COLOR", "CLICOLOR_FORCE", "PY_COLORS")}
    env.update(PYTHONPATH=str(Path(xlii.__file__).resolve().parents[1]), XLII_CONFIG_DIR=str(cfg_dir))
    return subprocess.run([sys.executable, "-c", child], env=env, cwd=str(tmp_path), timeout=60).returncode


def test_one_yes_sends_a_paid_line_once_even_when_the_runner_dies_after_it_sent(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/grok-film-g3, 2026-10-16 (H1, repro_kill: a runner killed after the paid POST replayed the approval on resume — two renders for one yes)"""
    api = use_fake_api(monkeypatch, cfg_dir)
    folder = _film(tmp_path)
    rec = _post(tmp_path, _render_toml('[[step]]\nid = "after"\nrun = "echo {{steps.render.output}} >> log"\n'))
    R.run_due()
    R.approve(rec["id"])
    assert _kill_after_the_post(tmp_path, cfg_dir) == 9
    assert len(api.posts) == 1 and R.load(rec["id"])["state"] == R.RUNNING
    assert not [p for p in (folder / "renders").iterdir() if p.name.startswith(".intent-")]   # merged
    (out,) = R.run_due(now=__import__("time").time() + 600)          # the next runner: the lease is dead
    assert out["state"] == R.WAITING and out["reason"] == R.OWNER and len(api.posts) == 1   # never replayed
    ask = out["ask"]
    assert ask["again"] == 1 and ask["command"] == RENDER
    assert "may already have been sent before the runner stopped" in ask["reason"]
    assert "renders/req-1.json: request req-1, running" in ask["replay"] and "this scene's prompt" in ask["replay"]
    assert "it may already have been sent" in R.render_record(out)
    R.approve(rec["id"])                                               # the owner looked, and says again
    (done,) = R.run_due()
    assert done["state"] == R.DONE and len(api.posts) == 2
    assert _lines(tmp_path / "proj" / "log") == ["req-2"]
    assert R.plan_counts(done) == {"asked": 2, "approved": 2, "usd": 1.92}
    api.close()


def test_a_render_that_died_mid_send_leaves_its_intent_on_the_folder(tmp_path, monkeypatch):
    """source: live review of feat/grok-film-g3, 2026-10-16 (H1: start writes an intent before the POST; an orphan is discoverable, and the resume ask names it)"""
    from xlii.instrument_scripts import grok_video as gv

    folder = _film(tmp_path)
    desk = str(tmp_path / "proj")
    monkeypatch.setattr(gv, "api_key", lambda: "k")
    monkeypatch.setattr(gv, "assert_live", lambda what: None)

    def dies(*a, **k):
        raise ConnectionResetError("the connection dropped after the request went out")

    monkeypatch.setattr("xlii.media_client.generate_video_start", dies)
    code = gv.main(["start", str(folder), "--desk", desk, "--prompt=a fox", "--refs=refs/sample_cast.png",
                    "--duration", "8"])
    # a send that died after it left "may have been sent": exit 3, the spend
    # grants' settle marker (proposals/spend-grants.md, review 2026-10-18)
    from xlii.instrument_scripts import SENT_UNKNOWN_EXIT

    assert code == SENT_UNKNOWN_EXIT
    (intent,) = [p for p in (folder / "renders").iterdir() if p.name.startswith(".intent-")]
    rec = json.loads(intent.read_text())
    assert rec["status"] == "sending" and rec["duration"] == 8
    note = gv.replay_note("start", {"folder": ".xlii/agents/iris/film/one", "prompt": "a fox"}, desk, 0)
    assert f"renders/{intent.name}: sent at" in note and "no request id recorded" in note
    assert "this scene's prompt" in note


def test_a_paid_line_is_shown_whole_never_redacted(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/grok-film-g3, 2026-10-16 (L4: what the owner is shown of a paid line is what is POSTed; a value that cannot be shown faithfully is refused by name)"""
    api = use_fake_api(monkeypatch, cfg_dir)
    _film(tmp_path)
    line = RENDER.replace("'a fox crosses the bar'", "'a fox --password=hunter2hunter2 crosses'")
    _post(tmp_path, f'name = "job"\n[[step]]\nid = "render"\nslash = {json.dumps(line)}\n')
    (out,) = R.run_due()
    assert out["ask"]["command"] == line and "[redacted]" not in out["ask"]["command"]
    glyph = RENDER.replace("'a fox crosses the bar'", "'a fox ␊ crosses'")
    _post(tmp_path, f'name = "job"\n[[step]]\nid = "render"\nslash = {json.dumps(glyph)}\n')
    outs = R.run_due()
    bad = next(o for o in outs if o["state"] == R.FAILED)
    assert "can't be shown faithfully: a value holds one of the display's escape marks" in bad["error"]
    assert api.posts == []
    api.close()


def test_paid_lines_are_counted_once_per_request_and_priced_by_the_card(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/grok-film-g3, 2026-10-16 (L6: asked counts once per request id; dollars come from the card's price, never from words in the preview)"""
    api = use_fake_api(monkeypatch, cfg_dir)
    _film(tmp_path)
    line = RENDER.replace("'a fox crosses the bar'", "'the sign says ≈ $999.00 for 1 s'")
    rec = _post(tmp_path, f'name = "job"\n[[step]]\nid = "render"\nslash = {json.dumps(line)}\n')
    (out,) = R.run_due()
    assert out["ask"]["usd"] == 0.96
    R.approve(rec["id"])
    (done,) = R.run_due()
    assert R.plan_counts(done) == {"asked": 1, "approved": 1, "usd": 0.96}
    again = dict(done)
    R._count_plan(again, "asked", {"request": out["ask"]["request"]})
    assert R.plan_counts(again)["asked"] == 1                           # the same request, not counted twice
    api.close()


def test_a_value_holding_a_placeholder_is_text_not_a_missing_param(tmp_path, cfg_dir):
    """source: live review of feat/grok-film-g3, 2026-10-16 (L3: only the card's template is read for unfilled ${…}; a stranger's ${word} fills its element as text)"""
    _post(tmp_path, 'name = "job"\n[params.w]\nrequired = true\n'
                    '[[step]]\nslash = "/play fake-act poke what={{w}}"\n', args={"w": "${HOME} and ${nope}"})
    done = [o for o in R.run_due() if o["state"] == R.DONE]
    assert done and _lines(tmp_path / "poked.txt")[-1].endswith(" ${HOME} and ${nope}")


def test_a_long_reply_reaches_the_script_on_stdin_and_never_trips_the_seal(tmp_path, cfg_dir):
    """source: live review of feat/grok-film-g3, 2026-10-16 (L2: a reply over argv's 128 KiB reaches the program on stdin; L5: a data param's free text is never read as a path)"""
    import xlii.instrument_run as ir
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest
    from xlii.seat_caps import porter_quarantine

    manifest = parse_manifest(Plugin(id="film").read_raw())
    action = manifest.get_action("scenes")
    assert action.stdin == "reply" and not any("reply" in a for a in action.argv)
    inbox = str(porter_quarantine()[0])
    merged = {"name": "x", "pin": "p", "model": "grok-imagine-video-1.5", "reply": f"see {inbox}/a.png"}
    assert ir._check_param_paths(manifest, action, dict(merged), desk_root=str(tmp_path), seat="house") == ""
    gather = manifest.get_action("gather")
    assert "quarantine" in ir._check_param_paths(manifest, gather, {"name": f"{inbox}/x"},
                                                 desk_root=str(tmp_path), seat="house")
    big = "x" * (300 * 1024)
    py = sys.executable
    card = parse_manifest(f"""---
id: echo-len
name: e
style: instrument
description: d
effect: local-system
trust: subscription
risk: act
probe: {{binary: python3}}
transport: {{kind: argv}}
actions:
  - id: count
    description: c
    risk: act
    stdin: body
    argv: [{json.dumps(py)}, "-c", "import sys; print(len(sys.stdin.read()))"]
    params:
      body: {{required: true}}
---
""")
    code, out, err = ir.run_instrument_action(card, card.get_action("count"), {"body": big}, desk=str(tmp_path),
                                              seat="house")
    assert (code, out.strip(), err) == (0, str(len(big)), "")
