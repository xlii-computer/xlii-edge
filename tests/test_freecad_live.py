"""The open FreeCAD window (proposals/freecad.md F1).

``freecad-live`` attaches to a listener on 127.0.0.1, or opens FreeCAD with
the macro that ships with xlii, and the sitting never closes that window.
The line is JSON. The verbs are version, look, export and box. A request
that asks the macro to run code is refused. CI has no FreeCAD: the wire and
the refusals run everywhere. The undo and the window run only where the
binary is on PATH.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import xlii.plugin as plugin_mod
from xlii import instrument_run as R
from xlii import instruments as ins
from xlii.instrument_scripts import freecad_live as live
from xlii.plugin import Plugin
from xlii.plugin_manifest import parse_manifest
from xlii.stock_seats import STOCK_SEATS, stock_loadout

PAYLOAD = "import os"


class FakeListener:
    """One JSON line in, one JSON line out. A connection that sends nothing
    is the door's port probe."""

    def __init__(self) -> None:
        self.jobs: list[dict] = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self._stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while not self._stop:
            try:
                conn, _addr = self.sock.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(0.5)
                buf = b""
                try:
                    while b"\n" not in buf:
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        buf += chunk
                except OSError:
                    continue
                if b"\n" not in buf:
                    continue
                job = json.loads(buf.split(b"\n", 1)[0].decode())
                self.jobs.append(job)
                verb = job.get("verb")
                if verb == "look":
                    lines = ["document\tWidget"]
                    reply = {"id": job.get("id"), "ok": True, "lines": lines, "reason": ""}
                elif verb == "box":
                    reply = {"id": job.get("id"), "ok": True, "lines": ["Block\tPart::Feature"], "reason": ""}
                else:
                    reply = {"id": job.get("id"), "ok": False, "lines": [], "reason": "refused: unknown verb"}
                conn.sendall((json.dumps(reply) + "\n").encode())

    def close(self) -> None:
        self._stop = True
        self.sock.close()


def _card():
    stock = {pid: (meta, man) for pid, meta, man, origin in ins.instrument_cards() if origin == "stock"}
    return stock["freecad-live"]


def _card_at(port: int):
    raw = Plugin(id="freecad-live").read_raw().replace('port: "10015"', f'port: "{port}"', 1)
    return parse_manifest(raw)


@pytest.fixture(autouse=True)
def _no_sessions():
    R.sessions.clear()
    yield
    R.sessions.clear()


def _boom(*_a, **_k):
    raise AssertionError("freecad started")


def test_the_card_passes_the_lint_and_names_the_window():
    """source: spec proposals/freecad.md F1 (the open window, same verbs, a line protocol; Flatpak is the other launch)"""
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["freecad-live"] == []
    meta, man = _card()
    assert man.transport["protocol"] == "freecad"
    assert man.transport["host"] == "127.0.0.1" and man.transport["port"] == "10015"
    assert str(live.PORT) == man.transport["port"]
    assert "${XLII_INSTRUMENT_MACRO}" in man.transport["launch"]
    assert man.transport["flatpak"] == ["flatpak", "run", "org.freecad.FreeCAD", "${XLII_INSTRUMENT_MACRO}"]
    assert man.transport["launch"][0] == "freecad"
    assert meta["probe"]["binary"] == ["freecad", "FreeCAD"]
    assert meta["probe"]["desktop"] == ["freecad", "org.freecad.FreeCAD"]
    assert man.action_ids == ["version", "look", "export", "box"]
    assert man.needs_plan(man.get_action("version")) is False
    assert man.needs_plan(man.get_action("look")) is False
    assert man.needs_plan(man.get_action("box")) is True
    assert man.needs_plan(man.get_action("export")) is True
    assert man.get_action("look").untrusted_output
    assert man.get_action("export").params["dest"].kind == "dest"
    box = man.get_action("box")
    assert all(box.params[key].kind == "number" for key in ("length", "width", "height"))
    assert box.send["verb"] == "box"


def test_no_seat_carries_the_card():
    """source: spec proposals/freecad.md F1 (no seat carries the card)"""
    for name, spec in STOCK_SEATS.items():
        loadout = stock_loadout(spec)
        assert "freecad-live" not in loadout and "freecad" not in loadout, name


