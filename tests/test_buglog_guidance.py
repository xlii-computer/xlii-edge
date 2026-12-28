"""The buglog's road into tool guidance (proposals/tool-guidance.md T1, T2).

T1: ``/buglog graduate <id> --guidance`` turns a closed bug or gripe into one
bullet of tool guidance, on the owner's yes. T2: Howie and Doctor answer a
row caused by tool misuse with a proposed ``/guidance add`` line on the tape;
neither writes a file. Fakes only.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii import buglog as B
from xlii import tool_guidance as G
from xlii.repl_cmds.buglog import buglog_line
from xlii.tool_handlers.buglog import t_buglog


@pytest.fixture
def house(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    desk = tmp_path / "toolroom"
    (desk / ".xlii").mkdir(parents=True)
    return SimpleNamespace(cfg=cfg, desk=desk)


@pytest.fixture
def answer(monkeypatch):
    """The owner's answer to a confirm, and every prompt that was asked."""
    import xlii.tools as tools_mod

    box = SimpleNamespace(text="n", asked=[])

    def _confirm(prompt):
        box.asked.append(prompt)
        return box.text

    monkeypatch.setattr(tools_mod, "_confirm", _confirm)
    return box


def _closed(text, outcome, kind="gripe"):
    row = B.add(text, kind=kind, filer="owner", project="toolroom")
    B.close(row["id"], outcome=outcome)
    return row["id"]


# --------------------------------------------------------------------------- #
#  T1 — /buglog graduate <id> --guidance
# --------------------------------------------------------------------------- #

def test_graduating_a_closed_gripe_previews_the_line_and_writes_nothing_on_no(house, answer):
    """source: spec proposals/tool-guidance.md T1 (Gate: previews the 1-line addition, refuses to write on N)"""
    rid = _closed("mojo ran bare pytest and wrote into the real config",
                  "run tests only with .venv/bin/python -m pytest")
    ok, said = buglog_line(f"/buglog graduate {rid} --guidance", desk_root=house.desk)
    assert not ok and "nothing was written" in said
    assert len(answer.asked) == 1
    assert str(G.desk_path()) in answer.asked[0]
    assert f"+ - run tests only with .venv/bin/python -m pytest ({rid})" in answer.asked[0]
    assert not G.desk_path().exists()
    assert "graduated_guidance" not in B.get(rid)


def test_graduating_on_yes_appends_the_bullet_and_marks_the_row(house, answer):
    """source: spec proposals/tool-guidance.md T1 (Gate: appends a redacted bullet on y, marks the buglog row)"""
    rid = _closed("mojo ran bare pytest and wrote into the real config",
                  "run tests only with .venv/bin/python -m pytest")
    answer.text = "y"
    ok, said = buglog_line(f"/buglog graduate {rid} --guidance", desk_root=house.desk)
    assert ok and "desk layer" in said
    assert G.load_guidance().text.endswith(f"- run tests only with .venv/bin/python -m pytest ({rid})")
    assert B.get(rid)["graduated_guidance"] == "desk"
    ok, said = buglog_line(f"/buglog graduate {rid} --guidance", desk_root=house.desk)
    assert not ok and "already tool guidance" in said and len(answer.asked) == 1


def test_graduating_scrubs_a_secret_from_the_line(house, answer):
    """source: spec proposals/tool-guidance.md rule 6 (any buglog-graduation helper that appends passes the line through redact_secrets)"""
    key = "-".join(("sk", "ant", "api03", "B" * 40))        # never a literal credential
    rid = _closed("the seat pasted a key into a curl line", f"read the key from the vault, not {key}")
    answer.text = "y"
    ok, _said = buglog_line(f"/buglog graduate {rid} --guidance", desk_root=house.desk)
    assert ok
    assert key not in answer.asked[0]
    assert key not in G.desk_path().read_text(encoding="utf-8")


def test_graduating_targets_the_project_or_a_seat_layer(house, answer):
    """source: spec proposals/tool-guidance.md T1 (/buglog graduate <id> --guidance [--project | --seat <name>])"""
    answer.text = "y"
    one = _closed("howie blamed stock code on an alt install", "check the install's divergence first")
    ok, _ = buglog_line(f"/buglog graduate {one} --guidance --seat howie", desk_root=house.desk)
    assert ok and B.get(one)["graduated_guidance"] == "seat"
    assert "divergence first" in G.seat_path("howie").read_text(encoding="utf-8")
    two = _closed("the worker ran the smoke script on the desk", "never run scripts/smoke_daemon.sh here")
    ok, _ = buglog_line(f"/buglog graduate {two} --guidance --project", desk_root=house.desk)
    assert ok and B.get(two)["graduated_guidance"] == "project"
    assert G.project_state(G.project_path(house.desk)) == "active"
    assert "smoke_daemon" in G.load_guidance(desk_root=house.desk).text
    assert not G.desk_path().exists()


def test_only_a_closed_bug_or_gripe_with_an_outcome_graduates(house, answer):
    """source: invariant a row with no outcome has no habit to teach, and nothing is asked of the owner"""
    answer.text = "y"
    open_row = B.add("the tab button did nothing", kind="gripe", filer="owner")["id"]
    no_outcome = _closed("closed with nothing said", "")
    note = _closed("remember the venv", "it is .venv", kind="note")
    for rid, word in ((open_row, "close it"), (no_outcome, "without an outcome"), (note, "is a note")):
        ok, said = buglog_line(f"/buglog graduate {rid} --guidance", desk_root=house.desk)
        assert not ok and word in said, (rid, said)
    assert answer.asked == [] and not G.desk_path().exists()


