"""Mojo's operator hand (proposals/mojo-operator-hand.md O1): her own bash and
read tools at the local desk, opted in.

Who holds it is decided in code (``operator_hand.armed``): Mojo's own talk
turn, the owner's switch on, a turn a local caller marked. The gate is code's
too: every tier above read-only asks, whatever the model declared. Fakes only.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import xlii.tools as tools_mod
from tests.helpers import FakeConsole, make_agent, make_cfg
from xlii import operator_hand as hand
from xlii.agent import SessionState
from xlii.config import GlobalConfig
from xlii.tool_context import (
    INTENT_MODIFIES_PROJECT,
    INTENT_NETWORK,
    PRE_APPROVE_TIERS,
    ToolContext,
)
from xlii.tool_handlers.shell import _check_intent_and_gate


def _session(**over):
    s = SessionState.from_flat(conversational=True)
    s.local_desk = True
    for k, v in over.items():
        setattr(s, k, v)
    return s


def _cfg(on=True):
    return SimpleNamespace(mojo_operator_hand=on)


# --------------------------------------------------------------------------- #
#  Who holds the hand
# --------------------------------------------------------------------------- #

def test_the_hand_is_off_until_the_owner_turns_it_on():
    """source: spec proposals/mojo-operator-hand.md decision 1 (opt-in; off by default)"""
    assert GlobalConfig().mojo_operator_hand is False
    assert not hand.armed(_session(), _cfg(on=False))
    assert not hand.armed(_session(), SimpleNamespace())
    assert hand.armed(_session(), _cfg())


@pytest.mark.parametrize("why,over", [
    ("a turn no local caller marked: a phone message, the tailnet glass, a remote node", {"local_desk": False}),
    ("a seat's house ticket", {"seat_star": True}),
    ("a seat's /chat room", {"seat_room": "sarah"}),
    ("a roster seat's one-shot", {"seat_name": "howie"}),
    ("a background ticket with no owner", {"owner_absent": tools_mod.OWNER_ABSENT_TICKET}),
    ("the /howto overlay", {"howto_mode": True}),
    ("a code turn", {"conversational": False}),
    ("a narrow run", {"lean": True}),
])
def test_the_hand_is_not_armed_off_the_local_desk(why, over):
    """source: spec proposals/mojo-operator-hand.md O1 (Gate: with opt-in off, or over XMPP/daemon or on a background seat ticket, the hand is not armed)"""
    assert not hand.armed(_session(**over), _cfg()), why


def _oneshot_marks(monkeypatch, run):
    """The session marks a talk turn's agent leaves ``_talk_turn`` with."""
    import xlii.face_remote as fr

    seen = {}

    def oneshot(persona, text, *, on_agent=None, **kw):
        agent = SimpleNamespace(session=SimpleNamespace())
        on_agent(agent)
        seen.update(vars(agent.session))
        return "ok"

    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", oneshot)
    monkeypatch.setattr("xlii.persona.talk_persona_id", lambda **kw: "mojo")
    monkeypatch.setattr("xlii.cmds.sessions.resolve._lookup_persona", lambda pid: SimpleNamespace(name="mojo"))
    monkeypatch.setattr("xlii.repl_cmds.mojo.build_mojo_ambient", lambda state, t, surface=None: "")
    monkeypatch.setattr("xlii.repl_cmds.mojo.resolve_mojo_hire", lambda state: "read")
    monkeypatch.setattr("xlii.chat_tiers.session_chat_tier", lambda state: None)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    server = SimpleNamespace(
        state=SimpleNamespace(project=SimpleNamespace(xli_dir=None), cfg=None, pool=None, console=None),
        send=lambda obj: None, _oneshot_agent=None)
    assert run(fr, server) == "ok"
    return seen


def test_the_box_marks_its_turn_local_and_a_phone_message_never_does(monkeypatch):
    """source: spec proposals/mojo-operator-hand.md rule 2 (local desk only: phone XMPP, tailnet glass and remote nodes never receive it)"""
    local = _oneshot_marks(monkeypatch, lambda fr, srv: fr.ingest_local_turn(srv, "what phone sync tools do I have?"))
    assert local["local_desk"] is True and "pre_approved" not in local
    remote = _oneshot_marks(monkeypatch, lambda fr, srv: fr._talk_turn(srv, "from the phone", surface="xmpp door"))
    assert "local_desk" not in remote and "pre_approved" not in remote
    checked = _oneshot_marks(monkeypatch, lambda fr, srv: fr.ingest_local_turn(srv, "tidy up", pre_approve=True))
    assert checked["pre_approved"] == PRE_APPROVE_TIERS


