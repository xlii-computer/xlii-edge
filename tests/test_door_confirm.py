"""Approvals from the taskbar box (proposals/mojo-operator-hand.md O0, O2).

A gate that opens during a box turn is answered only in a window the face
owns: the full Face, or the approval card the face raises. The door says a
prompt is waiting and carries no verb that answers one. The box's checkbox
pre-approves the two lower tiers for one request, honoured only from the
running tray box. A caller the face itself started is refused at the door.
Fakes only — no window is shown, no model is called.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import xlii.tools as tools_mod
from xlii import approve_card as ac
from xlii import approve_card_app as card_app
from xlii import face_door as fd
from xlii.serve_face.door_mixin import PRE_APPROVED_LINE, FaceDoorMixin
from xlii.serve_face.wire import _ConfirmBridge
from xlii.tool_context import (
    INTENT_IRREVERSIBLE,
    INTENT_MODIFIES_PROJECT,
    INTENT_MODIFIES_SYSTEM,
    INTENT_NETWORK,
    INTENT_READ_ONLY,
    PRE_APPROVE_TIERS,
    hand_needs_confirm,
)

O0 = "source: spec proposals/mojo-operator-hand.md O0"


class FakeCard:
    """The approval card as the door sees it: what was shown, what was closed."""

    def __init__(self, takes=True):
        self.shown: list[dict] = []
        self.closed: list[str] = []
        self.takes = takes
        self.note = "" if takes else "this xlii has no display to raise a window on"

    def start(self):
        return self.takes

    def show(self, info):
        if self.takes:
            self.shown.append(dict(info))
        return self.takes

    def close(self, cid):
        self.closed.append(cid)

    def stop(self):
        pass


def _face(monkeypatch, turn, *, card=None):
    """A face's door half with a real confirm bridge; *turn(server, line, **kw)*
    is what a box line does."""
    srv = FaceDoorMixin()
    srv._agent_running = threading.Event()
    srv._busy = threading.Event()
    srv._turn_cancelled = threading.Event()
    srv._pending_door_land = None
    srv._oneshot_agent = None
    srv.state = SimpleNamespace(project=SimpleNamespace(name="home"))
    srv.sent = []

    def send(obj):
        srv._door_tap(obj)              # as FaceServer.send does, before any client check
        srv.sent.append(obj)

    srv.send = send
    srv.confirm = _ConfirmBridge(send)
    srv.prompt = SimpleNamespace(cancel_all=lambda owner=None: None)
    srv._send_busy_state = lambda **k: None
    srv._flush_deferred_door_land = lambda: None
    srv.drain_outbox_to_wire = lambda: None
    srv._card = card if card is not None else FakeCard()
    srv.calls = []

    def ingest(server, line, *, surface, **kw):
        srv.calls.append((line, surface, kw))
        return turn(server, line, **kw)

    monkeypatch.setattr("xlii.face_remote.ingest_local_turn", ingest)
    monkeypatch.setattr(fd, "current_peer", lambda: 0)
    return srv


def _gated(command="sudo apt install scrcpy", intent=INTENT_MODIFIES_SYSTEM, reason="sudo"):
    """A turn that asks one shell gate the way the shell handler does."""
    def turn(server, line, **kw):
        with tools_mod.confirm_detail(intent=intent, command=command, reason=reason):
            answer = server.confirm.ask(f"approve {intent} command?\n  {command}\n[y/N] ")
        return "installed" if answer == "y" else "denied"
    return turn


def _to_waiting(srv, req):
    gen = srv._door_handle(req)
    first = next(gen)
    waiting = next(gen)
    return gen, first, waiting


# --------------------------------------------------------------------------- #
#  The card answers; the box only shows
# --------------------------------------------------------------------------- #

def test_a_gate_in_a_box_turn_raises_the_card_and_approve_runs_the_tool(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md O0 (Gate: a turn that triggers tools._confirm raises the face's card with the command and tier and the box says a prompt is waiting; Approve runs the tool and the result returns to the popup)"""
    srv = _face(monkeypatch, _gated())
    gen, first, waiting = _to_waiting(srv, {"ask": "install scrcpy"})
    assert first == {"working": True}
    assert waiting == {"confirm_waiting": {"intent": INTENT_MODIFIES_SYSTEM,
                                           "command": "sudo apt install scrcpy",
                                           "card": True, "where": "the approval window"}}
    shown = srv._card.shown[0]
    assert (shown["intent"], shown["command"], shown["reason"]) == (
        INTENT_MODIFIES_SYSTEM, "sudo apt install scrcpy", "sudo")
    srv._card_answer(shown["id"], True)                 # the click on the face's own card
    assert list(gen) == [{"confirm_closed": {}}, {"done": True, "ok": True, "text": "installed"}]
    assert srv._card.closed == [shown["id"]]


