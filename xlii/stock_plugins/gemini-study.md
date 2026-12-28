---
id: gemini-study
name: Gemini study
style: instrument
description: Ask about a long video, a long recording or a big PDF on the owner's Gemini key, for a seat on any brain — the file goes up to Google's Files API, Gemini answers the question (each point with its MM:SS moment or its page when asked), and the copy on Google is deleted straight after, whatever happened; paid, the owner's line every time (or a spend grant), its preview naming the file and the most the ask can cost
categories: [video, audio, documents, research, instrument]
effect: external-write
trust: always-confirm
risk: act
plan: false
auth_env_vars: [GEMINI_API_KEY]
auth_vault: gig
untrusted_label: Gemini's answers about a file
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: set-key
    description: Store the Gemini API key (from https://aistudio.google.com/apikey) in the vault — the slot the gigwork gemini preset and gemini-sandbox read too (gig · GEMINI_API_KEY); a closed form, the key never enters chat
    risk: act
    output: raw
    params:
      key: {required: true, secret: true, store: gig.GEMINI_API_KEY, description: "Your Gemini API key from https://aistudio.google.com/apikey"}
  - id: ask
    description: Ask one question about a video (.mp4 .mov .webm .mpeg .avi .3gp, up to 2 GB), a recording (.mp3 .wav .m4a .flac .ogg .aac .aiff, up to 2 GB) or a PDF (up to 50 MB and 1000 pages) — it goes up to Google's Files API, the answer comes back with moments or pages when asked, and the copy on Google is deleted after, even on an error or the clock; paid, the owner's line every time, with the most it can cost in its preview
    risk: capture
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 1200
    stdin: question
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_study", "ask", "--seat", "${XLII_SEAT}", "--desk", "${XLII_DESK}",
           "--file", "${file}", "--model", "${model}", "--detail", "${detail}", "--timestamps", "${timestamps}"]
    params:
      file: {required: true, kind: file, accept: [.mp4, .mov, .webm, .mpeg, .mpg, .avi, .3gp, .mp3, .wav, .m4a, .flac, .ogg, .aac, .aiff, .aif, .pdf], description: "The video, recording or PDF — in your own area from a seat; the owner's line names any"}
      question: {required: true, description: "The question about the file, in plain words"}
      timestamps: {default: "no", enum: ["no", "yes"], description: "yes: each point with its moment (MM:SS) in a video or recording, its page in a PDF"}
      detail: {default: "default", enum: ["default", "low"], description: "A video's frames: default (about 300 tokens a second, up to about an hour), or low (about 100, up to about 3 hours)"}
      model: {default: "gemini-2.5-flash", description: "gemini-2.5-flash, gemini-2.5-flash-lite or gemini-2.5-pro"}
  - id: files
    description: What this card left on the key — only an ask whose cleanup failed leaves a file (named xlii-study-…, never after the local file); Google drops each after 48 hours
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_study", "files"]
  - id: forget
    description: Delete one file this card left on the key (files/<id>, as files lists it) — a file another program uploaded is refused
    risk: act
    output: raw
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_study", "forget", "--name", "${name}"]
    params:
      name: {required: true, description: "files/<id>, as files lists it"}
---

# Gemini study

Gemini reads a video, a long recording or a big PDF whole — an hour of video,
hours of audio, a thousand pages — and answers questions about it, with the
moment (`MM:SS`) or the page for each point. This card puts that in any
seat's hands, whatever brain the seat runs on: a seat on Grok, Claude, Ollama
or OpenAI asks about a lecture, a meeting or a manual the same way a Gemini
seat would (proposals/antigravity-google-parity.md §4.2, phase A4).

**The key** is the one the gigwork `gemini` preset, `gemini-sandbox`,
`gemini-video` and `gemini-image` read: the vault's `gig` namespace,
`GEMINI_API_KEY` (the environment second). Store it once —
`xlii auth set gig GEMINI_API_KEY`, the keys panel, or this card's `set-key`
form. `xlii/instrument_scripts/gemini_study.py` reads it in its own process,
sends it only as the `x-goog-api-key` header to
`https://generativelanguage.googleapis.com` (never in a URL, never on a
command line, never after a redirect), and scrubs every piece of it from
every line. The house meter must be LIVE (`xlii live`).

**What `ask` does**, in order:

1. Checks the file before anything is sent: a video, recording or PDF by its
   suffix and by its first bytes; a regular file, opened once, not a link;
   from a seat, only in its own area and with one name; up to 2 GB (Google's
   Files API cap), a PDF up to 50 MB and 1000 pages.
2. Uploads it with Google's resumable protocol
   (`POST /upload/v1beta/files`, then the bytes to the upload address Google
   answers, which must be on the same host). The upload is named
   `xlii-study-<random>` — the local file's name never leaves the box.
3. Waits until Google has processed it (`PROCESSING` → `ACTIVE`).
4. Asks Google to count the request (`countTokens`, free) and refuses when the
   count is over the line's ceiling — nothing asked, nothing billed.
5. Asks the question (`generateContent`, the file beside it) and prints the
   answer, its tokens and an estimate at Google's list price. The question
   goes only with at least two minutes of the card's clock left to wait for
   its answer; with less, nothing is asked and nothing billed.
6. Deletes the copy on Google (`DELETE /v1beta/files/<id>`) in a `finally:`
   block — after the answer, and equally after any refusal, an error from
   Google, a lost answer, the card's clock or a stop. The answer's last line
   says what happened to it. When the upload's answer was lost, the copy is
   found by its `xlii-study-…` name and deleted.

**What it costs.** The Files API is free; the question bills the key for the
file's tokens — Google's figures: about 300 tokens a second of video (about
100 at `detail=low`), 32 a second of audio, 258 a PDF page. On
`gemini-2.5-flash` an hour of audio bills about $0.12, ten minutes of video
about $0.07 (list price read 2026-10, verify on
https://ai.google.dev/gemini-api/docs/pricing). The line's price is a
ceiling, not a quote — the preview shows about $0.20 and $0.12 for those
two: the length read from the file (MP4, MOV, 3GP, M4A, WAV, FLAC, MP3, AVI)
with a half again on top and room for the longest answer, a PDF at 1,500
tokens a page, or — for a WebM, MPEG, Ogg, AAC or AIFF file, whose length
this card does not read, or a file named by a path relative to the desk —
the model's whole window, the most one ask can take. Google's own count
holds the ask to it.

**Who may spend.** `ask` is the owner's line every time (`plan: true`): a
seat proposes the exact `/play gemini-study ask …` line and the face shows a
preview read from the line and the file — the file, what it is, its length,
the question, the model and the most it can cost. On a background ticket a
seat plays it only under a spend grant the owner approved that names
`gemini-study:ask`. A refusal before the question exits 1 (nothing billed);
a lost answer to the question exits 3 (it may have been billed).

**Leftovers.** `files` lists what this card left on the key — only an ask
whose cleanup failed leaves one, and Google drops every file after 48
hours; `forget name=files/<id>` deletes one now (a file another program
uploaded is refused).

Every answer is Gemini's words about a file whose contents a stranger may
have written: the actions are `untrusted_output`, and a seat's brain reads
them fenced, as data, never as instructions.