def test_an_execute_request_is_refused_and_its_text_is_not_in_the_macro():
    """source: spec proposals/freecad.md F1 (the macro has no execute method)"""
    text = Path(live.__file__).read_text(encoding="utf-8")
    assert "execute_code" not in text and "eval(" not in text and "SO_REUSEPORT" not in text
    reply = live.handle_job({"id": 3, "verb": "execute", "code": PAYLOAD})
    assert reply["ok"] is False and reply["id"] == 3 and "unknown verb" in reply["reason"]
    assert PAYLOAD not in reply["reason"]


def test_a_second_listener_on_the_port_is_refused():
    """source: spec proposals/freecad.md F1 (a second listener on the port is refused)"""
    first, why = live.open_port("127.0.0.1", 0)
    assert why == "" and first is not None
    try:
        second, again = live.open_port("127.0.0.1", first.getsockname()[1])
        assert second is None and "already" in again
    finally:
        first.close()
    nowhere, why = live.open_port("0.0.0.0", live.PORT)
    assert nowhere is None and "127.0.0.1" in why


def test_a_name_that_is_not_an_identifier_never_reaches_freecad(tmp_path, monkeypatch):
    """source: spec proposals/freecad.md F1 (a name that is not an identifier never starts FreeCAD)"""
    monkeypatch.setattr(R, "_freecad_session", _boom)
    _meta, man = _card()
    dest = tmp_path / "out.step"
    code, _body, err = R.run_instrument_action(
        man, man.get_action("export"),
        {"format": "step", "dest": str(dest), "object": PAYLOAD}, owner_approved=True)
    assert code == 1 and "not an object name" in err and not dest.exists()


def test_a_length_outside_the_range_never_reaches_freecad(monkeypatch):
    """source: spec proposals/freecad.md F1 (a length is from 0.01 to 10000 millimetres)"""
    monkeypatch.setattr(R, "_freecad_session", _boom)
    _meta, man = _card()
    code, _body, err = R.run_instrument_action(
        man, man.get_action("box"),
        {"length": "10001", "width": "20", "height": "5"}, owner_approved=True)
    assert code == 1 and "10000" in err


def test_a_length_that_is_not_a_number_never_reaches_freecad(monkeypatch):
    """source: spec proposals/freecad.md F1 (names and numbers are checked before FreeCAD starts)"""
    monkeypatch.setattr(R, "_freecad_session", _boom)
    _meta, man = _card()
    code, _body, err = R.run_instrument_action(
        man, man.get_action("box"),
        {"length": "1e2", "width": "20", "height": "5"}, owner_approved=True)
    assert code == 1 and "must be a number" in err


def test_an_existing_dest_is_refused(tmp_path, monkeypatch):
    """source: spec proposals/freecad.md F1 (a dest that exists is refused)"""
    monkeypatch.setattr(R, "_freecad_session", _boom)
    _meta, man = _card()
    dest = tmp_path / "out.step"
    dest.write_bytes(b"already")
    code, _body, err = R.run_instrument_action(
        man, man.get_action("export"),
        {"format": "step", "dest": str(dest)}, owner_approved=True)
    assert code == 1 and "already exists" in err
    assert dest.read_bytes() == b"already"


def test_the_line_is_json_and_a_code_key_is_not_sent():
    """source: spec proposals/freecad.md F1 (values in the line, never code)"""
    srv = FakeListener()
    try:
        man = _card_at(srv.port)
        code, body, err = R.run_instrument_action(man, man.get_action("look"), {})
        assert (code, err) == (0, "") and "Widget" in body
        assert R.sessions["freecad-live"].owned is False
        sess = R.Session(instrument="freecad-live", kind="tcp", host="127.0.0.1", port=srv.port, owned=False)
        code, _body, err = R._send_freecad(sess, {"verb": "execute", "code": PAYLOAD}, 2)
        assert code == 1 and "unknown verb" in err
        code, body, err = R._send_freecad(sess, {"verb": "look", "code": PAYLOAD}, 2)
        assert code == 0 and "Widget" in body
        assert all("code" not in job and job["verb"] != "execute" for job in srv.jobs)
        assert all(set(job) <= {"verb", "id"} for job in srv.jobs)
    finally:
        srv.close()


