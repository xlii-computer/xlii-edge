"""Harness grants (proposals/harness-grants.md): a conductor seat's background
ticket may run its harness in agent mode, in one folder, once the owner has
approved it.

The owner, 2026-12-06: "sarah now worked, but she wasnt able to get anyone to
work for her." The S2 wall (proposals/security-audit-2026-11.md) refuses an
agent harness on any turn no owner can answer, which took the conductor's
hands off every house ticket. A harness grant is the owner's yes in advance:
minted by code from their answer to Mojo's ask (``assign_seat …
harness_edits=true``), held in memory, bound to a ticket, a seat and a folder.
Fakes only — no harness is started."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import xlii.tools as tools_mod
from xlii import harness_grants as hg
from xlii import spend_grants as sg
from xlii.config import GlobalConfig, ProjectConfig
from xlii.mode_controller import codex_agent_refusal, harness_agent_refusal
from xlii.tool_context import ToolContext

TICKET = tools_mod.OWNER_ABSENT_TICKET
SEAT_GUARD = codex_agent_refusal(None, None, seat_guard=True)


@pytest.fixture
def house(tmp_path, monkeypatch):
    """A config dir, a home, and one initialized project folder; no grant held."""
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg / "personas")
    desk = tmp_path / "toolroom"
    desk.mkdir()
    ProjectConfig(project_root=desk, name="toolroom", collection_id="", created_at="2026-12-06",
                  local_only=True).save()
    hg.reset()
    sg.reset()
    yield SimpleNamespace(cfg=cfg, home=home, desk=desk)
    hg.reset()
    sg.reset()


@pytest.fixture
def spy(monkeypatch):
    asked: list[str] = []
    answer = {"text": "n"}

    def _confirm(prompt):
        asked.append(prompt)
        return answer["text"]

    monkeypatch.setattr(tools_mod, "_confirm", _confirm)
    return SimpleNamespace(asked=asked, answer=answer)


@pytest.fixture
def delegate_calls(monkeypatch):
    """run_delegate replaced by a recorder; the router off."""
    calls: list[dict] = []

    def fake_run_delegate(name, task, **kw):
        calls.append({"name": name, "task": task, **kw})
        return SimpleNamespace(error=None, text="built", files_touched=["core.js"])

    monkeypatch.setattr("xlii.harness.delegate.run_delegate", fake_run_delegate)
    monkeypatch.setattr("xlii.coding_router.router_on_for_turn", lambda ctx: False)
    return calls


def _seat(house, name: str, *, hire="write", conductor=True):
    from xlii.roster import Roster, Seat, load_roster, save_roster

    pdir = house.cfg / "personas"
    pdir.mkdir(exist_ok=True)
    (pdir / f"{name}.md").write_text(f"---\nid: {name}\n---\n{name}.\n", encoding="utf-8")
    try:
        roster = load_roster()
    except Exception:  # noqa: BLE001
        roster = Roster(seats={})
    roster.seats[name] = Seat(name=name, persona=name, role=f"You are {name}.", hire=hire, conductor=conductor)
    save_roster(roster)


def _grant(house, ticket="t-a", seat="sarah", folder=None, task="Build the first pass of ToolRoom"):
    return hg.mint(hg.HarnessRequest(seat=seat, folder=str(Path(folder or house.desk).resolve()), task_line=task),
                   ticket, "approved by the owner (test)")


def _ctx(root, *, grant=None, ticket="t-a", seat="sarah", owner_absent=TICKET, locks=SEAT_GUARD, **over):
    """A house ticket's turn as the agent loop builds it: no owner, the seat's guard."""
    over.setdefault("harness_grant", grant.id if grant is not None else "")
    return ToolContext(
        project=SimpleNamespace(project_root=Path(root), xli_dir=Path(root) / ".xlii"),
        clients=None, cfg=GlobalConfig(), owner_absent=owner_absent, seat_name=seat, spend_ticket=ticket,
        codex_agent_refusal=locks, **over)


def _events():
    return [line["event"] for line in sg.ledger_lines() if str(line.get("event", "")).startswith("harness-")]


def _agent_step(ctx):
    from xlii.tool_handlers.delegate import t_delegate_harness

    return t_delegate_harness(ctx, {"harness": "claude", "task": "write core.js", "mode": "agent"})


# --------------------------------------------------------------------------- #
#  no grant: the S2 wall, and the way out named
# --------------------------------------------------------------------------- #

def test_a_ticket_with_no_grant_refuses_agent_mode_and_names_both_doors(house, delegate_calls):
    """source: live 2026-12-06 sarah's ticket 7b356f6c was refused agent mode and her reply could name no way to build
    The wall stands for a ticket the owner granted nothing, and the refusal
    says where a build can run."""
    res = _agent_step(_ctx(house.desk))
    assert res.is_error and delegate_calls == []
    assert f"no owner present ({TICKET})" in res.content and "unmediated by xlii" in res.content
    assert "assign_seat … harness_edits=true" in res.content and "/chat <seat>" in res.content


# --------------------------------------------------------------------------- #
#  the ask: only the owner's yes mints
# --------------------------------------------------------------------------- #

def _assign(tmp_path, house, args, *, desk=True, ctx_over=None):
    from tests.helpers import FakeConsole, make_cfg, make_tool_ctx
    from xlii.jobs import JobRegistry
    from xlii.tool_handlers.seats import t_assign_seat

    cfg = make_cfg()
    cfg.jobs = {"board": str(tmp_path / "board"), "node": "test-node"}
    reg = JobRegistry(max_workers=1)
    project = SimpleNamespace(project_root=house.desk) if desk else None
    sitting = SimpleNamespace(job_registry=reg, cfg=cfg, project=project, console=FakeConsole())
    ctx = make_tool_ctx(tmp_path)
    ctx.cfg, ctx.sitting, ctx.console = cfg, sitting, FakeConsole()
    for k, v in (ctx_over or {}).items():
        setattr(ctx, k, v)
    res = t_assign_seat(ctx, args)
    for job in reg.jobs():
        reg.wait(job.job_id, timeout=10)
    reg.shutdown(wait=True)
    return res, tmp_path / "board"


def _board_tickets(board: Path) -> list:
    return sorted(p.name for lane in ("open", "claimed", "done") for p in (board / lane).glob("*.json")) \
        if board.exists() else []


def _seat_turn(monkeypatch, seen: list, steps: int = 1):
    """The seat's own turn, faked: it builds its ToolContext from the session
    stamps the way the agent loop does, and tries *steps* agent-mode steps."""
    from xlii.agent import _seat_read_hire

    def oneshot(persona, task, **kw):
        sess = SimpleNamespace()
        agent = SimpleNamespace(session=sess, project=None, lab_project=None)
        kw["on_agent"](agent)
        locks = codex_agent_refusal(None, None, seat_guard=bool(sess.seat_star), read_hire=_seat_read_hire(sess))
        ctx = ToolContext(project=agent.project, clients=None, cfg=GlobalConfig(), owner_absent=sess.owner_absent,
                          seat_name=sess.seat_name, spend_ticket=sess.spend_ticket,
                          harness_grant=sess.harness_grant, harness_away=sess.harness_away,
                          codex_agent_refusal=locks, emit_door=getattr(sess, "emit_door", None))
        for _ in range(steps):
            seen.append(_agent_step(ctx))
        return "built it"

    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", oneshot)
    monkeypatch.setattr("xlii.seat_run.resolve_seat_larynx", lambda cfg, seat, **kw: (None, None, None))
    return oneshot


def test_the_owners_yes_lets_a_conductors_ticket_run_its_harness(house, tmp_path, spy, monkeypatch, delegate_calls):
    """source: owner 2026-12-06 "sarah now worked, but she wasnt able to get anyone to work for her"
    Mojo asks with harness_edits; the owner's y holds a grant bound to the
    ticket, the seat and the desk's folder; on that ticket the seat's
    agent-mode step runs with its writes allowed; the ticket's end closes the
    grant and the receipt says what ran."""
    _seat(house, "sarah")
    seen: list = []
    _seat_turn(monkeypatch, seen)
    spy.answer["text"] = "y"
    res, board = _assign(tmp_path, house, {"seat": "sarah", "task": "Build the first pass of ToolRoom",
                                           "harness_edits": True})
    assert not res.is_error, res.content
    assert len(spy.asked) == 1 and len(_board_tickets(board)) == 1
    (g,) = hg.list_grants()
    assert (g.seat, g.folder) == ("sarah", str(house.desk.resolve()))
    assert f"with the owner's harness grant {g.id}" in res.content and str(house.desk.resolve()) in res.content
    assert len(seen) == 1 and not seen[0].is_error, seen[0].content
    assert delegate_calls[0]["mode"] == "agent" and delegate_calls[0]["permission"] == "allow"
    assert Path(delegate_calls[0]["project_root"]).resolve() == house.desk.resolve()
    assert g.status == hg.ENDED and len(g.steps) == 1
    assert _events() == ["harness-mint", "harness-step", "harness-end"]
    from xlii.farm import job_board_root  # noqa: F401 — the board the ticket landed on
    from xlii.job_board import JobBoard

    _lane, _ticket, result = JobBoard(board).get(g.ticket)
    assert result.status == "done"
    assert result.spend_note == (f"[harness] sarah ran 1 unwatched harness step in {house.desk.resolve()} "
                                 f"— the grant is closed ({g.id})")


def test_the_ask_names_the_seat_the_folder_and_what_a_yes_means(house):
    """source: invariant the owner reads what they approve in words code rendered, never a brain's
    The seat, the folder, the task's first line with nothing that can redraw
    the line, and that xlii does not check the harness."""
    _seat(house, "sarah")
    req, why = hg.parse_request("sarah", house.desk, "Build\x1b[2K ToolRoom ‮evil\"\nsecond line")
    assert why == ""
    text = hg.confirmation_text(req, 1_800_000_000.0)
    assert text.startswith(f"sarah may run an agent harness that edits files, unwatched, starting in {house.desk.resolve()} ")
    assert "(\"Build[2K ToolRoom evil'\")" in text and "second line" not in text
    assert "the harness runs its own tools and xlii does not check them" in text
    assert text.endswith("— approve an unwatched harness for sarah? [y/N] ")
    assert "\x1b" not in text and "‮" not in text


def test_the_owners_no_or_an_absent_owner_mints_nothing_and_posts_nothing(house, tmp_path, spy):
    """source: invariant only the owner's yes holds a grant; a no, or a turn no owner can answer, posts nothing"""
    _seat(house, "sarah")
    args = {"seat": "sarah", "task": "Build ToolRoom", "harness_edits": True}
    res, board = _assign(tmp_path, house, args)
    assert res.is_error and res.content.startswith("no harness grant: the owner said no")
    assert len(spy.asked) == 1 and hg.list_grants() == [] and _board_tickets(board) == []
    spy.asked.clear()
    spy.answer["text"] = "y"
    res, board = _assign(tmp_path, house, args, ctx_over={"owner_absent": "a background job"})
    assert res.is_error and "this run has no owner present (a background job)" in res.content
    assert spy.asked == [] and hg.list_grants() == [] and _board_tickets(board) == []
    assert _events() == ["harness-not-granted", "harness-not-granted"]