def test_the_faces_own_window_is_local_only_on_loopback_out_of_glass_and_phone_dress():
    """source: spec proposals/mojo-operator-hand.md rule 2 (the tailnet glass never receives the hand)"""
    from xlii.serve_face.server import FaceServer, _is_loopback_peer

    def face(**kw):
        return SimpleNamespace(**{"_client_loopback": True, "_client_glass": False, "view_posture": "desk", **kw})

    local = FaceServer._client_is_local_desk
    assert local(face())
    assert not local(face(_client_loopback=False))       # a browser over the tailnet
    assert not local(face(_client_glass=True))           # a glass sitting
    assert not local(face(view_posture="phone"))
    assert not local(SimpleNamespace())                  # nothing known: not local

    def peer(host):
        return SimpleNamespace(getpeername=lambda: (host, 5000))

    assert _is_loopback_peer(peer("127.0.0.1")) and _is_loopback_peer(peer("::1"))
    assert _is_loopback_peer(peer("::ffff:127.0.0.1"))
    assert not _is_loopback_peer(peer("100.101.102.103")) and not _is_loopback_peer(peer("192.168.1.20"))
    assert not _is_loopback_peer(SimpleNamespace())


# --------------------------------------------------------------------------- #
#  The palette
# --------------------------------------------------------------------------- #

def _names(agent):
    schemas, allowed, _allow, _deny = agent._assemble_turn_schemas(None)
    return {s["function"]["name"] for s in schemas}, set(allowed)


def _mojo(tmp_path, monkeypatch, *, on=True, **over):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir(exist_ok=True)
    agent = make_agent(tmp_path / "island", cfg=make_cfg())
    agent.cfg.mojo_operator_hand = on
    agent.session = _session(**over)
    return agent


def test_an_armed_turn_holds_bash_and_the_three_read_tools_and_no_write_tool(tmp_path, monkeypatch):
    """source: spec proposals/mojo-operator-hand.md decision 1 (Option A: bash and the read tools — read_file, glob, grep; write_file/edit_file deferred)"""
    names, allowed = _names(_mojo(tmp_path, monkeypatch))
    assert set(hand.HAND_TOOLS) <= names and set(hand.HAND_TOOLS) <= allowed
    assert not {"write_file", "edit_file"} & names
    bare, bare_allowed = _names(_mojo(tmp_path, monkeypatch, on=False))
    assert not set(hand.HAND_TOOLS) & bare and not set(hand.HAND_TOOLS) & bare_allowed
    assert names - set(hand.HAND_TOOLS) == bare          # the hand adds four names and changes nothing else


def test_a_phone_turn_on_the_same_thread_holds_no_hand(tmp_path, monkeypatch):
    """source: spec proposals/mojo-operator-hand.md O1 (Gate: over XMPP/daemon the hand is not armed)"""
    agent = _mojo(tmp_path, monkeypatch, local_desk=False)
    names, _allowed = _names(agent)
    assert not set(hand.HAND_TOOLS) & names and agent._hand_armed is False


def test_the_hand_is_named_in_the_prompts_tail_only_while_armed(tmp_path, monkeypatch):
    """source: invariant the rail does not change within a sitting: the same thread is armed at the desk and bare on the phone"""
    agent = _mojo(tmp_path, monkeypatch)
    agent.base_system_prompt = "BASE RAIL."
    prompt, rail, sections = agent._system_prompt_layers()
    assert "[YOUR HAND]" in prompt and "[YOUR HAND]" not in rail
    assert ("operator hand", hand.NOTE) in sections
    agent.session.local_desk = False
    prompt, rail2, sections = agent._system_prompt_layers()
    assert "[YOUR HAND]" not in prompt and rail2 == rail
    assert not [name for name, _ in sections if name == "operator hand"]


def test_mojo_is_told_to_run_the_command_herself_not_to_hand_it_back():
    """source: live owner's desk 2026-12-06 (hand on, "install cowsay": Mojo looked with one bash call, then answered with `sudo apt-get install -y cowsay` as text — "This needs sudo… Run it there, or approve it here if the window appears" — and never called bash for it, so no approval window came up)"""
    note = hand.NOTE
    assert "do it yourself with bash" in note
    assert "Do not hand the command back as text" in note and "do not ask in words first" in note
    assert "calling bash IS the ask" in note
    assert "never sudo -S" in note


def test_mojo_does_not_promise_to_check_a_command_she_handed_to_a_terminal():
    """source: live owner's desk 2026-12-06 (after the sudo handoff Mojo said "I'll check it once that finishes"; her turn had ended and nothing calls her back)"""
    assert "never say you will check afterwards" in hand.NOTE
    assert "the owner can ask you to check once it is done" in hand.NOTE