def test_graduating_leaves_the_install_as_it_was(house, answer):
    """source: spec proposals/tool-guidance.md T1 (Gate: leaves alt_version.divergence() unchanged)"""
    from xlii.alt_version import divergence

    before = divergence()
    rid = _closed("mojo proposed snap on debian", "packages come from apt, never snap")
    answer.text = "y"
    assert buglog_line(f"/buglog graduate {rid} --guidance", desk_root=house.desk)[0]
    after = divergence()
    assert (after.state, [d.path for d in after.files]) == (before.state, [d.path for d in before.files])


# --------------------------------------------------------------------------- #
#  T2 — Howie and Doctor propose, the owner writes
# --------------------------------------------------------------------------- #

def _seat_ctx(seat, role, sink):
    return SimpleNamespace(book_seat=seat, book_role=role, emit_door=sink.append, seat_name=seat,
                           project=SimpleNamespace(name="xlii"))


@pytest.mark.parametrize("seat,role", [("howie", "reader"), ("doctor", "holder")])
def test_a_tool_misuse_gripe_is_answered_with_a_proposed_line_citing_the_row(house, seat, role):
    """source: spec proposals/tool-guidance.md T2 (Gate: Howie/Doctor presents a concrete 1-line tool_guidance.md proposal through propose: citing the buglog row, and nothing is written until the owner approves)"""
    rid = B.add("mojo called plugin_call before plugin_get and guessed the params", kind="gripe",
                filer="owner")["id"]
    sink: list[dict] = []
    out = t_buglog(_seat_ctx(seat, role, sink), {
        "op": "guidance", "id": rid, "text": "call plugin_get on a card before the first plugin_call to it."})
    line = f'/guidance add "call plugin_get on a card before the first plugin_call to it ({rid})"'
    assert not out.is_error and line in out.content and "nothing was written" in out.content
    assert sink == [{"action": f"propose:{line}", "seat": seat, "name": "tool guidance"}]
    assert not G.desk_path().exists() and not G.seat_dir().exists()
    assert "graduated_guidance" not in B.get(rid)


def test_the_proposed_line_runs_as_the_owners_own_and_lands_in_the_named_layer(house):
    """source: invariant the line a seat proposes is the line /guidance accepts, unchanged"""
    rid = B.add("howie quoted a flag from memory", kind="gripe", filer="owner")["id"]
    sink: list[dict] = []
    t_buglog(_seat_ctx("doctor", "holder", sink), {
        "op": "guidance", "id": rid, "text": 'quote usage from "command_help", never memory',
        "layer": "seat", "seat": "Howie"})
    line = sink[0]["action"].split(":", 1)[1]
    assert line.endswith("--seat howie")
    from xlii.repl_cmds.guidance import guidance_line

    ok, _said = guidance_line(line, desk_root=house.desk)
    assert ok
    assert f"- quote usage from 'command_help', never memory ({rid})" in G.seat_path("howie").read_text(
        encoding="utf-8")


def test_a_proposal_needs_a_real_row_a_habit_and_a_known_layer(house):
    """source: invariant a proposal that cites no row, or says nothing, is not put in front of the owner"""
    rid = B.add("a gripe", kind="gripe", filer="owner")["id"]
    sink: list[dict] = []
    ctx = _seat_ctx("howie", "reader", sink)
    for args, word in (({"id": "b999", "text": "x"}, "no row"),
                       ({"id": "", "text": "x"}, "need the row's id"),
                       ({"id": rid, "text": "  "}, "need text"),
                       ({"id": rid, "text": "x", "layer": "house"}, "layer must be"),
                       ({"id": rid, "text": "x", "layer": "seat"}, "needs seat"),
                       ({"id": rid, "text": "x" * 300}, "240 at most")):
        out = t_buglog(ctx, {"op": "guidance", **args})
        assert out.is_error and word in out.content, (args, out.content)
    assert sink == []


def test_a_seat_that_does_not_hold_the_book_proposes_nothing(house):
    """source: spec proposals/buglog.md B0 (only Doctor and Howie hold the buglog tool; the handler refuses any other seat)"""
    rid = B.add("a gripe", kind="gripe", filer="owner")["id"]
    sink: list[dict] = []
    out = t_buglog(_seat_ctx("", "", sink), {"op": "guidance", "id": rid, "text": "x"})
    assert out.is_error and sink == []


def test_doctor_and_howie_are_told_a_tool_fumble_is_guidance_not_a_patch():
    """source: spec proposals/tool-guidance.md T2 (teach Howie's squad and Doctor's triage to classify repeated tool-misuse gripes as guidance candidates)"""
    from xlii import stock_seats as S
    from xlii.tool_schemas import BUGLOG_DESCRIPTION, BUGLOG_PARAMETERS

    for role in (S._HOWIE_ROLE, S._DOCTOR_ROLE):
        assert "buglog op=guidance" in role
    assert "guidance" in BUGLOG_PARAMETERS["properties"]["op"]["enum"]
    assert "never write a guidance file" in BUGLOG_DESCRIPTION
