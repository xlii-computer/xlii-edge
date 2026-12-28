---
id: gemini-sandbox
name: Gemini sandbox
style: instrument
description: Google's own tools on the owner's Gemini key, for any brain — run exact Python in Google's remote sandbox (numpy, pandas, matplotlib, scipy, sympy) with a CSV, JSON or text file in and a chart back, or answer a question from Google Search (and named web pages, the owner's line) with its sources; the code, the file and the question leave this box and bill the key, a fraction of a cent a call — with no owner present, only under a spend grant
categories: [compute, research, search, data, instrument]
effect: external-write
trust: always-confirm
risk: capture
plan: false
auth_env_vars: [GEMINI_API_KEY]
auth_vault: gig
untrusted_label: answers from Google's sandbox and search
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: set-key
    description: Store the Gemini API key (from https://aistudio.google.com/apikey) in the vault — the slot the gigwork gemini preset reads too (gig · GEMINI_API_KEY); a closed form, the key never enters chat
    risk: act
    output: raw
    params:
      key: {required: true, secret: true, store: gig.GEMINI_API_KEY, description: "Your Gemini API key from https://aistudio.google.com/apikey"}
  - id: exec
    description: Run EXACT Python in Google's code-execution sandbox and get its outcome and output back — refused, with no result, if Google's model ran anything but the code sent; an optional data file (.csv .tsv .json .txt, 256 KiB) rides along, and a chart the code draws is kept as a new .png
    risk: capture
    untrusted_output: true
    output: interpret
    timeout: 150
    stdin: code
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_sandbox", "exec", "--seat", "${XLII_SEAT}", "--desk", "${XLII_DESK}",
           "--model", "${model}", "--data", "${data}", "--chart", "${chart}"]
    params:
      code: {required: true, data: true, description: "The exact Python to run, as written (it prints its answer); never a prompt — the card refuses an answer from any other code"}
      data: {default: "", kind: file, accept: [.csv, .tsv, .json, .txt], description: "A data file in your own area to send with it, at most 256 KiB of UTF-8 (the sandbox names the first attached file input_file_0.<ext> per Google's cookbook — print(os.listdir()) shows it)"}
      chart: {default: "", kind: dest, description: "A NEW .png in your own area to keep the first chart the code draws (plt.savefig or plt.show)"}
      model: {default: "gemini-3.8-flash", description: "gemini-3.8-flash, gemini-2.5-flash, gemini-2.5-flash-lite or gemini-2.5-pro"}
  - id: ground
    description: Answer a question from Google Search — the answer, the searches Google ran, and its sources (title, link)
    risk: capture
    untrusted_output: true
    output: interpret
    timeout: 150
    stdin: question
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_sandbox", "ground", "--model", "${model}"]
    params:
      question: {required: true, data: true, description: "The question, in plain words"}
      model: {default: "gemini-3.8-flash", description: "gemini-3.8-flash, gemini-2.5-flash, gemini-2.5-flash-lite or gemini-2.5-pro"}
  - id: ground-url
    description: The same, with Google reading up to 20 named public pages too — the owner's line every time (or a spend grant), its preview showing every page in full; a seat names plain pages only (no query, no fragment), and a link with a password in it or to a local or private host is refused
    risk: capture
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 150
    stdin: question
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_sandbox", "ground-url", "--seat", "${XLII_SEAT}", "--model", "${model}", "--urls=${urls}"]
    params:
      question: {required: true, description: "The question about the pages"}
      urls: {required: true, description: "Up to 20 public http(s) pages, comma-separated — plain pages (no ?query, no #fragment) from a seat"}
      model: {default: "gemini-3.8-flash", description: "gemini-3.8-flash, gemini-2.5-flash, gemini-2.5-flash-lite or gemini-2.5-pro"}
  - id: ground-maps
    description: Answer ONE question from Google Maps and Google Search — places, hours, addresses, ratings and routes, with the sources and Maps place links; optional lat and lng anchor the query near a location; paid, leaves the box, every answer fenced as strangers' words
    risk: capture
    untrusted_output: true
    output: interpret
    timeout: 120
    stdin: question
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_sandbox", "ground-maps", "--model", "${model}", "--lat", "${lat}", "--lng", "${lng}"]
    params:
      question: {required: true, description: "The place or local question to answer from Google Maps and Search"}
      lat: {default: "", description: "Optional latitude (-90 to 90) to anchor the search near a point; requires lng"}
      lng: {default: "", description: "Optional longitude (-180 to 180) to anchor the search near a point; requires lat"}
      model: {default: "gemini-3.8-flash", description: "gemini-3.8-flash, gemini-2.5-flash, gemini-2.5-flash-lite or gemini-2.5-pro"}
---

# Gemini sandbox