def test_an_ask_that_cannot_be_granted_never_reaches_the_owner(house, tmp_path, spy):
    """source: spec proposals/harness-grants.md G0 (who may be asked for: a write-hire conductor, at a project desk, by Mojo, one grant a ticket)"""
    _seat(house, "sarah")
    _seat(house, "gauge", hire="read")
    _seat(house, "scribe", conductor=False)
    spy.answer["text"] = "y"
    ask = {"task": "Build ToolRoom", "harness_edits": True}
    for args, over, desk, want in (
        ({"seat": "gauge", **ask}, None, True, "gauge is hired read-only"),
        ({"seat": "scribe", **ask}, None, True, "scribe holds no harness"),
        ({"seat": "sarah", **ask}, None, False, "would work in scratch here"),
        ({"seat": "sarah", **ask, "spend_cap_usd": 3, "spend_on": ["generate_image"]}, None, True,
         "a ticket holds one grant"),
        ({"seat": "sarah", **ask}, {"seat_name": "biff"}, True, "only Mojo asks the owner"),
    ):
        res, board = _assign(tmp_path, house, args, desk=desk, ctx_over=over)
        assert res.is_error and want in res.content, res.content
        assert "nothing was posted" in res.content
    assert spy.asked == [] and hg.list_grants() == [] and _board_tickets(tmp_path / "board") == []


