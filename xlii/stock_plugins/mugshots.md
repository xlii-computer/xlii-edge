---
id: mugshots
name: Mugshots
style: instrument
description: Seat faces from mugshots.bot — the 100 bots (or animals) a name rolls, one as a new PNG for a seat's look, or the numbered sheet; keyless, version-pinned, drawn the same every time
categories: [images, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  module: urllib
transport:
  kind: argv
  limits: {index: 99, size: 2048, width: 4096, cols: 10}
actions:
  - id: lineup
    description: The 100 subjects a name rolls — booking, alias, role and look — to pick a face by its booking
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.mugshots", "lineup", "${name}", "--pack", "${pack}"]
    params:
      name: {required: true, description: "Roll name, A-Z and 0-9, up to 12 (the seat's name is the usual roll: SARAH)"}
      pack: {default: "bots", description: "bots or animals"}
  - id: portrait
    description: One subject as a NEW file — .png for a seat's look (drawn from the SVG on this box) or .svg
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.mugshots", "portrait", "${name}", "${index}", "${output}",
           "--booking", "${booking}", "--size", "${size}", "--pack", "${pack}", "--ink", "${ink}", "--fill", "${fill}", "--pal", "${pal}", "--bg", "${bg}"]
    params:
      name: {required: true, description: "Roll name, A-Z and 0-9, up to 12"}
      booking: {default: "none", description: "The booking under the face on the sheet — 8, SAR-0008 or SAR-0008-3152 (counts from 1)"}
      index: {default: "-1", kind: number, description: "Or the API's index, 0 to 99 (booking 8 is index 7); -1 when booking names the face"}
      output: {required: true, kind: dest, description: "New .png (or .svg) to write; its folder must exist"}
      size: {default: "512", kind: number, description: "Side in pixels, 64 to 2048"}
      pack: {default: "bots", description: "bots or animals"}
      ink: {default: "chalk", description: "ink, chalk, blueprint, sodium or paper"}
      fill: {default: "sticker", description: "sticker or outline"}
      pal: {default: "candy", description: "candy, ocean, retro or pastel"}
      bg: {default: "none", description: "none (the subject's own backdrop), transparent, paper, chalk, light, ink, blueprint or sodium"}
  - id: sheet
    description: A lineup of picked faces (five recommended, a range, or all 100) on one NEW numbered sheet (.png or .svg) for the owner to choose from
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.mugshots", "sheet", "${name}", "${output}",
           "--bookings", "${bookings}", "--cols", "${cols}", "--width", "${width}", "--pack", "${pack}", "--ink", "${ink}", "--fill", "${fill}", "--pal", "${pal}", "--bg", "${bg}"]
    params:
      name: {required: true, description: "Roll name, A-Z and 0-9, up to 12"}
      output: {required: true, kind: dest, description: "New .png (or .svg) to write; its folder must exist"}
      bookings: {default: "1-5", description: "Which faces — 8,14,27,41,63 (a lineup of five), 1-10, or 1-100 for the whole roll"}
      cols: {default: "5", kind: number, description: "Faces across, 1 to 10 (10 for the whole roll)"}
      width: {default: "1000", kind: number, description: "Sheet width in pixels, 64 to 4096; the height follows"}
      pack: {default: "bots", description: "bots or animals"}
      ink: {default: "chalk", description: "ink, chalk, blueprint, sodium or paper"}
      fill: {default: "sticker", description: "sticker or outline"}
      pal: {default: "candy", description: "candy, ocean, retro or pastel"}
      bg: {default: "none", description: "none, transparent, paper, chalk, light, ink, blueprint or sodium"}
---

# Mugshots

[mugshots.bot](https://mugshots.bot) is the owner's bot-mugshot generator: a
name rolls the same 100 subjects every time — each with a booking number, an
alias, a role and a rap sheet — as bots, or with `pack: animals` as animals
(`ANI-` bookings). Its public API (`https://mugshots.bot/api`, spec at
`/api/openapi.yaml`) is keyless and read-only, and its generator contract
`v=1` is frozen: the same recipe draws the same picture byte for byte, so a
seat's face can always be drawn again.

Each action is one fixed verb of `xlii/instrument_scripts/mugshots.py`, run in
xlii's own interpreter. Every request is pinned to this host and `v=1`,
carries xlii's own `X-Client-Id`, and is refused if the answer is not
version 1 or redirects anywhere but `https://mugshots.bot`. The SVG is never
passed on as served: it is checked against an allow-list (the plain shapes a
mugshot is drawn with, their presentation attributes, `url(#…)` inside the
file — no style, script, image, link, comment or declaration but UTF-8) and
what is written or drawn is xlii's own serialization of that checked tree.

A seat's look takes raster images, so a `.png` output is drawn from it by the
first renderer on the box — `rsvg-convert`, `inkscape`, `magick` or `convert`
— under a throwaway HOME, within 25 MP, inside the door's time; with none,
write the `.svg` (or install `librsvg2-bin`).

Like every instrument script, a verb writes one NEW file and never over an
existing one, and answers in one line that ends with the recipe
(`mugshots.bot v1 name=SARAH i=7 size=512 pack=bots ink=chalk …`) — keep it
with the face, it is how the picture is drawn again.

The usual road for a seat's face: `lineup` the seat's name to read the 100,
recommend five that fit the seat and `sheet` just those (`bookings=8,14,27,41,63`
— one row, each face big enough to judge in the chat; the whole roll on one
picture, `bookings=1-100 cols=10`, is too small for that), take the booking
printed under the face they pick
(`8`, `SAR-0008` or `SAR-0008-3152` — bookings count from 1, the API's index
from 0, so `booking` is the safe way to say it), `portrait` it as a `.png`,
then `propose_look(seat, icon, path)` — the owner's approve sets it.

`plan: false` — a new file from a public, read-only API is an act with a way
back, so a seat with this card plays it itself. The site's terms are the
owner's (mugshots.bot TERMS.md); this card fetches pictures for this desk only.