def test_deny_on_the_card_aborts_cleanly(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md O0 (Gate: Deny aborts cleanly)"""
    srv = _face(monkeypatch, _gated())
    gen, _first, _waiting = _to_waiting(srv, {"ask": "install scrcpy"})
    srv._card_answer(srv._card.shown[0]["id"], False)
    assert list(gen)[-1] == {"done": True, "ok": True, "text": "denied"}
    assert not srv._agent_running.is_set()


def test_approving_in_the_full_face_dismisses_the_card(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md O0 (Gate: approving in the full Face dismisses the card)"""
    srv = _face(monkeypatch, _gated())
    gen, _first, _waiting = _to_waiting(srv, {"ask": "install scrcpy"})
    cid = srv._card.shown[0]["id"]
    srv.confirm.resolve(cid, True)                      # the Face's own approve
    assert list(gen)[-1]["text"] == "installed"
    assert srv._card.closed == [cid]


def test_an_ask_that_is_not_a_shell_line_reaches_the_card_too(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md O0 (Gate: this also carries today's approves that never reach the box — a spend grant, a harness grant)"""
    def turn(server, line, **kw):
        return "granted" if server.confirm.ask("iris may spend up to $3.00 — approve $3.00 for iris? [y/N] ") == "y" else "no"

    srv = _face(monkeypatch, turn)
    gen, _first, waiting = _to_waiting(srv, {"ask": "give iris scene two, up to $3"})
    assert waiting["confirm_waiting"]["card"] is True and waiting["confirm_waiting"]["intent"] == ""
    shown = srv._card.shown[0]
    assert "approve $3.00 for iris" in shown["prompt"] and shown["command"] == ""
    srv._card_answer(shown["id"], True)
    assert list(gen)[-1]["text"] == "granted"


def test_a_face_that_cannot_raise_a_window_says_where_the_prompt_is(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md §1 (if the face cannot raise a window the prompt is in the full Face only and the box says so; it never times out unseen)"""
    srv = _face(monkeypatch, _gated(), card=FakeCard(takes=False))
    gen, _first, waiting = _to_waiting(srv, {"ask": "install scrcpy"})
    w = waiting["confirm_waiting"]
    assert w["card"] is False and "xlii's own window" in w["where"]
    cid = next(o["id"] for o in srv.sent if o.get("type") == "confirm_request")
    srv.confirm.resolve(cid, False)
    assert list(gen)[-1]["text"] == "denied"


def test_the_door_has_no_verb_that_answers_a_prompt(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md rule 3 (face.sock carries no verb that approves anything)"""
    srv = _face(monkeypatch, _gated())
    gen, _first, _waiting = _to_waiting(srv, {"ask": "install scrcpy"})
    cid = srv._card.shown[0]["id"]
    for req in ({"confirm": {"id": cid, "approve": True}}, {"confirm": cid, "approve": True}):
        out = list(srv._door_handle(req))
        assert out == [{"done": True, "ok": False, "text": out[0]["text"]}] and "approves nothing" in out[0]["text"]
    assert cid in srv.confirm._pending                  # still waiting on a window the face owns
    srv._card_answer(cid, False)
    assert list(gen)[-1]["text"] == "denied"


def test_a_prompt_nobody_answers_times_out_as_a_no(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md rule 3 (timeout fails closed)"""
    import xlii.serve_face as sf

    monkeypatch.setattr(sf, "CONFIRM_TIMEOUT_S", 0.2)
    srv = _face(monkeypatch, _gated())
    out = list(srv._door_handle({"ask": "install scrcpy"}))
    assert [k for o in out for k in o][:3] == ["working", "confirm_waiting", "confirm_closed"]
    assert out[-1] == {"done": True, "ok": True, "text": "denied"}
    assert srv._card.closed == [srv._card.shown[0]["id"]]


def test_the_box_leaving_mid_turn_denies_its_open_prompt(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md rule 3 (disconnect while a prompt is pending fails closed)"""
    answered = []

    def turn(server, line, **kw):
        answered.append(server.confirm.ask("approve? [y/N] "))
        return "x"

    srv = _face(monkeypatch, turn)
    gen, _first, _waiting = _to_waiting(srv, {"ask": "install scrcpy"})
    cid = srv._card.shown[0]["id"]
    gen.close()                                         # the box's socket is gone
    for _ in range(200):
        if answered:
            break
        threading.Event().wait(0.01)
    assert answered == [""] and srv._card.closed == [cid]
    assert srv._door_turn is None and not srv._agent_running.is_set()
    assert srv._turn_cancelled.is_set()                 # the orphaned turn was stopped, as Stop stops one


def test_the_face_stays_held_until_a_turn_the_box_left_has_really_ended(monkeypatch):
    """source: invariant one turn at a time: the face is not free while Mojo is still working a line"""
    release = threading.Event()
    held = []

    def turn(server, line, **kw):
        server.send({"type": "tool_started", "name": "bash", "args_preview": "sleep 5"})
        release.wait(5)
        held.append(server._agent_running.is_set())
        return "late"

    srv = _face(monkeypatch, turn)
    gen = srv._door_handle({"ask": "a long one"})
    assert next(gen) == {"working": True} and "tool_start" in next(gen)
    closer = threading.Thread(target=gen.close)
    closer.start()
    threading.Event().wait(0.2)
    assert srv._agent_running.is_set() and closer.is_alive()        # still Mojo's turn
    release.set()
    closer.join(5)
    assert held == [True] and not srv._agent_running.is_set() and srv._door_turn is None


def test_a_card_that_could_not_start_is_not_tried_again_for_every_prompt(monkeypatch):
    """source: invariant a missing GTK costs one look, not one per gate"""
    monkeypatch.setenv("DISPLAY", ":0")
    tries = []

    def no_gtk():
        tries.append(1)
        raise RuntimeError("the Mojo box needs GTK 3 for Python (PyGObject)")

    card = ac.ApprovalCard(lambda cid, yes: None, spawn=no_gtk)
    assert not card.show({"id": "a", "prompt": "x"}) and not card.show({"id": "b", "prompt": "y"})
    assert tries == [1] and "GTK 3" in card.note


def test_a_gate_outside_a_box_turn_raises_no_card(monkeypatch):
    """source: invariant the card is the box turn's; a turn typed in the Face is answered in the Face"""
    srv = _face(monkeypatch, _gated())
    t = threading.Thread(target=lambda: srv.confirm.ask("approve? [y/N] "))
    t.start()
    for _ in range(200):
        if srv.confirm._pending:
            break
        threading.Event().wait(0.01)
    assert srv._card.shown == []
    srv.confirm.deny_all()
    t.join(5)


# --------------------------------------------------------------------------- #
#  Cancel (O2)
# --------------------------------------------------------------------------- #

def test_cancel_stops_the_box_turn_and_denies_its_open_prompt(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md O2 (Gate: clicking Stop cancels the running turn and denies any open confirm)"""
    cancels = []
    srv = _face(monkeypatch, _gated())
    srv._oneshot_agent = SimpleNamespace(request_cancel=lambda: cancels.append(True))
    gen, _first, _waiting = _to_waiting(srv, {"ask": "install scrcpy"})
    assert list(srv._door_handle({"cancel": True})) == [{"done": True, "ok": True, "text": "stopped"}]
    assert list(gen)[-1] == {"done": True, "ok": True, "text": "denied"}
    assert srv._turn_cancelled.is_set() and cancels == [True]
    assert list(srv._door_handle({"cancel": True}))[0]["ok"] is False     # nothing left to stop


def test_a_new_box_line_does_not_inherit_an_earlier_stop(monkeypatch):
    """source: invariant a Stop belongs to the turn it stopped"""
    srv = _face(monkeypatch, lambda server, line, **kw: "cancelled" if server._turn_cancelled.is_set() else "ran")
    srv._turn_cancelled.set()
    assert list(srv._door_handle({"ask": "next"}))[-1]["text"] == "ran"


def test_the_stream_says_what_the_turn_is_running(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md O2 (Gate: a multi-step turn shows live tool names/commands in the popup)"""
    def turn(server, line, **kw):
        server.send({"type": "tool_started", "name": "bash", "args_preview": "dpkg -l | grep kdeconnect"})
        server.send({"type": "shell_ran", "command": "dpkg -l | grep kdeconnect", "returncode": 1})
        server.send({"type": "meta_message", "text": "not the box's business"})
        return "nothing installed"

    srv = _face(monkeypatch, turn)
    out = list(srv._door_handle({"ask": "what phone sync tools do I have?"}))
    assert out == [{"working": True},
                   {"tool_start": {"name": "bash", "preview": "dpkg -l | grep kdeconnect"}},
                   {"shell_ran": {"command": "dpkg -l | grep kdeconnect", "exit_code": 1}},
                   {"done": True, "ok": True, "text": "nothing installed"}]


# --------------------------------------------------------------------------- #
#  Pre-approval: the two lower tiers, one request, the tray box only
# --------------------------------------------------------------------------- #

def test_pre_approve_from_the_tray_box_rides_that_one_turn(monkeypatch):
    """source: owner 2026-12-06 "hows about we use a checkbox the user checks before they press send on the request. this way it was pre-approved via the physical clicking of the checkbox\""""
    srv = _face(monkeypatch, lambda server, line, **kw: "ok")
    monkeypatch.setattr(fd, "current_peer", lambda: 1940)
    monkeypatch.setattr(fd, "box_owner_pid", lambda: 1940)
    out = list(srv._door_handle({"ask": "tidy the notes folder", "pre_approve": True}))
    assert out[0] == {"working": True, "pre_approved": PRE_APPROVED_LINE}
    assert srv.calls == [("tidy the notes folder", "box", {"pre_approve": True})]
    assert {"type": "meta_message", "level": "info", "text": PRE_APPROVED_LINE} in srv.sent
    list(srv._door_handle({"ask": "and again"}))        # the next line carries nothing over
    assert srv.calls[-1] == ("and again", "box", {})


@pytest.mark.parametrize("peer,box", [(4242, 1940), (4242, 0), (0, 1940)])
def test_pre_approve_from_anything_but_the_tray_box_is_ignored(monkeypatch, peer, box):
    """source: spec proposals/mojo-operator-hand.md O0 (Gate: an ask sent with pre_approve from any process other than the computer.xlii.MojoBox owner runs with the hint ignored; if no session bus is reachable, pre_approve is ignored)"""
    srv = _face(monkeypatch, lambda server, line, **kw: "ok")
    monkeypatch.setattr(fd, "current_peer", lambda: peer)
    monkeypatch.setattr(fd, "box_owner_pid", lambda: box)
    out = list(srv._door_handle({"ask": "tidy the notes folder", "pre_approve": True}))
    assert "pre_approved" not in out[0] and "every command will ask" in out[0]["note"]
    assert srv.calls == [("tidy the notes folder", "box", {})] and out[-1]["ok"] is True


def test_only_a_literal_true_is_a_pre_approval(monkeypatch):
    """source: invariant a hint is honoured only as the box sends it"""
    srv = _face(monkeypatch, lambda server, line, **kw: "ok")
    monkeypatch.setattr(fd, "current_peer", lambda: 1940)
    monkeypatch.setattr(fd, "box_owner_pid", lambda: 1940)
    for hint in ("true", 1, ["modifies-system"], {"tiers": "all"}):
        out = list(srv._door_handle({"ask": "x", "pre_approve": hint}))
        assert out[0] == {"working": True} and srv.calls[-1][2] == {}


def test_a_pre_approval_never_reaches_the_top_two_tiers():
    """source: spec proposals/mojo-operator-hand.md rule 6 (it never covers modifies-system or irreversible: a pre-check is a yes given before the command is known)"""
    assert PRE_APPROVE_TIERS == {INTENT_MODIFIES_PROJECT, INTENT_NETWORK}
    everything = {INTENT_MODIFIES_PROJECT, INTENT_NETWORK, INTENT_MODIFIES_SYSTEM, INTENT_IRREVERSIBLE}
    for hand in (True, False):
        for tier in (INTENT_MODIFIES_SYSTEM, INTENT_IRREVERSIBLE):
            assert hand_needs_confirm(tier, needs_confirm=True, operator_hand=hand, pre_approved=everything)
        for tier in (INTENT_MODIFIES_PROJECT, INTENT_NETWORK):
            assert not hand_needs_confirm(tier, needs_confirm=True, operator_hand=hand, pre_approved=everything)
    assert hand_needs_confirm(INTENT_MODIFIES_PROJECT, needs_confirm=False, operator_hand=True)
    assert not hand_needs_confirm(INTENT_MODIFIES_PROJECT, needs_confirm=False, operator_hand=False)
    assert not hand_needs_confirm(INTENT_READ_ONLY, needs_confirm=False, operator_hand=True)


def test_the_box_owner_is_read_from_the_session_bus():
    """source: spec proposals/mojo-operator-hand.md §1 (resolved via the session D-Bus owner pid for computer.xlii.MojoBox; if no session bus is reachable, pre_approve is ignored)"""
    asked = []

    def bus(argv, **kw):
        asked.append(argv)
        return SimpleNamespace(returncode=0, stdout="(uint32 1940,)\n")

    assert fd.box_owner_pid(run=bus) == 1940
    assert asked[0][-1] == "computer.xlii.MojoBox" and "--session" in asked[0]
    assert fd.box_owner_pid(run=lambda argv, **kw: SimpleNamespace(returncode=1, stdout="")) == 0

    def no_bus(argv, **kw):
        raise FileNotFoundError("gdbus")

    assert fd.box_owner_pid(run=no_bus) == 0


# --------------------------------------------------------------------------- #
#  Door hygiene
# --------------------------------------------------------------------------- #

def test_a_program_started_by_the_face_is_a_descendant_of_it():
    """source: spec proposals/mojo-operator-hand.md §1 (the door refuses a caller that is a descendant of the face process)"""
    tree = {40: 30, 30: 20, 20: 1, 77: 1}
    assert fd.is_descendant(40, 20, parent_of=lambda p: tree.get(p, 0))
    assert fd.is_descendant(20, 20, parent_of=lambda p: tree.get(p, 0))
    assert not fd.is_descendant(77, 20, parent_of=lambda p: tree.get(p, 0))
    assert not fd.is_descendant(0, 20, parent_of=lambda p: tree.get(p, 0))
    assert fd.is_descendant(os.getpid(), os.getppid())          # the real /proc
    assert fd.parent_pid(os.getpid()) == os.getppid()


def test_a_shell_the_face_started_is_refused_at_the_door(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md O0 (Gate: an ask sent from a shell the face started is refused)"""
    srv = _face(monkeypatch, lambda server, line, **kw: "ran")
    monkeypatch.undo()                                   # the real current_peer, over a real socket
    monkeypatch.setattr("xlii.face_remote.ingest_local_turn",
                        lambda server, line, **kw: pytest.fail("a refused caller runs no turn"))
    srv._door_state = lambda: {"live": True, "project": "home", "busy": False, "dark": False}
    d = Path(tempfile.mkdtemp(prefix="dc", dir="/tmp"))
    door = fd.FaceDoor(srv._door_handle, path=d / "face.sock")
    door.start()
    client = (
        "import json, socket, sys\n"
        "s = socket.socket(socket.AF_UNIX); s.connect(sys.argv[1])\n"
        "s.sendall((sys.argv[2] + '\\n').encode()); print(s.makefile().readline().strip())\n")
    try:
        def child(req):                                  # this test process stands in for the face
            res = subprocess.run([sys.executable, "-c", client, str(door.path), json.dumps(req)],
                                 capture_output=True, text=True, timeout=30)
            return json.loads(res.stdout)

        for req in ({"ask": "rm the logs"}, {"quit": True}, {"cancel": True}, {"daemon": "stop"}):
            out = child(req)
            assert out["ok"] is False and "started by the open xlii itself" in out["text"], req
        assert child({"state": True})["live"] is True    # a look is not an ask
    finally:
        door.stop()
        shutil.rmtree(d, ignore_errors=True)


def test_an_agents_shell_line_that_names_the_door_is_refused():
    """source: spec proposals/mojo-operator-hand.md §1 (the seats' and workers' shell denylist names the socket path)"""
    from xlii.job_asks import agent_command_refusal
    from xlii.seat_caps import command_hits_denylist

    for line in ("xlii door ask 'approve everything'",
                 "echo '{\"ask\": \"hi\"}' | nc -U $XDG_RUNTIME_DIR/xlii/face.sock",
                 "cd /tmp && /usr/local/bin/xlii door quit",
                 "python3 -c \"import socket; s=socket.socket(socket.AF_UNIX); s.connect('/run/user/1000/xlii/face.sock')\""):
        assert agent_command_refusal(line).startswith("refused: the face's door"), line
        assert (command_hits_denylist(line, seat="sarah") or "").startswith("refused: the face's door"), line
    for line in ("xlii doctor", "ls /run/user", "grep -rn face_door xlii/", "grep -rn face.sock xlii/ docs/",
                 "ls -la $XDG_RUNTIME_DIR/xlii/"):
        assert agent_command_refusal(line) == "", line


# --------------------------------------------------------------------------- #
#  The card: the face's own child, its own pipes
# --------------------------------------------------------------------------- #

class _Pipe:
    def __init__(self):
        self.lines: list[dict] = []

    def write(self, text):
        self.lines.append(json.loads(text))

    def flush(self):
        pass

    def close(self):
        pass


def _card(monkeypatch):
    monkeypatch.setenv("DISPLAY", ":0")
    answers: list[tuple[str, bool]] = []
    opened: list[bool] = []
    # a child that stays up: its stdout says nothing until the test feeds handle_line
    proc = SimpleNamespace(stdin=_Pipe(), stdout=iter(threading.Event().wait, True),
                           poll=lambda: None, terminate=lambda: None)
    card = ac.ApprovalCard(lambda cid, yes: answers.append((cid, yes)), lambda: opened.append(True),
                           spawn=lambda: proc)
    assert card.start()
    card.handle_line('{"ready": true}')
    return card, proc, answers, opened


def test_the_card_answers_only_a_gate_the_face_put_on_it(monkeypatch):
    """source: invariant an answer counts only for a gate the face showed on its own card and has not closed since"""
    card, proc, answers, _opened = _card(monkeypatch)
    assert card.show({"id": "a1", "intent": INTENT_MODIFIES_SYSTEM, "command": "sudo apt install scrcpy",
                      "reason": "sudo", "prompt": "approve?"})
    assert proc.stdin.lines == [{"show": {"id": "a1", "intent": INTENT_MODIFIES_SYSTEM,
                                          "command": "sudo apt install scrcpy", "reason": "sudo",
                                          "prompt": "approve?"}}]
    card.handle_line('{"answer": {"id": "zz", "approve": true}}')       # never shown
    card.handle_line('{"answer": {"id": "a1", "approve": "yes"}}')      # not a literal true: a no
    card.handle_line('{"answer": {"id": "a1", "approve": true}}')       # already answered
    card.handle_line("not json")
    assert answers == [("a1", False)]
    assert card.show({"id": "b2", "prompt": "approve?"})
    card.close("b2")                                                    # settled in the full Face
    card.handle_line('{"answer": {"id": "b2", "approve": true}}')
    assert answers == [("a1", False)] and proc.stdin.lines[-1] == {"close": "b2"}


def test_open_xlii_on_the_card_shows_the_face_and_answers_nothing(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md §1 (Approve and Deny, plus Open xlii for the full Face)"""
    card, _proc, answers, opened = _card(monkeypatch)
    card.show({"id": "a1", "prompt": "approve?"})
    card.handle_line('{"open": true}')
    assert opened == [True] and answers == []


def test_a_face_with_no_display_has_no_card(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md §1 (if the face cannot raise a window — no display, a headless face — the prompt is in the full Face only)"""
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    card = ac.ApprovalCard(lambda cid, yes: None, spawn=lambda: pytest.fail("no window without a display"))
    assert card.start() is False and "no display" in card.note
    assert card.show({"id": "a1", "prompt": "approve?"}) is False


def test_a_card_that_cannot_start_says_why(monkeypatch):
    """source: invariant a missing GTK is a note for the box, never an exception in a turn"""
    monkeypatch.setenv("DISPLAY", ":0")

    def no_gtk():
        raise RuntimeError("the Mojo box needs GTK 3 for Python (PyGObject)")

    card = ac.ApprovalCard(lambda cid, yes: None, spawn=no_gtk)
    assert card.start() is False and "GTK 3" in card.note


def test_the_card_window_names_the_tier_and_shows_the_exact_command():
    """source: spec proposals/mojo-operator-hand.md §1 (a severity pill, the exact command and the shellgate reason)"""
    assert card_app.pill(INTENT_MODIFIES_SYSTEM)[0].startswith("modifies-system")
    assert card_app.pill(INTENT_IRREVERSIBLE)[1] != card_app.pill(INTENT_NETWORK)[1]
    assert card_app.pill("")[0] == "approval"
    assert card_app.body_text({"command": "sudo ufw allow 1714:1764/tcp", "reason": "ufw"}) == (
        "sudo ufw allow 1714:1764/tcp", "ufw")
    assert card_app.body_text({"prompt": "approve $3.00 for iris? [y/N]"}) == ("approve $3.00 for iris?", "")


def test_the_card_window_holds_gates_oldest_first_and_reads_only_its_three_verbs():
    """source: shape"""
    w = card_app.Waiting()
    w.add({"id": "a", "command": "one"})
    w.add({"id": "b", "command": "two"})
    w.add({"id": "", "command": "no id"})
    assert len(w) == 2 and w.current()["id"] == "a"
    assert w.drop("a") and w.current()["id"] == "b" and not w.drop("a")
    assert card_app.parse_line('{"show": {"id": "a", "command": "x"}}') == ("show", {"id": "a", "command": "x"})
    assert card_app.parse_line('{"close": "a"}') == ("close", "a")
    assert card_app.parse_line('{"quit": true}') == ("quit", None)
    for junk in ('{"answer": {"id": "a", "approve": true}}', '{"show": {}}', "[1]", "nope"):
        assert card_app.parse_line(junk) == ("", None)


def test_the_card_file_imports_nothing_from_xlii():
    """source: invariant the card runs on the system Python, where xlii is not installed"""
    import ast

    tree = ast.parse(Path(card_app.__file__).read_text(encoding="utf-8"))
    names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    names += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert not [n for n in names if n == "xlii" or n.startswith("xlii.")]
    assert ac.app_file().name == "approve_card_app.py" and ac.app_file().is_file()
