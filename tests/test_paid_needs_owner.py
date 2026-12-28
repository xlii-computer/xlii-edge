"""A paid render needs the owner's yes, and a turn no owner can answer never
claims the owner's "no" (2026-10-18).

Live on the owner's desk: asked for a short video with no music, Mojo planned
the film itself and assign_seat'ed Iris as a background house ticket. Iris
called generate_image; the paid gate asked a console nobody sat at, heard
nothing, and answered "paid action denied by user … Ask the user before trying
again" — the owner never saw a prompt. Now a turn with no owner at its prompt
(a house seat ticket, a background job, a headless body) refuses by name and
names the owner's doors; the paid media tools leave such a turn's palette; and
Mojo's own lookup and brief send a film to the film task."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import xlii.tools as tools_mod
from xlii.tool_context import ToolContext

TICKET = "a background seat ticket"
CMD = "sudo apt-get install -y cowsay"      # modifies-system: always asks the owner


def _ctx(tmp_path, *, owner_absent="", yolo=False, console="c"):
    return ToolContext(
        project=SimpleNamespace(project_root=Path(tmp_path)),
        clients=SimpleNamespace(chat=SimpleNamespace(api_key="k-test")),
        cfg=SimpleNamespace(),
        pool=None,
        yolo=yolo,
        console=console,
        owner_absent=owner_absent,
    )


@pytest.fixture
def spy(monkeypatch):
    """The confirm prompt, recorded: what was asked, and a scripted answer."""
    asked: list[str] = []
    answer = {"text": "n"}

    def _confirm(prompt):
        asked.append(prompt)
        return answer["text"]

    monkeypatch.setattr(tools_mod, "_confirm", _confirm)
    return SimpleNamespace(asked=asked, answer=answer)


@pytest.fixture
def no_wire(monkeypatch):
    """Any call to xAI's media endpoints is recorded and fails the test."""
    called: list[str] = []
    monkeypatch.setattr("xlii.media_client.generate_image", lambda *a, **k: called.append("generate") or [])
    monkeypatch.setattr("xlii.artifacts.edit_and_store", lambda *a, **k: called.append("edit") or ([], "", None))
    return called


def _assert_no_owner_refusal(content: str, why: str = TICKET) -> None:
    assert content.startswith("refused: a paid render needs the owner's yes")
    assert f"this run has no owner present ({why})" in content
    assert "nothing was spent" in content
    assert "/tasks --durable film name=… length=… brief=…" in content
    assert "/play grok-video start …" in content
    assert "denied by user" not in content and "Ask the user" not in content


def test_a_seat_ticket_generate_image_is_refused_without_asking(tmp_path, spy, no_wire):
    """source: live owner's desk 2026-10-18, Iris's background ticket was told "paid action denied by user"
    Iris on a house ticket calls generate_image: no prompt is raised, nothing
    goes to xAI, and the refusal names why and the owner's doors."""
    from xlii.tool_handlers import t_generate_image

    res = t_generate_image(_ctx(tmp_path, owner_absent=TICKET), {"prompt": "a fox in a bar"})
    assert res.is_error
    _assert_no_owner_refusal(res.content)
    assert "a fox in a bar" in res.content          # what was refused travels with it
    assert spy.asked == [] and no_wire == []


def test_a_seat_ticket_edit_image_is_refused_without_asking(tmp_path, spy, no_wire):
    """source: invariant every paid media tool refuses a turn with no owner present, never as the owner's no"""
    from xlii.tool_handlers import t_edit_image

    (tmp_path / "a.png").write_bytes(b"\x89PNG-fake")
    res = t_edit_image(_ctx(tmp_path, owner_absent=TICKET), {"prompt": "warmer light", "refs": ["a.png"]})
    assert res.is_error
    _assert_no_owner_refusal(res.content)
    assert spy.asked == [] and no_wire == []