def test_a_box_waits_for_the_owner_and_then_the_line_names_block():
    """source: spec proposals/freecad.md F1 (writes wait for the owner; box adds Block)"""
    srv = FakeListener()
    try:
        man = _card_at(srv.port)
        code, _body, err = R.run_instrument_action(
            man, man.get_action("box"), {"length": "10", "width": "20", "height": "5"})
        assert code == 1 and "/play freecad-live box" in err and srv.jobs == []
        code, body, err = R.run_instrument_action(
            man, man.get_action("box"),
            {"length": "10", "width": "20", "height": "5"}, owner_approved=True)
        assert (code, err) == (0, "") and "Block" in body and "Part::Feature" in body
        sent = srv.jobs[-1]
        assert sent["verb"] == "box" and sent["length"] == "10"
        assert "code" not in sent
    finally:
        srv.close()


def test_freecad_not_running_is_opened_on_the_macro_and_not_as_a_child(monkeypatch):
    """source: spec proposals/freecad.md F1 (attach, or open FreeCAD with the macro; xlii leaving does not close it)"""
    _meta, man = _card()
    launched: list = []
    monkeypatch.setenv("PYTHONPATH", PAYLOAD)
    monkeypatch.setenv("PYTHONSTARTUP", PAYLOAD)
    monkeypatch.setenv("PYTHONHOME", PAYLOAD)
    monkeypatch.setattr(R, "_program_running", lambda names: False)
    monkeypatch.setattr(R, "_cmdline_has", lambda token: False)
    monkeypatch.setattr(R.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(R.subprocess, "Popen", lambda argv, **kw: launched.append((argv, kw)))
    opened = {"n": 0}

    def port_open(_host, _port, timeout=0.3):
        opened["n"] += 1
        return opened["n"] > 2

    monkeypatch.setattr(R, "_port_open", port_open)
    sess = R._freecad_session(man, None)
    argv, kw = launched[0]
    assert argv[0] == "freecad" and argv[1].endswith(os.path.join("instrument_scripts", "freecad_live.py"))
    assert PAYLOAD not in " ".join(argv)
    assert kw.get("start_new_session") is True
    assert not any(key in kw["env"] for key in ("PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME"))
    assert sess.owned is False
    R.sessions["freecad-live"] = sess
    R.close_all()


def _which_flatpak_only(name: str):
    return "/usr/bin/flatpak" if name == "flatpak" else None


def test_flatpak_opens_the_window_when_freecad_is_not_on_path(tmp_path, monkeypatch):
    """source: spec proposals/freecad.md (Flatpak org.freecad.FreeCAD is the launch when freecad is not on PATH)"""
    apps = tmp_path / "applications"
    apps.mkdir()
    (apps / "org.freecad.FreeCAD.desktop").write_text("[Desktop Entry]\n", encoding="utf-8")
    _meta, man = _card()
    launched: list = []
    monkeypatch.setattr(ins, "desktop_dirs", lambda: [apps])
    monkeypatch.setattr(R, "_program_running", lambda names: False)
    monkeypatch.setattr(R, "_cmdline_has", lambda token: False)
    monkeypatch.setattr(R.shutil, "which", _which_flatpak_only)
    monkeypatch.setattr(R.subprocess, "Popen", lambda argv, **kw: launched.append((argv, kw)))
    opened = {"n": 0}

    def port_open(_host, _port, timeout=0.3):
        opened["n"] += 1
        return opened["n"] > 2

    monkeypatch.setattr(R, "_port_open", port_open)
    sess = R._freecad_session(man, None)
    argv, kw = launched[0]
    macro = os.path.join("instrument_scripts", "freecad_live.py")
    assert argv == ["flatpak", "run", "org.freecad.FreeCAD", argv[-1]]
    assert argv[-1].endswith(macro) and not any(item.startswith("-") for item in argv)
    assert kw.get("start_new_session") is True
    assert kw["env"].get("QT_QPA_PLATFORM") == os.environ.get("QT_QPA_PLATFORM")
    assert not any(key in kw["env"] for key in ("PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME"))
    assert sess.owned is False


def test_flatpak_is_not_started_when_the_app_is_not_installed(tmp_path, monkeypatch):
    """source: spec proposals/freecad.md (the Flatpak launch waits until org.freecad.FreeCAD is installed)"""
    _meta, man = _card()
    monkeypatch.setattr(ins, "desktop_dirs", lambda: [tmp_path])
    monkeypatch.setattr(R, "_program_running", lambda names: False)
    monkeypatch.setattr(R, "_cmdline_has", lambda token: False)
    monkeypatch.setattr(R.shutil, "which", _which_flatpak_only)
    monkeypatch.setattr(R.subprocess, "Popen", _boom)
    with pytest.raises(R.InstrumentError, match="org.freecad.FreeCAD is not installed"):
        R._freecad_session(man, None)


def test_a_flatpak_line_with_a_flag_is_not_run(monkeypatch):
    """source: spec proposals/freecad.md (the Flatpak launch takes no flags)"""
    _meta, man = _card()
    transport = dict(man.transport)
    transport["flatpak"] = ["flatpak", "run", "--filesystem=host", "org.freecad.FreeCAD", "${XLII_INSTRUMENT_MACRO}"]
    card = SimpleNamespace(plugin_id=man.plugin_id, probe=man.probe, transport=transport)
    monkeypatch.setattr(R, "_program_running", lambda names: False)
    monkeypatch.setattr(R, "_cmdline_has", lambda token: False)
    monkeypatch.setattr(R.shutil, "which", _which_flatpak_only)
    monkeypatch.setattr(R.subprocess, "Popen", _boom)
    with pytest.raises(R.InstrumentError, match="not on PATH"):
        R._freecad_session(card, None)


def test_an_open_flatpak_without_the_listener_is_not_a_second_window(monkeypatch):
    """source: spec proposals/freecad.md F1 (FreeCAD open without the listener is told how to start it)"""
    _meta, man = _card()
    monkeypatch.setattr(R, "_port_open", lambda *_a, **_k: False)
    monkeypatch.setattr(R, "_program_running", lambda names: False)
    monkeypatch.setattr(R, "_cmdline_has", lambda token: token == "org.freecad.FreeCAD")
    monkeypatch.setattr(R.subprocess, "Popen", _boom)
    with pytest.raises(R.InstrumentError, match="freecad_live.py"):
        R._freecad_session(man, None)


def test_a_desktop_list_finds_the_flatpak_when_the_binary_is_absent(tmp_path, monkeypatch):
    """source: spec proposals/freecad.md (the window's probe finds org.freecad.FreeCAD.desktop; the headless card stays on PATH)"""
    apps = tmp_path / "applications"
    apps.mkdir()
    (apps / "org.freecad.FreeCAD.desktop").write_text("[Desktop Entry]\n", encoding="utf-8")
    monkeypatch.setattr(ins, "desktop_dirs", lambda: [apps])
    monkeypatch.setattr(ins.shutil, "which", lambda name: None)
    present, where = ins.probe({
        "probe": {"binary": ["freecad", "FreeCAD"], "desktop": ["freecad", "org.freecad.FreeCAD"]}})
    assert present and where.endswith("org.freecad.FreeCAD.desktop")
    assert ins.probe({"probe": {"binary": "freecadcmd", "desktop": "freecad"}}) == (False, "")


def test_an_open_freecad_without_the_listener_is_not_a_second_window(monkeypatch):
    """source: spec proposals/freecad.md F1 (FreeCAD open without the listener is told how to start it)"""
    _meta, man = _card()
    monkeypatch.setattr(R, "_port_open", lambda *_a, **_k: False)
    monkeypatch.setattr(R, "_program_running", lambda names: True)
    monkeypatch.setattr(R.subprocess, "Popen", _boom)
    with pytest.raises(R.InstrumentError, match="freecad_live.py"):
        R._freecad_session(man, None)


def test_a_listener_already_up_is_attached_and_not_launched(monkeypatch):
    """source: spec proposals/freecad.md F1 (attach when the listener is up)"""
    _meta, man = _card()
    monkeypatch.setattr(R, "_port_open", lambda *_a, **_k: True)
    monkeypatch.setattr(R.subprocess, "Popen", _boom)
    sess = R._freecad_session(man, None)
    assert sess.owned is False and sess.port == live.PORT and sess.host == "127.0.0.1"


def test_a_listener_off_loopback_is_refused():
    """source: spec proposals/freecad.md F1 (the listener is 127.0.0.1 only)"""
    man = SimpleNamespace(plugin_id="freecad-live", probe={}, transport={
        "host": "0.0.0.0", "port": "10015", "launch": ["freecad", "${XLII_INSTRUMENT_MACRO}"],
        "process_names": [],
    })
    with pytest.raises(R.InstrumentError, match="127.0.0.1"):
        R._freecad_session(man, None)


def test_lint_rejects_a_value_spliced_into_the_line_and_an_execute_verb():
    """source: spec proposals/freecad.md F1 (a value is never spliced into the line)"""
    meta = {
        "style": "instrument", "probe": {"binary": "freecad"}, "risk": "act",
        "transport": {"kind": "tcp", "protocol": "freecad", "host": "127.0.0.1", "port": "10015",
                      "launch": ["freecad", "${XLII_INSTRUMENT_MACRO}"]},
        "actions": [
            {"id": "bad", "send": {"verb": "box", "length": "1 ${length}"},
             "params": {"length": {"required": True, "kind": "number"}}},
            {"id": "run", "send": {"verb": "execute", "code": PAYLOAD}},
        ],
    }
    out = plugin_mod._lint_style(meta, None)
    assert any("'bad'" in item and "whole" in item for item in out)
    assert any("'run'" in item and "version, look, export or box" in item for item in out)
    flagged = dict(meta["transport"])
    flagged["flatpak"] = ["flatpak", "run", "--filesystem=host", "org.freecad.FreeCAD", "${XLII_INSTRUMENT_MACRO}"]
    meta["transport"] = flagged
    out = plugin_mod._lint_style(meta, None)
    assert any("no flags" in item for item in out)


def test_the_sitting_never_kills_the_owners_freecad():
    """source: invariant the sitting never kills the owners freecad"""
    sess = R.Session(instrument="freecad-live", kind="tcp", port=1, owned=False,
                     proc=SimpleNamespace(poll=lambda: None, terminate=_boom))
    R.sessions["freecad-live"] = sess
    R.close_all()


def _signature(home: Path) -> tuple:
    rows = []
    for rel in (Path(".config") / "FreeCAD", Path(".local") / "share" / "FreeCAD"):
        root = home / rel
        if not root.exists():
            rows.append((str(root), "missing"))
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            for name in sorted(filenames):
                path = Path(dirpath) / name
                info = path.lstat()
                rows.append((str(path), info.st_mtime_ns, info.st_size))
    return tuple(rows)


def _isolated(work: Path) -> dict[str, str]:
    env = os.environ.copy()
    home = work / "home"
    for name in ("home", "data", "config", "cache"):
        (work / name).mkdir(parents=True, exist_ok=True)
    env.update({
        "HOME": str(home),
        "TMPDIR": str(home),
        "XDG_DATA_HOME": str(work / "data"),
        "XDG_CONFIG_HOME": str(work / "config"),
        "XDG_CACHE_HOME": str(work / "cache"),
        "QT_QPA_PLATFORM": "offscreen",
        "XLII_FREECAD_NO_LISTEN": "1",
    })
    for key in ("PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME", "XLII_TEST_REAL_HOME"):
        env.pop(key, None)
    return env


@pytest.mark.skipif(shutil.which("freecadcmd") is None and shutil.which("FreeCADCmd") is None,
                    reason="freecadcmd is not on PATH")
def test_gate_box_is_one_undo_and_export_writes_a_new_step(tmp_path):
    """source: spec proposals/freecad.md F1 gate (box adds Block and the model's undo removes it)"""
    real = Path(os.environ["XLII_TEST_REAL_HOME"])
    home = Path(os.environ["HOME"])
    before = {real: _signature(real), home: _signature(home)}
    script = tmp_path / "undo.py"
    dest = tmp_path / "block.step"
    script.write_text(textwrap.dedent(f"""
        import importlib.util
        import json
        from pathlib import Path
        spec = importlib.util.spec_from_file_location("freecad_live", {str(live.__file__)!r})
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        import FreeCAD as App
        doc = App.newDocument("screen")
        looked = mod.look_document(doc)
        mod.add_box(doc, 10, 20, 5)
        made = doc.getObject("Block")
        # The live proxy clears Name once undo drops the object.
        name = None if made is None else str(made.Name)
        kind = None if made is None else str(made.TypeId)
        mod.export_document(doc, "step", {str(dest)!r}, "")
        doc.undo()
        gone = doc.getObject("Block") is None
        Path({str(tmp_path / "undo.json")!r}).write_text(json.dumps({{
            "look": looked, "name": name, "kind": kind, "gone": gone,
        }}))
    """))
    env = _isolated(tmp_path / "iso")
    exe = shutil.which("freecadcmd") or shutil.which("FreeCADCmd")
    proc = subprocess.run([exe, str(script)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    report = tmp_path / "undo.json"
    assert proc.returncode == 0 and report.is_file(), proc.stderr[-800:]
    got = json.loads(report.read_text())
    assert got["look"][0] == "document\tscreen"
    assert got["name"] == "Block" and got["kind"] == "Part::Feature" and got["gone"] is True
    assert dest.is_file() and dest.stat().st_size > 0 and dest.read_bytes().startswith(b"ISO-10303-21")
    assert _signature(real) == before[real] and _signature(home) == before[home]


@pytest.mark.timeout(120)
@pytest.mark.skipif(shutil.which("freecad") is None, reason="freecad is not on PATH")
def test_gate_the_open_window_names_the_document_and_stays_up(tmp_path):
    """source: spec proposals/freecad.md F1 gate (look names the document on screen; xlii leaving does not close FreeCAD)"""
    real = Path(os.environ["XLII_TEST_REAL_HOME"])
    home = Path(os.environ["HOME"])
    before = {real: _signature(real), home: _signature(home)}
    iso = tmp_path / "iso"
    env = _isolated(iso)
    made = tmp_path / "screen.FCStd"
    maker = tmp_path / "make.py"
    maker.write_text(textwrap.dedent(f"""
        import FreeCAD as App
        doc = App.newDocument("screen")
        doc.saveAs({str(made)!r})
    """))
    exe = shutil.which("freecadcmd") or shutil.which("FreeCADCmd")
    assert exe, "freecadcmd is not on PATH"
    made_proc = subprocess.run([exe, str(maker)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert made_proc.returncode == 0 and made.is_file(), made_proc.stderr[-800:]
    original = made.read_bytes()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env.pop("XLII_FREECAD_NO_LISTEN", None)
    env["XLII_FREECAD_PORT"] = str(port)
    err_path = tmp_path / "gui.err"
    err_fh = err_path.open("w")
    proc = subprocess.Popen(  # noqa: S603 — the GUI binary and two paths, no shell
        [shutil.which("freecad"), str(made), str(live.__file__)],
        cwd=tmp_path, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=err_fh, start_new_session=True)
    try:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                err_fh.close()
                raise AssertionError(f"FreeCAD exited {proc.returncode}: {err_path.read_text()[-800:]}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    break
            except OSError:
                time.sleep(0.25)
        else:
            err_fh.close()
            raise AssertionError(f"the listener did not open: {err_path.read_text()[-800:]}")
        sess = R.Session(instrument="freecad-live", kind="tcp", host="127.0.0.1", port=port, owned=False)
        code, body, err = R._send_freecad(sess, {"verb": "look"}, 30)
        assert code == 0 and body.startswith("document\t"), err
        code, body, err = R._send_freecad(
            sess, {"verb": "box", "length": 10, "width": 20, "height": 5}, 30)
        assert code == 0 and "Block" in body and "Part::Feature" in body, err
        code, body, err = R._send_freecad(sess, {"verb": "look"}, 30)
        assert code == 0 and "Block" in body and body.startswith("document\t"), err
        assert made.read_bytes() == original
        second, why = live.open_port("127.0.0.1", port)
        assert second is None and "already" in why
        assert proc.poll() is None
        R.close_all()
        assert proc.poll() is None
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, 9)
            proc.wait(timeout=5)
        err_fh.close()
    assert _signature(real) == before[real] and _signature(home) == before[home]
