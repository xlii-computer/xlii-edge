"""Instruments P4.2 (proposals/instruments.md): Doctor's extras reader. The
importable extras are read the way a module probe is read (find_spec, nothing
imported); a venv without pymupdf shows `pdf-render extra: not installed ·
<the install line>` and, when asked, the line lands as a proposal row on the
tape; the line is a shell line into xlii's own interpreter; Doctor never runs
pip."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from xlii import instruments as ins


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg_dir / "personas")
    return cfg_dir


def _origins(present: set[str]):
    return lambda name: f"/venv/site-packages/{name}/__init__.py" if name in present else ""


def test_the_extras_table_is_pyproject_and_each_is_proved_by_a_module_only_it_brings():
    """source: invariant the extras table is pyproject and each is proved by a module only it brings"""
    import tomllib
    from pathlib import Path

    import xlii

    pyproject = tomllib.loads((Path(xlii.__file__).resolve().parents[1] / "pyproject.toml").read_text())
    declared = pyproject["project"]["optional-dependencies"]
    table = {name: (module, specs) for name, module, specs, _w in ins.EXTRAS}
    assert set(table) == set(declared) - {"dev"}                                   # every extra but dev
    for name, (module, specs) in table.items():
        assert list(specs) == [s.split("#", 1)[0].strip() for s in declared[name]], name   # the pins ARE pyproject's
    assert table["pdf-render"] == ("pymupdf", ("pymupdf>=1.24",))                     # not the deprecated fitz shim
    assert table["daemon"][0] == "slixmpp_omemo" and table["web"][0] == "textual_serve"
    assert len({m for m, _s in table.values()}) == len(table)                        # one module proves one extra


def test_the_extras_are_read_by_find_spec_and_nothing_runs(monkeypatch, tmp_path):
    """source: spec proposals/instruments.md P4.2 (Doctor's extras reader)"""
    names = [e[0] for e in ins.EXTRAS]
    assert names[0] == "pdf-render" and {"tui", "web", "daemon", "remote", "mcp", "files", "pdf", "pinecone", "webdav", "smb"} <= set(names)
    monkeypatch.setattr(ins, "module_origin", _origins({"textual", "paramiko"}))
    rows = {r.name: r for r in ins.extras_scan()}
    assert not rows["pdf-render"].present and rows["pdf-render"].where == ""
    assert rows["tui"].present and rows["tui"].where.endswith("textual/__init__.py") and rows["remote"].present
    assert "poppler is absent" in rows["pdf-render"].what


def test_the_real_reader_never_imports(monkeypatch, tmp_path):
    # a module whose body writes a marker stays unrun: find_spec looks, nothing imports
    """source: invariant the real reader never imports"""
    marker = tmp_path / "ran"
    (tmp_path / "xlii_extra_canary.py").write_text(f"open({str(marker)!r}, 'w').write('ran')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(ins, "EXTRAS", (("canary", "xlii_extra_canary", ("canary>=1",), "a canary"), ("gone", "xlii_no_such_extra_mod", (), "x")))
    rows = ins.extras_scan()
    assert rows[0].present and rows[0].where == str(tmp_path / "xlii_extra_canary.py") and not marker.exists()
    assert not rows[1].present and "xlii_extra_canary" not in sys.modules


def test_gate_a_venv_without_pymupdf_shows_the_row_and_doctor_proposes_the_line_without_running_pip(cfg_env, monkeypatch):
    """source: shape"""
    from xlii.tool_handlers.instruments import t_instrument_scan

    monkeypatch.setattr(ins, "instrument_cards", lambda: [])
    monkeypatch.setattr(ins, "network_shares", lambda: [])
    present = {"textual", "textual_serve", "slixmpp_omemo", "paramiko", "mcp", "tkinterdnd2", "weasyprint", "pinecone", "requests", "smbprotocol", "mutagen", "pip"}
    monkeypatch.setattr(ins, "module_origin", _origins(present))
    import shlex

    exe = shlex.quote(sys.executable)
    line = ins.install_line("pdf-render")
    assert line == f"!{exe} -m pip install 'pymupdf>=1.24'"                            # the extra's OWN pins, into xlii's own interpreter
    assert ins.install_line("pdf-render", shell=False) == line[1:]                    # the terminal form has no `!`
    assert ins.install_line("tui", shell=False).endswith(" -m pip install 'textual>=0.60' 'textual-image>=0.7'")
    assert ins.install_line("nope") == "" and ins.install_argv("nope") == ([], "no extra named 'nope'")
    sc = ins.scan()
    assert sc.python == sys.executable
    text = ins.render_scan(sc)
    assert f"  pdf-render extra: not installed · {line[1:]}  — pymupdf: the renderer" in text
    assert "  tui extra: installed · /venv/site-packages/textual/__init__.py" in text
    assert [p.name for p in ins.extra_proposals(sc)] == ["pdf-render"] and ins.extra_proposals(sc)[0].line == line
    led = ins.ledger_lines(sc)
    assert any(l.startswith("extras installed: tui, web, daemon, remote, mcp, files, pdf, pinecone, webdav, smb, audio · not installed: pdf-render (") for l in led)
    # the ledger round-trips, says which interpreter read it, and an older ledger without extras still loads
    again = ins.Scan.from_dict(sc.to_dict())
    assert [r.name for r in again.extras if not r.present] == ["pdf-render"] and again.python == sys.executable
    assert ins.Scan.from_dict({"at": "x", "instruments": [], "shares": []}).extras == []
    foreign = ins.Scan.from_dict({**sc.to_dict(), "python": "/elsewhere/bin/python"})
    assert any("scanned by another interpreter, /elsewhere/bin/python" in l for l in ins.ledger_lines(foreign))
    # Doctor's door: nothing proposed unless asked; asked, the line lands as a proposal row and pip never runs
    import subprocess

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("pip ran")))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("pip ran")))
    doors: list = []
    ctx = SimpleNamespace(emit_door=doors.append)
    res = t_instrument_scan(ctx, {})
    assert doors == [] and "extras this venv lacks" not in res.content and "pdf-render extra: not installed" in res.content
    res = t_instrument_scan(ctx, {"propose_extras": True})
    assert doors == [{"action": f"propose:{line}", "seat": "doctor", "name": "pdf-render"}]
    assert "extras this venv lacks:" in res.content and "proposed on the tape — approve or edit it" in res.content
    res = t_instrument_scan(SimpleNamespace(), {"propose_extras": True})
    assert "the owner runs this line to install it" in res.content
    # a door that refuses the row (the REPL / TUI front door has no surface behind it): the line is the owner's
    def refusing(payload):
        raise RuntimeError("no door on this surface")

    res = t_instrument_scan(SimpleNamespace(emit_door=refusing), {"propose_extras": True})
    assert "the owner runs this line to install it" in res.content and "proposed on the tape" not in res.content
    # the ask narrows to the extras named
    monkeypatch.setattr(ins, "module_origin", _origins(present - {"textual_serve", "smbprotocol"}))
    del doors[:]
    res = t_instrument_scan(ctx, {"propose_extras": ["web"]})
    assert [d["name"] for d in doors] == ["web"] and "smb" not in res.content.split("extras this venv lacks:")[1]
    # every extra present: the ask says so, no rows
    monkeypatch.setattr(ins, "module_origin", _origins(present | {"pymupdf"}))
    del doors[:]
    res = t_instrument_scan(ctx, {"propose_extras": True})
    assert doors == [] and "none — every extra asked for is installed" in res.content
    from xlii.tool_schemas import INSTRUMENT_SCAN_DESCRIPTION, INSTRUMENT_SCAN_PARAMETERS

    assert "propose_extras" in INSTRUMENT_SCAN_PARAMETERS["properties"] and "never installs" in INSTRUMENT_SCAN_DESCRIPTION