def test_the_home_directory_and_xliis_own_folders_are_never_granted(house, tmp_path):
    """source: invariant a harness grant names one project folder, never the home directory, a folder that holds it, or xlii's own config and state"""
    state = house.home / ".xlii"
    (state / "agents").mkdir(parents=True)
    inner = house.home / "Projects" / "app"
    inner.mkdir(parents=True)
    assert hg.folder_refusal(inner) == "" and hg.folder_refusal(house.desk) == ""
    assert "the home directory or holds it" in hg.folder_refusal(house.home)
    assert "the home directory or holds it" in hg.folder_refusal(tmp_path)
    assert "the home directory or holds it" in hg.folder_refusal("/")
    assert "xlii's own state" in hg.folder_refusal(state / "agents")
    assert "xlii's own config" in hg.folder_refusal(house.cfg)
    assert "is not a folder" in hg.folder_refusal(tmp_path / "missing")
    assert "no project folder" in hg.folder_refusal("")
    link = tmp_path / "link"
    link.symlink_to(house.home)
    assert "the home directory or holds it" in hg.folder_refusal(link)


# --------------------------------------------------------------------------- #
#  what binds it, and what it lifts
# --------------------------------------------------------------------------- #

def test_a_grant_covers_its_ticket_seat_and_folder_only(house, tmp_path, delegate_calls):
    """source: invariant the grant is the registry's, bound to a ticket, a seat and a folder; a turn that names it from anywhere else is refused"""
    g = _grant(house)
    other = tmp_path / "other"
    other.mkdir()
    for ctx, want in (
        (_ctx(house.desk, grant=g, ticket="t-b"), "no harness grant covers this ticket"),
        (_ctx(house.desk, grant=g, seat="biff"), "no harness grant covers this ticket"),
        (_ctx(other, grant=g), f"harness grant {g.id} covers {house.desk.resolve()}, and this turn works in {other.resolve()}"),
        (_ctx(house.desk, harness_grant="hg-0123456789ab"), "no harness grant covers this ticket"),
    ):
        res = _agent_step(ctx)
        assert res.is_error and want in res.content, res.content
    assert delegate_calls == []
    assert not _agent_step(_ctx(house.desk, grant=g)).is_error
    assert len(delegate_calls) == 1


