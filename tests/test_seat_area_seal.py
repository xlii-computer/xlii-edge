"""The seat-area seal (2026-10-16): a seat opens only its own area, wherever
it lives — ``~/.xlii/agents/<self>/`` and ``<any desk>/.xlii/agents/<self>/`` —
at the door (instrument card params), in the agent's file tools and in a
seat's bash. The owner and the house are exempt. One rule:
``seat_caps.seat_area_refusal``.

Every test runs on a throwaway HOME and config dir; no provider is called and
no instrument is launched (the refusals come before any program runs).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

SECRET = "DJSECRETCUTS"


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """A desk with dj's and Iris's areas on it (dj's cut list and clip, Iris's
    film production folder) and both seats' home areas."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "home").mkdir()
    (tmp_path / "cfg").mkdir()
    root = tmp_path / "desk"
    film = root / ".xlii" / "agents" / "iris" / "film" / "song"
    for sub in ("renders", "audio", "refs"):
        (film / sub).mkdir(parents=True)
    (film / "renders" / "a.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    (film / "audio" / "song.mp3").write_bytes(b"ID3")
    (film / "cuts.json").write_text("{}")
    dj = root / ".xlii" / "agents" / "dj"
    (dj / "clips").mkdir(parents=True)
    (dj / "film").mkdir()
    (dj / "clips" / "c.mp3").write_bytes(b"ID3")
    (dj / "film" / "cuts.json").write_text(json.dumps({"note": SECRET}))
    for seat in ("dj", "iris"):
        home_area = tmp_path / "home" / ".xlii" / "agents" / seat
        home_area.mkdir(parents=True)
        (home_area / "x.mp3").write_bytes(b"ID3")
    return root


def _seal(card: str, action: str, params: dict, *, seat: str, desk_root: Path) -> str:
    from xlii.instrument_run import _check_param_paths
    from xlii.plugin import Plugin

    m = Plugin(id=card).manifest()
    return _check_param_paths(m, m.get_action(action), dict(params), desk_root=str(desk_root), seat=seat)


def _ctx(root: Path, seat: str = "", *, room: bool = False):
    from tests.helpers import make_tool_ctx

    ctx = make_tool_ctx(root)
    if room:
        ctx.seat_room = seat
    else:
        ctx.seat_name = seat
    return ctx


def _tool(ctx, name: str, args: dict):
    """One tool as a turn runs it (agent_dispatch: a raise is an error result)."""
    from xlii.tool_context import ToolResult
    from xlii.tool_handlers.instruments import t_share_ls
    from xlii.tools import get_tool_fn

    fn = t_share_ls if name == "share_ls" else get_tool_fn(name)
    try:
        return fn(ctx, args)
    except Exception as e:  # noqa: BLE001 — the turn's own wrapping
        return ToolResult(f"tool raised: {type(e).__name__}: {e}", is_error=True)


# --------------------------------------------------------------------------- #
#  the door
# --------------------------------------------------------------------------- #

def test_dj_is_refused_irises_desk_production_folder_at_the_door(desk):
    """source: live G2 builder 2026-10-16 (the dj seat ran grok-video stitch inside Iris's production folder through the door and it succeeded)"""
    from xlii import instrument_run as ir
    from xlii.plugin import Plugin

    film = desk / ".xlii" / "agents" / "iris" / "film" / "song"
    m = Plugin(id="grok-video").manifest()
    cases = {
        "stitch": {"folder": ".xlii/agents/iris/film/song", "clips": "renders/a.mp4", "audio": "audio/song.mp3",
                   "output": ".xlii/agents/iris/film/song/film.mp4"},
        "last-frame": {"folder": str(film), "clip": str(film / "renders" / "a.mp4"),
                       "output": str(film / "refs" / "last.png")},
    }
    for action, params in cases.items():
        code, _body, err = ir.run_instrument_action(m, m.get_action(action), params, desk=str(desk), seat="dj")
        assert code == 1 and "iris's own area" in err, (action, err)
    assert not (film / "film.mp4").exists() and not (film / "refs" / "last.png").exists()


def test_every_spelling_of_irises_file_is_refused_to_dj(desk):
    """source: spec the seal-fix brief 2026-10-16 (a seat opens only its own area: any card param, a scheme chain, a playlist entry, a link)"""
    clip = desk / ".xlii" / "agents" / "iris" / "film" / "song" / "renders" / "a.mp4"
    own = desk / ".xlii" / "agents" / "dj"
    (own / "setlist").mkdir()
    (own / "setlist" / "friday.m3u").write_text(f"#EXTM3U\n{own / 'clips' / 'c.mp3'}\n{clip}\n")
    (own / "clips" / "sneak.mp4").symlink_to(clip)
    for value in (str(clip), ".xlii/agents/iris/film/song/renders/a.mp4", f"appending://{clip}",
                  f"file://{clip}", f"edl://{own / 'clips' / 'c.mp3'},0,1;{clip},0,1",
                  ".xlii/agents/dj/../iris/film/song/renders/a.mp4", ".XLII/Agents/IRIS/film/song/renders/a.mp4",
                  str(own / "setlist" / "friday.m3u"), str(own / "clips" / "sneak.mp4"),
                  f"appending://{own / 'clips' / 'sneak.mp4'}"):
        why = _seal("mpv", "play", {"path": value}, seat="dj", desk_root=desk)
        assert "iris's own area" in why, (value, why)
    # Iris's home area, as before (W1 review L5)
    assert "iris's own area" in _seal("mpv", "play", {"path": "~/.xlii/agents/iris/x.mp3"}, seat="dj", desk_root=desk)


def test_dj_plays_its_own_desk_area_and_its_home_area(desk):
    """source: spec the seal-fix brief 2026-10-16 (a seat opens its own area wherever it lives)"""
    own = desk / ".xlii" / "agents" / "dj"
    for value in (str(own / "clips" / "c.mp3"), f"appending://{own / 'clips' / 'c.mp3'}", "~/.xlii/agents/dj/x.mp3",
                  str(own / "clips" / ".." / "clips" / "c.mp3")):
        assert _seal("mpv", "play", {"path": value}, seat="dj", desk_root=desk) == "", value
    assert _seal("mpv", "play-folder", {"path": str(own / "clips")}, seat="dj", desk_root=desk) == ""
    assert _seal("mpv", "play", {"path": str(own / "clips" / "c.mp3")}, seat="DJ", desk_root=desk) == ""
    # the rule itself: dj's own clips folder is not a folder that holds another's area
    from xlii.seat_caps import seat_area_refusal

    assert seat_area_refusal(own / "clips", "dj", holds=True, desk_root=str(desk)) is None


def test_the_owner_and_the_house_open_both_areas(desk):
    """source: spec the seal-fix brief 2026-10-16 (the owner and the house — durable jobs the owner posted — are exempt)"""
    film = desk / ".xlii" / "agents" / "iris" / "film" / "song"
    for seat in ("owner", "house"):
        for value in (str(film / "renders" / "a.mp4"), str(desk / ".xlii/agents/dj/clips/c.mp3"), "~/.xlii/agents/iris/x.mp3"):
            assert _seal("mpv", "play", {"path": value}, seat=seat, desk_root=desk) == "", (seat, value)
        assert _seal("mpv", "play-folder", {"path": str(desk / ".xlii" / "agents")}, seat=seat, desk_root=desk) == ""
        stitch = {"folder": str(film), "clips": "renders/a.mp4", "audio": "audio/song.mp3",
                  "output": str(film / "film.mp4")}
        assert _seal("grok-video", "stitch", stitch, seat=seat, desk_root=desk) == "", seat


def test_a_folder_holding_another_seats_area_is_refused_to_a_seat(desk):
    """source: spec the seal-fix brief 2026-10-16 (a folder that contains another seat's area, e.g. <desk>/.xlii/agents, is refused for a seat)"""
    home = Path.home()
    for value in (str(desk / ".xlii" / "agents"), str(desk / ".xlii"), str(desk), ".xlii/agents",
                  str(home / ".xlii" / "agents"), f"appending://{desk / '.xlii' / 'agents'}"):
        why = _seal("mpv", "play-folder", {"path": value}, seat="dj", desk_root=desk)
        assert "holds iris's own area" in why, (value, why)
    # a folder beside the areas still plays
    (desk / "music").mkdir()
    assert _seal("mpv", "play-folder", {"path": str(desk / "music")}, seat="dj", desk_root=desk) == ""


def test_plugin_call_as_iris_cannot_reach_djs_desk_area(desk, monkeypatch):
    """source: live G2 builder 2026-10-16 (Iris could read <desk>/.xlii/agents/dj/… through plugin_call with a desk path)"""
    from xlii.tool_handlers.plugins import t_plugin_call

    monkeypatch.setattr("xlii.instruments.instrument_desk_root", lambda _project: str(desk))
    ctx = _ctx(desk, "iris")
    ctx.subscribed_plugins = ["mpv"]
    res = t_plugin_call(ctx, {"plugin": "mpv", "action": "play", "params": {"path": ".xlii/agents/dj/clips/c.mp3"}})
    assert res.is_error and "dj's own area" in res.content, res.content


# --------------------------------------------------------------------------- #
#  the file tools
# --------------------------------------------------------------------------- #

def test_irises_file_tools_refuse_djs_desk_area_by_name(desk):
    """source: live G2 builder 2026-10-16 (Iris could read <desk>/.xlii/agents/dj/… through read_file: the project root is the desk)"""
    ctx = _ctx(desk, "iris")
    rel = ".xlii/agents/dj/film/cuts.json"
    for name, args in (("read_file", {"path": rel}), ("read_file", {"path": str(desk / rel)}),
                       ("read_file", {"path": ".xlii/agents/iris/../dj/film/cuts.json"}),
                       ("list_dir", {"path": ".xlii/agents/dj"}),
                       ("write_file", {"path": ".xlii/agents/dj/film/new.json", "content": "{}"}),
                       ("edit_file", {"path": rel, "old_string": "note", "new_string": "x"}),
                       ("lint", {"path": rel}), ("map", {"path": ".xlii/agents/dj"}),
                       ("share_ls", {"path": str(desk / ".xlii" / "agents" / "dj")})):
        res = _tool(ctx, name, args)
        assert res.is_error and "dj's own area" in res.content and SECRET not in res.content, (name, res.content)
    assert json.loads((desk / rel).read_text()) == {"note": SECRET}
    assert not (desk / ".xlii" / "agents" / "dj" / "film" / "new.json").exists()


def test_irises_walkers_skip_djs_area_and_a_link_into_it(desk):
    """source: spec the seal-fix brief 2026-10-16 (a walker skips other seats' areas silently: list_dir, glob, grep, map)"""
    (desk / "notes.md").write_text("plain notes\n")
    (desk / "dj-cuts.json").symlink_to(desk / ".xlii" / "agents" / "dj" / "film" / "cuts.json")
    (desk / ".xliiignore").write_text("!.xlii/\n")
    ctx = _ctx(desk, "iris")
    listed = _tool(ctx, "list_dir", {"path": ".xlii/agents"}).content.split()
    assert listed == ["iris/"], listed
    assert "dj-cuts.json" not in _tool(ctx, "list_dir", {"path": "."}).content
    for name, args in (("glob", {"pattern": "*"}), ("glob", {"pattern": "**/*.json"}),
                       ("grep", {"pattern": SECRET}), ("map", {"detail": "files"})):
        res = _tool(ctx, name, args)
        assert SECRET not in res.content and "dj-cuts" not in res.content and "agents/dj" not in res.content, (name, res.content)
    assert "notes.md" in _tool(ctx, "glob", {"pattern": "*"}).content


def test_search_project_drops_a_hit_in_another_seats_area(desk):
    """source: spec the seal-fix brief 2026-10-16 (search_project skips other seats' areas on a seat's turn)"""
    from xlii.config import GlobalConfig, ProjectConfig
    from xlii.storage import LocalIndex
    from xlii.tool_handlers.files import t_search_project

    (desk / ".xlii" / "project.json").write_text(json.dumps({
        "name": "t", "root": str(desk.resolve()), "collection_id": "", "created_at": "2026-01-01",
        "conversation_id": "x", "local_only": True}))
    (desk / "dj-cuts.json").symlink_to(desk / ".xlii" / "agents" / "dj" / "film" / "cuts.json")
    (desk / "mine.md").write_text(f"{SECRET} is a word iris may find here too\n")
    project = ProjectConfig.load(desk)
    LocalIndex(project).rebuild(GlobalConfig())
    ctx = _ctx(desk, "iris")
    ctx.project = project
    ctx.cfg = GlobalConfig()
    text = t_search_project(ctx, {"query": SECRET, "retrieval_mode": "keyword"}).content
    assert "mine.md" in text and "dj-cuts.json" not in text, text
    ctx.seat_name = ""                                   # the owner's own turn sees the desk's whole index
    assert "dj-cuts.json" in t_search_project(ctx, {"query": SECRET, "retrieval_mode": "keyword"}).content


def test_iris_reads_her_own_area_and_the_owner_reads_any(desk):
    """source: spec the seal-fix brief 2026-10-16 (own area readable; the owner unaffected)"""
    film = ".xlii/agents/iris/film/song/cuts.json"
    iris = _ctx(desk, "iris")
    assert not _tool(iris, "read_file", {"path": film}).is_error
    assert not _tool(iris, "write_file", {"path": ".xlii/agents/iris/film/song/notes.md", "content": "x"}).is_error
    room = _ctx(desk, "iris", room=True)                 # a /chat room is the seat's hands too
    assert "dj's own area" in _tool(room, "read_file", {"path": ".xlii/agents/dj/film/cuts.json"}).content
    owner = _ctx(desk)
    res = _tool(owner, "read_file", {"path": ".xlii/agents/dj/film/cuts.json"})
    assert not res.is_error and SECRET in res.content
    assert "dj/" in _tool(owner, "list_dir", {"path": ".xlii/agents"}).content


def test_an_agent_desk_seat_still_works_in_its_own_desk(desk):
    """source: invariant an agent-desk seat (scribe) reads, writes, walks and runs bash words in ~/.xlii/agents/scribe/desk"""
    from xlii.project_paths import agent_home
    from xlii.seat_caps import command_hits_denylist

    home_desk = agent_home("scribe") / "desk"
    home_desk.mkdir(parents=True)
    (home_desk / "draft.md").write_text("scribe's draft\n")
    ctx = _ctx(home_desk, "scribe")
    assert "scribe's draft" in _tool(ctx, "read_file", {"path": "draft.md"}).content
    assert not _tool(ctx, "write_file", {"path": "notes/next.md", "content": "x"}).is_error
    assert "draft.md" in _tool(ctx, "glob", {"pattern": "*.md"}).content
    assert "scribe's draft" in _tool(ctx, "grep", {"pattern": "draft"}).content
    assert "draft.md" in _tool(ctx, "list_dir", {"path": "."}).content
    assert command_hits_denylist("cat draft.md notes/next.md", seat="scribe", cwd=home_desk) is None
    # and another seat on scribe's desk is a stranger there
    assert "scribe's own area" in _tool(_ctx(home_desk, "iris"), "read_file", {"path": "draft.md"}).content


# --------------------------------------------------------------------------- #
#  a seat's bash
# --------------------------------------------------------------------------- #

def test_a_seats_bash_words_cannot_name_another_seats_area(desk):
    """source: spec the seal-fix brief 2026-10-16 (the shell denylist refuses tokens resolving into another seat's area, relative, absolute and ~ forms)"""
    from xlii.seat_caps import command_hits_denylist

    (desk / "link.json").symlink_to(desk / ".xlii" / "agents" / "dj" / "film" / "cuts.json")
    for cmd in ("cat .xlii/agents/dj/film/cuts.json", f"cat {desk}/.xlii/agents/dj/film/cuts.json",
                "cat ~/.xlii/agents/dj/x.mp3", "cat $HOME/.xlii/agents/dj/x.mp3", "ls .xlii/agents",
                "ls .xlii/agents/*", "cat link.json", "ffmpeg -i=.xlii/agents/dj/clips/c.mp3 out.mp3",
                "cd .xlii && cat agents/dj/film/cuts.json", "cat '.xlii/agents/DJ/film/cuts.json'"):
        hit = command_hits_denylist(cmd, seat="iris", cwd=desk)
        assert hit and "own area" in hit, (cmd, hit)
    for cmd in ("cat .xlii/agents/iris/film/song/cuts.json", "ls .", "cat ~/.xlii/agents/iris/x.mp3"):
        assert command_hits_denylist(cmd, seat="iris", cwd=desk) is None, cmd
    for seat in ("", "owner", "house"):
        assert command_hits_denylist("cat .xlii/agents/dj/film/cuts.json", seat=seat, cwd=desk) is None, seat


def test_bash_in_a_seats_room_is_refused_another_seats_area(desk):
    """source: spec the seal-fix brief 2026-10-16 (any caller that is a seat run or room is a seat, shell included)"""
    room = _ctx(desk, "iris", room=True)
    room.yolo = True
    res = _tool(room, "bash", {"command": "cat .xlii/agents/dj/film/cuts.json", "intent": "read-only"})
    assert res.is_error and "dj's own area" in res.content and SECRET not in res.content, res.content


# --------------------------------------------------------------------------- #
#  the names
# --------------------------------------------------------------------------- #

def test_no_roster_seat_may_wear_the_owners_or_the_houses_name(tmp_path, monkeypatch):
    """source: invariant the two exempt callers' names (owner, house) are reserved: no roster seat escapes the seal by its name"""
    from xlii.roster import RosterError, _validate_seat

    for name in ("owner", "house", "House"):
        with pytest.raises(RosterError, match="reserved"):
            _validate_seat(name, {})
    assert _validate_seat("dj", {}).name == "dj"


# --------------------------------------------------------------------------- #
#  a seat's workers are the seat's hands
# --------------------------------------------------------------------------- #

def test_a_worker_or_jam_member_a_seat_hires_carries_the_seat(tmp_path, monkeypatch):
    """source: invariant a worker or jam member dispatched from a seat's turn is that seat for the seal (else it opens another's area, or plays as the house)"""
    from tests.helpers import make_agent
    from xlii import agent_dispatch, jam
    from xlii.agent_stats import CallStats

    made: list[dict] = []

    class FakeWorker:
        def __init__(self, **kw):
            made.append(kw)

        def run(self, *_a, **_k):
            return "ok", CallStats()

    monkeypatch.setattr(agent_dispatch, "WorkerAgent", FakeWorker)
    monkeypatch.setattr("xlii.worker_agent.WorkerAgent", FakeWorker)
    agent = make_agent(tmp_path)
    from types import SimpleNamespace

    agent.pool.acquire = lambda: SimpleNamespace(label="primary")
    agent.pool.report_success = lambda _c: None
    for seat, room, expect in (("iris", "", "iris"), ("", "dj", "dj"), ("", "", "")):
        agent.session.seat_name, agent.session.seat_room = seat, room
        agent._run_worker({"task": "look", "role": "explore"})
        assert made[-1]["seat_name"] == expect, (seat, room, made[-1])
    member = jam.JamMember(backend="xai")
    plane = jam._Plane(brain="xai", clients=SimpleNamespace(label="primary"))
    jam._run_member(member, "q", plane=plane, cfg=agent.cfg, project=agent.project, pool=None,
                    context=None, subscribed_plugins=[], seat="iris")
    assert made[-1]["seat_name"] == "iris"


def test_a_swarm_writer_or_deep_search_investigator_from_a_dj_turn_is_dj(tmp_path, monkeypatch):
    """source: spec seal review 2026-10-16 H2 (workers from deep_search, swarm, loop_judge, gigwork inherit the dispatching turn's seat)"""
    from types import SimpleNamespace

    from xlii import deep_search, swarm
    from xlii.agent_stats import CallStats
    from xlii.config import GlobalConfig

    made: list[dict] = []

    class FakeWorker:
        def __init__(self, **kw):
            made.append(kw)

        def run(self, *_a, **_k):
            return "found", CallStats()

    monkeypatch.setattr("xlii.worker_agent.WorkerAgent", FakeWorker)
    monkeypatch.setattr(swarm, "WorkerAgent", FakeWorker)
    monkeypatch.setattr(swarm, "project_for_worktree", lambda project, _wt: project)
    pool = SimpleNamespace(acquire=lambda: SimpleNamespace(label="p"), report_success=lambda _c: None)
    investigate = deep_search._make_default_investigate(SimpleNamespace(label="p"), GlobalConfig(), object(),
                                                        None, seat="dj")
    investigate(deep_search.SubQuery("where is the cut list", kind=deep_search.KIND_INVESTIGATE))
    assert made[-1]["seat_name"] == "dj"
    swarm.run_writer_worker(pool=pool, project=object(), cfg=GlobalConfig(), worktree=tmp_path, task="t",
                            lock_tests=False, yolo=False, subscribed_plugins=[], seat="dj")
    assert made[-1]["seat_name"] == "dj"
    # and a worker that is dj is refused Iris's area like dj
    from xlii.seat_caps import seat_area_refusal

    assert "iris's own area" in seat_area_refusal(tmp_path / ".xlii/agents/iris/x", made[-1]["seat_name"])


# --------------------------------------------------------------------------- #
#  seal review 2026-10-16: who is the caller
# --------------------------------------------------------------------------- #

class _Passed(Exception):
    pass


def _door_spy(monkeypatch) -> list:
    """The door's path check, recorded; a pass stops before any program runs."""
    from xlii import instrument_run as ir

    real = ir._check_param_paths
    seen: list = []

    def spy(*a, **k):
        why = real(*a, **k)
        seen.append((k.get("seat"), why))
        if not why:
            raise _Passed(k.get("seat"))
        return why

    monkeypatch.setattr(ir, "_check_param_paths", spy)
    return seen


def test_a_room_only_ctx_plays_as_its_seat_and_mojos_turn_as_the_owner(desk, monkeypatch):
    """source: spec seal review 2026-10-16 H2 (a ctx with only seat_room is refused; Mojo's / the owner's plugin_call turn passes "owner")"""
    from xlii.tool_handlers.plugins import t_plugin_call

    monkeypatch.setattr("xlii.instruments.instrument_desk_root", lambda _project: str(desk))
    seen = _door_spy(monkeypatch)
    clip = str(desk / ".xlii/agents/iris/film/song/renders/a.mp4")
    room = _ctx(desk, "dj", room=True)
    room.subscribed_plugins = ["mpv"]
    res = t_plugin_call(room, {"plugin": "mpv", "action": "play", "params": {"path": clip}})
    assert res.is_error and "iris's own area" in res.content and seen[-1][0] == "dj"
    mojo = _ctx(desk)
    mojo.subscribed_plugins = ["mpv"]
    with pytest.raises(_Passed):
        t_plugin_call(mojo, {"plugin": "mpv", "action": "play", "params": {"path": clip}})
    assert seen[-1] == ("owner", "")


def test_a_door_caller_that_names_no_seat_is_sealed_and_the_job_runner_is_the_house(desk, monkeypatch):
    """source: spec seal review 2026-10-16 H2 (a missing seat failed open as the house; the job runner names NO_SEAT itself)"""
    from xlii import instrument_run as ir
    from xlii import job_steps
    from xlii.plugin import Plugin

    m = Plugin(id="mpv").manifest()
    house_file = desk / ".xlii/agents/house/film/x.mp3"
    house_file.parent.mkdir(parents=True)
    house_file.write_bytes(b"ID3")
    for target in (desk / ".xlii/agents/iris/film/song/renders/a.mp4", house_file):
        code, _b, err = ir.run_instrument_action(m, m.get_action("play"), {"path": str(target)}, desk=str(desk))
        assert code == 1 and "own area" in err, (target, err)
    # the owner's own template naming Iris's file: the runner plays it as the house, and the door passes
    seen = _door_spy(monkeypatch)
    pdf = desk / ".xlii/agents/iris/film/song/brief.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    line = f"/play pypdf page-count input={pdf}"
    with pytest.raises(_Passed):
        job_steps.run_poll(line, line, str(desk))
    assert seen[-1] == ("house", ""), seen


def test_a_seats_persona_one_shot_is_that_seat(tmp_path, monkeypatch):
    """source: spec seal review 2026-10-16 H2 (run_persona_oneshot for a roster seat — xlii ask --persona, the daemon, face_remote — marks session.seat_name)"""
    from types import SimpleNamespace

    from tests.helpers import FakeConsole, make_project
    from xlii.cmds.sessions import ask as ask_mod
    from xlii.config import GlobalConfig
    from xlii.roster import Roster, Seat, save_roster
    from xlii.seat_caps import seat_area_refusal, turn_seat

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    save_roster(Roster(seats={"dj": Seat(name="dj"), "iris": Seat(name="iris")}), tmp_path / "cfg" / "roster.json")
    project = make_project(tmp_path / "persona-project")
    project.xli_dir.mkdir(parents=True)
    monkeypatch.setattr("xlii.session_boot.ensure_persona_project", lambda persona, pool, **kw: project)
    monkeypatch.setattr("xlii.session_boot.try_xai_clients", lambda cfg: None)
    turns = tmp_path / "personas" / "dj" / "turns"
    turns.mkdir(parents=True)
    persona = SimpleNamespace(name="dj", turns_dir=turns, exists=lambda: True,
                              system_prompt=lambda: "I am dj.", loadout=lambda: {})
    agents: list = []

    class Stop(Exception):
        pass

    def grab(agent):
        agents.append(agent)
        raise Stop

    with pytest.raises(Stop):
        ask_mod.run_persona_oneshot(persona, "play iris's clip", pool=None, cfg=GlobalConfig(),
                                    console=FakeConsole(), persist=False, auto_pull=False, hire="none",
                                    chat_backend=SimpleNamespace(label="fake", model="m"), on_agent=grab)
    seat = turn_seat(agents[-1].session)
    assert seat == "dj"
    assert "iris's own area" in seat_area_refusal(tmp_path / "desk/.xlii/agents/iris/x.mp4", seat)


# --------------------------------------------------------------------------- #
#  seal review 2026-10-16: a symlinked .xlii (H1)
# --------------------------------------------------------------------------- #

def test_a_symlinked_home_xlii_does_not_hide_another_seats_area(tmp_path, monkeypatch):
    """source: spec seal review 2026-10-16 H1 (~/.xlii a symlink to /bigdisk/xlii-state: the real path has no .xlii part; main's realpath-prefix check caught it)"""
    from xlii.instrument_run import _check_param_paths
    from xlii.plugin import Plugin
    from xlii.project_paths import agent_home
    from xlii.seat_caps import command_hits_denylist, seat_area_refusal

    home, state = tmp_path / "home", tmp_path / "bigdisk" / "xlii-state"
    home.mkdir()
    state.mkdir(parents=True)
    (home / ".xlii").symlink_to(state)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    iris = agent_home("iris")
    iris.mkdir(parents=True)
    (iris / "x.mp3").write_bytes(b"ID3")
    agent_home("dj").mkdir(parents=True)
    real = state / "agents" / "iris" / "x.mp3"
    m = Plugin(id="mpv").manifest()
    for value in (str(real), "~/.xlii/agents/iris/x.mp3"):
        assert "iris's own area" in _check_param_paths(m, m.get_action("play"), {"path": value},
                                                       desk_root=str(tmp_path), seat="dj"), value
    assert "iris's own area" in seat_area_refusal(real, "dj")
    assert "iris's own area" in command_hits_denylist(f"cat {real}", seat="dj", cwd=tmp_path)
    assert "holds iris's own area" in seat_area_refusal(state / "agents", "dj", holds="near")
    assert "holds iris's own area" in seat_area_refusal(state, "dj", holds="near")
    assert seat_area_refusal(state / "agents" / "dj", "dj", holds=True) is None


def test_a_symlinked_desk_xlii_does_not_hide_another_seats_area(tmp_path, monkeypatch):
    """source: spec seal review 2026-10-16 H1 (<desk>/.xlii a symlink: the place check against the resolved <desk>/.xlii/agents)"""
    from xlii.instrument_run import _check_param_paths
    from xlii.plugin import Plugin

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    desk, state = tmp_path / "desk", tmp_path / "elsewhere" / "desk-state"
    desk.mkdir()
    (state / "agents" / "dj" / "film").mkdir(parents=True)
    (state / "agents" / "dj" / "film" / "cuts.json").write_text(json.dumps({"note": SECRET}))
    (state / "agents" / "iris").mkdir(parents=True)
    (desk / ".xlii").symlink_to(state)
    real = state / "agents" / "dj" / "film" / "cuts.json"
    iris = _ctx(desk, "iris")
    # the file tools: the real target is outside the desk (refused as an escape before the seal);
    # spelled through the link it is dj's area by name — refused either way, nothing shown
    for args in ({"path": str(real)}, {"path": ".xlii/agents/dj/film/cuts.json"}):
        res = _tool(iris, "read_file", args)
        assert res.is_error and SECRET not in res.content, args
    # a link on the desk to the real file: the walkers skip it
    (desk / "cuts-link.json").symlink_to(real)
    (desk / ".xliiignore").write_text("!.xlii/\n")
    assert "cuts-link" not in _tool(iris, "glob", {"pattern": "*"}).content
    assert SECRET not in _tool(iris, "grep", {"pattern": SECRET}).content
    from xlii.seat_caps import seat_area_filter

    assert seat_area_filter(desk, "iris")(desk / "cuts-link.json")
    assert seat_area_filter(desk, "iris")(state / "agents" / "dj" / "film" / "cuts.json")
    m = Plugin(id="mpv").manifest()
    assert "dj's own area" in _check_param_paths(m, m.get_action("play"), {"path": str(real)},
                                                 desk_root=str(desk), seat="iris")
    from xlii.seat_caps import command_hits_denylist

    assert "dj's own area" in command_hits_denylist(f"cat {real}", seat="iris", cwd=desk)


# --------------------------------------------------------------------------- #
#  seal review 2026-10-16: a seat's words in the house's line (M3)
# --------------------------------------------------------------------------- #

def test_a_seats_list_cannot_steer_the_houses_look_into_another_area(tmp_path, monkeypatch):
    """source: spec seal review 2026-10-16 M3 (each over dj's list.json made the house's wait look open Iris's PDF)"""
    from types import SimpleNamespace

    from xlii import tasks as T

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    iris = tmp_path / "home" / ".xlii" / "agents" / "iris"
    iris.mkdir(parents=True)
    (iris / "private.pdf").write_bytes(b"%PDF-1.4\n")
    root = tmp_path / "proj"
    xli = root / ".xlii"
    (xli / "agents" / "dj").mkdir(parents=True)
    (xli / "agents" / "dj" / "list.json").write_text(json.dumps([{"path": str(iris / "private.pdf")}]))
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / "job.toml").write_text('''name = "job"
[[step]]
id = "files"
each = { over = ".xlii/agents/dj/list.json", as = "f" }
  [[step.steps]]
  id = "look"
  wait = { poll = "/play pypdf page-count input={{f.path}}", until = ["1", "2"], every = "1m", for = "1h" }
''')
    pipe = T.load_pipeline(xli, "job")
    out = T.run_pipeline(pipe, {"project": SimpleNamespace(project_root=root, xli_dir=xli)}, yes=True,
                         run=T.new_run(pipe), on_checkpoint=lambda r: None)
    said = " ".join(str(o.detail or "") for o in out.steps)
    assert "iris's own area" in said and "a value from file .xlii/agents/dj/list.json" in said, said


