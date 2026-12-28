"""The command door (proposals/mojo-knows-its-house.md K7): every xlii command
has a class, and Mojo's ``xlii_run`` decides by it."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from tests.helpers import make_tool_ctx
from xlii import command_class as C
from xlii.tool_handlers import xlii_run as X


@pytest.fixture
def door(tmp_path, monkeypatch):
    """A Mojo turn's context, a recorder in place of the child process, and the owner's answer."""
    ran: list = []
    asked: list = []
    state = {"answer": "y", "rc": 0, "out": "done"}

    def fake_run(argv, cwd):
        ran.append(list(argv))
        return subprocess.CompletedProcess(argv, state["rc"], stdout=state["out"], stderr="")

    def confirm(prompt):
        asked.append(prompt)
        return state["answer"]

    monkeypatch.setattr(X, "_run", fake_run)
    monkeypatch.setattr("xlii.tools._confirm", confirm)
    monkeypatch.setattr("xlii.tools.owner_absent", lambda where=None: "")
    monkeypatch.delenv(X.DEPTH_ENV, raising=False)
    ctx = make_tool_ctx(tmp_path)
    return SimpleNamespace(ctx=ctx, ran=ran, asked=asked, state=state,
                           call=lambda *argv: X.t_xlii_run(ctx, {"argv": list(argv)}))


def test_every_command_has_a_class_and_every_row_names_a_command():
    """source: spec proposals/mojo-knows-its-house.md K7 (every command carries a class in one table)"""
    assert C.unclassed() == [] and C.stale() == []
    assert set(C.COMMAND_CLASS.values()) == set(C.CLASSES)
    assert len(C.COMMAND_CLASS) == len(C.leaf_commands())


def test_a_command_with_no_class_fails_the_docs_check_by_name(monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K7 gate (a new command with no class fails check_docs by name)"""
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "check_docs_k7", Path(__file__).resolve().parents[1] / "scripts" / "check_docs.py")
    check_docs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check_docs)
    assert check_docs.check_command_classes() == []
    monkeypatch.setattr(C, "_LEAVES", C.leaf_commands() + ["brand new"])
    monkeypatch.delitem(C.COMMAND_CLASS, "account")
    monkeypatch.setitem(C.COMMAND_CLASS, "gone away", C.READ)
    errors = check_docs.check_command_classes()
    assert any("`xlii brand new` has no class" in e for e in errors)
    assert any("`xlii account` has no class" in e for e in errors)
    assert any("'gone away' names no command" in e for e in errors)


def test_mojo_runs_a_read_on_its_own_and_reports_it(door):
    """source: spec proposals/mojo-knows-its-house.md K7 gate (Mojo runs `xlii account usage` on its own and reports it)"""
    door.state["out"] = "xAI usage · total $42.10"
    r = door.call("account", "usage")
    assert not r.is_error and door.ran == [["account", "usage"]] and door.asked == []
    assert r.content == "xlii account usage (read) → exit 0\nxAI usage · total $42.10"
    assert not door.call("xlii", "projects").is_error and door.ran[-1] == ["projects"]      # a leading `xlii` is dropped
    door.state["rc"] = 2
    assert door.call("status").is_error                                                    # a failing command says so


def test_a_change_runs_and_a_small_spend_runs_with_no_ask(door):
    """source: owner 2026-11-30 "small spends like images = no spend ask\""""
    assert not door.call("watch", "add", "TSLA").is_error
    assert not door.call("artifact", "image", "a red fox").is_error
    assert not door.call("artifact", "video", "a red fox running").is_error       # one short clip
    assert door.asked == [] and len(door.ran) == 3
    assert C.classify(["artifact", "image", "x"]).cls == C.SPEND_SMALL


def test_a_large_spend_asks_first_and_a_no_runs_nothing(door):
    """source: owner 2026-11-30 "long videos (30 s plus, heavy rendering) = ask\""""
    door.state["answer"] = "n"
    r = door.call("job", "run-due")
    assert r.is_error and door.ran == [] and "did not say yes — nothing ran" in r.content
    assert len(door.asked) == 1 and "xlii job run-due — run it? [y/N]" in door.asked[0]
    door.state["answer"] = "y"
    assert not door.call("job", "run-due").is_error and door.ran == [["job", "run-due"]]
    # a spend that names a length of 30 s or more is large, whatever its command's row
    v = C.classify(["artifact", "video", "a film", "--duration", "45"])
    assert (v.cls, v.why) == (C.SPEND_LARGE, "45 s is 30 s or more")
    assert C.classify(["artifact", "video", "a clip", "--duration=5"]).cls == C.SPEND_SMALL
    door.state["answer"] = ""
    assert door.call("artifact", "video", "a film", "--duration", "45").is_error and len(door.ran) == 1


