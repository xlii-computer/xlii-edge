---
id: tesseract
name: Tesseract OCR
style: instrument
description: Text out of an image (OCR) from the command line; reads only, writes nothing
categories: [images, documents, instrument]
effect: local-system
trust: subscription
risk: observe
plan: false
probe:
  binary: tesseract
transport:
  kind: argv
  sniff: raster
actions:
  - id: image-to-text
    description: The text in an image, in the given language (list-langs says which are installed) — shown to the owner; the seat gets the receipt
    risk: observe
    output: raw
    argv: ["tesseract", "${input}", "-", "-l", "${lang}"]
    params:
      input: {required: true, kind: file, description: "Image file (png, jpeg, tiff)"}
      lang: {default: "eng", description: "A language pack name from list-langs, e.g. eng"}
  - id: list-langs
    description: The language packs installed on this box
    risk: observe
    output: interpret
    argv: ["tesseract", "--list-langs"]
---

# Tesseract OCR

A found program: the card binds when `tesseract` is on PATH. Both actions
only read: the text comes back on stdout, nothing is written. An input is read
by its header — only a raster image reaches the program. A language the
box lacks is the program's own one-line refusal; `list-langs` is the check
(installing a pack is the owner's, e.g. the `tesseract-ocr-<lang>` package).
Scanned pages: `poppler pdf-to-images` first, then this on each page
(proposals/instruments.md P4.1).