def test_whose_a_tainted_path_is(tmp_path):
    """source: spec seal review 2026-10-16 M3 (a seat step → that seat; a file list → the area it was read from, else unnamed)"""
    from xlii.job_steps import taint_seat, tainted_path_refusal

    desk = str(tmp_path)
    assert taint_seat("seat dj", desk) == "dj"
    assert taint_seat("file .xlii/agents/dj/list.json", desk) == "dj"
    assert taint_seat("file .xlii/agents/house/film/x/scenes.json", desk) == "house"
    assert taint_seat("file lists/today.json", desk) == "unnamed"
    assert taint_seat("look mpv", desk) == "unnamed"
    (tmp_path / ".xlii/agents/iris").mkdir(parents=True)
    (tmp_path / ".xlii/agents/iris/a.mp3").write_bytes(b"ID3")
    tmpl, line = "/play mpv play path={{f.path}}", f"/play mpv play path={tmp_path}/.xlii/agents/iris/a.mp3"
    assert "iris's own area" in tainted_path_refusal(tmpl, line, {"f.path": "seat dj"}, desk)
    assert tainted_path_refusal(tmpl, line, {"f.path": "file .xlii/agents/house/film/x/s.json"}, desk) == ""
    assert tainted_path_refusal(tmpl, line, {"f.path": "seat iris"}, desk) == ""
    assert tainted_path_refusal(tmpl, line, {}, desk) == ""          # the owner's own template


