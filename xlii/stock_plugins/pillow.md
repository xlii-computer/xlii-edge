---
id: pillow
name: Pillow
style: instrument
description: Image toolbox in xlii's own interpreter — identify, resize, thumbnail, convert, crop, strip EXIF, montage; writes a new file beside an untouched input
categories: [images, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  module: PIL
transport:
  kind: argv
actions:
  - id: identify
    description: Format, pixel size, mode and whether EXIF is present
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pillow", "identify", "${input}"]
    params:
      input: {required: true, kind: file, description: "Image file"}
  - id: resize
    description: Resize to a width in pixels; the height follows the aspect
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pillow", "resize", "${input}", "${output}", "--width", "${width}"]
    params:
      input: {required: true, kind: file, description: "Image file"}
      output: {required: true, kind: dest, description: "File to write — not the input; its folder must exist"}
      width: {required: true, kind: number, description: "Width in pixels"}
  - id: thumbnail
    description: Fit the image inside a square of the given side, aspect kept, never enlarged
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pillow", "thumbnail", "${input}", "${output}", "--size", "${size}"]
    params:
      input: {required: true, kind: file, description: "Image file"}
      output: {required: true, kind: dest, description: "File to write — not the input; its folder must exist"}
      size: {default: "256", kind: number, description: "Longest side in pixels"}
  - id: convert-format
    description: Write the image in another format — the output's extension picks it (.png, .jpg, .webp, .gif, .bmp, .tiff)
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pillow", "convert-format", "${input}", "${output}"]
    params:
      input: {required: true, kind: file, description: "Image file"}
      output: {required: true, kind: dest, description: "File to write with the wanted extension — not the input"}
  - id: crop
    description: Cut a rectangle to a new file
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pillow", "crop", "${input}", "${output}", "--box", "${box}"]
    params:
      input: {required: true, kind: file, description: "Image file"}
      output: {required: true, kind: dest, description: "File to write — not the input; its folder must exist"}
      box: {required: true, description: "Left,top,right,bottom in pixels, e.g. 10,10,400,300 (identify gives the size)"}
  - id: strip-exif
    description: The same pixels without EXIF and other metadata (camera, place, time)
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pillow", "strip-exif", "${input}", "${output}"]
    params:
      input: {required: true, kind: file, description: "Image file"}
      output: {required: true, kind: dest, description: "File to write — not the input; its folder must exist"}
  - id: montage
    description: Every image in a folder, in name order, on one sheet
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pillow", "montage", "${folder}", "${output}", "--cols", "${cols}", "--cell", "${cell}"]
    params:
      folder: {required: true, kind: folder, description: "Folder of images (png, jpeg, webp, gif)"}
      output: {required: true, kind: dest, description: "Sheet to write — not one of the images; its folder must exist"}
      cols: {default: "4", kind: number, description: "Images per row"}
      cell: {default: "256", kind: number, description: "Cell side in pixels; each image fits inside"}
---

# Pillow

Pillow is a Python library, not a program on PATH, so Doctor cannot find it
the way it finds mpv: it ships with xlii as a dependency and the card's probe
is its import name (`module: PIL`), so the scan lists it on every install,
the VM and the desk alike. Each action is one fixed verb of
`xlii/instrument_scripts/pillow.py`, run as `${XLII_PYTHON} -m …` — xlii's
own interpreter, never a bare `python`.

Every writer takes an `output` beside its `input` and never writes over it:
an output equal to the input is refused by name, an output whose folder is
missing is refused at the door, and the input's bytes are the same after
every action. `identify` only reads. `montage` lays out every image in a
folder in name order. A verb the card lacks is proposed as a card action (the
`propose_play` / stork road), never run as a snippet — the card hands out
verbs, not an interpreter.

`plan: false` — a new file beside an untouched input is an act with a way
back, so a seat with this card in its loadout plays these itself; that is the
proposal's lean, and the operator's to change (proposals/instruments.md P4).
Every verb's answer is the program's own line (`format=PNG size=64x40 …`,
`wrote <file> (32x20 PNG)`), so it reaches the seat that played it
(`output: interpret`); nothing here prints a document's words.
