---
id: libreoffice
name: LibreOffice
style: instrument
description: Office suite — headless conversion between document formats (docx, odt, pdf, xlsx, csv, …)
categories: [documents, office, instrument]
effect: local-system
trust: subscription
risk: act
probe:
  binary: soffice
  desktop: libreoffice-writer
transport:
  kind: argv
actions:
  - id: convert
    description: Convert a document to another format into a folder
    risk: act
    argv: ["soffice", "--headless", "--convert-to", "${format}", "--outdir", "${outdir}", "${input}"]
    params:
      input: {required: true, kind: file, description: "Source document"}
      format: {required: true, description: "Target format, e.g. pdf, docx, odt, csv"}
      outdir: {required: true, kind: folder, description: "Existing folder to write into"}
---

# LibreOffice

`soffice --headless --convert-to` is the door; live documents over the UNO
bridge are a later card. Played through `plugin_call libreoffice convert` on a
subscribed desk (proposals/instruments.md P1).
