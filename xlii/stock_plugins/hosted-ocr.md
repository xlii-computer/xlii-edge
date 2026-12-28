---
id: hosted-ocr
name: Hosted OCR
style: instrument
description: The words in a picture, and where a page's tables, charts and titles sit — NVIDIA's hosted models (nemotron-ocr-v2, page elements) on the owner's free NVIDIA key; the picture goes to NVIDIA; free and rate-limited (about 40 a minute), for trial and evaluation, not production
categories: [documents, ocr, instrument]
effect: external-write
trust: subscription
risk: act
plan: false
auth_env_vars: [NVIDIA_API_KEY]
auth_vault: gig
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: set-key
    description: Store the NVIDIA API key (free at https://build.nvidia.com) in the vault — the slot the gigwork nvidia preset reads too (gig · NVIDIA_API_KEY); a closed form, the key never enters chat
    risk: act
    output: raw
    params:
      key: {required: true, secret: true, store: gig.NVIDIA_API_KEY, description: "Your NVIDIA API key (nvapi-…) from https://build.nvidia.com"}
  - id: read
    description: Read the words in a PNG or JPEG (a PDF page — the poppler card's page-png first); the text back, or written to a NEW .txt; the picture goes to NVIDIA
    risk: act
    untrusted_output: true
    output: raw
    timeout: 150
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.hosted_ai", "ocr", "--provider", "nvidia",
           "--file", "${file}", "--level", "${level}", "--output=${output}"]
    params:
      file: {required: true, kind: file, accept: [".png", ".jpg", ".jpeg"], description: "The picture to read (at most 10 MiB)"}
      level: {default: "paragraph", enum: ["word", "sentence", "paragraph"], description: "How the words are grouped"}
      output: {default: "", kind: dest, description: "A NEW .txt to write the text to — left out, the text comes back"}
  - id: layout
    description: Where a page's tables, charts, titles and paragraphs sit (counts back, the boxes to a NEW .json); the picture goes to NVIDIA
    risk: act
    output: raw
    timeout: 150
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.hosted_ai", "layout", "--provider", "nvidia",
           "--file", "${file}", "--output=${output}"]
    params:
      file: {required: true, kind: file, accept: [".png", ".jpg", ".jpeg"], description: "The page as a picture"}
      output: {default: "", kind: dest, description: "A NEW .json for the boxes — left out, the counts come back"}
---

# Hosted OCR

Reading text out of pictures on NVIDIA's hosted models, free on the owner's
NVIDIA key (`gig` · `NVIDIA_API_KEY`, the gigwork `nvidia` preset's — one key
for NVIDIA's chat models and the hosted cards). The local twin is the
`tesseract` card: nothing leaves the box there.

NVIDIA's build catalog is a free trial: rate limits (about 40 requests a
minute), for evaluation, not production (NVIDIA API Trial Terms of Service).
Its models are retired from time to time; a 404 from NVIDIA usually means the
model moved on. `xlii/instrument_scripts/hosted_ai.py`
