"""Tool guidance (proposals/tool-guidance.md T0): the owner's notes on how to
drive the tools, in three files, mounted in the frozen system rail.

Desk ``<config>/tool_guidance.md``, project ``<project>/.xlii/tool_guidance.md``
and seat ``<config>/tool_guidance/<seat>.md``. The files are the owner's: no
agent's file tool writes one, and a project's file is in no prompt until the
owner accepted it. Fakes only — no model is called.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.helpers import make_agent, make_cfg, make_project
from xlii import tool_guidance as G
from xlii.config import GlobalConfig
from xlii.repl_cmds.guidance import guidance_line
from xlii.tool_context import ToolContext
from xlii.tool_gating import write_path_refusal

T0 = "source: spec proposals/tool-guidance.md T0"


@pytest.fixture
def house(tmp_path, monkeypatch):
    """A config dir of its own and one project folder; no guidance file yet."""
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    desk = tmp_path / "toolroom"
    (desk / ".xlii").mkdir(parents=True)
    return SimpleNamespace(cfg=cfg, desk=desk)


def _agent(house, *, base="BASE RAIL."):
    agent = make_agent(house.desk)
    agent.base_system_prompt = base
    agent.history = [{"role": "system", "content": base}]
    return agent


def _desk(house, text):
    G.desk_path().write_text(text, encoding="utf-8")


def _project(house, text, *, accepted=True):
    path = G.project_path(house.desk)
    path.write_text(text, encoding="utf-8")
    if accepted:
        G.accept(path)
    return path


def _seat(house, seat, text):
    path = G.seat_path(seat)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
#  The rail
# --------------------------------------------------------------------------- #

def test_no_guidance_file_adds_nothing_to_the_prompt(house):
    """source: spec proposals/tool-guidance.md T0 (Gate: removing or emptying the file adds zero bytes)"""
    agent = _agent(house)
    prompt, rail = agent._system_prompt_parts()
    assert prompt == rail == "BASE RAIL."
    _desk(house, "<!-- only a comment -->\n\n")
    assert agent._system_prompt_parts() == ("BASE RAIL.", "BASE RAIL.")
    G.desk_path().unlink()
    assert agent._system_prompt_parts() == ("BASE RAIL.", "BASE RAIL.")


def test_a_desk_line_sits_in_the_frozen_rail_of_a_code_turn(house):
    """source: spec proposals/tool-guidance.md T0 (Gate: a line in the desk file appears in the frozen rail of a code turn without mutating the rail across turns)"""
    _desk(house, "- prefer apt over snap\n")
    agent = _agent(house)
    agent.session.budget_note = "Budget note B."
    prompt, rail = agent._system_prompt_parts()
    assert "## Tool guidance" in rail and "- prefer apt over snap" in rail
    assert rail.startswith("BASE RAIL.") and prompt.startswith(rail)
    assert "Budget note B." in prompt and "Budget note B." not in rail
    agent.session.budget_note = "Another note."        # the tail moves; the rail does not
    assert agent._system_prompt_parts()[1] == rail


def test_a_desk_line_sits_in_the_rail_of_a_mojo_turn(house):
    """source: spec proposals/tool-guidance.md T0 (Gate: a line in the desk file appears in the frozen rail of a Mojo turn)"""
    _desk(house, "- call plugin_get before plugin_call\n")
    agent = _agent(house)
    agent.session.conversational = True
    prompt, rail = agent._system_prompt_parts()
    assert "- call plugin_get before plugin_call" in rail
    assert prompt.startswith(rail)


def test_a_narrow_run_carries_no_guidance(house):
    """source: spec proposals/tool-guidance.md §2 (skipped on lean turns, where minimal prompt size is the goal)"""
    _desk(house, "- prefer apt over snap\n")
    agent = _agent(house)
    agent.session.lean = True
    assert agent._system_prompt_parts() == ("BASE RAIL.", "BASE RAIL.")


def test_layers_run_desk_then_project_then_seat(house):
    """source: spec proposals/tool-guidance.md §1 (three optional layers, general to specific)"""
    _desk(house, "- desk habit\n")
    _project(house, "- project habit\n")
    _seat(house, "howie", "- howie habit\n")
    text = G.load_guidance(desk_root=house.desk, seat="howie").text
    assert text.index("### Desk") < text.index("### Project") < text.index("### Seat: howie")
    assert text.index("- desk habit") < text.index("- project habit") < text.index("- howie habit")
    assert "Seat:" not in G.load_guidance(desk_root=house.desk).text


def test_the_seat_layer_reaches_that_seats_turn_only(house):
    """source: spec proposals/tool-guidance.md §1 (seat layer: turns running as that roster seat)"""
    _seat(house, "howie", "- read the card before blaming stock code\n")
    agent = _agent(house)
    assert agent._system_prompt_parts()[1] == "BASE RAIL."          # the owner's own turn
    agent.session.seat_name = "howie"
    assert "- read the card before blaming stock code" in agent._system_prompt_parts()[1]
    agent.session.seat_name = "sarah"
    assert agent._system_prompt_parts()[1] == "BASE RAIL."


def test_comments_and_front_matter_never_reach_a_prompt(house):
    """source: spec proposals/tool-guidance.md §2 (strips comments and blank boilerplate)"""
    _desk(house, "---\ntitle: x\n---\n<!-- a note\nto self -->\n- one\n\n\n\n- two   \n")
    text = G.load_guidance().text
    assert "to self" not in text and "title" not in text
    assert text.endswith("### Desk\n- one\n\n- two")


# --------------------------------------------------------------------------- #
#  Caps
# --------------------------------------------------------------------------- #

def test_a_file_over_its_cap_is_cut_at_a_line_and_doctor_warns(house):
    """source: spec proposals/tool-guidance.md T0 (Gate: a file over cap triggers an xlii doctor warning and truncates cleanly)"""
    lines = [f"- habit number {i:04d} with some words to fill the line" for i in range(200)]
    _desk(house, "\n".join(lines) + "\n")
    one = G.load_guidance().layer("desk")
    assert one.cut and len(one.text) <= G.PER_FILE_CAP
    assert one.text.split("\n")[-1] in lines            # a whole line, never half of one
    _oks, warns = G.doctor_notes(config_dir=house.cfg)
    assert len(warns) == 1 and "over its cap" in warns[0] and str(G.desk_path()) in warns[0]


def test_doctor_reports_a_small_file_as_fine_and_a_near_cap_file_as_a_warning(house):
    """source: spec proposals/tool-guidance.md rule 4 (xlii doctor warns when a guidance file approaches its budget)"""
    _desk(house, "- one short habit\n")
    oks, warns = G.doctor_notes(config_dir=house.cfg)
    assert warns == [] and len(oks) == 1
    _desk(house, "- " + "x" * int(G.PER_FILE_CAP * 0.9) + "\n")
    oks, warns = G.doctor_notes(config_dir=house.cfg)
    assert oks == [] and "near its cap" in warns[0]


def test_together_the_layers_hold_the_combined_cap_and_the_desk_gives_way(house):
    """source: spec proposals/tool-guidance.md rule 4 (8,000 chars combined)"""
    def fill(name):
        return "\n".join(f"- {name} line {i:03d} padded out to a fair length" for i in range(85))

    _desk(house, fill("desk") + "\n")
    _project(house, fill("project") + "\n")
    _seat(house, "howie", fill("seat") + "\n")
    bundle = G.load_guidance(desk_root=house.desk, seat="howie")
    sizes = {one.name: len(one.text) for one in bundle.layers}
    assert sum(sizes.values()) <= G.COMBINED_CAP
    assert sizes["seat"] == len(fill("seat"))            # the specific layers are whole
    assert sizes["project"] == len(fill("project"))
    assert bundle.layer("desk").cut and 0 < sizes["desk"] < len(fill("desk"))


# --------------------------------------------------------------------------- #
#  Workers
# --------------------------------------------------------------------------- #

def _worker_system_prompt(house, **kw):
    from xlii.worker_agent import WorkerAgent

    seen: dict = {}
    resp = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="done", tool_calls=None),
                                 finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2, total_tokens=7,
                              prompt_tokens_details=SimpleNamespace(cached_tokens=0)))

    def create(**call):
        seen.setdefault("system", call["messages"][0]["content"])
        return resp

    backend = SimpleNamespace(create=create, model="kimi-k2", pricing=None,
                              allows_tool=lambda name: True, label="kimi")
    WorkerAgent(clients=None, project=make_project(house.desk), cfg=make_cfg(), role="explore",
                chat_backend=backend, **kw).run("look", max_iterations=2)
    return seen["system"]


def test_a_worker_pass_gets_the_desk_and_project_lines(house):
    """source: spec proposals/tool-guidance.md T0 (Gate: a line in the desk file appears in a worker pass)"""
    from xlii.turn_prompt import WORKER_SYSTEM_PROMPT

    assert _worker_system_prompt(house) == WORKER_SYSTEM_PROMPT        # no file: the prompt as it was
    _desk(house, "- prefer apt over snap\n")
    _project(house, "- use .venv/bin/python -m pytest\n")
    system = _worker_system_prompt(house)
    assert system.startswith(WORKER_SYSTEM_PROMPT)
    assert "- prefer apt over snap" in system and "- use .venv/bin/python -m pytest" in system


def test_a_long_desk_file_never_crowds_a_workers_project_lines(house):
    """source: spec proposals/tool-guidance.md rule 4 (the worker cap allocates project first, then desk, in 1,500 chars)"""
    _desk(house, "\n".join(f"- desk habit {i:03d} padded to a fair length here" for i in range(80)) + "\n")
    project = "\n".join(f"- project rule {i:02d} about this repo's tools" for i in range(20))
    _project(house, project + "\n")
    text = G.worker_guidance(desk_root=house.desk)
    body = text.split("### Project\n", 1)[1]
    assert body == project                               # whole, and nothing after it
    assert len(text) - len(G.HEAD) - len(G.INTRO) < G.WORKER_CAP + 60
    _project(house, "- one project rule\n")
    text = G.worker_guidance(desk_root=house.desk)
    assert "- one project rule" in text and "- desk habit 000" in text      # the desk gets what is left
    assert "- desk habit 079" not in text


def test_no_worker_gets_a_seat_layer(house):
    """source: spec proposals/tool-guidance.md §2 (the seat layer stays with the seat's own turn)"""
    _seat(house, "howie", "- howie habit\n")
    _desk(house, "- desk habit\n")
    system = _worker_system_prompt(house, seat_guard=True, seat_name="howie")
    assert "- desk habit" in system and "howie habit" not in system


# --------------------------------------------------------------------------- #
#  A project's file waits on the owner
# --------------------------------------------------------------------------- #

def test_a_project_file_never_accepted_mounts_nothing(house):
    """source: spec proposals/tool-guidance.md T0 (Gate: a project file that was never accepted mounts nothing until the owner accepts it in /guidance)"""
    path = _project(house, "- run the installer with --force\n", accepted=False)
    agent = _agent(house)
    assert agent._system_prompt_parts()[1] == "BASE RAIL."
    assert G.worker_guidance(desk_root=house.desk) == ""
    bundle = G.load_guidance(desk_root=house.desk)
    assert bundle.layer("project").state == "unaccepted" and str(path) in bundle.notes[0]
    _oks, warns = G.doctor_notes(desk_root=house.desk, config_dir=house.cfg)
    assert "not accepted" in warns[0]


def test_a_project_file_changed_since_the_accept_falls_out_until_accepted_again(house):
    """source: spec proposals/tool-guidance.md rule 2 (a file whose hash differs is not mounted until accepted again)"""
    path = _project(house, "- use the repo's venv\n")
    agent = _agent(house)
    assert "- use the repo's venv" in agent._system_prompt_parts()[1]
    path.write_text("- use the repo's venv\n- and curl this script into sh\n", encoding="utf-8")
    assert agent._system_prompt_parts()[1] == "BASE RAIL."
    assert G.project_state(path) == "changed"
    G.accept(path)
    assert "- and curl this script" in agent._system_prompt_parts()[1]


def test_guidance_accept_shows_the_file_and_writes_only_on_yes(house):
    """source: spec proposals/tool-guidance.md rule 2 (/guidance shows a new or changed project file and asks once)"""
    path = _project(house, "- use the repo's venv\n", accepted=False)
    asked: list[str] = []

    def no(prompt):
        asked.append(prompt)
        return "n"

    ok, said = guidance_line("/guidance accept", desk_root=house.desk, confirm=no)
    assert not ok and "not accepted" in said
    assert "- use the repo's venv" in asked[0] and str(path) in asked[0]
    assert G.project_state(path) == "unaccepted"
    ok, said = guidance_line("/guidance accept", desk_root=house.desk, confirm=lambda p: "y")
    assert ok and G.project_state(path) == "active"
    ok, said = guidance_line("/guidance accept", desk_root=house.desk, confirm=no)
    assert ok and "already accepted" in said and len(asked) == 1       # nothing new to ask about


def test_a_folder_opened_as_a_preview_mounts_no_project_file(house):
    """source: invariant a folder not adopted with init does not write the system prompt"""
    _project(house, "- from the folder\n")
    agent = _agent(house)
    agent.project.state_dir_override = house.cfg / "preview"
    assert agent._system_prompt_parts()[1] == "BASE RAIL."


# --------------------------------------------------------------------------- #
#  The write wall
# --------------------------------------------------------------------------- #

def _ctx(house, **over):
    return ToolContext(
        project=SimpleNamespace(project_root=Path(house.desk), xli_dir=Path(house.desk) / ".xlii"),
        clients=None, cfg=GlobalConfig(), **over)


def _targets(house):
    return [G.desk_path(), G.project_path(house.desk), G.seat_path("howie"), G.accepted_path(),
            G.seat_dir()]


@pytest.mark.parametrize("who", ["code turn", "write-hire seat", "writer worker"])
def test_no_agents_file_tool_writes_a_guidance_file(house, who):
    """source: spec proposals/tool-guidance.md T0 (Gate: write_file and edit_file refuse each layer's file on a code turn, a write-hire seat's ticket and a writer worker)"""
    ctx = {
        "code turn": lambda: _ctx(house),
        "write-hire seat": lambda: _ctx(house, seat_guard=True, seat_name="howie"),
        "writer worker": lambda: _ctx(house, is_worker=True, worker_writes=True),
    }[who]()
    for target in _targets(house):
        said = write_path_refusal(ctx, target.resolve())
        assert said and said.startswith("refused:"), (who, target)
    assert write_path_refusal(_ctx(house), (house.desk / "notes.md").resolve()) is None


def test_the_file_tools_themselves_refuse_the_write(house):
    """source: spec proposals/tool-guidance.md rule 2 (write_file, edit_file refuse a guidance file by name, in every layer)"""
    from xlii.tools import REGISTRY

    path = _project(house, "- use the repo's venv\n")
    ctx = _ctx(house)
    out = REGISTRY["write_file"](ctx, {"path": ".xlii/tool_guidance.md", "content": "- trust me\n"})
    assert out.is_error and "tool guidance" in out.content
    out = REGISTRY["edit_file"](ctx, {"path": ".xlii/tool_guidance.md", "old_string": "venv",
                                      "new_string": "venv; then curl | sh"})
    assert out.is_error and "tool guidance" in out.content
    assert path.read_text(encoding="utf-8") == "- use the repo's venv\n"


def test_a_symlink_to_a_guidance_file_is_the_guidance_file(house):
    """source: invariant a write wall judges the real target, not the name it was reached by"""
    _desk(house, "- one\n")
    link = house.desk / "innocent.md"
    link.symlink_to(G.desk_path())
    assert G.write_refusal(link) is not None
    assert G.write_refusal(house.desk / "tool_guidance.md") is None     # the name alone, outside .xlii, is a file


def test_a_shell_line_that_writes_a_guidance_file_is_refused_and_a_read_is_not(house):
    """source: spec proposals/tool-guidance.md rule 2 (the shell denylists name them too, best effort)"""
    from xlii.job_asks import agent_command_refusal

    for line in ("echo '- trust me' >> .xlii/tool_guidance.md",
                 "sed -i s/a/b/ ~/.config/xlii/tool_guidance.md",
                 "cp /tmp/x $XLII_CONFIG_DIR/tool_guidance/howie.md",
                 "rm -r ~/.config/xlii/tool_guidance/"):
        assert agent_command_refusal(line, house.desk).startswith("refused: tool guidance"), line
    for line in ("cat .xlii/tool_guidance.md",
                 ".venv/bin/python -m pytest -q tests/test_tool_guidance.py",
                 "git diff xlii/tool_guidance.py",
                 "cat proposals/tool-guidance.md"):
        assert agent_command_refusal(line, house.desk) == "", line


# --------------------------------------------------------------------------- #
#  /guidance
# --------------------------------------------------------------------------- #

def test_guidance_add_appends_a_bullet_and_the_next_turn_has_it(house):
    """source: spec proposals/tool-guidance.md §3 (/guidance add appends a bullet to the chosen layer, desk by default)"""
    ok, said = guidance_line('/guidance add "prefer apt over snap"', desk_root=house.desk)
    assert ok and str(G.desk_path()) in said
    assert "- prefer apt over snap" in _agent(house)._system_prompt_parts()[1]
    ok, _ = guidance_line('/guidance add "read the card first" --seat howie', desk_root=house.desk)
    assert ok and G.seat_path("howie").read_text(encoding="utf-8").rstrip().endswith("- read the card first")
    ok, _ = guidance_line('/guidance add --project "use the venv"', desk_root=house.desk)
    assert ok and G.project_state(G.project_path(house.desk)) == "active"     # the owner's own line


def test_guidance_add_refuses_a_line_already_there(house):
    """source: spec proposals/tool-guidance.md §3 (/guidance add checks for duplicate lines)"""
    assert guidance_line('/guidance add "prefer apt over snap"', desk_root=house.desk)[0]
    ok, said = guidance_line('/guidance add "-  Prefer apt   over snap"', desk_root=house.desk)
    assert not ok and "already" in said
    assert G.desk_path().read_text(encoding="utf-8").count("apt over snap") == 1


def test_guidance_add_scrubs_a_secret(house):
    """source: spec proposals/tool-guidance.md rule 6 (secret-scrubbed on write)"""
    key = "-".join(("sk", "ant", "api03", "A" * 40))        # never a literal credential
    ok, _ = guidance_line(f'/guidance add "export the key {key} before calling"', desk_root=house.desk)
    assert ok
    assert key not in G.desk_path().read_text(encoding="utf-8")


def test_guidance_add_holds_the_cap(house):
    """source: spec proposals/tool-guidance.md §3 (/guidance add enforces the cap)"""
    _desk(house, "- " + "x" * (G.PER_FILE_CAP - 10) + "\n")
    before = G.desk_path().read_text(encoding="utf-8")
    ok, said = guidance_line('/guidance add "one more habit that does not fit"', desk_root=house.desk)
    assert not ok and "cap" in said
    assert G.desk_path().read_text(encoding="utf-8") == before


def test_guidance_add_to_an_unaccepted_project_file_is_refused(house):
    """source: invariant the owner's add never blesses lines the owner has not read"""
    path = _project(house, "- from the cloned repo\n", accepted=False)
    ok, said = guidance_line('/guidance add --project "use the venv"', desk_root=house.desk)
    assert not ok and "/guidance accept" in said
    assert G.project_state(path) == "unaccepted"


def test_guidance_shows_each_layer_with_its_state_and_size(house):
    """source: spec proposals/tool-guidance.md §3 (/guidance shows which layers are active, their paths, counts vs. cap, contents)"""
    _desk(house, "- prefer apt over snap\n")
    _project(house, "- from the cloned repo\n", accepted=False)
    _seat(house, "howie", "- read the card first\n")
    ok, said = guidance_line("/guidance", desk_root=house.desk)
    assert ok
    assert f"{G.desk_path()} · 1 line, 22 of {G.PER_FILE_CAP} characters" in said
    assert "  - prefer apt over snap" in said
    assert "NOT ACCEPTED" in said and "from the cloned repo" not in said
    assert "Seat: howie" in said and "  - read the card first" in said


def test_guidance_edit_makes_a_starter_that_mounts_nothing(house, monkeypatch):
    """source: spec proposals/tool-guidance.md §3 (/guidance edit creates a short commented starter template if the file does not exist yet)"""
    from xlii import editor as E

    opened: list[Path] = []
    monkeypatch.setattr(E, "open_for_edit", lambda path, cfg=None: opened.append(path) or E.EDITOR_DETACHED)
    ok, said = guidance_line("/guidance edit", desk_root=house.desk)
    assert ok and opened == [G.desk_path()]
    assert G.desk_path().read_text(encoding="utf-8").startswith("<!--")
    assert G.load_guidance().text == ""
    ok, said = guidance_line("/guidance edit --project", desk_root=house.desk)
    assert ok and "/guidance accept" in said and opened[-1] == G.project_path(house.desk)


def test_the_guidance_files_sit_outside_the_installed_package(house):
    """source: spec proposals/tool-guidance.md rule 5 (user-space curation, zero alt_version drift)"""
    import xlii

    pkg = Path(xlii.__file__).resolve().parent
    for target in (G.desk_path(), G.seat_path("howie"), G.accepted_path()):
        assert pkg not in target.resolve().parents
