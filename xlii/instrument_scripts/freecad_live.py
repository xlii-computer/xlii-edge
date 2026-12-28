"""The listener inside the owner's FreeCAD window (proposals/freecad.md F1).

FreeCAD runs this file. It binds ``127.0.0.1`` and answers one JSON line per
connection: ``version``, ``look``, ``export`` and ``box``. A value is a JSON
value. There is no execute verb, and a key this file does not know is
ignored. ``box`` is one document transaction, so Ctrl+Z in that window
undoes it. ``export`` writes a new file. xlii never closes the window.

Importing this module from anywhere FreeCAD's GUI is not loaded does nothing.
"""

from __future__ import annotations

import json
import math
import os
import re
import socket
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

HOST = "127.0.0.1"
PORT = 10015
VERBS = ("version", "look", "export", "box")
KEYS = {
    "version": (),
    "look": (),
    "box": ("length", "width", "height"),
    "export": ("format", "dest", "object"),
}
FORMATS = {"step": (".step", ".stp"), "stl": (".stl",), "brep": (".brep",)}
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
MM_MIN = 0.01
MM_MAX = 10000.0
_LOOK_MAX = 400

_sock: Optional[socket.socket] = None
_wake: Any = None
_readers: list = []


class _No(Exception):
    """A refusal, one line, never a traceback."""


def _millimetres(raw: object, key: str) -> float:
    try:
        number = float(str(raw).strip())
    except (TypeError, ValueError, AttributeError):
        raise _No(f"refused: {key} is not a number") from None
    if math.isnan(number) or number < MM_MIN or number > MM_MAX:
        raise _No(f"refused: {key} must be from {MM_MIN:g} to {MM_MAX:g} millimetres")
    return number


def _object_name(raw: object) -> str:
    name = str(raw or "").strip()
    if name and IDENT.fullmatch(name) is None:
        raise _No(f"refused: {name!r} is not an object name")
    return name


def _clean(text: object) -> str:
    return str(text or "").replace("\t", " ").replace("\n", " ").replace("\r", " ")


def _dest_new(raw: object, suffixes: tuple[str, ...]) -> Path:
    """A new file: absolute, not a link, not already there, suffix matches."""
    if not isinstance(raw, str) or not raw.strip():
        raise _No("refused: dest is empty")
    path = Path(os.path.expanduser(raw))
    if not path.is_absolute():
        raise _No("refused: dest must be an absolute path")
    if path.suffix.lower() not in suffixes:
        raise _No(f"refused: {path.name} must end in {' or '.join(suffixes)}")
    if path.is_symlink():
        raise _No(f"refused: dest already exists, pick a new name: {path}")
    if path.exists():
        raise _No(f"refused: dest already exists, pick a new name: {path}")
    if not path.parent.is_dir():
        raise _No(f"refused: no such folder to write into: {path.parent}")
    return path


def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's refusal, before FreeCAD is opened or a line is sent."""
    try:
        if action_id == "box":
            for key in ("length", "width", "height"):
                if str(params.get(key) or "").strip():
                    _millimetres(params.get(key), key)
        elif action_id == "export":
            _object_name(params.get("object"))
            fmt = str(params.get("format") or "")
            if fmt and fmt not in FORMATS:
                raise _No("refused: format is step, stl or brep")
            if params.get("dest"):
                _dest_new(params.get("dest"), FORMATS.get(fmt, ()))
    except _No as exc:
        return str(exc)
    return ""


def active_document() -> Any:
    """The document on screen, or the one FreeCAD calls active."""
    import FreeCAD as App

    gui_mod = sys.modules.get("FreeCADGui")
    gui = getattr(gui_mod, "ActiveDocument", None) if gui_mod is not None else None
    doc = getattr(gui, "Document", None) if gui is not None else None
    return doc if doc is not None else getattr(App, "ActiveDocument", None)


def look_document(doc: Any) -> list[str]:
    if doc is None:
        raise _No("refused: no document is open")
    lines = [f"document\t{_clean(doc.Name)}"]
    objects = list(doc.Objects)
    if len(objects) > _LOOK_MAX:
        raise _No(f"refused: the document has more than {_LOOK_MAX} objects")
    if not objects:
        lines.append("(no objects)")
        return lines
    for obj in objects:
        name = _clean(obj.Name)
        kind = _clean(obj.TypeId)
        label = _clean(getattr(obj, "Label", "") or "")
        shape = getattr(obj, "Shape", None)
        if shape is not None and not shape.isNull() and shape.BoundBox.isValid():
            box = shape.BoundBox
            bounds = "\t".join(
                format(n, ".6g") for n in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)
            )
            lines.append(f"{name}\t{kind}\t{label}\t{bounds}")
        else:
            lines.append(f"{name}\t{kind}\t{label}")
    return lines