def test_a_background_job_and_a_headless_body_are_named_too(tmp_path):
    """source: invariant a background job thread and an auto_deny body have no owner at the prompt"""
    from xlii.jobs import headless_confirms
    from xlii.tool_handlers import confirm_paid_action

    with headless_confirms():
        res = confirm_paid_action(_ctx(tmp_path), "generate 1 image(s)", "$0.07")
    _assert_no_owner_refusal(res.content, "a background job")
    with tools_mod.confirm_override(tools_mod.auto_deny):
        res = confirm_paid_action(_ctx(tmp_path), "generate 1 image(s)", "$0.07")
    _assert_no_owner_refusal(res.content, "a headless turn with no approval channel")


def test_a_closed_input_is_no_answer_not_a_no(tmp_path, monkeypatch):
    """source: invariant an unreadable answer is never reported as the owner's denial
    The daemon's `xlii ask` has a console and a closed stdin: the prompt's
    EOFError is no answer at all."""
    from xlii.tool_handlers import confirm_paid_action

    def _closed(prompt):
        raise EOFError

    monkeypatch.setattr(tools_mod, "_confirm", _closed)
    res = confirm_paid_action(_ctx(tmp_path), "generate 1 image(s)", "$0.07")
    assert res.is_error and "denied by user" not in res.content
    assert "no answer could be read on this run" in res.content and "nothing was spent" in res.content


def test_the_owners_live_turn_still_asks(tmp_path, spy):
    """source: invariant on the owner's live turn the paid gate still asks, and their no is a no"""
    from xlii.tool_handlers import confirm_paid_action

    res = confirm_paid_action(_ctx(tmp_path), "generate 1 image(s)", "$0.07")
    assert len(spy.asked) == 1 and "approve paid action?" in spy.asked[0] and "$0.07" in spy.asked[0]
    assert "paid action denied by user" in res.content
    spy.answer["text"] = "y"
    assert confirm_paid_action(_ctx(tmp_path), "generate 1 image(s)", "$0.07") is None
    assert len(spy.asked) == 2
    # yolo is the owner's standing yes, on any turn
    assert confirm_paid_action(_ctx(tmp_path, owner_absent=TICKET, yolo=True), "x", "$0.07") is None


def test_the_bash_and_mail_gates_refuse_a_ticket_by_name(tmp_path, spy):
    """source: invariant no confirm gate turns a turn with no owner present into "denied by user"
    The same class as the paid gate: a gated bash and send_email on a house
    ticket refuse without asking, and say nothing ran or was sent."""
    from xlii.email import gate_send_email
    from xlii.tool_handlers import _check_intent_and_gate
    from tests.helpers import FakeConsole, make_tool_ctx

    ctx = make_tool_ctx(tmp_path, console=FakeConsole())
    ctx.owner_absent = TICKET
    res = _check_intent_and_gate(ctx, CMD, "modifies-system")
    assert res is not None and res.is_error
    assert res.content.startswith("bash refused: intent=modifies-system needs the owner's yes")
    assert f"no owner present ({TICKET})" in res.content and "nothing ran" in res.content
    assert "denied by user" not in res.content
    mail = gate_send_email(ctx, to="a@b.c", subject="hi", body="hello")
    assert mail is not None and "nothing was sent" in mail.content and f"({TICKET})" in mail.content
    assert spy.asked == []
    ctx.owner_absent = ""                            # the owner's own turn: asked, as before
    assert "bash denied by user" in _check_intent_and_gate(ctx, CMD, "modifies-system").content
    assert len(spy.asked) == 1


def _names(schemas):
    return {s["function"]["name"] for s in schemas}


def _iris_session(agent, **over):
    s = agent.session
    s.conversational = True
    s.seat_star = True
    s.seat_name = "iris"
    s.hire = "read"
    s.seat_images = True
    for k, v in over.items():
        setattr(s, k, v)


