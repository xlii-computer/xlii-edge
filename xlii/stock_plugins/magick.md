---
id: magick
name: Sketchbook (ImageMagick 7)
style: instrument
description: Draw charts, badges, buttons and shapes from an ImageMagick 7 recipe — generators, draws, stacks and layers, checked token by token and run under ImageMagick's own security policy; one NEW picture, no file read but the ones named
categories: [images, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  binary: magick
transport:
  kind: argv
actions:
  - id: draw
    description: Draw a recipe (ImageMagick's arguments without magick and without the output) to a NEW .png, .jpg, .webp or .gif; pictures come in only as input1..input3, named $1..$3 in the recipe
    risk: act
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.magick_draw", "draw", "${output}", "--recipe=${recipe}",
           "--input1", "${input1}", "--input2", "${input2}", "--input3", "${input3}"]
    params:
      recipe: {required: true, description: "ImageMagick 7 arguments without magick and without the output, e.g. -size 200x60 xc:none -fill gold -draw 'roundrectangle 2,2 197,57 12,12' -fill black -pointsize 28 -gravity center -annotate +0+0 'Ship it'"}
      output: {required: true, kind: dest, description: "New .png, .jpg, .webp or .gif to write; its folder must exist"}
      input1: {default: "", kind: file, description: "A picture the recipe reads as $1 (png, jpeg, gif, webp)"}
      input2: {default: "", kind: file, description: "A picture the recipe reads as $2"}
      input3: {default: "", kind: file, description: "A picture the recipe reads as $3"}
---

# Sketchbook (ImageMagick 7)

`draw` takes a recipe in ImageMagick 7's own argument language — the
generators (`xc:` `canvas:` `gradient:` `radial-gradient:` `plasma:`
`pattern:` `label:` `caption:`), `-draw` primitives, `( … )` stacks,
`-layers merge`, `-append`, `-extent` and the rest — written WITHOUT the
leading `magick` and WITHOUT the output, and draws it to `output`, a NEW
file. A picture comes in only as `input1` … `input3`, named `$1` … `$3` in
the recipe; nothing else is read.

The language can read any file (`label:@file`, `text:`, a bare path, a
`-fill` that is not a color), fetch a URL, run a script (`msl:`, `-fx`) or
write a second file (`-write`), so a recipe never reaches ImageMagick as it
was written. Two walls (`xlii/instrument_scripts/magick_draw.py`):

1. **Token by token, before anything runs.** The recipe is split like a
   shell would split it (quotes, `\(`, a backslash at the end of a line) and
   every token must be an option the sketchbook takes, with each argument
   checked by its kind — a geometry, a color, a number, a name off a list,
   literal text (never `@file`, never a percent escape — `%f`, `%d`, `%[…]`; a `%` before a space, a digit or the end, and `%%`, are just characters), a font by name
   (never a path), a `-draw` string parsed primitive by primitive (no
   `image`, no `url(…)`) — or a parenthesis, a generator, or exactly `$1`,
   `$2`, `$3`. Anything else is refused by name: `text:`, `msl:`, `svg:`,
   `mvg:`, `ephemeral:`, `inline:`, a URL, a pipe, `-` (standard input), a
   path, a file name, `-write` and `mpr:` (a second output), `-fx`,
   `-script`, `-define`, `-set`, `-limit`, `-texture`, `-profile`.
2. **ImageMagick's own security policy.** Each draw gets a private work
   folder holding copies of the named pictures and the one output.
   ImageMagick runs with its configuration pointed at the shipped policy
   (`xlii/instrument_scripts/magick_policy.xml`, written for that folder),
   every `MAGICK_*` of the caller's dropped, a throwaway HOME, and
   `-limit` flags in argv: no delegate (no Ghostscript, no curl), no coder
   but the generators and png / jpeg / webp / gif, no path but the work
   folder, no `@file` anywhere; 8192 pixels a side, 256 MiB of memory,
   1 GiB of disk, 30 seconds, two threads. Before a draw, ImageMagick must
   list that policy as loaded AND refuse, by that policy, a picture placed
   just outside the work folder — or nothing runs. Each ImageMagick run is
   its own process group, killed whole on a timeout.

The output is checked by its header and size (8192 a side, 25 MP), then
published as a new file — never over an existing one or an input. The answer
is one line: the path, the size in pixels and in bytes. A picture is in the
owner's chat only once `send_file` delivered it.

ImageMagick 7 only (the `magick` entry point): a box with only `convert`
(ImageMagick 6, or GraphicsMagick's compatible wrapper) cannot run a
recipe's `( … )` stacks, and the card stays absent there. The `imagemagick`
card's fixed verbs (resize, crop, montage …) run on either.

`plan: false` — a new file drawn from a recipe is an act with a way back
(proposals/instruments.md P5.1).