def _solids(obj: Any) -> list:
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        return []
    return list(shape.Solids)


def _picked(doc: Any, name: str) -> list:
    if name:
        obj = doc.getObject(name)
        if obj is None:
            raise _No(f"refused: no object named {name}")
        solids = _solids(obj)
        if not solids:
            raise _No(f"refused: {name} has no solid")
        return solids
    solids: list = []
    for obj in doc.Objects:
        solids.extend(_solids(obj))
    if not solids:
        raise _No("refused: the document has no solid")
    return solids


def _publish(dest: Path, write: Any) -> None:
    """Write beside *dest*, then link it into place. A name that appeared
    in the meantime is left untouched."""
    fd, raw = tempfile.mkstemp(dir=str(dest.parent), prefix=f".{dest.name}.", suffix=dest.suffix)
    os.close(fd)
    tmp = Path(raw)
    try:
        write(tmp)
        if not tmp.is_file() or tmp.stat().st_size == 0:
            raise _No("refused: FreeCAD wrote no file")
        try:
            os.link(tmp, dest)
        except OSError as exc:
            raise _No(f"refused: dest already exists, pick a new name: {dest}") from exc
    finally:
        tmp.unlink(missing_ok=True)


def export_document(doc: Any, fmt: str, dest: object, name: object) -> list[str]:
    import Part

    if doc is None:
        raise _No("refused: no document is open")
    method = {"step": "exportStep", "stl": "exportStl", "brep": "exportBrep"}.get(str(fmt or ""))
    if method is None:
        raise _No("refused: format is step, stl or brep")
    path = _dest_new(dest, FORMATS[str(fmt)])
    solids = _picked(doc, _object_name(name))
    shape = solids[0] if len(solids) == 1 else Part.makeCompound(solids)

    def write(tmp: Path) -> None:
        getattr(shape, method)(str(tmp))

    _publish(path, write)
    return [path.name]


def add_box(doc: Any, length: object, width: object, height: object) -> list[str]:
    """One ``Part::Feature`` named ``Block``, in one transaction."""
    import Part

    if doc is None:
        raise _No("refused: no document is open")
    x = _millimetres(length, "length")
    y = _millimetres(width, "width")
    z = _millimetres(height, "height")
    if doc.getObject("Block") is not None:
        raise _No("refused: Block is already in the document")
    doc.UndoMode = 1
    doc.openTransaction("xlii box")
    try:
        obj = doc.addObject("Part::Feature", "Block")
        obj.Shape = Part.makeBox(x, y, z)
        obj.Label = "Block"
        doc.recompute()
        made = doc.getObject("Block")
        if made is None or made.TypeId != "Part::Feature":
            raise _No("refused: the box was not a Part::Feature named Block")
        doc.commitTransaction()
    except _No:
        doc.abortTransaction()
        raise
    except Exception as exc:
        doc.abortTransaction()
        raise _No(f"refused: {type(exc).__name__}: {exc}") from None
    return ["Block\tPart::Feature"]


def _version(_job: dict) -> list[str]:
    import FreeCAD as App

    version = App.Version()
    return [f"FreeCAD {version[0]}.{version[1]}.{version[2]}"]


def _look(_job: dict) -> list[str]:
    return look_document(active_document())


def _export(job: dict) -> list[str]:
    return export_document(active_document(), str(job.get("format") or ""), job.get("dest"), job.get("object"))


def _box(job: dict) -> list[str]:
    return add_box(active_document(), job.get("length"), job.get("width"), job.get("height"))


_FN = {"version": _version, "look": _look, "export": _export, "box": _box}


def handle_job(job: object) -> dict[str, Any]:
    """One request. Unknown verbs are refused. Unknown keys are not read."""
    ident = job.get("id") if isinstance(job, dict) else None

    def pack(ok: bool, lines: list[str], reason: str) -> dict[str, Any]:
        reply: dict[str, Any] = {"ok": ok, "lines": lines, "reason": reason}
        if type(ident) is int:
            reply["id"] = ident
        return reply

    if not isinstance(job, dict):
        return pack(False, [], "refused: the request is not an object")
    verb = job.get("verb")
    if verb not in _FN:
        return pack(False, [], "refused: unknown verb")
    narrowed = {key: job[key] for key in KEYS[verb] if key in job}
    try:
        lines = _FN[verb](narrowed)
    except _No as exc:
        return pack(False, [], str(exc))
    except Exception as exc:  # noqa: BLE001 — one line back to the window, never a traceback
        return pack(False, [], f"refused: {type(exc).__name__}: {exc}")
    if not isinstance(lines, list) or not all(isinstance(line, str) and line for line in lines):
        return pack(False, [], "refused: FreeCAD returned no answer")
    return pack(True, lines, "")