def test_a_seat_ticket_palette_holds_no_paid_tool(tmp_path):
    """source: owner 2026-10-18 "seats must work whatever brain they run on; fix things in the harness"
    The wall is the palette: an images seat's house ticket is offered neither
    generate_image nor edit_image, and may not call them; the same seat with
    the owner present (a handoff on the owner's turn) and a yolo ticket keep
    them."""
    from tests.helpers import make_agent

    agent = make_agent(tmp_path)
    _iris_session(agent)
    schemas, allowed, _a, _d = agent._assemble_turn_schemas(None)
    assert {"generate_image", "edit_image"} <= _names(schemas) and "generate_image" in allowed
    agent.session.owner_absent = TICKET
    schemas, allowed, _a, _d = agent._assemble_turn_schemas(None)
    assert not ({"generate_image", "edit_image"} & (_names(schemas) | set(allowed)))
    assert "propose_look" in _names(schemas)          # the rest of the seat's hands stay
    agent.session.yolo = True
    schemas, _allowed, _a, _d = agent._assemble_turn_schemas(None)
    assert "generate_image" in _names(schemas)


def test_a_house_ticket_stamps_its_seat_as_owner_absent(tmp_path, monkeypatch):
    """source: invariant every house seat ticket runs with no owner at its prompt
    post_house_seat → run_seat_ticket → the seat's agent: its session says no
    owner is present, so its palette is built without the paid tools."""
    from tests.helpers import make_agent, make_cfg
    from xlii.roster import Roster, Seat, save_roster
    from xlii.seat_run import post_house_seat

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    save_roster(Roster(seats={"iris": Seat(name="iris", persona="iris", role="r", images=True)}))
    cfg = make_cfg()
    cfg.jobs = {"board": str(tmp_path / "board"), "node": "test-node"}
    seen: dict = {}

    def oneshot(persona, task, **kw):
        agent = make_agent(tmp_path / "desk")
        agent.session.conversational = True
        kw["on_agent"](agent)
        seen["owner_absent"] = agent.session.owner_absent
        seen["names"] = _names(agent._assemble_turn_schemas(None)[0])
        return "ok"

    post_house_seat("iris", "draw four stills", cfg, oneshot=oneshot)
    assert seen["owner_absent"] == TICKET
    assert "propose_look" in seen["names"] and "generate_image" not in seen["names"]


def test_a_tickets_turn_carries_owner_absent_to_its_gates(tmp_path, spy):
    """source: invariant the agent copies a session's owner_absent onto every tool call's context
    A scripted gated bash on such a turn comes back refused by name, and the
    prompt is never raised."""
    from tests.helpers import make_agent, script_iterations

    agent = make_agent(tmp_path)
    agent.session.owner_absent = TICKET
    script_iterations(agent, (None, [("bash", {"command": CMD, "intent": "modifies-system"})]),
                      ("done", None))
    agent.run_turn("install a package")
    tool = [str(m.get("content") or "") for m in agent.history if m.get("role") == "tool"]
    assert any(f"no owner present ({TICKET})" in t for t in tool), tool
    assert spy.asked == []


def test_mojos_brief_sends_a_film_to_the_film_task(tmp_path, monkeypatch):
    """source: owner 2026-10-18 "lets get background seats able to spend. if mojo tells them its ok. mojo should be able to drop permissions downward once the user approves."
    A film or a paid render is the owner's door; a seat gets one only with a
    spend grant the owner approves (the "never assign_seat it" line it replaces)."""
    from xlii.roster import Roster, Seat, save_roster
    from xlii.turn_prompt import house_assigner_addendum

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    save_roster(Roster(seats={"iris": Seat(name="iris", persona="iris", role="r", images=True)}))
    text = house_assigner_addendum()
    assert "A film or a paid render is the owner's" in text and "/tasks --durable film" in text
    assert "Never assign_seat a paid render" not in text
    assert "A paid render goes to a seat only with a spend grant the owner approves" in text
    assert "spend_cap_usd=" in text