def test_the_cli_door_prints_the_extras_and_the_line_to_paste(cfg_env, monkeypatch, capsys):
    """source: shape"""
    import argparse

    from xlii.cmds.diag import cmd_doctor

    monkeypatch.setattr(ins, "instrument_cards", lambda: [])
    monkeypatch.setattr(ins, "network_shares", lambda: [])
    monkeypatch.setattr(ins, "module_origin", _origins({"textual", "pip"}))
    assert cmd_doctor(argparse.Namespace(instruments=True, online=False, migrate_legacy=False, dry_run=False)) == 0
    out = capsys.readouterr().out
    assert "extras this venv lacks (paste one into your shell" in out and "saved → " in out
    assert ins.install_line("pdf-render", shell=False) in out and "\n  !" not in out       # a terminal line: no `!` anywhere
    assert "  tui extra: installed" in out


def test_the_extra_is_declared_and_the_owners_approve_is_a_shell_line():
    """source: shape"""
    import re
    from pathlib import Path

    import xlii

    pyproject = (Path(xlii.__file__).resolve().parents[1] / "pyproject.toml").read_text()
    assert re.search(r"^pdf-render = \[", pyproject, re.M) and "pymupdf>=1.24" in pyproject
    # the line the owner approves is a `!` shell line — the face and the REPL run it through
    # the owner's own shell door (shell_toolkit.gate_shell_command), never Doctor's hands
    from xlii.stock_seats import CORE_SEATS

    assert "propose_extras=" in CORE_SEATS["doctor"].role and "never run pip" in CORE_SEATS["doctor"].role