def answer_line(raw: str) -> str:
    try:
        job = json.loads(raw)
    except json.JSONDecodeError:
        job = None
    return json.dumps(handle_job(job), ensure_ascii=True)


def open_port(host: str, port: int) -> tuple[Optional[socket.socket], str]:
    """Bind one listener. A second bind on the same port is refused, and the
    first socket is left as it was."""
    if host != HOST:
        return None, "refused: the listener is 127.0.0.1 only"
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        # A port probe and a request can both be waiting. Two listeners still cannot bind.
        sock.listen(8)
        sock.setblocking(False)
    except OSError:
        sock.close()
        return None, f"refused: a listener is already on port {port}"
    return sock, ""


def listen_port() -> int:
    raw = os.environ.get("XLII_FREECAD_PORT", "")
    if raw.isdigit() and 1 <= int(raw) <= 65535:
        return int(raw)
    return PORT


def _drop_reader(conn: socket.socket, note: Any) -> None:
    kept = [pair for pair in _readers if pair[0] is not conn]
    if len(kept) == len(_readers):
        return
    _readers[:] = kept
    try:
        note.setEnabled(False)
        note.deleteLater()
    except RuntimeError:
        pass
    try:
        conn.close()
    except OSError:
        pass


def _finish_line(conn: socket.socket, note: Any, raw: bytes) -> None:
    line = raw.split(b"\n", 1)[0].decode("utf-8", "replace")
    try:
        reply = answer_line(line)
    except Exception as exc:  # noqa: BLE001 — the window stays up; the caller gets one line
        reply = json.dumps({"ok": False, "lines": [], "reason": f"refused: {type(exc).__name__}: {exc}"})
    try:
        conn.sendall((reply + "\n").encode("utf-8"))
    except OSError:
        pass
    _drop_reader(conn, note)


def _read_client(conn: socket.socket, note: Any, buf: bytearray) -> None:
    """Read whatever has arrived. A probe that sends nothing never blocks the window."""
    note.setEnabled(False)
    try:
        while b"\n" not in buf and len(buf) < 65536:
            try:
                chunk = conn.recv(65536)
            except BlockingIOError:
                note.setEnabled(True)
                return
            except OSError:
                _drop_reader(conn, note)
                return
            if not chunk:
                _drop_reader(conn, note)
                return
            buf.extend(chunk)
    except Exception:  # noqa: BLE001 — one bad connection must not take the window's listener down
        _drop_reader(conn, note)
        return
    if b"\n" not in buf:
        _drop_reader(conn, note)
        return
    _finish_line(conn, note, bytes(buf))


def _arm_client(conn: socket.socket, qtcore: Any, app: Any) -> None:
    conn.setblocking(False)
    note = qtcore.QSocketNotifier(conn.fileno(), qtcore.QSocketNotifier.Read, app)
    buf = bytearray()
    _readers.append((conn, note))

    def on_ready(*_args: object) -> None:
        _read_client(conn, note, buf)

    note.activated.connect(on_ready)
    on_ready()


def _accept_ready(sock: socket.socket, note: Any, qtcore: Any, app: Any) -> None:
    note.setEnabled(False)
    try:
        while True:
            try:
                conn, addr = sock.accept()
            except BlockingIOError:
                return
            except OSError:
                return
            if not addr or addr[0] != HOST:
                conn.close()
                continue
            _arm_client(conn, qtcore, app)
    finally:
        note.setEnabled(True)


def start_listener() -> str:
    """Listen on the GUI thread. '' when the port is ours; a reason when
    another listener already holds it. The window is not closed either way."""
    global _sock, _wake
    if _sock is not None:
        return ""
    try:
        from PySide2 import QtCore
    except ImportError as exc:
        return f"refused: PySide2 is not available ({exc})"
    app = QtCore.QCoreApplication.instance()
    if app is None:
        return "refused: FreeCAD's window is not up yet"
    sock, why = open_port(HOST, listen_port())
    if sock is None:
        return why
    _sock = sock
    note = QtCore.QSocketNotifier(sock.fileno(), QtCore.QSocketNotifier.Read, app)

    def on_listen(*_args: object) -> None:
        _accept_ready(sock, note, QtCore, app)

    note.activated.connect(on_listen)
    _wake = note
    on_listen()
    return ""


def _boot() -> None:
    """FreeCAD runs this file with its GUI already imported. A test that
    imports the module has no GUI, so it does not listen."""
    if os.environ.get("XLII_FREECAD_NO_LISTEN") == "1":
        return
    if "FreeCADGui" not in sys.modules:
        return
    why = start_listener()
    if why:
        print(why, file=sys.stderr)


_boot()
