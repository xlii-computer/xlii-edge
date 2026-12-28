---
id: imagemagick
name: ImageMagick
style: instrument
description: Image toolbox from the command line — identify, resize, crop, convert, composite, montage, strip metadata; writes a new file beside an untouched input
categories: [images, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  binary: [magick, convert]
transport:
  kind: argv
  via: magick
  sniff: raster
  accept: [.png, .jpg, .jpeg, .webp, .gif, .bmp, .tif, .tiff]
  limits: {width: 16000, height: 16000, left: 100000, top: 100000, x: 100000, y: 100000, cols: 64}
  env:
    MAGICK_LIMIT_PIXELS: "25000000"
    MAGICK_AREA_LIMIT: "25MP"
    MAGICK_WIDTH_LIMIT: "16KP"
    MAGICK_HEIGHT_LIMIT: "16KP"
    MAGICK_LIMIT_DISK: "1GB"
    MAGICK_DISK_LIMIT: "1GB"
actions:
  - id: identify
    description: Format, pixel size, depth and class of an image
    risk: observe
    output: interpret
    argv: ["identify", "${input}"]
    params:
      input: {required: true, kind: file, description: "Image file"}
  - id: resize
    description: Resize to a width in pixels; the height follows the aspect
    risk: act
    output: interpret
    argv: ["convert", "${input}", "-resize", "${width}x", "${output}"]
    params:
      input: {required: true, kind: file, description: "Image file"}
      output: {required: true, kind: dest, description: "File to write — not the input; its folder must exist"}
      width: {required: true, kind: number, description: "Width in pixels"}
  - id: crop
    description: Cut a rectangle to a new file
    risk: act
    output: interpret
    argv: ["convert", "${input}", "-crop", "${width}x${height}+${left}+${top}", "+repage", "${output}"]
    params:
      input: {required: true, kind: file, description: "Image file"}
      output: {required: true, kind: dest, description: "File to write — not the input; its folder must exist"}
      width: {required: true, kind: number, description: "Width of the cut in pixels"}
      height: {required: true, kind: number, description: "Height of the cut in pixels"}
      left: {default: "0", kind: number, description: "Left edge of the cut in pixels"}
      top: {default: "0", kind: number, description: "Top edge of the cut in pixels"}
  - id: convert-format
    description: Write the image in another format — the output's extension picks it (.png, .jpg, .webp, .gif, .bmp, .tiff)
    risk: act
    output: interpret
    argv: ["convert", "${input}", "${output}"]
    params:
      input: {required: true, kind: file, description: "Image file"}
      output: {required: true, kind: dest, description: "File to write with the wanted extension — not the input"}
  - id: composite
    description: Lay one image over another at an offset, to a new file
    risk: act
    output: interpret
    argv: ["composite", "-geometry", "+${x}+${y}", "${overlay}", "${input}", "${output}"]
    params:
      overlay: {required: true, kind: file, description: "The image laid on top"}
      input: {required: true, kind: file, description: "The image underneath"}
      output: {required: true, kind: dest, description: "File to write — not the input; its folder must exist"}
      x: {default: "0", kind: number, description: "Offset from the left in pixels"}
      y: {default: "0", kind: number, description: "Offset from the top in pixels"}
  - id: montage
    description: Every image in a folder, in name order, on one sheet
    risk: act
    output: interpret
    argv: ["montage", "${folder}/*", "-tile", "${cols}x", "-geometry", "+4+4", "${output}"]
    params:
      folder: {required: true, kind: folder, description: "Folder of images (png, jpeg, webp, gif, bmp, tiff); xlii lists it by name and nothing else there reaches the program"}
      output: {required: true, kind: dest, description: "Sheet to write — beside the folder, never inside it (the door refuses); its folder must exist"}
      cols: {default: "4", kind: number, description: "Images per row (at most 64)"}
  - id: strip-metadata
    description: The same pixels without EXIF, profiles and comments (camera, place, time)
    risk: act
    output: interpret
    argv: ["convert", "${input}", "-strip", "${output}"]
    params:
      input: {required: true, kind: file, description: "Image file"}
      output: {required: true, kind: dest, description: "File to write — not the input; its folder must exist"}
---

# ImageMagick

A found program, not a shipped library: Doctor's scan binds the card when
`magick` (ImageMagick 7) or `convert` (the ImageMagick 6 names — on some
desks GraphicsMagick's compatible wrappers) is on PATH, and the actions run
under whichever is there. The argv lines are written in the v6 tool names
(`identify`, `convert`, `composite`, `montage`); where only the v7 `magick`
entry point exists each runs as `magick <tool> …` (the card's `via`). With
neither the card stays absent — no guess.

Every writer takes an `output` beside its `input` and writes a NEW file: the
door refuses an output that is the input (by file identity — a symlink or a
hard link does not slip), one that already exists, one inside the folder a
verb reads, and a missing folder, before anything runs. Every input is read by
its header, never its name — only a raster image (png, jpeg, gif, webp, bmp,
tiff) reaches the program, so a PostScript file named `.png` never meets
Ghostscript. Numbers have ceilings (`limits`), and the program runs under its
own resource limits (`env`: 25 MP an image, 16K a side, 1 GB of disk).
`identify` only reads. `montage` never lets the program glob: xlii lists the
folder itself, by name, admits only the image files, and hands each one to the
program as its own argument. The Pillow card does the same verbs in xlii's
own interpreter on every install; this card is for a desk that has the
program and wants its codecs and speed (proposals/instruments.md P4.1).

`plan: false` — a new file beside an untouched input is an act with a way
back (the P4 lean, the operator's to change).