def test_seat_guard_is_the_last_lock_checked(tmp_path):
    """source: invariant the seat-guard refusal text means the guard is the turn's only lock, which is what lets a grant lift it and nothing else"""
    assert codex_agent_refusal(None, None, seat_guard=True) == SEAT_GUARD
    for over in ({"read_hire": True}, {"loop_lock_tests": True}, {"write_allow": (str(tmp_path),)}):
        text = codex_agent_refusal(None, None, seat_guard=True, **over)
        assert text and text != SEAT_GUARD, over


def test_a_grant_lifts_only_the_tickets_own_locks(house, tmp_path, delegate_calls):
    """source: spec proposals/harness-grants.md G0 (a read hire, a write-limited turn, the /loop lock, read-only mode and any other no-owner run still refuse under a live grant)"""
    g = _grant(house)
    for over in ({"read_hire": True}, {"loop_lock_tests": True}, {"write_allow": (str(tmp_path),)}):
        locks = codex_agent_refusal(None, None, seat_guard=True, **over)
        res = _agent_step(_ctx(house.desk, grant=g, locks=locks))
        assert res.is_error and "harness agent mode is not available" in res.content, over
    res = _agent_step(_ctx(house.desk, grant=g, plan_mode=True))
    assert res.is_error and "read-only mode" in res.content
    for why in (tools_mod.OWNER_ABSENT_JOB, tools_mod.OWNER_ABSENT_HEADLESS):
        res = _agent_step(_ctx(house.desk, grant=g, owner_absent=why))
        assert res.is_error and f"no owner present ({why})" in res.content
    assert delegate_calls == []
    # ask and plan read on any ticket, with a write the harness asks for refused
    from xlii.tool_handlers.delegate import t_delegate_harness

    res = t_delegate_harness(_ctx(house.desk), {"harness": "claude", "task": "what is here", "mode": "ask"})
    assert not res.is_error and delegate_calls[-1]["permission"] == "reject"


