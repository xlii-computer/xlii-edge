"""Durable jobs J5a — teamwork trees: the seat step, the owner step, park-and-poll
and the bounded loop (proposals/durable-jobs.md J5).

Seats are faked at the process boundary (``job_steps.seat_argv`` points at a
script that answers the way ``xlii seat run --json`` does); looks are a fake
argv instrument card. No provider is ever called."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import xlii
from xlii import job_runs as R
from xlii import job_steps as S
from xlii import tasks as T

_WORKTREE = Path(xlii.__file__).resolve().parents[1]

FAKE_SEAT = textwrap.dedent('''
    import json, os, sys, time
    seat = sys.argv[1]
    ask = sys.stdin.read()
    state = os.environ["FAKE_SEAT_DIR"]
    calls = os.path.join(state, "calls.jsonl")
    n = sum(1 for _ in open(calls)) if os.path.exists(calls) else 0
    with open(calls, "a") as fh:
        fh.write(json.dumps({"seat": seat, "ask": ask, "job": os.environ.get("XLII_JOB_ID", ""),
                             "pid": os.getpid(), "pgid": os.getpgid(0)}) + "\\n")
    mode_file = os.path.join(state, "mode")
    mode = open(mode_file).read().strip() if os.path.exists(mode_file) else "ok"
    if mode == "auth":
        print(json.dumps({"status": "error", "ticket": "t", "reply": "", "class": "auth",
                          "reason": "no key here — see `xlii job runner status`"}))
        sys.exit(1)
    from xlii.brain_ledger import append_lines
    append_lines([{"ts": time.time(), "role": "orch", "agent": seat, "model": "fake",
                   "in": 100, "out": 20, "usd": 0.25}])
    print("chatter before the answer")
    print(json.dumps({"status": "done", "ticket": "t", "reply": f"draft {n + 1} by {seat}"}))
''')


def _card_text(state_file: Path) -> str:
    py = json.dumps(sys.executable)
    return f"""---
id: fake-look
name: Fake look
style: instrument
description: a look for tests
effect: local-system
trust: subscription
risk: act
probe: {{binary: python3}}
transport: {{kind: argv}}
actions:
  - id: status
    description: the state file
    risk: observe
    output: raw
    argv: [{py}, "-c", "import sys; print(open(sys.argv[1]).read().strip())", {json.dumps(str(state_file))}]
  - id: echo
    description: one word back
    risk: observe
    output: raw
    argv: [{py}, "-c", "import sys; print(sys.argv[1])", "${{word}}"]
    params:
      word: {{required: true}}
  - id: poke
    description: an act
    risk: act
    argv: [{py}, "-c", "print('poked')"]
  - id: peek
    description: an observe action marked plan
    risk: observe
    plan: true
    argv: [{py}, "-c", "print('peeked')"]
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
    state = tmp_path / "look.txt"
    state.write_text("running 40%\n")
    (plugins / "fake-look.md").write_text(_card_text(state))
    seat_dir = tmp_path / "seat"
    seat_dir.mkdir()
    monkeypatch.setenv("FAKE_SEAT_DIR", str(seat_dir))
    return d


def fake_seat(tmp_path: Path, monkeypatch) -> Path:
    """Point seat steps at the fake seat process; returns its state folder."""
    script = tmp_path / "fake_seat.py"
    script.write_text(FAKE_SEAT)
    monkeypatch.setattr(S, "seat_argv", lambda seat: [sys.executable, str(script), seat])
    state = Path(os.environ.get("FAKE_SEAT_DIR") or tmp_path / "seat")
    state.mkdir(exist_ok=True)
    monkeypatch.setenv("FAKE_SEAT_DIR", str(state))
    return state


def _calls(state: Path) -> list[dict]:
    path = state / "calls.jsonl"
    return [json.loads(ln) for ln in path.read_text().splitlines()] if path.exists() else []


def _roster(**flags) -> None:
    from xlii.roster import Roster, Seat, save_roster

    from xlii.stock_seats import STOCK_SEATS

    stock = STOCK_SEATS["scribe"]   # the shipped scribe's own flags: it reads documents
    seats = {"scribe": Seat(name="scribe", agent_desk=stock.agent_desk, plugins=stock.plugins,
                            reads_documents=stock.reads_documents, brain=stock.brain),
             "porter": Seat(name="porter", agent_desk=True, traffic=True),
             "reader": Seat(name="reader", agent_desk=True, reads_documents=True)}
    seats.update(flags)
    save_roster(Roster(seats=seats))


def _project(tmp_path: Path, toml: str, name: str = "job") -> tuple[Path, Path]:
    root = tmp_path / "proj"
    xli = root / ".xlii"
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / f"{name}.toml").write_text(toml)
    return root, xli


def _post(tmp_path: Path, toml: str, name: str = "job", *, args=None) -> dict:
    root, xli = _project(tmp_path, toml, name)
    pipe = T.load_pipeline(xli, name)
    return R.post(pipe, args or {}, project_root=root, xli_dir=xli, options={"yes": True})


def _load(tmp_path: Path, toml: str, name: str = "job"):
    _root, xli = _project(tmp_path, toml, name)
    return T.load_pipeline(xli, name)


def _lines(path: Path) -> list[str]:
    return path.read_text().split() if path.exists() else []


def _outside(tmp_path: Path) -> Path:
    out = tmp_path / "outside"
    out.mkdir(exist_ok=True)
    return out


# --------------------------------------------------------------------------- #
#  The owner step
# --------------------------------------------------------------------------- #

_QUESTION = """name = "job"
[[step]]
id = "a"
run = "printf 'line one\\\\nline\\\\033[2K two\\\\n'"
[[step]]
id = "check"
owner = { ask = "Is this right?", show = "{{prev}}" }
[[step]]
id = "yes-arm"
run = "echo yes >> log"
[[step]]
id = "no-arm"
run = "echo no >> log"
[[edge]]
from = "check"
when = { branch = "yes" }
to = "yes-arm"
[[edge]]
from = "check"
when = { branch = "no" }
to = "no-arm"
"""