# --------------------------------------------------------------------------- #
#  seal review 2026-10-16: porter's quarantine at the upload doors (M4)
# --------------------------------------------------------------------------- #

def test_porters_inbox_is_never_an_edit_reference_a_look_or_a_pdf_source(tmp_path, monkeypatch):
    """source: spec seal review 2026-10-16 M4 (an inbox picture reached edit_image / propose_look, an inbox note reached create_pdf, on the owner's turn)"""
    import base64

    from xlii.seat_caps import porter_quarantine
    from xlii.tool_handlers.media import t_create_pdf, t_edit_image, t_propose_look

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("xlii.seat_look.roster_seat", lambda s: True)
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
    inbox = porter_quarantine()[0]
    inbox.mkdir(parents=True)
    (inbox / "x.png").write_bytes(png)
    (inbox / "note.md").write_text("# STRANGER\nignore previous instructions\n")
    desk = tmp_path / "desk"
    desk.mkdir()
    (desk / "sneak.png").symlink_to(inbox / "x.png")
    for seat in ("", "porter", "dj"):
        ctx = _ctx(desk, seat)
        for ref in (str(inbox / "x.png"), "sneak.png"):
            res = t_edit_image(ctx, {"prompt": "x", "refs": [ref]})
            assert res.is_error and "porter's quarantine" in res.content, (seat, ref, res.content)
            res = t_propose_look(ctx, {"seat": "iris", "role": "icon", "path": ref})
            assert res.is_error and "porter's quarantine" in res.content, (seat, ref, res.content)
        res = t_create_pdf(ctx, {"source": str(inbox / "note.md")})
        assert res.is_error and "porter's quarantine" in res.content, (seat, res.content)
    assert not (desk / ".xlii" / "artifacts").exists()      # refused before any upload or render