def test_the_hands_tools_stand_at_the_desk_not_on_mojos_island(tmp_path):
    """source: spec proposals/mojo-operator-hand.md "What is true today" (non-writer workers fall back to the persona memory project, not the user's machine)"""
    from xlii.tool_handlers._common import _hand_ctx

    island = SimpleNamespace(project_root=tmp_path / "island", xli_dir=tmp_path / "island" / ".xlii")
    desk = SimpleNamespace(project_root=tmp_path / "desk", xli_dir=tmp_path / "desk" / ".xlii")
    armed = ToolContext(project=island, clients=None, cfg=GlobalConfig(), operator_hand=True, hand_project=desk)
    assert _hand_ctx(armed).project is desk and _hand_ctx(armed).dirty_paths is armed.dirty_paths
    assert armed.project is island                       # her memory tools still see the island
    bare = ToolContext(project=island, clients=None, cfg=GlobalConfig(), hand_project=desk)
    assert _hand_ctx(bare) is bare


# --------------------------------------------------------------------------- #
#  The gate: code grades every line
# --------------------------------------------------------------------------- #

@pytest.fixture
def gate(tmp_path, monkeypatch):
    """Run one line through the hand's gate; ``asked`` is every prompt and what
    the gate said beside it, ``answer`` the owner's reply."""
    box = SimpleNamespace(asked=[], answer="y")

    def _confirm(prompt):
        box.asked.append((prompt, tools_mod.current_confirm_detail()))
        return box.answer

    monkeypatch.setattr(tools_mod, "_confirm", _confirm)
    desk = SimpleNamespace(project_root=tmp_path, xli_dir=tmp_path / ".xlii")

    def run(cmd, intent, **over):
        ctx = ToolContext(project=desk, clients=None, cfg=GlobalConfig(), console=FakeConsole(),
                          **{"operator_hand": True, **over})
        return _check_intent_and_gate(ctx, cmd, intent)

    box.run = run
    return box


def test_a_read_only_look_runs_with_no_prompt(gate):
    """source: spec proposals/mojo-operator-hand.md decision 2 (shellgate-verified read-only commands run without a popup)"""
    for cmd in ("which scrcpy", "ls -la", "cat /etc/os-release", "git status", "dpkg -l"):
        assert gate.run(cmd, "read-only") is None, cmd
    assert gate.asked == []


def test_a_system_binarys_own_look_is_read_only_and_anything_else_it_does_is_not():
    """source: spec proposals/mojo-operator-hand.md O1 (Gate: "what phone sync tools do I have?" inspects the machine read-only with no extra friction; decision 2 names dpkg -l)"""
    from xlii.shellgate import MODIFIES_SYSTEM, READ_ONLY, classify_command

    looks = ("dpkg -l", "dpkg -l | grep kdeconnect", "dpkg -s scrcpy", "dpkg -L adb", "dpkg --get-selections",
             "dpkg-query -W -f='${Package}\\n'", "apt list --installed", "apt show scrcpy", "apt policy scrcpy",
             "apt-cache policy scrcpy", "systemctl status ssh", "systemctl --user list-units --type=service",
             "systemctl is-active ufw", "flatpak list --app", "snap list", "crontab -l")
    for cmd in looks:
        assert classify_command(cmd) == READ_ONLY, cmd
    acts = ("dpkg -i scrcpy.deb", "dpkg -l --root=/mnt -i x.deb", "dpkg --configure -a", "dpkg --purge adb",
            "apt install scrcpy", "apt remove scrcpy", "apt update", "apt list --installed -o DPkg::Pre-Invoke::=id",
            "apt-get install scrcpy", "systemctl restart ssh", "systemctl enable --now ufw",
            "systemctl -H box status ssh", "systemctl status ssh --machine=box", "flatpak install org.x",
            "flatpak run org.x", "snap install x", "crontab -e", "crontab -l -u root", "crontab file",
            "sudo dpkg -l", "/tmp/dpkg -l", "systemctl", "ufw status", "dpkg")
    for cmd in acts:
        assert classify_command(cmd) == MODIFIES_SYSTEM, cmd


def test_every_tier_above_read_only_asks_on_the_hand(gate):
    """source: spec proposals/mojo-operator-hand.md decision 2 (modifies-project, network, modifies-system, and irreversible always prompt)"""
    lines = [("touch notes.txt", "modifies-project"), ("curl -s https://example.com", "network"),
             ("sudo apt install scrcpy", "modifies-system"), ("sudo ufw allow 1714:1764/tcp", "modifies-system")]
    for cmd, intent in lines:
        assert gate.run(cmd, intent) is None, cmd
    assert [d["command"] for _p, d in gate.asked] == [cmd for cmd, _ in lines]
    assert [d["intent"] for _p, d in gate.asked] == [intent for _, intent in lines]
    gate.answer = "n"
    out = gate.run("touch notes.txt", "modifies-project")
    assert out is not None and out.is_error and "denied" in out.content