def test_the_line_fits_the_interpreter_it_installs_into(monkeypatch):
    # pip in the interpreter: python -m pip, the interpreter's path quoted for the shell
    """source: shape"""
    monkeypatch.setattr(ins, "module_origin", lambda name: "/venv/pip/__init__.py" if name == "pip" else "")
    argv, why = ins.install_argv("pdf-render", python="/opt/my venv/bin/python")
    assert argv == ["/opt/my venv/bin/python", "-m", "pip", "install", "pymupdf>=1.24"] and why == ""
    assert ins.install_line("pdf-render", python="/opt/my venv/bin/python") == "!'/opt/my venv/bin/python' -m pip install 'pymupdf>=1.24'"
    # no pip (a uv-made venv) but uv on PATH: uv pip install --python <exe>
    monkeypatch.setattr(ins, "module_origin", lambda name: "")
    monkeypatch.setattr(ins.shutil, "which", lambda n: "/usr/local/bin/uv" if n == "uv" else None)
    argv, why = ins.install_argv("daemon", python="/v/bin/python")
    assert argv == ["/usr/local/bin/uv", "pip", "install", "--python", "/v/bin/python", "slixmpp>=1.9", "slixmpp-omemo>=2", "qrcode>=7"]
    assert ins.install_line("daemon", shell=False, python="/v/bin/python").startswith("/usr/local/bin/uv pip install --python /v/bin/python ")
    # neither: no line, and the reason rides the proposal
    monkeypatch.setattr(ins.shutil, "which", lambda n: None)
    argv, why = ins.install_argv("tui", python="/v/bin/python")
    assert argv == [] and why == "/v/bin/python has no pip and uv is not on PATH — `/v/bin/python -m ensurepip` first"
    sc = ins.Scan(at="x", extras=[ins.ExtraRow(name="tui", module="textual", present=False, what="the TUI")], python="/v/bin/python")
    props = ins.extra_proposals(sc)
    assert props[0].line == "" and props[0].why.endswith("`/v/bin/python -m ensurepip` first")
    assert "no install line: /v/bin/python has no pip" in ins.render_scan(sc)


def test_the_shell_door_grades_python_m_pip_install_as_the_package_manager_it_is():
    """source: shape"""
    from xlii.shellgate import NETWORK, classify_command

    assert classify_command("pip install pymupdf") == NETWORK
    assert classify_command("/home/x/.venv/bin/python -m pip install 'pymupdf>=1.24'") == NETWORK
    assert classify_command("python3.12 -m pip install x") == NETWORK and classify_command("python3 -m uv pip install x") == NETWORK
    assert classify_command("/home/x/.venv/bin/python -m pip --version") != NETWORK           # no network verb
    assert classify_command("python -m pytest -q") != NETWORK                                  # the read-only module stays its read


def test_the_front_door_refuses_a_proposal_it_cannot_land_so_the_tool_hands_the_line_over(cfg_env, monkeypatch):
    """source: invariant the front door refuses a proposal it cannot land so the tool hands the line over"""
    from tests.test_handoff import _oneshot
    from xlii.handoff import run_handoff
    from xlii.reflex import Reflex

    from xlii.stock_seats import ensure_core_seats

    ensure_core_seats()                                                                     # stork on the roster
    stork = Reflex(lane="newbot", seat="stork", why="bot")
    seen: list = []

    def oneshot(persona, text, **kw):
        on_agent = kw.get("on_agent")
        agent = SimpleNamespace(session=SimpleNamespace())
        if on_agent:
            on_agent(agent)
        try:
            agent.session.emit_door({"action": "propose:/seat add mailman"})
            seen.append("landed")
        except RuntimeError as e:
            seen.append(str(e))
        return "ok"

    res = run_handoff(stork, "make me a bot", cfg=None, console=None, oneshot=oneshot)
    assert res.answered and seen == ["no door on this surface"]                              # no surface: refused, never dropped
    got: list = []
    res = run_handoff(stork, "make me a bot", cfg=None, console=None, emit_door=got.append, oneshot=oneshot)
    assert seen[-1] == "landed" and got == [{"action": "propose:/seat add mailman"}]
    _oneshot  # the module's helper is imported for its fixtures' sake
