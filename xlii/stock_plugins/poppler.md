---
id: poppler
name: poppler
style: instrument
description: PDF tools from the command line — a page per PNG, the text with its layout, page count and metadata; writes new files beside an untouched input
categories: [pdf, documents, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  binary: [pdftoppm, pdftotext]
transport:
  kind: argv
  sniff: pdf
  limits: {dpi: 600}
actions:
  - id: pdf-to-images
    description: One PNG per page into a folder — page-<n>.png, the number zero-padded to the page count (page-1.png under ten pages, page-01.png from ten) — at the given resolution; the folder must hold no page-… yet
    risk: act
    output: interpret
    argv: ["pdftoppm", "-png", "-r", "${dpi}", "${input}", "${folder}/page"]
    params:
      input: {required: true, kind: file, description: "PDF file"}
      folder: {required: true, kind: folder, description: "Folder to write the pages into; it must exist and hold no page-… from an earlier run"}
      dpi: {default: "100", kind: number, description: "Resolution in dots per inch (at most 600)"}
  - id: pdf-to-text
    description: The text of the whole PDF with its layout kept, to a text file (a scanned page has none)
    risk: act
    output: interpret
    argv: ["pdftotext", "-layout", "${input}", "${output}"]
    params:
      input: {required: true, kind: file, description: "PDF file"}
      output: {required: true, kind: dest, description: "Text file to write — not the input; its folder must exist"}
  - id: page-count
    description: Pages, page size, producer and dates (pdfinfo) — shown to the owner; the seat gets the receipt (pypdf page-count answers a seat)
    risk: observe
    output: raw
    argv: ["pdfinfo", "${input}"]
    params:
      input: {required: true, kind: file, description: "PDF file"}
---

# poppler

A found program: the card binds when `pdftoppm` or `pdftotext` is on PATH.
`page-count` runs `pdfinfo`; on a box without it the scan lists the card as
present *without page-count* and that one action is refused by name — the
other two are untouched. The shipped `pypdf` card has a pure-Python
`page-count`, `metadata` and `extract-text` on every install; this card is
for rendering a page to an image, which pypdf cannot do, and for the layout
poppler keeps (proposals/instruments.md P4.1).

Every writer writes a NEW file beside an untouched input: the door refuses an
output that is the input (by file identity), one that already exists, a folder
that already holds a `page-…` from an earlier run, and a missing folder, before
anything runs. An input is read by its header — only a PDF reaches the program.
`dpi` is at most 600. Page files are numbered the way `pdftoppm` numbers them:
zero-padded to the page count.
