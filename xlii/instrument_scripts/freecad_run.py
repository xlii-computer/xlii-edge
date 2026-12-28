"""The script ``freecadcmd`` runs for the freecad card (proposals/freecad.md F0).

This file ships with xlii and is never rewritten. The caller's values live in
``job.json`` in the working directory; this process only reads that file and
passes the checked values to FreeCAD's own API. It does not evaluate them.
``import`` reads the copy (a ``.step``, ``.stl`` or ``.brep``) into one new
document and does not open any other document.
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

PREFIX = "XLII\t"
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
FORMATS = {"step": "exportStep", "stl": "exportStl", "brep": "exportBrep"}
MM_MIN = 0.01
MM_MAX = 10000.0


class _No(Exception):
    """A refusal this script prints on one line."""


def _say(line: str) -> None:
    print(PREFIX + line, flush=True)


def _under_work(raw: object, *, exists: bool) -> Path:
    """A path from the sidecar, and it stays inside the working directory."""
    root = Path.cwd().resolve()
    if not isinstance(raw, str) or not raw:
        raise _No("refused: missing path")
    path = Path(raw)
    if not path.is_absolute() or path.is_symlink():
        raise _No("refused: a path leaves the work folder")
    parent = path.parent.resolve()
    if parent != root and root not in parent.parents:
        raise _No("refused: a path leaves the work folder")
    full = parent / path.name
    if exists and not full.is_file():
        raise _No(f"refused: missing {full.name}")
    return full


def _object_name(job: dict) -> str:
    name = job.get("object") or ""
    if not isinstance(name, str):
        raise _No("refused: object is not a name")
    if name and IDENT.fullmatch(name) is None:
        raise _No(f"refused: {name!r} is not an object name")
    return name


def _millimetres(job: dict, key: str) -> float:
    try:
        number = float(job[key])
    except (KeyError, TypeError, ValueError):
        raise _No(f"refused: {key} is not a number") from None
    if math.isnan(number) or number < MM_MIN or number > MM_MAX:
        raise _No(f"refused: {key} must be from {MM_MIN:g} to {MM_MAX:g} millimetres")
    return number


def _solids(obj: object) -> list:
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        return []
    return list(shape.Solids)


def _picked(doc: object, name: str) -> list:
    if name:
        obj = doc.getObject(name)
        if obj is None:
            raise _No(f"refused: no object named {name}")
        solids = _solids(obj)
        if not solids:
            raise _No(f"refused: {name} has no solid")
        return solids
    solids = []
    for obj in doc.Objects:
        solids.extend(_solids(obj))
    if not solids:
        raise _No("refused: the document has no solid")
    return solids


def _version(_job: dict) -> list[str]:
    import FreeCAD as App

    version = App.Version()
    return [f"FreeCAD {version[0]}.{version[1]}.{version[2]}"]


def _look(job: dict) -> list[str]:
    import FreeCAD as App

    doc = App.openDocument(str(_under_work(job.get("source"), exists=True)))
    if not doc.Objects:
        return ["(no objects)"]
    lines = []
    for obj in doc.Objects:
        label = str(getattr(obj, "Label", "") or "").replace("\t", " ").replace("\n", " ")
        name = str(obj.Name).replace("\t", " ").replace("\n", " ")
        kind = str(obj.TypeId)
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


def _export(job: dict) -> list[str]:
    import FreeCAD as App
    import Part

    fmt = str(job.get("format") or "")
    method = FORMATS.get(fmt)
    if method is None:
        raise _No("refused: format is step, stl or brep")
    doc = App.openDocument(str(_under_work(job.get("source"), exists=True)))
    solids = _picked(doc, _object_name(job))
    shape = solids[0] if len(solids) == 1 else Part.makeCompound(solids)
    dest = _under_work(job.get("dest"), exists=False)
    getattr(shape, method)(str(dest))
    if not dest.is_file() or dest.stat().st_size == 0:
        raise _No("refused: FreeCAD wrote no file")
    return [dest.name]


def _import(job: dict) -> list[str]:
    """One new document holding the shape that was read. No other document is opened."""
    import FreeCAD as App

    fmt = str(job.get("format") or "")
    src = _under_work(job.get("source"), exists=True)
    allowed = {"step": (".step", ".stp"), "stl": (".stl",), "brep": (".brep",)}
    if src.suffix.lower() not in allowed.get(fmt, ()):
        raise _No("refused: format is step, stl or brep")
    dest = _under_work(job.get("dest"), exists=False)
    doc = App.newDocument("round")
    if fmt == "stl":
        import Mesh

        mesh = Mesh.Mesh(str(src))
        count = mesh.CountFacets
        if count < 1:
            raise _No("refused: the mesh is empty")
        doc.addObject("Mesh::Feature", "Mesh").Mesh = mesh
        want_name, want_type = "Mesh", "Mesh::Feature"
    else:
        import Part

        shape = Part.read(str(src))
        if shape is None or shape.isNull():
            raise _No("refused: the file has no shape")
        doc.addObject("Part::Feature", "Solid").Shape = shape
        want_name, want_type = "Solid", "Part::Feature"
    doc.recompute()
    doc.saveAs(str(dest))
    made = doc.getObject(want_name)
    if made is None or made.TypeId != want_type:
        raise _No("refused: FreeCAD did not keep the shape")
    if not dest.is_file() or dest.stat().st_size == 0:
        raise _No("refused: FreeCAD wrote no file")
    return [f"{want_name}\t{want_type}"]


def _box(job: dict) -> list[str]:
    import FreeCAD as App
    import Part

    length = _millimetres(job, "length")
    width = _millimetres(job, "width")
    height = _millimetres(job, "height")
    dest = _under_work(job.get("dest"), exists=False)
    doc = App.newDocument("box")
    Part.show(Part.makeBox(length, width, height), "Block")
    doc.recompute()
    doc.saveAs(str(dest))
    made = doc.getObject("Block")
    if made is None or made.TypeId != "Part::Feature":
        raise _No("refused: the box was not a Part::Feature named Block")
    return ["Block\tPart::Feature"]


def _record(ok: bool, lines: list[str], reason: str) -> None:
    """The answer the parent reads. FreeCAD loads this file as a module, so
    a raised ``SystemExit`` is not the result; the file is."""
    Path("result.json").write_text(
        json.dumps({"ok": ok, "lines": lines, "reason": reason}, ensure_ascii=True),
        encoding="utf-8",
    )
    if ok:
        for line in lines:
            _say(line)
    elif reason:
        print(reason, file=sys.stderr)


def main() -> int:
    try:
        job = json.loads(Path("job.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _record(False, [], f"refused: cannot read job.json ({exc})")
        return 1
    if not isinstance(job, dict):
        _record(False, [], "refused: job.json is not an object")
        return 1
    verbs = {"version": _version, "look": _look, "export": _export, "import": _import, "box": _box}
    verb = str(job.get("verb") or "")
    try:
        fn = verbs.get(verb)
        if fn is None:
            raise _No(f"refused: unknown verb {verb!r}")
        lines = fn(job)
    except _No as exc:
        _record(False, [], str(exc))
        return 1
    except Exception as exc:  # noqa: BLE001 — FreeCAD's failure is one line, never a traceback
        _record(False, [], f"refused: {type(exc).__name__}: {exc}")
        return 1
    _record(True, lines, "")
    return 0


# FreeCAD loads a script file as a module (__name__ stays the module's), so the
# work runs whenever the sidecar is in the working directory. Importing this
# file from anywhere else does nothing.
if Path("job.json").is_file():
    sys.exit(main())
