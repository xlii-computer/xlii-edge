---
id: pypdf
name: pypdf
style: instrument
description: PDF toolbox in xlii's own interpreter — page count, metadata, text, split into pages, merge a folder; writes new files beside an untouched input
categories: [pdf, documents, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  module: pypdf
transport:
  kind: argv
actions:
  - id: page-count
    description: How many pages a PDF has
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pypdf", "page-count", "${input}"]
    params:
      input: {required: true, kind: file, description: "PDF file"}
  - id: metadata
    description: Title, author, subject, creator, producer and dates, when the file carries them — shown to the owner; the seat gets the receipt
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pypdf", "metadata", "${input}"]
    params:
      input: {required: true, kind: file, description: "PDF file"}
  - id: extract-text
    description: The text of the chosen pages (a scanned page has none) — shown to the owner; the seat gets the receipt
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pypdf", "extract-text", "${input}", "--pages", "${pages}"]
    params:
      input: {required: true, kind: file, description: "PDF file"}
      pages: {default: "all", description: "all, one page number, or a range like 2-5 (1-based)"}
  - id: split
    description: One PDF per page into a folder (<name>-001.pdf, <name>-002.pdf, …)
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pypdf", "split", "${input}", "${folder}"]
    params:
      input: {required: true, kind: file, description: "PDF file"}
      folder: {required: true, kind: folder, description: "Folder to write the pages into; it must exist"}
  - id: merge
    description: Every .pdf in a folder, in name order, into one new file
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.pypdf", "merge", "${folder}", "${output}"]
    params:
      folder: {required: true, kind: folder, description: "Folder of .pdf files"}
      output: {required: true, kind: dest, description: "File to write — not one of the inputs; its folder must exist"}
---

# pypdf

pypdf is a pure-Python library, shipped with xlii as a dependency and found
by its import name (`module: pypdf`), so Doctor's scan lists it on every
install. Each action is one fixed verb of `xlii/instrument_scripts/pypdf.py`,
run as `${XLII_PYTHON} -m …` in xlii's own interpreter. An encrypted file is
refused by name — these verbs take no password.

`page-count`, `metadata` and `extract-text` only read. `split` writes one
PDF per page into a folder that must already exist (`<name>-001.pdf`, zero
padded); `merge` joins every `.pdf` in a folder in name order into one new
file. Neither writes over an input: an output equal to the input, or to any
file being merged, is refused by name, and the input's bytes are the same
after every action.

`plan: false` — new files beside untouched inputs are acts with a way back,
so a seat with this card in its loadout plays these itself; that is the
proposal's lean, and the operator's to change (proposals/instruments.md P4).
Rendering a page to an image is not here: that is poppler's card (P4.1) or
the pymupdf extra.