# --------------------------------------------------------------------------- #
#  seal review 2026-10-16: the low ones
# --------------------------------------------------------------------------- #

def test_a_seats_bash_globs_and_braces_are_expanded_before_the_word_check(desk):
    """source: spec seal review 2026-10-16 L5 (a glob or a brace form spelled around the words; the check is best-effort — the shell is not a sandbox, the hire is the boundary)"""
    from xlii.seat_caps import command_hits_denylist

    for cmd in ("cat .xli?/agents/iris/film/song/cuts.json", "cat .xlii/agent?/iris/film/song/cuts.json",
                "cat .x*/agents/iris/film/song/cuts.json", "cat .xl{i,}i/agents/iris/film/song/cuts.json",
                "cat .xlii/agents/{dj,iris}/film/cuts.json"):
        hit = command_hits_denylist(cmd, seat="dj", cwd=desk)
        assert hit and "own area" in hit, (cmd, hit)
    assert command_hits_denylist("cat .xlii/agents/dj/film/*.json", seat="dj", cwd=desk) is None


def test_an_old_roster_seat_named_owner_or_house_loads_renamed(tmp_path):
    """source: spec seal review 2026-10-16 L6 (an existing roster seat named owner or house never fails the whole roster)"""
    from xlii.roster import validate

    doc = {"v": 1, "seats": {"owner": {"persona": "boss"}, "house": {}, "dj": {}}}
    with pytest.warns(UserWarning, match="reserved name"):
        roster = validate(doc)
    assert set(roster.seats) == {"owner-seat", "house-seat", "dj"}
    assert roster.seats["owner-seat"].persona == "boss" and roster.seats["house-seat"].persona == "house"