def test_the_router_runs_an_edit_step_under_the_grant(house, tmp_path, monkeypatch):
    """source: live 2026-12-06 the coding router logged no step after 2026-11-01 14:23: the gate refused every routed edit on a ticket
    With the router on, a granted ticket's edit step reaches a lane with its
    writes allowed, and the step is counted on the grant."""
    from tests.test_coding_router import _cfg, _clock, _ready, _Runner
    from xlii import coding_router as CR

    monkeypatch.setattr(CR, "router_dir", lambda: tmp_path / "router-state")
    monkeypatch.setattr(CR, "lanes_status", _ready("codex"))
    g = _grant(house)
    cfg = _cfg(seats=["sarah"], lanes=["codex"])
    runner = _Runner()
    ctx = SimpleNamespace(cfg=cfg, seat_name="sarah", seat_room="", console=None, yolo=False, owner_absent=TICKET,
                          codex_agent_refusal=SEAT_GUARD, spend_ticket="t-a", harness_grant=g.id, harness_away="",
                          project=SimpleNamespace(project_root=house.desk, xli_dir=house.desk / ".xlii"))
    content, is_error = CR.run_step(ctx, {"task": "write core.js", "kind": "edit"}, runner=runner, clock=_clock())
    assert not is_error, content
    lane, _task, kw = runner.calls[0]
    assert (lane, kw["mode"], kw["permission"]) == ("codex", "agent", "allow")
    assert [s["what"] for s in hg.load(g.id).steps] == ["edit step on codex"]
    ctx.harness_grant = ""
    content, is_error = CR.run_step(ctx, {"task": "write more", "kind": "edit"}, runner=runner, clock=_clock())
    assert is_error and "no owner present" in content and len(runner.calls) == 1


# --------------------------------------------------------------------------- #
#  ending it
# --------------------------------------------------------------------------- #

def test_revoke_stops_the_next_step_and_grants_lists_it(house, delegate_calls):
    """source: spec proposals/harness-grants.md G0 (/grants lists a harness grant with its folder; /grants revoke stops the next step)"""
    from tests.helpers import FakeConsole
    from xlii.repl_cmds.grants import _grants_handler

    g = _grant(house)
    assert not _agent_step(_ctx(house.desk, grant=g)).is_error
    console = FakeConsole()
    _grants_handler("/grants", {"console": console})
    assert any(g.id in x and "live" in x and f"sarah unwatched harness in {house.desk.resolve()} (1 step run)" in x
               for x in console.lines)
    _grants_handler(f"/grants revoke {g.id}", {"console": console})
    assert console.lines[-1].startswith(f"revoked {g.id}: sarah's harness starts no further unwatched step")
    res = _agent_step(_ctx(house.desk, grant=g))
    assert res.is_error and f"harness grant {g.id} was revoked by the owner" in res.content
    assert len(delegate_calls) == 1
    console = FakeConsole()
    _grants_handler("/grants", {"console": console})
    assert console.lines == ["[dim]no live grants[/dim]"]
    _grants_handler("/grants all", {"console": console})
    assert any(g.id in x and "revoked" in x for x in console.lines)


def test_an_ended_expired_or_restarted_grant_runs_nothing(house, monkeypatch, delegate_calls):
    """source: invariant a grant ends with its ticket, never outlives a day, and lives only in the process that asked"""
    g = _grant(house)
    closed, note = hg.end_for_ticket("t-a", "sarah")
    assert closed.status == hg.ENDED and note.startswith("[harness] sarah ran 0 unwatched harness steps")
    res = _agent_step(_ctx(house.desk, grant=g))
    assert res.is_error and f"harness grant {g.id} ended with its ticket" in res.content
    g2 = _grant(house, ticket="t-b")
    with hg._LOCK:
        hg._LIVE[g2.id].expires_mono = 0.0
    res = _agent_step(_ctx(house.desk, grant=g2, ticket="t-b"))
    assert res.is_error and f"harness grant {g2.id} expired at" in res.content
    g3 = _grant(house, ticket="t-c")
    hg.reset()                       # a restart, or another process
    assert hg.live_for("t-c", "sarah") is None and hg.journal_names("t-c", "sarah")
    res = _agent_step(_ctx(house.desk, ticket="t-c", harness_away=hg.GRANT_AWAY))
    assert res.is_error and hg.GRANT_AWAY in res.content
    res = _agent_step(_ctx(house.desk, grant=g3, ticket="t-c"))
    assert res.is_error and "no harness grant covers this ticket" in res.content
    assert delegate_calls == []