def test_minting_and_destroying_are_refused_with_the_reason(door):
    """source: owner 2026-11-30 "minting keys = doctor only; destroy = hard no\""""
    mint = door.call("node", "setup", "cloudbox", "--mint-xai")
    assert mint.is_error and "is mint-class" in mint.content and "doctor's alone" in mint.content
    assert "The owner's line: xlii node setup cloudbox --mint-xai" in mint.content
    destroy = door.call("stack", "destroy", "aws", "ec2.terminate")
    assert destroy.is_error and "is destroy-class" in destroy.content and "never runs a destroy" in destroy.content
    for argv in (["keys", "add", "x"], ["keys", "revoke", "x"], ["destroy-all"], ["project", "rm", "x"], ["gc"],
                 ["rm", "file:///etc/passwd"], ["seat", "rm", "dj"], ["remote", "rm", "box"]):
        assert door.call(*argv).is_error, argv
    assert door.ran == [] and door.asked == []


def test_a_flag_can_raise_a_commands_class(door):
    """source: invariant the owner's yes is the owner's: a flag that answers a confirmation, shows a secret or deletes makes the call refused"""
    for argv, cls in ((["init", "--yes"], C.OWNER), (["init", "-y"], C.OWNER), (["status", "--ye"], C.OWNER),
                      (["artifact", "image", "x", "--yolo"], C.OWNER), (["jid", "show", "a", "--reveal"], C.OWNER),
                      (["projects", "--open"], C.OWNER), (["page", "inbox", "--clear"], C.OWNER),
                      (["loop", "--push"], C.OWNER), (["watch", "add", "x", "--delete-all"], C.DESTROY),
                      (["fabric", "new", "n", "p", "--mint-key"], C.MINT), (["watch", "list", "--revoke=x"], C.DESTROY)):
        assert C.classify(argv).cls == cls, argv
        assert door.call(*argv).is_error
    assert door.ran == []
    assert C.classify(["serve", "--help"]).cls == C.READ                     # help alone only prints
    assert C.classify(["door", "ask", "hey", "--help"]).cls == C.OWNER       # help beside other words is not help alone
    assert C.classify(["ftp", "list"]).path == "remote list"                 # an alias is its command


PUBLISH = ("remote", "publish", "/home/user/serve-sandbox/cat-games", "sftp://appbox/srv/apps/cat-games.xlii-code.com")


def test_a_publish_asks_the_owner_and_runs_on_a_yes(door):
    """source: owner 2026-12-02 "yes build it" (the agent runs a publish itself after asking the owner for a yes)"""
    assert C.classify(list(PUBLISH)).cls == C.ASK
    door.state["answer"] = "n"
    r = door.call(*PUBLISH)
    assert r.is_error and door.ran == [] and "did not say yes — nothing ran" in r.content
    assert len(door.asked) == 1 and "a publish to a remote" in door.asked[0]
    assert "xlii remote publish /home/user/serve-sandbox/cat-games sftp://appbox/" in door.asked[0]
    door.state.update(answer="y", out="  uploaded  index.html\n✓ published (1 uploaded · 0 unchanged)")
    r = door.call(*PUBLISH)
    assert not r.is_error and door.ran == [list(PUBLISH)] and len(door.asked) == 2
    assert "(ask) → exit 0" in r.content and "1 uploaded" in r.content


def test_a_publish_is_never_refused_as_the_owners_to_paste(door):
    """source: live 2026-12-02 on the box the agent was refused `remote publish` four times and told the owner each time "Publish is owner-class on this box, run this yourself" (it asks; it is never handed back)"""
    r = door.call(*PUBLISH)
    assert "owner-class" not in r.content and "The owner's line" not in r.content
    from xlii.tool_schemas import XLII_RUN_DESCRIPTION
    from xlii.turn_prompt import HOUSE_ASSIGNER_ADDENDUM

    assert "never tell the owner to paste the line" in XLII_RUN_DESCRIPTION
    assert "a publish to a remote asks the owner first" in HOUSE_ASSIGNER_ADDENDUM