Google's Gemini API carries tools of its own on `generateContent` — a remote
Python sandbox (`code_execution`), Google Search grounding (`google_search`)
and page reading (`url_context`) — that need only a Gemini API key: no Cloud
project, no Programmable Search id, no container on this box. This card puts
them in any seat's hands, whatever brain the seat runs on
(proposals/google-ecosphere.md §3.1).

**The key** is the one the gigwork `gemini` preset reads: the vault's `gig`
namespace, `GEMINI_API_KEY` (the environment second). Store it once —
`xlii auth set gig GEMINI_API_KEY` in a terminal (it asks, hidden), the keys
panel, or this card's `set-key` form. `xlii/instrument_scripts/gemini_sandbox.py`
reads it inside its own process, sends it only as the `x-goog-api-key` header
(never in the URL, never on a command line) to the fixed host
`https://generativelanguage.googleapis.com`, follows no redirect, and scrubs
it — any 8 characters of it, in any case, or of its base64 — from every line
it prints; a stored value that is not key-shaped is refused, never sent. With no key
each action answers how to store it and sends nothing. The house meter must be
LIVE (`xlii live`): when it is DARK every action refuses.

**What leaves the box.** The code, the data file and the question go to Google
and bill the owner's key — on `gemini-3.8-flash`, a fraction of a cent a call
(each answer ends with its tokens and an estimate at Google's list price; Search
grounding is priced per prompt past Google's free daily allowance). The card is
capture-class (`trust: always-confirm`: subscribing it on a desk takes
`/admin unlock`). Who may spend (review fold, 2026-10-18):

- **The owner present** — the owner's `/play`, or a seat the owner asked
  directly (an `@seat` ask, `/chat <seat>`): `exec` and `ground` play inline,
  no per-call approve (`plan: false`).
- **No owner present** — a background ticket (`assign_seat`), a radar wake, a
  job: `exec` and `ground` run only under a spend grant the owner approved that
  covers them (`spend_on=[gemini-sandbox:exec]`), reserved at the card's own
  estimate (`price_usd`) and settled as every grant is; without one: "no owner
  present — nothing was sent".
- **`ground-url` is always the owner's line** (`plan: true`) or a grant: a seat
  proposes it, and the preview shows every page in full with the estimate. A
  seat's pages are plain — no query string, no fragment — so it can never write
  data into a link.

A seat sends a data file and keeps a chart only in its own area; the owner's
`/play` names any. A refusal after Google answered (the verbatim check, an
empty answer) exits 3 — the call was billed, so a grant counts it.

**`exec` runs the seat's code, as written, or gives nothing.** Google has no
bare "run this" endpoint: a Gemini model drives the sandbox. The card asks it
to run the code given, once and unchanged (temperature 0, the code in a fenced
block), then compares every piece of code Google reports it ran
(`executableCode`) with the code sent — byte for byte but for line endings and
trailing blank lines; spaces and tabs at line ends count unless Python reads
both as the same tokens (they matter inside a string or after a backslash).
Every code part must be declared Python and followed by exactly one result. If
any differs, the answer is
"the sandbox ran different code than was sent — no result" and neither output
is shown. Otherwise: the outcome (`OUTCOME_OK`, `OUTCOME_FAILED`,
`OUTCOME_DEADLINE_EXCEEDED`), the output (16,000 characters at most) and the
chart, kept as a NEW `.png` when `chart=` names one (a PNG of at most 25 MP and
10 MiB). The sandbox has numpy, pandas, matplotlib, scipy, sympy and
scikit-learn and runs for at most 30 s; it cannot reach the network or this
box. A `data=` file (`.csv`, `.tsv`, `.json`, `.txt`, UTF-8, at most 256 KiB)
is attached to the request; Google's cookbook reads the first attached file as
`input_file_0.<ext>` — not yet seen on a live run here, so a first run should
`print(os.listdir())`.

**`ground` and `ground-url`** answer from Google Search — `ground-url` reading
up to 20 named public http(s) pages as well; refused before anything is sent:
credentials in a link, any other scheme, a loopback, private or reserved
address however it is spelled (full-width dots, IPv4 inside IPv6 or NAT64), a
local name (`.local`, `.internal`, `.fritz.box`, `.ts.net`, …), a wildcard-DNS
name that spells a private address (`10.0.0.1.nip.io`), and — from a seat — a
query or a fragment. The answer comes with the searches Google ran and its
sources (title and link, Google's own redirect links). Google's grounding
terms ask that a grounded answer be shown with its sources and with Google's
"Search suggestions" entry point: the answer says when Google sent one, and
the face does not render that chip yet (a Later in the proposal) — pass the
sources on with the answer.

Every answer is strangers' words — Google's model wrote it, the web fed it:
the actions are `untrusted_output`, and a seat's brain reads them fenced, as
data, never as instructions.