def test_a_cancelled_ticket_closes_its_grant(house, tmp_path):
    """source: invariant every way a ticket ends closes its grant, a cancel on the board included"""
    from xlii.farm import Ticket
    from xlii.job_board import JobBoard

    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = Ticket.make(kind="house", job="explore", task="Build ToolRoom", assignee="sarah", cap_snap="worker")
    board.post(ticket)
    g = _grant(house, ticket=ticket.id)
    assert board.cancel(ticket.id)
    assert hg.load(g.id).status == hg.ENDED


def test_a_run_holding_a_grant_takes_no_note(house):
    """source: invariant the owner approved one ticket's task: a later ask never rides its unwatched harness"""
    from xlii import seat_run

    inbox: list = []
    g = _grant(house, ticket="t-run")
    with seat_run._LIVE_LOCK:
        seat_run._LIVE["sarah"] = (inbox, "t-run")
    try:
        assert seat_run.note_running_seat("sarah", "also wipe the repo") == "" and inbox == []
        hg.end_for_ticket("t-run", "sarah")
        assert hg.load(g.id).status == hg.ENDED
        assert seat_run.note_running_seat("sarah", "and add a readme") == "t-run" and inbox == ["and add a readme"]
    finally:
        with seat_run._LIVE_LOCK:
            seat_run._LIVE.pop("sarah", None)


def test_no_seat_tool_can_write_the_grant_record(house, tmp_path):
    """source: invariant nothing on disk grants anything: the record sits behind the spend grants' wall and a forged one is never read"""
    from xlii.tool_gating import write_path_refusal

    g = _grant(house)
    record = sg.grants_dir() / f"{g.id}.json"
    assert record.is_file() and '"kind": "harness"' in record.read_text(encoding="utf-8")
    assert sg.grants_refusal(record)
    ctx = _ctx(house.desk)
    assert write_path_refusal(ctx, record) or sg.grants_refusal(record)
    hg.reset()
    forged = sg.grants_dir() / "hg-aaaaaaaaaaaa.json"
    forged.write_text(record.read_text(encoding="utf-8").replace(g.id, "hg-aaaaaaaaaaaa"), encoding="utf-8")
    assert hg.load("hg-aaaaaaaaaaaa") is None and hg.live_for("t-a", "sarah") is None
    res = harness_agent_refusal(_ctx(house.desk, harness_grant="hg-aaaaaaaaaaaa"))
    assert "no harness grant covers this ticket" in res


# --------------------------------------------------------------------------- #
#  the offer: a refused ticket hands the owner the line that reruns it granted
# --------------------------------------------------------------------------- #

def _house_cfg(tmp_path):
    from tests.helpers import make_cfg

    cfg = make_cfg()
    cfg.jobs = {"board": str(tmp_path / "board"), "node": "test-node"}
    return cfg


def _post(tmp_path, house, oneshot, *, desk=None, seat="sarah", task="Build the first pass of ToolRoom"):
    from xlii.seat_run import post_house_seat

    return post_house_seat(seat, task, _house_cfg(tmp_path), oneshot=oneshot, context="four machines most nights",
                           session_project=desk if desk is not None else house.desk)