def test_a_publish_that_deletes_or_answers_for_the_owner_is_still_refused(door, monkeypatch):
    """source: invariant the owner's yes is the owner's: a flag that deletes makes the call a destroy, a flag that answers a confirmation makes it the owner's, and a turn with no owner present runs reads only"""
    r = door.call(*PUBLISH, "--delete")
    assert r.is_error and "destroy-class" in r.content and "--delete deletes or revokes" in r.content
    r = door.call(*PUBLISH, "--force")
    assert r.is_error and "owner-class" in r.content
    monkeypatch.setattr("xlii.tools.owner_absent", lambda where=None: "the phone")
    r = door.call(*PUBLISH)
    assert r.is_error and "runs reads only" in r.content
    assert door.ran == [] and door.asked == []


def test_commands_that_reach_anything_or_speak_for_the_owner_stay_the_owners(door):
    """source: invariant xlii_run is not a way around Mojo's own limits: it never reads any file or remote, approves for the owner, pairs a device, sends a message or opens a door"""
    for argv in (["cat", "file:///home/u/.ssh/id_rsa"], ["ls", "remote://box/"], ["cp", "a", "b"],
                 ["job", "approve", "d-1"], ["job", "deny", "d-1"], ["daemon", "trust", "x"], ["pair"],
                 ["serve", "--public"], ["page", "publish", "x"], ["notify", "hi"], ["email", "send"],
                 ["dark"], ["live"], ["ask", "do it"], ["door", "ask", "do it"], ["seat", "run", "dj", "x"],
                 ["auth", "set", "p", "K"], ["remote", "add", "x"], ["node", "install", "x"], ["plugin"]):
        r = door.call(*argv)
        assert r.is_error and "is owner-class" in r.content and "The owner's line: xlii " in r.content, argv
    assert door.ran == []


def test_only_mojos_own_turn_with_an_owner_present_runs_more_than_reads(door, monkeypatch):
    """source: invariant a seat never holds the command door, and a turn with no owner present runs reads only"""
    monkeypatch.setattr("xlii.tools.owner_absent", lambda where=None: "a background seat ticket")
    assert not door.call("account").is_error
    r = door.call("watch", "add", "TSLA")
    assert r.is_error and "runs reads only" in r.content and door.ran == [["account"]]
    monkeypatch.setattr("xlii.tools.owner_absent", lambda where=None: "")
    monkeypatch.setattr("xlii.tool_handlers.seats._asking_seat", lambda ctx: "sarah")
    assert "never a seat's (sarah's turn)" in door.call("account").content
    monkeypatch.setattr("xlii.tool_handlers.seats._asking_seat", lambda ctx: "")
    monkeypatch.setenv(X.DEPTH_ENV, "1")
    assert "a command never starts another" in door.call("account").content
    assert door.ran == [["account"]]


def test_argv_is_words_never_a_shell_line(door, monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K7 (one xlii command, argv, no shell)"""
    assert X.t_xlii_run(door.ctx, {"argv": "account usage"}).is_error
    assert X.t_xlii_run(door.ctx, {"argv": []}).is_error
    assert door.call("account; rm -rf ~").is_error and door.call("nope").is_error and door.call("models").is_error
    assert door.ran == []
    door.call("watch", "add", "TSLA; rm -rf ~")
    assert door.ran == [["watch", "add", "TSLA; rm -rf ~"]]                   # one word, handed on as one word
    seen: dict = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.undo()
    monkeypatch.setattr(subprocess, "run", run)
    X._run(["account", "usage"], None)
    assert seen["cmd"][1:] == ["-m", "xlii", "account", "usage"] and "shell" not in seen
    assert seen["stdin"] == subprocess.DEVNULL and seen["env"][X.DEPTH_ENV] == "1" and seen["timeout"] == X.RUN_TIMEOUT_S


def test_mojo_holds_the_door_and_is_told_its_rules():
    """source: spec proposals/mojo-knows-its-house.md K7 (the command door on Mojo's talk)"""
    from xlii.tool_schemas import HOUSE_SEAT_DOORS, XLII_RUN_DESCRIPTION, house_seat_door_schemas
    from xlii.turn_prompt import HOUSE_ASSIGNER_ADDENDUM

    assert "xlii_run" in HOUSE_SEAT_DOORS
    schema = next(s for s in house_seat_door_schemas() if s["function"]["name"] == "xlii_run")
    assert schema["function"]["parameters"]["required"] == ["argv"]
    assert "the owner's yes is the owner's" in XLII_RUN_DESCRIPTION
    assert "You run xlii's own commands with xlii_run (argv, never a shell line)" in HOUSE_ASSIGNER_ADDENDUM
