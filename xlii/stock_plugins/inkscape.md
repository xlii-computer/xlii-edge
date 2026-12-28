---
id: inkscape
name: Inkscape
style: instrument
description: Vector editor — export SVGs to PNG / PDF / EPS, convert text and shapes to paths, list its thousand named actions
categories: [images, vector, graphics, instrument]
effect: local-system
trust: subscription
risk: act
plan: true
probe:
  binary: inkscape
  desktop: org.inkscape.Inkscape
transport:
  kind: argv
actions:
  - id: export
    description: Export a file to another format — the output's extension picks it (.png, .pdf, .eps, .svg)
    risk: act
    argv: ["inkscape", "${input}", "--export-filename=${output}"]
    params:
      input: {required: true, kind: file, description: "SVG (or any file Inkscape opens)"}
      output: {required: true, kind: dest, description: "File to write; its folder must exist"}
  - id: export-png
    description: Export a PNG at a chosen resolution (96 dpi = the SVG's own size)
    risk: act
    argv: ["inkscape", "${input}", "--export-type=png", "--export-dpi=${dpi}", "--export-filename=${output}"]
    params:
      input: {required: true, kind: file, description: "SVG to render"}
      output: {required: true, kind: dest, description: "PNG to write"}
      dpi: {default: "96", kind: number, description: "Dots per inch; 192 doubles the pixel size"}
  - id: to-paths
    description: Convert every shape and text in an SVG to paths (fonts no longer needed) and save as a new file
    risk: act
    argv: ["inkscape", "${input}", "--actions=select-all:all;object-to-path", "--export-plain-svg", "--export-filename=${output}"]
    params:
      input: {required: true, kind: file, description: "SVG file"}
      output: {required: true, kind: dest, description: "SVG to write (a new file keeps the original)"}
  - id: list-actions
    description: The action names this Inkscape knows
    risk: observe
    output: raw
    argv: ["inkscape", "--action-list"]
---

# Inkscape

Inkscape runs as a one-shot command line per action: it opens the file,
does the work and writes the output — the original is untouched unless the
output names it. `inkscape --action-list` names its thousand actions.

`plan: true` — a seat proposes these as one `/play inkscape …` line and the
owner's approve runs them (they write files). `list-actions` a seat may call
itself. A live Inkscape window (`--shell`, D-Bus) is a later transport.