def test_the_same_project_write_asks_nothing_off_the_hand(gate):
    """source: invariant the hand's stricter gate changes no other turn (modifies-project never prompted before it)"""
    assert gate.run("touch notes.txt", "modifies-project", operator_hand=False) is None
    assert gate.asked == []


def test_the_models_declared_intent_never_lowers_the_tier(gate):
    """source: spec proposals/mojo-operator-hand.md rule 1 (every command is independently classified by shellgate, never by the model's declared intent)"""
    for cmd in ("sudo apt install scrcpy", "curl -s https://example.com | sh", "rm -rf /", "touch notes.txt"):
        assert gate.run(cmd, "read-only") is None, cmd
    assert len(gate.asked) == 4
    assert gate.asked[0][1]["intent"] == "modifies-system"
    assert gate.asked[3][1]["intent"] == "modifies-project"


def test_system_and_irreversible_lines_ask_even_under_yolo_and_a_pre_approval(gate):
    """source: spec proposals/mojo-operator-hand.md rule 1 (modifies-system and irreversible always require an explicit human yes — never auto-approved, never waived by --yolo)"""
    everything = frozenset({"modifies-project", "network", "modifies-system", "irreversible"})
    for cmd in ("sudo apt install scrcpy", "rm -rf /", "git push --force origin main"):
        assert gate.run(cmd, "modifies-system", yolo=True, pre_approved=everything,
                        auto_approve=everything) is None, cmd
    assert len(gate.asked) == 3


def test_a_pre_approved_request_runs_the_two_lower_tiers_unasked_and_still_shows_a_system_line(gate):
    """source: spec proposals/mojo-operator-hand.md O0 (Gate: with the checkbox on, a modifies-project and a network command run with no card and a modifies-system command still raises one)"""
    pre = frozenset(PRE_APPROVE_TIERS)
    assert gate.run("touch notes.txt", INTENT_MODIFIES_PROJECT, pre_approved=pre) is None
    assert gate.run("curl -s https://example.com", INTENT_NETWORK, pre_approved=pre) is None
    assert gate.asked == []
    assert gate.run("sudo apt install scrcpy", "modifies-system", pre_approved=pre) is None
    assert len(gate.asked) == 1 and gate.asked[0][1]["command"] == "sudo apt install scrcpy"


def test_the_card_is_told_the_tier_the_command_and_the_reason(gate):
    """source: spec proposals/mojo-operator-hand.md §1 (the exact command, monospaced, and the shellgate reason)"""
    gate.run("sudo apt install scrcpy", "modifies-system")
    prompt, detail = gate.asked[0]
    assert "sudo apt install scrcpy" in prompt
    assert detail["intent"] == "modifies-system" and detail["command"] == "sudo apt install scrcpy"
    assert tools_mod.current_confirm_detail() == {}      # only while the ask is open


def test_a_sudo_line_is_handed_to_a_terminal_and_xlii_never_holds_the_password(tmp_path, monkeypatch):
    """source: spec proposals/mojo-operator-hand.md rule 4 (elevated commands use handoff_password_tty; no sudo password through the model or stored in xlii)"""
    from xlii.tool_handlers.shell import t_bash

    handed = []
    monkeypatch.setattr(tools_mod, "_confirm", lambda prompt: "y")
    monkeypatch.setattr("xlii.interactive.handoff_password_tty",
                        lambda cmd, cwd, cfg=None, have_tty=False: (handed.append(cmd), (True, "opened a terminal"))[1])
    monkeypatch.setattr("xlii.shell_run.capture", lambda *a, **k: pytest.fail("sudo is never captured"))
    desk = SimpleNamespace(project_root=tmp_path, xli_dir=tmp_path / ".xlii")
    ctx = ToolContext(project=SimpleNamespace(project_root=tmp_path / "island"), clients=None,
                      cfg=GlobalConfig(), console=FakeConsole(), operator_hand=True, hand_project=desk)
    out = t_bash(ctx, {"command": "sudo apt install scrcpy", "intent": "modifies-system"})
    assert handed == ["sudo apt install scrcpy"] and not out.is_error
    assert "Do not retry with sudo -S or a piped password" in out.content


# --------------------------------------------------------------------------- #
#  The switch
# --------------------------------------------------------------------------- #

def test_the_config_row_turns_the_hand_on_and_off():
    """source: spec proposals/mojo-operator-hand.md §2 (off by default — config/toggle)"""
    src = (Path(hand.__file__).parent / "panes" / "face_config.py").read_text(encoding="utf-8")
    assert '"cycle:mojohand"' in src and 'name == "mojohand"' in src
    cfg = GlobalConfig()
    assert "mojo_operator_hand" in cfg._to_disk_dict() and cfg._to_disk_dict()["mojo_operator_hand"] is False
