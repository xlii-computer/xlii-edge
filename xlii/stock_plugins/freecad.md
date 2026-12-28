---
id: freecad
name: FreeCAD
style: instrument
description: CAD — read a FreeCAD document, export a solid to STEP, STL or BREP, read one of those into a new document, or write a new box, through freecadcmd. Values travel in a JSON sidecar; the script FreeCAD runs ships with xlii.
categories: [cad, engineering, instrument]
effect: local-system
trust: subscription
risk: act
plan: true
probe:
  binary: [freecadcmd, FreeCADCmd]
  desktop: freecad
transport:
  kind: argv
actions:
  - id: version
    description: The FreeCAD version on this box
    risk: observe
    timeout: 30
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.freecad", "version"]
  - id: look
    description: The objects in a FreeCAD document — name, type, label, and the bounding box when the object has a shape
    risk: observe
    untrusted_output: true
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.freecad", "look", "${file}"]
    params:
      file: {required: true, kind: file, accept: [.fcstd], description: "A .FCStd document"}
  - id: files
    description: The .FCStd documents in one folder, as JSON — each one's path and the new .step it would become. FreeCAD is not started
    risk: observe
    timeout: 30
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.freecad", "files", "--folder", "${folder}", "--into", "${into}"]
    params:
      folder: {required: true, kind: folder, description: "The folder of .FCStd documents, one level"}
      into: {required: true, kind: folder, description: "An existing folder; each document is named <stem>.step there, and that file must not exist yet"}
  - id: export
    description: Write every solid, or one named object, to a new STEP, STL or BREP file. The document is only read
    risk: act
    timeout: 180
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.freecad", "export",
           "--file", "${file}", "--format", "${format}", "--dest", "${dest}", "--object", "${object}"]
    params:
      file: {required: true, kind: file, accept: [.fcstd], description: "A .FCStd document"}
      format: {required: true, enum: [step, stl, brep], description: "step, stl or brep"}
      dest: {required: true, kind: dest, description: "A new .step, .stp, .stl or .brep file; its folder must exist"}
      object: {default: "", description: "One object's internal name; empty exports every solid"}
  - id: import
    description: Read a STEP, STL or BREP into a new .FCStd. The file is only read. A document that already exists is not opened
    risk: act
    timeout: 180
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.freecad", "import",
           "--file", "${file}", "--dest", "${dest}"]
    params:
      file: {required: true, kind: file, accept: [.step, .stp, .stl, .brep], description: "A .step, .stp, .stl or .brep file"}
      dest: {required: true, kind: dest, description: "A new .FCStd file; its folder must exist"}
  - id: box
    description: Write a new .FCStd holding one box, Block, a Part feature. The three sizes are millimetres
    risk: act
    timeout: 90
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.freecad", "box",
           "--length", "${length}", "--width", "${width}", "--height", "${height}", "--dest", "${dest}"]
    params:
      length: {required: true, kind: number, description: "X size in millimetres, 0.01 to 10000"}
      width: {required: true, kind: number, description: "Y size in millimetres, 0.01 to 10000"}
      height: {required: true, kind: number, description: "Z size in millimetres, 0.01 to 10000"}
      dest: {required: true, kind: dest, description: "A new .FCStd file; its folder must exist"}
---

# FreeCAD

`freecadcmd` is the door. It runs one script that ships with xlii,
`freecad_run.py`, and that file is never rewritten with a value from the
call. The values ride in `job.json` beside it. A length is a number of
millimetres from 0.01 to 10000. An object name is a FreeCAD identifier.
Anything else is refused before FreeCAD starts.

FreeCAD opens a copy of the document in a throwaway directory, with `HOME`
and the XDG directories pointed there, and without `PYTHONPATH`,
`PYTHONSTARTUP` or `PYTHONHOME`. The file you named is only read. `export`,
`box` and `import` write a new file. `version` and `look` only read, and a
document's names come back fenced.

`import` reads a STEP, STL or BREP and writes a new `.FCStd` holding that
shape: one `Part::Feature` named `Solid`, or one `Mesh::Feature` named
`Mesh` for an STL. It does not open a document, so a design history is
left where it is.

`files` reads the folder and does not start FreeCAD. It names each
`.FCStd` one level down and the new `<stem>.step` that file would become
in `into`. A link, a name a task line cannot carry, a document that is
not a zip with `Document.xml`, or a `.step` that already exists is refused
by name, and nothing is written.

`plan: true` — a seat proposes `export`, `import` and `box` as one
`/play freecad …` line, and your approve runs them. No seat carries the card until you say
who holds it. The open window is the ``freecad-live`` card. The stock task
``fcstd-step`` plays `files`, then one `export` per document.
