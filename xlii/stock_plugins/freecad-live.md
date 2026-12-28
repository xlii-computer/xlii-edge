---
id: freecad-live
name: FreeCAD window
style: instrument
description: CAD — the open FreeCAD window. look names the document on screen; box adds one undoable Block; export writes a new STEP, STL or BREP. A line protocol on 127.0.0.1, four verbs, no execute.
categories: [cad, engineering, instrument]
effect: local-system
trust: subscription
risk: act
plan: true
probe:
  binary: [freecad, FreeCAD]
  desktop: [freecad, org.freecad.FreeCAD]
transport:
  kind: tcp
  protocol: freecad
  host: "127.0.0.1"
  port: "10015"
  process_names: [freecad, FreeCAD]
  launch: ["freecad", "${XLII_INSTRUMENT_MACRO}"]
  flatpak: ["flatpak", "run", "org.freecad.FreeCAD", "${XLII_INSTRUMENT_MACRO}"]
actions:
  - id: version
    description: The FreeCAD version in the open window
    risk: observe
    timeout: 30
    send: {verb: version}
  - id: look
    description: The document on screen — its name, then one object a line (name, type, label, bounding box)
    risk: observe
    untrusted_output: true
    timeout: 60
    send: {verb: look}
  - id: export
    description: Write every solid in the open document, or one named object, to a new STEP, STL or BREP file
    risk: act
    timeout: 180
    send: {verb: export, format: "${format}", dest: "${dest}", object: "${object}"}
    params:
      format: {required: true, enum: [step, stl, brep], description: "step, stl or brep"}
      dest: {required: true, kind: dest, description: "A new .step, .stp, .stl or .brep file; its folder must exist"}
      object: {default: "", description: "One object's internal name; empty exports every solid"}
  - id: box
    description: Add one box, Block, to the open document. One undo step — Ctrl+Z in FreeCAD removes it
    risk: act
    timeout: 90
    send: {verb: box, length: "${length}", width: "${width}", height: "${height}"}
    params:
      length: {required: true, kind: number, description: "X size in millimetres, 0.01 to 10000"}
      width: {required: true, kind: number, description: "Y size in millimetres, 0.01 to 10000"}
      height: {required: true, kind: number, description: "Z size in millimetres, 0.01 to 10000"}
---

# FreeCAD's window

This is the open window, not the headless `freecad` card. xlii attaches to
`127.0.0.1` port `10015`, or starts FreeCAD with the macro that ships beside
this card (`freecad_live.py`). Leaving xlii does not close that window. If
FreeCAD is already open and the listener is not, the reply says where the
macro file is; it does not open a second window.

`freecad` on PATH is the launch. When that name is absent, the launch is
`flatpak run org.freecad.FreeCAD` with the same macro, and only when that
app's desktop entry is installed. The line has no flags. The headless card
still wants `freecadcmd` on PATH.

`look` names the document on screen. `box` adds one `Part::Feature` named
`Block` inside a single transaction, so Ctrl+Z in FreeCAD removes it.
`export` writes a new file and does not save over the document. The listener
accepts `version`, `look`, `export` and `box`. A request that asks it to run
code is refused, and a key it does not know is ignored.

`plan: true`. `version` and `look` only read. `export` and `box` are your
`/play freecad-live …` line. No seat carries the card.