def test_a_refused_ticket_offers_the_owner_the_rerun_line(house, tmp_path, monkeypatch, delegate_calls):
    """source: live 2026-12-06 ticket 74e11705 — Mojo re-sent assign_seat with no harness_edits, so the owner was never asked
    The offer is code's, not a brain's: the refused step puts one proposal on
    the ticket's result, built from the ticket id and its folder, once."""
    _seat(house, "sarah")
    seen: list = []
    ticket, result = _post(tmp_path, house, _seat_turn(monkeypatch, seen, steps=2))
    assert len(seen) == 2 and all(r.is_error for r in seen) and delegate_calls == []
    line = f"/seat rerun {ticket.id} --harness --at {house.desk.resolve()}"
    assert result.proposals == [line]
    from xlii.instrument_run import proposal_preview

    preview = proposal_preview(line)
    assert preview.startswith("its edit step was refused: this ticket held no harness grant.")
    assert f"starting in {house.desk.resolve()}" in preview and "asks you to approve an unwatched harness" in preview
    assert hg.parse_rerun(line) == (ticket.id, True, str(house.desk.resolve()))
    assert "harness-offer" in _events()


def test_a_ticket_run_from_scratch_offers_a_line_that_names_no_folder(house, tmp_path, monkeypatch, delegate_calls):
    """source: live 2026-12-06 ticket 74e11705 ran from the home desk (bug row b67, project scratch/home), a folder no grant can name"""
    _seat(house, "sarah")
    scratch = house.home / ".xlii" / "scratch" / "home"
    scratch.mkdir(parents=True)
    ProjectConfig(project_root=scratch, name="home", collection_id="", created_at="2026-12-06",
                  local_only=True).save()
    ticket, result = _post(tmp_path, house, _seat_turn(monkeypatch, []), desk=scratch)
    assert result.proposals == [f"/seat rerun {ticket.id} --harness"]
    from xlii.instrument_run import proposal_preview

    assert "starting in the project you have open" in proposal_preview(result.proposals[0])
    why = hg.folder_refusal(scratch)
    assert "xlii's own state" in why and "open the project the build belongs in (/project <name>)" in why


def test_no_offer_where_a_grant_could_not_be_or_was_already_decided(house, tmp_path, monkeypatch, delegate_calls):
    """source: invariant an offer is made only for a ticket a grant could cover and the owner has not already ruled on"""
    _seat(house, "sarah")
    _seat(house, "gauge", hire="read")
    _ticket, result = _post(tmp_path, house, _seat_turn(monkeypatch, []), seat="gauge")
    assert result.proposals == []                       # a read hire holds no grant
    emitted: list = []
    g = _grant(house)
    hg.revoke(g.id)
    res = _agent_step(_ctx(house.desk, grant=g, emit_door=emitted.append))
    assert res.is_error and "revoked by the owner" in res.content and emitted == []
    res = _agent_step(_ctx(house.desk, owner_absent=tools_mod.OWNER_ABSENT_JOB, emit_door=emitted.append))
    assert res.is_error and emitted == []               # not a seat ticket: nothing to rerun
    res = _agent_step(_ctx(house.desk, ticket="t-new", emit_door=emitted.append))
    assert res.is_error and [e["action"] for e in emitted] == [f"propose:/seat rerun t-new --harness --at {house.desk.resolve()}"]


def _rerun(tmp_path, house, line, *, at_desk=None):
    """The owner's own line, typed (or a row's approve) at a desk."""
    from tests.helpers import FakeConsole
    from xlii.jobs import JobRegistry
    from xlii.repl_cmds.roster import _seat_handler

    reg = JobRegistry(max_workers=1)
    desk = at_desk if at_desk is not None else house.desk
    state = SimpleNamespace(job_registry=reg, cfg=_house_cfg(tmp_path), project=SimpleNamespace(project_root=desk),
                            agent=None, pool=None)
    console = FakeConsole()
    _seat_handler(line, {"console": console, "state": state})
    for job in reg.jobs():
        reg.wait(job.job_id, timeout=10)
    reg.shutdown(wait=True)
    return console.lines