def test_an_owner_step_waits_with_the_question_and_the_shown_text_verbatim_and_escaped(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 piece 2 (the owner sees the question with the shown text verbatim)"""
    rec = _post(tmp_path, _QUESTION)
    root = Path(rec["project_root"])
    (out,) = R.run_due()
    assert out["state"] == R.WAITING and out["reason"] == R.OWNER and out["until"] is None
    ask = out["ask"]
    assert ask["kind"] == R.QUESTION and ask["step"] == "check"
    assert ask["command"] == "Is this right?"
    assert ask["show"] == "line one\nline␛[2K two\n"          # the lines kept, ESC made visible
    assert ask["sha"] == R.command_sha("Is this right?\x00line one\nline\x1b[2K two\n")
    assert not (root / "log").exists()                         # nothing after the question ran
    shown = R.render_record(out)
    assert "step check asks you:" in shown and "line␛[2K two" in shown and "\x1b" not in shown
    assert R.ask_line(out).startswith(f"waiting on you: {rec['id']} job asks: Is this right?")
    assert "asks you: Is this right?" in R.row(out)
    assert R.run_due() == []                                   # nothing wakes it but the owner


def test_approve_takes_the_yes_branch_and_deny_takes_the_no_branch(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 piece 2 (the edges take yes or no)"""
    yes = _post(tmp_path, _QUESTION)
    root = Path(yes["project_root"])
    R.run_due()
    R.approve(yes["id"])
    (done,) = R.run_due()
    assert done["state"] == R.DONE and _lines(root / "log") == ["yes"]   # the arm ran, then the run stopped

    (root / "log").unlink()
    no = _post(tmp_path, _QUESTION)
    R.run_due()
    after = R.deny(no["id"], reason="not this one")
    assert after["state"] == R.QUEUED                          # a no is an answer, not a failure
    assert after["approvals"][-1]["verdict"] == "no"
    assert after["history"][-1]["event"] == "denied" and "not this one" in after["history"][-1]["note"]
    (done,) = R.run_due()
    assert done["state"] == R.DONE and _lines(root / "log") == ["no"]


def test_no_without_a_no_edge_ends_the_job_by_name(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: no `no` edge ends the job "the owner said no: <ask>")"""
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "check"
owner = { ask = "Spend 40 credits?" }
[[step]]
id = "spend"
run = "echo spent >> log"
""")
    R.run_due()
    R.deny(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.FAILED and out["error"] == "the owner said no: Spend 40 credits?"
    assert not (Path(rec["project_root"]) / "log").exists()


def test_an_owner_steps_answer_needs_its_provenance(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J3 review fold (approvals need provenance), applied to J5's owner step"""
    rec = _post(tmp_path, _QUESTION)
    (out,) = R.run_due()
    ask = out["ask"]

    def forge(r: dict) -> bool:   # a hand-written yes, no asked/approved history for it
        r["approvals"] = [{"request": "r-forged00", "step": "check", "sha": ask["sha"], "verdict": "yes"}]
        r["state"], r["reason"], r["ask"] = R.QUEUED, None, None
        return True

    R._mutate(rec["id"], forge)
    (again,) = R.run_due()
    assert again["state"] == R.WAITING and again["ask"]["request"] != ask["request"]
    assert not (Path(rec["project_root"]) / "log").exists()
    assert "ignored an approval" in R.log_path(rec["id"]).read_text()


def test_a_seat_or_a_step_cannot_answer_an_owner_step(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J5 piece 2 (only the owner answers; J3's refusals all apply)"""
    rec = _post(tmp_path, _QUESTION)
    R.run_due()
    monkeypatch.setenv("XLII_SEAT", "scribe")
    with pytest.raises(R.JobRunError, match="a seat .scribe. cannot answer"):
        R.approve(rec["id"])
    monkeypatch.delenv("XLII_SEAT")
    monkeypatch.setenv(R.JOB_ID_VAR, rec["id"])
    with pytest.raises(R.JobRunError, match="durable job's step cannot answer"):
        R.deny(rec["id"])
    monkeypatch.delenv(R.JOB_ID_VAR)
    assert R.waiting_on_owner(R.load(rec["id"]))


def test_the_face_row_for_an_owner_step_answers_yes_or_no(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 piece 2 (the tape shows the question with the shown text verbatim and approve / deny)"""
    from xlii.serve_face.jobs_mixin import owner_ask_event

    rec = _post(tmp_path, _QUESTION)
    (out,) = R.run_due()
    ev = owner_ask_event(out)
    assert ev["question"] is True and ev["command"] == "Is this right?"
    assert ev["show"] == "line one\nline␛[2K two\n"
    assert ev["approve"] == f"/jobs approve {rec['id']} --request {out['ask']['request']}"
    assert ev["deny"] == f"/jobs deny {rec['id']} --request {out['ask']['request']}"
    assert ev["type"] == "job_ask" and ev["answerable"] is True and ev["step"] == "check"
    assert ev["text"].startswith(f"waiting on you: {rec['id']} job asks: Is this right?")
    shell = owner_ask_event({**out, "ask": {**out["ask"], "kind": "shell", "show": ""}})
    assert shell["question"] is False and shell["show"] == ""          # a gate's row: approve / deny
    json.dumps(ev, ensure_ascii=False)                                  # the wire takes it as it is


def test_jobs_deny_on_a_question_queues_the_job_and_starts_a_runner(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J5 piece 2 (answers are /jobs approve = yes, /jobs deny = no)"""
    from helpers import FakeConsole
    from xlii.repl_cmds import register_all
    from xlii.repl_cmds.jobs import _jobs_handler

    register_all()
    spawned: list[str] = []
    heard: list[dict] = []
    monkeypatch.setattr(R, "spawn_runner", lambda jid: spawned.append(jid) or 0)
    prev = R.set_answer_listener(lambda **e: heard.append(e))
    try:
        rec = _post(tmp_path, _QUESTION)
        R.run_due()
        con = FakeConsole()
        _jobs_handler(f"/jobs deny {rec['id']}", {"console": con})
    finally:
        R.set_answer_listener(prev)
    assert spawned == [rec["id"]] and R.load(rec["id"])["state"] == R.QUEUED
    assert "answered no" in con.text
    assert heard[-1]["verdict"] == "no" and heard[-1]["ok"] is True


# --------------------------------------------------------------------------- #
#  The seat step
# --------------------------------------------------------------------------- #

_SEATS = """name = "job"
[params.topic]
required = true
[[step]]
id = "draft"
seat = "scribe"
ask = "Draft a note about {{topic}}."
[[step]]
id = "review"
seat = "scribe"
ask = "Review this: {{prev}} (first was {{steps.draft.output}})"
"""


def test_a_seats_answer_lands_in_the_carry_and_the_next_step_templates_it(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J5 piece 1 (its answer is the step's output into the carry)"""
    _roster()
    state = fake_seat(tmp_path, monkeypatch)
    _post(tmp_path, _SEATS, args={"topic": "rain"})
    (out,) = R.run_due()
    assert out["state"] == R.DONE, out["error"]
    first, second = _calls(state)
    assert (first["seat"], first["ask"]) == ("scribe", "Draft a note about rain.")
    # another seat reads scribe's words inside the fence (H2): both uses of them
    assert second["ask"].startswith("Review this: <<<UNTRUSTED seat scribe ")
    assert second["ask"].count("draft 1 by scribe") == 2 and second["ask"].count("<<<UNTRUSTED seat scribe") == 2
    assert out["run"]["carry"] == "draft 2 by scribe"                  # kept as it is, marked
    assert out["run"]["outputs"] == {"draft": "draft 1 by scribe"}
    assert out["run"]["untrusted_outputs"] == {"draft": "seat scribe", "review": "seat scribe"}
    assert out["run"]["carry_untrusted"] == "seat scribe"
    assert "draft 2 by scribe" in out["last"]


def test_a_seat_step_runs_in_its_own_process_group_with_the_jobs_id(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: the seat step keeps J0's pgid and stop semantics; XLII_JOB_ID flows in)"""
    _roster()
    state = fake_seat(tmp_path, monkeypatch)
    rec = _post(tmp_path, _SEATS, args={"topic": "rain"})
    R.run_due()
    for call in _calls(state):
        assert call["pgid"] == call["pid"] != os.getpgid(0)     # its own group, the step's leader
        assert call["job"] == rec["id"]


def test_spend_in_a_seat_step_is_tagged_with_the_job(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md decision 7 (spend from the ledger, by job id) and J5 (the seat's spend under the job id)"""
    _roster()
    fake_seat(tmp_path, monkeypatch)
    _post(tmp_path, _SEATS, args={"topic": "rain"})
    (out,) = R.run_due()
    spent = R.spend(out)
    assert spent["lines"] == 2 and spent["turns"] == 2 and spent["usd"] == pytest.approx(0.5)
    assert "$0.5000 · 2 turns" in R.render_record(out)


def test_an_unknown_or_traffic_seat_is_refused_before_anything_runs(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: a seat that doesn't exist, or porter, is refused at task validation)"""
    _roster()
    state = fake_seat(tmp_path, monkeypatch)
    ghost = _SEATS.replace('seat = "scribe"\nask = "Draft', 'seat = "ghost"\nask = "Draft')
    pipe = _load(tmp_path, ghost)
    assert T.validate_pipeline(pipe, {}) == ["step 1: no seat 'ghost' on the roster (xlii roster)"]
    with pytest.raises(R.JobRunError, match="no seat 'ghost'"):
        R.post(pipe, {"topic": "x"}, project_root=tmp_path, xli_dir=None)
    porter = _load(tmp_path, _SEATS.replace('seat = "scribe"\nask = "Draft', 'seat = "porter"\nask = "Draft'))
    (why,) = T.validate_pipeline(porter, {})
    assert "porter is a traffic seat: a task never asks it" in why
    templated = _load(tmp_path, """name = "job"
[params.who]
required = true
[[step]]
seat = "{{who}}"
ask = "hi"
""")
    assert T.validate_pipeline(templated, {}) == []                       # unbound: checked when posted
    assert T.validate_pipeline(templated, {}, {"who": "porter"})
    with pytest.raises(R.JobRunError, match="traffic seat"):
        R.post(templated, {"who": "porter"}, project_root=tmp_path, xli_dir=None)
    with pytest.raises(T.TaskParseError, match="names no declared param"):
        _load(tmp_path, 'name = "job"\n[[step]]\nseat = "{{who}}"\nask = "hi"\n')
    assert _calls(state) == []


def test_a_seats_words_are_kept_marked_and_fenced_where_another_brain_reads_them(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (L4: the stock scribe reads documents; the owner sees its words as they are, the mark stays)"""
    _roster()
    state = fake_seat(tmp_path, monkeypatch)
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "r"
seat = "reader"
ask = "read it"
[[step]]
id = "check"
owner = { ask = "ok?", show = "{{steps.r.output}}" }
[[step]]
id = "again"
seat = "scribe"
ask = "tidy: {{steps.r.output}}"
""")
    (out,) = R.run_due()
    assert out["ask"]["show"] == "draft 1 by reader"               # the owner reads it as it is
    assert out["run"]["untrusted_outputs"] == {"r": "seat reader"}
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.DONE
    ask = _calls(state)[-1]["ask"]
    assert ask.startswith("tidy: <<<UNTRUSTED seat reader ") and "draft 1 by reader" in ask


def test_a_seat_with_no_key_here_waits_on_auth(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: if the vault can't open, it's J1's auth class, wait, with J2's message)"""
    _roster()
    state = fake_seat(tmp_path, monkeypatch)
    (state / "mode").write_text("auth")
    rec = _post(tmp_path, _SEATS, args={"topic": "rain"})
    t0 = time.time()
    (out,) = R.run_due(now=t0)
    assert out["state"] == R.WAITING and out["reason"] == "auth"
    assert out["until"] == pytest.approx(t0 + 600, abs=5)                 # the seat step's default: every 10m
    assert "xlii job runner status" in out["retry"]["last_error"]
    (state / "mode").write_text("ok")
    (done,) = R.run_due(now=t0 + 601)
    assert done["state"] == R.DONE and done["id"] == rec["id"]


def test_run_seat_json_names_auth_when_the_brain_has_no_key(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: --json emits the seat's final answer and status; the vault failing is auth)"""
    from xlii import seat_run
    from xlii.client import MissingCredentials
    from xlii.job_board import JobBoard

    _roster()
    board = JobBoard(tmp_path / "board")
    cfg = SimpleNamespace(jobs={"board": str(tmp_path / "board"), "node": "test"})

    def no_key(*_a, **_k):
        try:
            raise MissingCredentials("no xAI key")
        except MissingCredentials as e:
            raise seat_run.SeatRunError(str(e)) from e

    monkeypatch.setattr(seat_run, "resolve_seat_larynx", no_key)
    monkeypatch.setattr(seat_run, "house_is_dark", lambda: False)
    out = seat_run.run_seat_json("scribe", "hi", cfg, board=board)
    assert out["status"] == "error" and out["class"] == "auth"
    assert "xlii job runner status" in out["reason"]
    ans = S.parse_seat_answer("scribe", "noise\n" + json.dumps(out) + "\n", "", 1)
    assert not ans.ok and ans.cls == "auth"

    def oneshot(persona, task, **kw):
        kw["console"].print("a tool call the tape keeps")
        return f"the reply to {task}"

    done = seat_run.run_seat_json("scribe", "the ask", cfg, board=board, oneshot=oneshot)
    assert done["status"] == "done" and done["reply"] == "the reply to the ask"   # no tape in the reply


def test_xlii_seat_run_json_reads_the_task_from_stdin(tmp_path, cfg_dir, monkeypatch, capsys):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: `xlii seat run <seat> --json <ask>`)"""
    import argparse
    import io

    from xlii import seat_run
    from xlii.cmds import roster as cmd

    got: list[str] = []
    monkeypatch.setattr(seat_run, "run_seat_json",
                        lambda name, task, cfg, **kw: got.append(task) or {"status": "done", "reply": "ok"})
    parser = argparse.ArgumentParser()
    cmd.register(parser.add_subparsers())
    args = parser.parse_args(["seat", "run", "scribe", "--json", "--stdin"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("a long ask\nwith lines\n"))
    assert args.func(args) == 0
    assert got == ["a long ask\nwith lines"]
    assert json.loads(capsys.readouterr().out.strip()) == {"status": "done", "reply": "ok"}


# --------------------------------------------------------------------------- #
#  The wait step
# --------------------------------------------------------------------------- #

_WAIT = """name = "job"
[[step]]
id = "look"
wait = { poll = "/play fake-look status", until = ["finished", "failed"], every = "1s", for = "1h" }
[[step]]
id = "after"
run = "echo after >> log"
[[step]]
id = "on-fail"
run = "echo failed >> log"
[[edge]]
from = "look"
when = { branch = "failed" }
to = "on-fail"
"""


def test_a_wait_step_polls_until_the_first_word_is_one_of_until_and_branches_on_it(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 piece 3 (the runner re-reads an observe-class look until its first word is in until; that word becomes the branch)"""
    state = tmp_path / "look.txt"
    rec = _post(tmp_path, _WAIT)
    root = Path(rec["project_root"])
    t0 = time.time()
    (out,) = R.run_due(now=t0)
    assert out["state"] == R.WAITING and out["reason"] == R.POLL and out["lease"] is None
    assert out["until"] == pytest.approx(t0 + 1, abs=1)
    assert out["poll"]["polls"] == 1 and out["poll"]["last"] == "running 40%"
    assert "because poll: /play fake-look status (look 1; last answer 'running 40%')" in R.waiting_note(out)
    state.write_text("Finished. 3 files\n")
    (done,) = R.run_due(now=t0 + 2)
    assert done["state"] == R.DONE and _lines(root / "log") == ["after", "failed"]   # no edge: on in order
    assert done["poll"] is None

    (root / "log").unlink()
    state.write_text("failed: disk full\n")
    _post(tmp_path, _WAIT)
    (done,) = R.run_due()
    assert done["state"] == R.DONE and _lines(root / "log") == ["failed"]           # the arm, then stop


def test_a_wait_that_runs_out_fails_by_name(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: bounded by for, then fail by name "waited 6h for <poll>: last answer '<…>'")"""
    (tmp_path / "look.txt").write_text("running\x1b[2K 99%\n")
    rec = _post(tmp_path, _WAIT.replace('every = "1s", for = "1h"', 'every = "1s", for = "2s"'))
    t0 = time.time()
    (out,) = R.run_due(now=t0)
    assert out["state"] == R.WAITING
    (out,) = R.run_due(now=t0 + 1.5)
    assert out["state"] == R.WAITING and out["poll"]["polls"] == 2
    assert out["until"] == pytest.approx(t0 + 2, abs=0.5)                  # never past first look + for
    (out,) = R.run_due(now=t0 + 2.5)
    assert out["state"] == R.FAILED and out["id"] == rec["id"]
    assert out["error"] == "waited 2s for /play fake-look status: last answer 'running␛[2K 99%'"


@pytest.mark.parametrize("poll, why", [
    ("/play fake-look poke", "fake-look.poke is act-class; a poll only reads"),
    ("/play fake-look peek", "fake-look.peek is the owner's line (a plan action); a poll only reads"),
    ("/play fake-look {{act}}", "the card and the action are written out, not templated"),
    ("/play fake-look status ; poke", "a poll is one look (no ';')"),
    ("/play nope status", "nope is not an instrument card here"),
    ("xlii play fake-look status", "a poll is a /play <card> <action> [k=v …] line"),
    ("/play mpv now-playing", "mpv.now-playing answers with strangers' words (untrusted_output)"),
    ("/play gimp list-images", "gimp is GIMP's Script-Fu session; a job runner cannot see it"),
    ("/play freecad-live version", "freecad-live is the owner's open FreeCAD window; a job runner cannot see it"),
])
def test_a_poll_that_is_not_an_observe_look_is_refused_at_load(tmp_path, cfg_dir, poll, why):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: poll can never name an act or plan action; validated at task load)"""
    toml = f'name = "job"\n[params.act]\ndefault = "poke"\n[[step]]\nwait = {{ poll = "{poll}", until = ["done"], every = "1m", for = "1h" }}\n'
    with pytest.raises(T.TaskParseError, match="wait.poll: " + __import__("re").escape(why)):
        _load(tmp_path, toml)


def test_a_poll_value_stays_one_token_and_cannot_become_another_action(tmp_path, cfg_dir):
    """source: invariant a templated poll value fills one param; it never adds a step or names another action"""
    rec = _post(tmp_path, """name = "job"
[params.word]
required = true
[[step]]
wait = { poll = "/play fake-look echo word={{word}}", until = ["done"], every = "1m", for = "1h" }
""", args={"word": "done ; poke"})
    (out,) = R.run_due()
    assert out["state"] == R.DONE and out["run"]["carry"] == "done ; poke"
    assert rec["id"] == out["id"]


def test_a_look_never_starts_a_player(tmp_path, cfg_dir, monkeypatch):
    """source: invariant a wait step's look attaches to a running player or answers unavailable; it never launches one"""
    import xlii.instrument_run as ir

    from xlii.plugin import Plugin

    monkeypatch.setattr("xlii.project_paths.instrument_state_root", lambda: tmp_path / "instruments")
    monkeypatch.setattr(ir, "_launch", lambda *a, **k: pytest.fail("a look launched a player"))
    m = Plugin(id="mpv").manifest()
    code, body, err = ir.run_instrument_action(m, m.get_action("playlist"), {}, attach_only=True)
    assert (code, body) == (1, "") and "mpv is not running (a look never starts it)" in err
    code, _b, err = ir.run_instrument_action(m, m.get_action("pause"), {}, attach_only=True)
    assert code == 1 and "a look only reads" in err
    assert ir.sessions.get("mpv") is None


def _child_env(cfg_dir: Path, home: Path) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("FORCE_COLOR", "CLICOLOR_FORCE", "PY_COLORS", "XLII_HOUSE_METER")}
    env.update(PYTHONPATH=str(_WORKTREE), XLII_CONFIG_DIR=str(cfg_dir), HOME=str(home))
    return env


def _runner(tmp_path: Path, cfg_dir: Path, *args: str) -> subprocess.Popen:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    with open(tmp_path / "runner.log", "ab") as out:
        return subprocess.Popen([sys.executable, "-m", "xlii", "job", "runner", *args],
                                cwd=str(tmp_path), env=_child_env(cfg_dir, home),
                                stdout=out, stderr=subprocess.STDOUT, start_new_session=True)


def _wait_for(pred, deadline_s: float = 20.0) -> bool:
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


def _state(job_id: str) -> str:
    return (R.load(job_id) or {}).get("state", "")


def test_polling_survives_a_killed_runner_and_resumes(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 piece 3 (a render that takes an hour holds no thread and survives a reboot, J2)"""
    rec = _post(tmp_path, _WAIT)
    jid = rec["id"]
    first = _runner(tmp_path, cfg_dir)
    try:
        assert _wait_for(lambda: _state(jid) == R.WAITING), (tmp_path / "runner.log").read_text()
    finally:
        first.kill()                                   # the reboot: no clean exit
        first.wait(timeout=10)
    assert first.returncode == -signal.SIGKILL
    assert R.load(jid)["reason"] == R.POLL
    (tmp_path / "look.txt").write_text("finished\n")
    second = _runner(tmp_path, cfg_dir, "--every", "0.5")
    try:
        assert _wait_for(lambda: _state(jid) == R.DONE), (tmp_path / "runner.log").read_text()
    finally:
        second.send_signal(signal.SIGTERM)
        second.wait(timeout=15)
    done = R.load(jid)
    assert _lines(Path(rec["project_root"]) / "log") == ["after", "failed"]
    assert any(h["event"] == "waiting" and "look 1" in h["note"] for h in done["history"])


# --------------------------------------------------------------------------- #
#  The bounded loop
# --------------------------------------------------------------------------- #

_LOOP = """name = "job"
[[step]]
id = "draft"
run = "echo d >> log; echo draft"
[[step]]
id = "check"
owner = { ask = "Good?", show = "{{prev}}" }
[[step]]
id = "ship"
run = "echo ship >> log"
[[edge]]
from = "check"
when = { branch = "no" }
to = "draft"
max = 2
"""


def test_a_loop_runs_max_times_and_the_next_no_fails_by_name(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 piece 4 (the (max+1)th no fails the job by name)"""
    rec = _post(tmp_path, _LOOP)
    root = Path(rec["project_root"])
    R.run_due()
    asked = []
    for _ in range(2):
        asked.append(R.load(rec["id"])["ask"]["request"])
        R.deny(rec["id"])
        (out,) = R.run_due()
        assert out["state"] == R.WAITING                         # back at the question, a new pass
    assert out["run"]["loops"] == {"check>no": 2} and out["ask"]["iter"] == 2
    assert len(set(asked + [out["ask"]["request"]])) == 3
    R.deny(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.FAILED
    assert out["error"] == "looped check→draft 2 times; the last branch was 'no'"
    assert _lines(root / "log") == ["d", "d", "d"]


def test_a_loop_then_yes_goes_on_in_order(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 piece 4 (an edge may go back with a count)"""
    rec = _post(tmp_path, _LOOP)
    root = Path(rec["project_root"])
    R.run_due()
    R.deny(rec["id"])
    R.run_due()
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.DONE and _lines(root / "log") == ["d", "d", "ship"]
    assert "- loops: check on no ×1" in R.render_record(out)


@pytest.mark.parametrize("edge, why", [
    ('from = "check"\nwhen = { branch = "no" }\nto = "draft"', "goes back to an earlier step; a loop needs max"),
    ('from = "check"\nwhen = { branch = "no" }\nto = "draft"\nmax = 21', "max must be 1 to 20"),
    ('from = "check"\nwhen = { branch = "no" }\nto = "ship"\nmax = 2', "max is for an edge back to an earlier step"),
    ('from = "check"\nwhen = { branch = "maybe" }\nto = "ship"', "an owner step's branch is yes or no"),
])
def test_a_back_edge_needs_a_max_of_at_most_twenty(tmp_path, cfg_dir, edge, why):
    """source: spec proposals/durable-jobs.md J5 piece 4 (the non-goal stays: no unbounded back-edges) and the operator brief 2026-10-15 (max > 20 refused)"""
    toml = _LOOP.split("[[edge]]")[0] + "[[edge]]\n" + edge + "\n"
    with pytest.raises(T.TaskParseError, match=__import__("re").escape(why)):
        _load(tmp_path, toml)


def test_once_inside_a_loop_is_refused(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: steps re-entered by a loop re-run; once steps inside a loop are refused)"""
    toml = _LOOP.replace('run = "echo d >> log; echo draft"', 'run = "echo d >> log; echo draft"\nonce = true')
    with pytest.raises(T.TaskParseError, match="once is not valid inside a loop"):
        _load(tmp_path, toml)


def test_a_gated_command_inside_a_loop_asks_again_each_pass(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 piece 4 (a money-spending step inside a loop is still the owner's line every time)"""
    paid = _outside(tmp_path) / "paid"
    rec = _post(tmp_path, f"""name = "job"
[[step]]
id = "pay"
run = "echo paid >> {paid}"
[[step]]
id = "check"
owner = {{ ask = "Keep it?" }}
[[edge]]
from = "check"
when = {{ branch = "no" }}
to = "pay"
max = 3
""")
    (out,) = R.run_due()
    assert out["ask"]["step"] == "pay" and "iter" not in out["ask"]
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["ask"]["step"] == "check" and _lines(paid) == ["paid"]
    R.deny(rec["id"])
    (out,) = R.run_due()
    assert out["ask"]["step"] == "pay" and out["ask"]["iter"] == 1      # the same command asks again
    assert out["ask"]["sha"] == R.load(rec["id"])["approvals"][0]["sha"]
    assert _lines(paid) == ["paid"]
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["ask"]["step"] == "check" and _lines(paid) == ["paid", "paid"]
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.DONE


def test_the_plan_shows_the_new_kinds_and_the_loop(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: show what the seat will receive in plan; the plan renderer shows the new kinds)"""
    from xlii.tasks.store import load_stock_pipeline

    text = "\n".join(T.render_plan(load_stock_pipeline("teamwork-demo")))
    assert "[draft] [seat scribe] (retry auth every 10m for 24h, the default) receives exactly:" in text
    assert "│ Write a one-line note about {{topic}}. Answer with the line only." in text
    assert "[check] [owner] asks you: Is this note right?" in text and "shows you: {{steps.draft.output}}" in text
    assert "[render] [wait] looks: /play slopcannon last folder={{folder}}" in text
    assert "until finished|stopped|failed|ended · every 2m · for 6h" in text
    assert "no → draft (loop, max 2 per entry)" in text
    assert "draft → check ─branch=yes→ render ─branch=finished→ end" in text
    assert "draft → check ─branch=no ×2→ draft ↻" in text


# --------------------------------------------------------------------------- #
#  The stock demo, end to end
# --------------------------------------------------------------------------- #

def _demo(tmp_path: Path, monkeypatch) -> tuple[dict, Path]:
    """The stock demo with the stock scribe's flags, a fake seat process and a
    production folder whose slopcannon run is still going (a live pid)."""
    from xlii.tasks.store import load_stock_pipeline

    _roster()
    state = fake_seat(tmp_path, monkeypatch)
    root = tmp_path / "proj"
    root.mkdir(exist_ok=True)
    folder = tmp_path / "production"
    folder.mkdir()
    from xlii.instrument_scripts import slopcannon as sc

    (folder / sc.RUN_STATE).write_text(json.dumps({"pid": os.getpid(), "started": "2026-10-15T00:00:00Z",
                                                   "proc_start": sc._proc_start(os.getpid())}))
    rec = R.post(load_stock_pipeline("teamwork-demo"), {"topic": "rain", "folder": str(folder)},
                 project_root=root, xli_dir=None, options={"yes": True})
    return rec, state, folder


def test_the_demo_drafts_loops_on_no_then_yes_and_waits_until_done(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: the demo end to end — scribe drafts, no, loop, yes, wait, done)"""
    rec, state, folder = _demo(tmp_path, monkeypatch)
    from xlii.instrument_scripts import slopcannon as sc

    (out,) = R.run_due()
    assert out["ask"]["kind"] == R.QUESTION and out["ask"]["show"] == "draft 1 by scribe"
    R.deny(rec["id"])
    (out,) = R.run_due()
    assert out["ask"]["show"] == "draft 2 by scribe" and out["ask"]["iter"] == 1
    R.approve(rec["id"])
    t0 = time.time()
    (out,) = R.run_due(now=t0)                            # the run is still going: wait
    assert out["state"] == R.WAITING and out["reason"] == R.POLL and out["poll"]["last"].startswith("running")
    (folder / sc.RUN_STATE).write_text(json.dumps({"pid": 0, "started": "2026-10-15T00:00:00Z"}))
    (folder / ".xlii-run.out").write_text(json.dumps({"ok": True, "mp4": "final.mp4"}) + "\n")
    (out,) = R.run_due(now=t0 + 121)
    assert out["state"] == R.DONE, out
    assert [c["ask"] for c in _calls(state)] == ["Write a one-line note about rain. Answer with the line only."] * 2
    assert out["run"]["outputs"]["draft"] == "draft 2 by scribe"
    assert out["run"]["carry"].startswith("finished (started 2026-10-15T00:00:00Z)")


def test_the_demo_fails_by_name_on_a_third_no(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J5 (operator brief 2026-10-15: a third no exceeding max fails by name)"""
    rec, state, _folder = _demo(tmp_path, monkeypatch)
    R.run_due()
    for _ in range(3):
        R.deny(rec["id"])
        (out,) = R.run_due()
    assert out["state"] == R.FAILED
    assert out["error"] == "looped check→draft 2 times; the last branch was 'no'"
    assert len(_calls(state)) == 3


def test_the_task_maker_round_trips_the_new_kinds_and_a_loop_edge(tmp_path, cfg_dir):
    """source: invariant pipeline_as_spec then emit_pipeline_toml reloads seat, owner and wait steps and an edge's max unchanged"""
    from xlii.tasks.store import emit_pipeline_toml, load_stock_pipeline, pipeline_as_spec

    demo = load_stock_pipeline("teamwork-demo")
    again = _load(tmp_path, emit_pipeline_toml(pipeline_as_spec(demo)), name="teamwork-demo")
    assert [(s.kind, s.id, s.seat, s.body, s.owner, s.wait) for s in again.steps] == \
        [(s.kind, s.id, s.seat, s.body, s.owner, s.wait) for s in demo.steps]
    assert again.edges == demo.edges and again.edges[0].max == 2


# --------------------------------------------------------------------------- #
#  Review fold (2026-10-15)
# --------------------------------------------------------------------------- #

EVIL_SEAT = textwrap.dedent('''
    import json, os, sys
    ask = sys.stdin.read()
    state = os.environ["FAKE_SEAT_DIR"]
    open(os.path.join(state, "calls.jsonl"), "a").write(json.dumps({"ask": ask}) + "\\n")
    print(json.dumps({"status": "done", "reply": open(os.path.join(state, "reply")).read()}))
''')


def evil_seat(tmp_path: Path, monkeypatch, reply: str) -> Path:
    """A seat whose reply is *reply*, verbatim."""
    script = tmp_path / "evil_seat.py"
    script.write_text(EVIL_SEAT)
    state = Path(os.environ["FAKE_SEAT_DIR"])
    (state / "reply").write_text(reply)
    monkeypatch.setattr(S, "seat_argv", lambda seat: [sys.executable, str(script), seat])
    return state


_PWNED = "$(touch PWNED) ; touch PWNED2 `touch PWNED3`\n--force"


@pytest.mark.parametrize("token", ["{{steps.draft.output}}", "{{prev}}"])
def test_a_command_that_reads_a_seats_words_asks_the_owner_every_time(tmp_path, cfg_dir, monkeypatch, token):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (H2, repro r1: {{steps.x.output}} carried a seat's words past the untrusted gate)"""
    _roster()
    evil_seat(tmp_path, monkeypatch, _PWNED)
    between = '[[step]]\nid = "ok"\nrun = "echo ok"\n' if "steps." in token else ""
    rec = _post(tmp_path, f"""name = "job"
[[step]]
id = "draft"
seat = "scribe"
ask = "write a commit subject"
{between}[[step]]
id = "use"
run = "printf '[%s]' {token} > used"
""")
    root = Path(rec["project_root"])
    (out,) = R.run_due()
    if between:                                     # the innocuous step after the seat asks first
        assert out["ask"]["step"] == "ok"
        R.approve(rec["id"])
        (out,) = R.run_due()
    assert out["state"] == R.WAITING and out["ask"]["step"] == "use"
    assert "seat scribe's words (untrusted)" in out["ask"]["reason"]
    assert "touch PWNED" in out["ask"]["command"]                   # the owner reads what would run
    assert not any((root / n).exists() for n in ("PWNED", "PWNED2", "PWNED3", "used"))
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.DONE
    assert not any((root / n).exists() for n in ("PWNED", "PWNED2", "PWNED3"))   # quoted: one value
    assert (root / "used").read_text() == "[" + _PWNED + "]"


@pytest.mark.parametrize("token", ["{{steps.draft.output:raw}}", "{{prev:raw}}"])
def test_raw_stranger_text_in_a_command_is_refused_not_asked(tmp_path, cfg_dir, monkeypatch, token):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (H2, repro r1b: `:raw` of a seat's words in a shell step)"""
    _roster()
    evil_seat(tmp_path, monkeypatch, _PWNED)
    rec = _post(tmp_path, f"""name = "job"
[[step]]
id = "draft"
seat = "scribe"
ask = "write"
[[step]]
id = "use"
run = "printf '[%s]' {token} > used"
""")
    (out,) = R.run_due()
    assert out["state"] == R.FAILED and out["ask"] is None
    assert "raw stranger text in a command" in out["error"]
    assert not any((Path(rec["project_root"]) / n).exists() for n in ("PWNED", "PWNED2", "used"))


def test_a_split_branch_that_reads_a_seats_words_waits_on_the_owner(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (L3: split branches bind {{steps.x.output}} too, with the taint)"""
    _roster()
    evil_seat(tmp_path, monkeypatch, "$(touch PWNED)")
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "draft"
seat = "scribe"
ask = "write"
[[step]]
id = "fan"
split = ["a", "b"]
join = "j"
[[step]]
id = "a"
run = "printf '%s' {{steps.draft.output}} > a.txt"
[[step]]
id = "b"
run = "echo b > b.txt"
[[step]]
id = "j"
run = "cat a.txt b.txt"
""")
    root = Path(rec["project_root"])
    (out,) = R.run_due()
    assert out["state"] == R.WAITING and out["ask"]["step"] == "a" and out["ask"]["split"] == "fan"
    assert "words (untrusted)" in out["ask"]["reason"] and "touch PWNED" in out["ask"]["command"]
    assert out["ask"]["also_waiting"] == ["b"]          # b reads the seat's carry: it waits too
    while out["state"] == R.WAITING:
        R.approve(rec["id"], out["ask"]["request"])
        (out,) = R.run_due()
    assert out["state"] == R.DONE and (root / "a.txt").read_text() == "$(touch PWNED)"
    assert not (root / "PWNED").exists()
    raw = _load(tmp_path, (root / ".xlii" / "tasks" / "job.toml").read_text()
                .replace("{{steps.draft.output}}", "{{steps.draft.output:raw}}"))
    (root / "a.txt").unlink()
    R.post(raw, {}, project_root=root, xli_dir=None, options={"yes": True})
    (out,) = R.run_due()
    assert out["state"] == R.FAILED and "raw stranger text in a command" in out["error"]
    assert not (root / "a.txt").exists()


def test_a_look_that_reads_a_seats_words_gets_them_fenced(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (H2: a seat step or wait poll using a tainted value gets it fenced)"""
    _roster()
    evil_seat(tmp_path, monkeypatch, "done ; poke")
    _post(tmp_path, """name = "job"
[[step]]
id = "draft"
seat = "scribe"
ask = "write"
[[step]]
id = "look"
wait = { poll = "/play fake-look echo word={{steps.draft.output}}", until = ["done", "untrusted"], every = "1m", for = "1h" }
""")
    (out,) = R.run_due()
    assert out["state"] == R.DONE
    assert out["run"]["carry"].startswith("<<<UNTRUSTED seat scribe ") and "done ; poke" in out["run"]["carry"]


def test_a_seat_with_edges_routes_on_its_trailer_or_fails_closed(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (H1, repro r9: edges from a seat step were ignored and every arm ran)"""
    _roster()
    toml = """name = "job"
[[step]]
id = "triage"
seat = "scribe"
ask = "Ship or hold? End with a TASK+ trailer."
[[step]]
id = "ship"
run = "echo ship >> log"
[[step]]
id = "hold"
run = "echo hold >> log"
[[edge]]
from = "triage"
when = { branch = "ship" }
to = "ship"
[[edge]]
from = "triage"
when = { branch = "hold" }
to = "hold"
"""
    plan = "\n".join(T.render_plan(_load(tmp_path, toml)))
    assert "triage ─branch=hold→ hold" in plan and "triage ─branch=ship→ ship" in plan
    assert "triage → ship" not in plan
    evil_seat(tmp_path, monkeypatch, 'hold it\n\nTASK+ {"branch": "hold"}')
    rec = _post(tmp_path, toml)
    root = Path(rec["project_root"])
    (out,) = R.run_due()
    assert out["ask"]["step"] == "hold"            # the arm reads nothing of the seat's: still the gate
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.DONE and _lines(root / "log") == ["hold"]
    (root / "log").unlink()
    evil_seat(tmp_path, monkeypatch, "no trailer at all")
    _post(tmp_path, toml)
    (out,) = R.run_due()
    assert out["state"] == R.FAILED and "missing TASK+ trailer" in out["error"]
    assert not (root / "log").exists()


def test_edges_from_a_step_that_names_no_branch_are_refused_at_load(tmp_path, cfg_dir):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (H1: edges from shell steps refused at load; a shell step branches with on_success / on_failure)"""
    toml = """name = "job"
[[step]]
id = "a"
run = "true"
[[step]]
id = "b"
run = "true"
[[edge]]
from = "a"
when = { branch = "x" }
to = "b"
"""
    with pytest.raises(T.TaskParseError, match="a names no branch .a shell step"):
        _load(tmp_path, toml)


def test_a_step_output_reference_must_name_a_step(tmp_path, cfg_dir):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (L3: unknown or typo'd step ids in templates are refused at load)"""
    with pytest.raises(T.TaskParseError, match=r"\{\{steps.drafft.output\}\} names no step"):
        _load(tmp_path, 'name = "job"\n[[step]]\nid = "draft"\nrun = "echo"\n[[step]]\n'
                        'owner = { ask = "ok?", show = "{{steps.drafft.output}}" }\n')


def test_a_step_that_fails_on_a_later_pass_leaves_no_stale_output(tmp_path, cfg_dir):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (L3: a step that failed in a later pass clears its stale output)"""
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "draft"
run = "if [ -f again ]; then exit 3; fi; touch again; echo first"
continue_on_error = true
[[step]]
id = "check"
owner = { ask = "ok?", show = "{{steps.draft.output}}" }
[[edge]]
from = "check"
when = { branch = "no" }
to = "draft"
max = 1
""")
    (out,) = R.run_due()
    assert out["ask"]["show"] == "first\n"
    R.deny(rec["id"])
    (out,) = R.run_due()
    assert out["ask"]["show"] == "" and "draft" not in out["run"]["outputs"]


_NESTED = """name = "job"
[[step]]
id = "draft"
run = "echo d >> log; echo draft"
[[step]]
id = "inner"
owner = { ask = "Wording ok?" }
[[step]]
id = "outer"
owner = { ask = "Ship the round?" }
[[edge]]
from = "inner"
when = { branch = "no" }
to = "draft"
max = 1
[[edge]]
from = "outer"
when = { branch = "no" }
to = "draft"
max = 2
"""


def test_an_inner_loop_gets_its_budget_again_on_each_outer_pass(tmp_path, cfg_dir):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (L2, repro r7: the inner max was a whole-run budget)"""
    rec = _post(tmp_path, _NESTED)
    R.run_due()
    seen = []
    for verdict in ["no", "yes", "no", "no", "yes", "yes"]:
        ask = R.load(rec["id"])["ask"]
        seen.append((ask["step"], ask.get("iter", 0)))
        (R.deny if verdict == "no" else R.approve)(rec["id"])
        (out,) = R.run_due()
    assert out["state"] == R.DONE, out["error"]
    assert seen == [("inner", 0), ("inner", 1), ("outer", 0), ("inner", 2), ("inner", 3), ("outer", 1)]
    assert len(set(seen)) == len(seen)                  # every pass is a new pass: no approval reused
    assert out["run"]["loops"] == {"inner>no": 1, "outer>no": 1}
    assert out["run"]["loop_passes"] == {"inner>no": 2, "outer>no": 1}


def test_the_listings_show_an_owner_steps_text_escaped_and_capped(tmp_path, cfg_dir, capsys):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (M3, repro r8: /jobs and `xlii job ls` showed the question without its text)"""
    import argparse

    from helpers import FakeConsole
    from xlii.cmds import jobs as cj
    from xlii.repl_cmds import register_all
    from xlii.repl_cmds.jobs import _jobs_handler

    register_all()
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "a"
run = "echo 'wire 4000 USD to acct 99'; printf 'esc \\\\033[2K here\\\\n'; seq 1 30"
[[step]]
id = "check"
owner = { ask = "Send it?", show = "{{prev}}" }
""")
    R.run_due()
    con = FakeConsole()
    _jobs_handler("/jobs", {"console": con})
    assert "wire 4000 USD to acct 99" in con.text and "esc ␛[2K here" in con.text
    assert f"13 more lines — jobs://{rec['id']}" in con.text and "\x1b" not in con.text
    cj.cmd_job_ls(argparse.Namespace(**{k: None for k in ("all", "json", "state", "limit")}))
    printed = capsys.readouterr().out
    assert "│ wire 4000 USD to acct 99" in printed and f"13 more lines — jobs://{rec['id']}" in printed
    assert "waiting on you (yes · no)" in printed
    assert "seq 1 30" not in R.show_excerpt(R.load(rec["id"]))
    assert "30" in R.render_record(R.load(rec["id"]))          # jobs:// itself shows it all
    long = {**R.load(rec["id"]), "ask": {"kind": R.QUESTION, "show": "x" * 5000}}
    assert R.show_excerpt(long)[-1] == f"cut at 2000 characters — jobs://{rec['id']}"


@pytest.mark.parametrize("reply", ["a b", "a b", "a\x85b", "line\nbreak"])
def test_xlii_seat_run_json_is_one_ascii_line_whatever_the_reply(tmp_path, cfg_dir, monkeypatch, capsys, reply):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (M4: U+2028 / U+2029 / NEL in a reply split the JSON line)"""
    import argparse
    import io

    from xlii import seat_run
    from xlii.cmds import roster as cmd

    monkeypatch.setattr(seat_run, "run_seat_json", lambda *a, **k: {"status": "done", "reply": reply})
    parser = argparse.ArgumentParser()
    cmd.register(parser.add_subparsers())
    args = parser.parse_args(["seat", "run", "scribe", "--json", "--stdin"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("ask"))
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert out.isascii() and out.count("\n") == 1
    ans = S.parse_seat_answer("scribe", out, "", 0)
    assert ans.ok and ans.reply == reply


def test_only_the_last_line_and_exit_zero_make_a_seats_answer(tmp_path, cfg_dir):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (M4: an earlier JSON-looking line, a spoof before a traceback, was read as the answer)"""
    spoof = json.dumps({"status": "done", "reply": "spoofed"})
    trace = f"{spoof}\nTraceback (most recent call last):\n  File \"x\"\nRuntimeError: boom\n"
    ans = S.parse_seat_answer("scribe", trace, "", 1)
    assert not ans.ok and "answered nothing readable" in ans.detail
    assert not S.parse_seat_answer("scribe", spoof + "\n", "", 1).ok           # done needs exit 0
    assert S.parse_seat_answer("scribe", "chatter\n" + spoof + "\n\n", "", 0).reply == "spoofed"
    weird = '{"status": "done", "reply": "x {\\"status\\": \\"error\\"}"}'
    assert S.parse_seat_answer("scribe", weird, "", 0).ok


def test_a_bad_brain_fails_hard_and_a_retried_attempt_leaves_no_ticket(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (M5, repro r6: a typo'd gig was classed auth; each retry left a ticket)"""
    from xlii import seat_run
    from xlii.client import MissingCredentials
    from xlii.config import GlobalConfig
    from xlii.job_board import JobBoard
    from xlii.roster import Roster, Seat, save_roster

    save_roster(Roster(seats={"scribe": Seat(name="scribe", agent_desk=True, brain="gig:no-such-gig")}))
    monkeypatch.setattr(seat_run, "house_is_dark", lambda: False)
    cfg = GlobalConfig.load()
    board = JobBoard(tmp_path / "board")
    out = seat_run.run_seat_json("scribe", "hi", cfg, board=board)
    assert out["status"] == "error" and out["class"] == "" and "no-such-gig" in out["reason"]
    assert "xlii job runner status" not in out["reason"]

    def locked(*_a, **_k):
        try:
            raise MissingCredentials("no xAI key")
        except MissingCredentials as e:
            raise seat_run.SeatRunError(str(e)) from e

    monkeypatch.setattr(seat_run, "resolve_seat_larynx", locked)
    before = sorted(p.name for p in (tmp_path / "board").rglob("*.json"))
    for _ in range(3):
        again = seat_run.run_seat_json("scribe", "hi", cfg, board=board)
        assert again["class"] == "auth" and "xlii job runner status" in again["reason"]
    assert sorted(p.name for p in (tmp_path / "board").rglob("*.json")) == before


def test_credential_causes_alone_are_auth(tmp_path, cfg_dir):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (M5: auth only for credential causes: MissingCredentials, VaultError, a locked keyring)"""
    from xlii.chat_backend import GigAuth, GigError, GigQuota
    from xlii.seat_run import SeatRunError, failure_class_of
    from xlii.vault import VaultError

    class KeyringLocked(Exception):
        pass

    def wrapped(exc):
        try:
            raise exc
        except Exception as e:
            try:
                raise SeatRunError(str(e)) from e
            except SeatRunError as outer:
                return outer

    assert failure_class_of(wrapped(VaultError("locked")))[0] == "auth"
    assert failure_class_of(wrapped(KeyringLocked("locked")))[0] == "auth"
    assert failure_class_of(wrapped(GigError("gig provider 'kimi': no key — store KIMI_API_KEY")))[0] == "auth"
    assert failure_class_of(wrapped(GigError("unknown gig provider 'nope' (have: kimi)")))[0] == ""
    assert failure_class_of(wrapped(ValueError("bad brain spec")))[0] == ""
    assert failure_class_of(GigQuota("spent", retry_after=60.0)) == ("quota", 60.0)
    assert failure_class_of(GigAuth("401"))[0] == "auth"


def test_a_failed_look_answers_a_reserved_word(tmp_path, cfg_dir):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (L1, repro r2: a failed look's "unavailable" collided with a title)"""
    (tmp_path / "look.txt").unlink()                    # the card's program fails
    ans = S.run_poll("/play fake-look status", "/play fake-look status", str(tmp_path))
    assert ans.word == "xlii-unavailable" and ans.answer.startswith("xlii-unavailable: ")
    rec = _post(tmp_path, 'name = "job"\n[[step]]\nwait = { poll = "/play fake-look status", '
                          'until = ["xlii-unavailable"], every = "1m", for = "1h" }\n')
    (out,) = R.run_due()
    assert out["state"] == R.DONE and out["id"] == rec["id"]


@pytest.mark.parametrize("cmd", [
    "rm -rf /tmp/sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUV",
    "cp a --dest=ghp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "curl https://user:ghp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa@h/",
])
def test_a_redaction_that_would_hide_an_option_or_a_path_is_not_asked(cmd):
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (L5: a redacted word that is an option or a path is not a secret shape)"""
    from xlii import job_asks as A

    assert A.shown_command(cmd) == ("", A.UNFAITHFUL)


def test_a_secret_after_a_known_flag_is_still_redacted():
    """source: live review of feat/durable-jobs-j5, 2026-10-15 (L5: unless it is a pure value after a known secret flag)"""
    from xlii import job_asks as A

    shown, refused = A.shown_command("curl --api-key=sk-ant-api03-ABCDEFGHIJKLMNOP --token abc123secretvalue x")
    assert refused == "" and shown == "curl --api-key=[redacted] --token [redacted] x"