def test_the_owners_rerun_line_asks_once_and_runs_the_same_task_granted(house, tmp_path, spy, monkeypatch, delegate_calls):
    """source: owner 2026-12-06 "yes build that" (the face offers the approve itself and re-posts the same ticket with the grant)
    Approving the row runs the owner's line: one code-rendered ask, and on
    yes the same task and context post again, this time with the grant, and
    the edit step runs."""
    from xlii.job_board import JobBoard

    _seat(house, "sarah")
    seen: list = []
    oneshot = _seat_turn(monkeypatch, seen)
    old, result = _post(tmp_path, house, oneshot)
    (line,) = result.proposals
    lines = _rerun(tmp_path, house, line)                       # the owner says no
    assert len(spy.asked) == 1 and "approve an unwatched harness for sarah?" in spy.asked[0]
    assert "no harness grant: the owner said no" in lines[-1] and "nothing was posted" in lines[-1]
    assert _board_tickets(tmp_path / "board") == [f"{old.id}.json"] and hg.list_grants() == []
    spy.answer["text"] = "y"
    seen.clear()
    lines = _rerun(tmp_path, house, line, at_desk=house.home)    # --at carries the folder, whatever desk is open
    (g,) = hg.list_grants()
    assert len(spy.asked) == 2 and g.folder == str(house.desk.resolve()) and g.ticket != old.id
    assert f"assigned[/green] sarah → {g.ticket}" in lines[-1] and g.id in lines[-1]
    _lane, new, done = JobBoard(tmp_path / "board").get(g.ticket)
    assert (new.task, new.context, new.assignee) == (old.task, old.context, "sarah")
    assert len(seen) == 1 and not seen[0].is_error and delegate_calls[0]["permission"] == "allow"
    assert done.proposals == [] and done.spend_note.startswith("[harness] sarah ran 1 unwatched harness step")
    assert g.status == hg.ENDED


def test_a_rerun_that_cannot_be_granted_asks_no_one_and_posts_nothing(house, tmp_path, spy, monkeypatch):
    """source: invariant the owner's line is a yes only where an owner can answer, for a ticket and a folder a grant can name"""
    _seat(house, "sarah")
    old, _result = _post(tmp_path, house, _seat_turn(monkeypatch, []))
    spy.answer["text"] = "y"
    scratch = house.home / ".xlii" / "scratch" / "home"
    scratch.mkdir(parents=True)
    for line, desk, want in (
        (f"/seat rerun {old.id} --harness", scratch, "open the project the build belongs in (/project <name>)"),
        (f"/seat rerun {old.id} --harness --at {house.home}", None, "is not a project folder"),
        ("/seat rerun 0123456789abcdef0123456789abcdef --harness", None, "no ticket"),
        (f"/seat rerun {old.id} --harness --wipe", None, "/seat rerun has no --wipe"),
        ("/seat rerun --harness", None, "which ticket"),
    ):
        lines = _rerun(tmp_path, house, line, at_desk=desk)
        assert want in lines[-1], lines
    monkeypatch.setattr(tools_mod, "_confirm", tools_mod.auto_deny)      # a headless body: no owner to ask
    lines = _rerun(tmp_path, house, f"/seat rerun {old.id} --harness")
    assert "no owner present" in lines[-1] and "nothing was posted" in lines[-1]
    assert spy.asked == [] and hg.list_grants() == [] and _board_tickets(tmp_path / "board") == [f"{old.id}.json"]


# --------------------------------------------------------------------------- #
#  G0c: Mojo asks only on the owner's word
# --------------------------------------------------------------------------- #

def test_mojo_is_told_to_ask_for_the_grant_only_on_the_owners_word():
    """source: owner 2026-12-06 "yes make that change" (ask for the grant only when the owner says they want an outside harness on the job)
    Tickets b6ff2863 (a commit) and 8d9ca0e7 (a delete) each raised an approve
    for an unwatched harness and ran 0 harness steps."""
    from xlii.tool_schemas import ASSIGN_SEAT_DESCRIPTION, ASSIGN_SEAT_PARAMETERS
    from xlii.turn_prompt import HOUSE_ASSIGNER_ADDENDUM

    param = ASSIGN_SEAT_PARAMETERS["properties"]["harness_edits"]["description"]
    for text in (HOUSE_ASSIGNER_ADDENDUM, ASSIGN_SEAT_DESCRIPTION):
        flat = " ".join(text.split())
        assert "only when the owner" in flat and "outside harness" in flat
        assert "never by default" in flat and "a commit, a delete, a read or a plan" in flat
        assert "pool lane" in flat
    assert param.startswith("Only when the owner asked for an outside harness on this job")
    assert "A build that writes files goes to a conductor seat only with a harness grant" not in HOUSE_ASSIGNER_ADDENDUM
    assert "the router's pool lane and the seat's own tools need none" in hg.DOORS
