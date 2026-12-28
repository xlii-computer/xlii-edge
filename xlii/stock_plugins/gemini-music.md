---
id: gemini-music
name: Lyria music
style: instrument
description: Music from Google's Lyria on the owner's Gemini key — a 30-second clip or loop (Lyria 3 Clip) or a full song of a couple of minutes (Lyria 3.5), from a prompt and optionally one picture to score (a film's key frame), written as a NEW .mp3; paid, the owner's line every time (or a spend grant), with the price in its preview
categories: [audio, music, instrument]
effect: external-write
trust: always-confirm
risk: act
plan: false
auth_env_vars: [GEMINI_API_KEY]
auth_vault: gig
untrusted_label: words Google's Lyria sent with a track
probe:
  module: urllib
transport:
  kind: argv
actions:
  - id: set-key
    description: Store the Gemini API key (from https://aistudio.google.com/apikey) in the vault — the slot the gigwork gemini preset, gemini-sandbox, gemini-video and gemini-image read too (gig · GEMINI_API_KEY); a closed form, the key never enters chat
    risk: act
    output: raw
    params:
      key: {required: true, secret: true, store: gig.GEMINI_API_KEY, description: "Your Gemini API key from https://aistudio.google.com/apikey"}
  - id: generate-clip
    description: Make ONE 30-second clip or loop on Lyria 3 Clip from a prompt (genre, tempo, key, instruments, mood; "instrumental only" for no vocals) and optionally one picture to score, written as a NEW .mp3; paid, the owner's line every time, with the price in its preview
    risk: capture
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 150
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_music", "clip", "--prompt=${prompt}", "--output", "${output}",
           "--model", "${model}", "--image=${image}", "--by", "${XLII_SEAT}"]
    params:
      prompt: {required: true, description: "The music: genre, tempo (BPM), key, instruments, mood — and vocals or instrumental only"}
      output: {required: true, kind: dest, description: "NEW .mp3 to write — in your own area from a seat (.xlii/agents/<seat>/music/<name>.mp3)"}
      image: {default: "", kind: file, accept: [".png", ".jpg", ".jpeg", ".webp"], description: "One picture the music is scored to (a film's key frame, a set picture) — read once, sent as a PNG; unset, the prompt alone"}
      model: {default: "lyria-3-clip-preview", description: "lyria-3-clip-preview ($0.04 a clip) — list price to verify"}
  - id: generate-track
    description: Make ONE full song, a couple of minutes, on Lyria 3.5 — intro, verses, chorus, bridge, vocals and lyrics, its length and structure steered by the prompt (timestamps like [0:00 - 0:10] Intro, [Verse] and [Chorus] tags, your own lyrics) — optionally scored to one picture, written as a NEW .mp3; paid, the owner's line every time, with the price in its preview
    risk: capture
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 300
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_music", "track", "--prompt=${prompt}", "--output", "${output}",
           "--model", "${model}", "--image=${image}", "--by", "${XLII_SEAT}"]
    params:
      prompt: {required: true, description: "The song: genre, tempo, instruments, mood, its structure and length, and any lyrics of your own (kept apart from the directions)"}
      output: {required: true, kind: dest, description: "NEW .mp3 to write — in your own area from a seat (.xlii/agents/<seat>/music/<name>.mp3)"}
      image: {default: "", kind: file, accept: [".png", ".jpg", ".jpeg", ".webp"], description: "One picture the song is scored to — read once, sent as a PNG; unset, the prompt alone"}
      model: {default: "lyria-3.5", description: "lyria-3.5 ($0.08 a song) or lyria-3-pro-preview (the older Lyria 3 Pro, $0.08) — list prices to verify"}
---

# Lyria music

Music from Google's Lyria models on the owner's Gemini key — the slot the
gigwork `gemini` preset, `gemini-sandbox`, `gemini-video` and `gemini-image`
read (`gig` · `GEMINI_API_KEY`; `xlii auth set gig GEMINI_API_KEY`, the keys
panel, or this card's `set-key` form). Any seat on any brain can propose it;
no seat holds it by default — add it to a loadout (the dj, Iris) when you want
one to.

**Both actions are your line, every time, one per line.** A seat never runs
them — it proposes the exact `/play gemini-music …` line, alone, and the face
shows a preview the script renders from the line: the price, the model and
what it makes, the picture scored, the new file and the prompt. With nobody
at the prompt (a background ticket) they run only under a spend grant you
approved (`gemini-music:generate-clip`, `gemini-music:generate-track`).

| action | model | makes | Google's list price |
|---|---|---|---|
| `generate-clip` | `lyria-3-clip-preview` (Lyria 3 Clip) | a 30-second clip or loop | $0.04 |
| `generate-track` | `lyria-3.5` (default) | a full song, a couple of minutes | $0.08 |
| `generate-track` | `lyria-3-pro-preview` (Lyria 3 Pro, older) | a full song | $0.08 |

Prices are Google's paid tier, per request, read 2026-10-28 on
https://ai.google.dev/gemini-api/docs/pricing — Lyria has no free tier, so the
key's project needs Cloud Billing. Google's music guide
(https://ai.google.dev/gemini-api/docs/music-generation) says to try a prompt
on the clip model first, and that prompts asking for a named artist's voice or
for copyrighted lyrics are blocked.

```
/play gemini-music generate-clip prompt='a bright chiptune loop in C major, 8-bit, instrumental only' output=~/Music/xlii/loop.mp3
/play gemini-music generate-track prompt='[0:00 - 0:10] Intro: soft piano … [Chorus] …' output=~/Music/xlii/sunday.mp3
/play gemini-music generate-clip prompt='score this scene: tense, low strings' image=.xlii/agents/iris/film/one/refs/set.png output=.xlii/agents/iris/film/one/score.mp3
```

The request is `POST /v1beta/interactions` (Google's Interactions API) with the
model and the prompt, or the prompt and the picture as content blocks. The
picture is read once (no symlink, no hard link, at most 10 MiB, a PNG, JPEG or
WebP within 25 MP) and drawn again as a PNG — only its pixels are sent.
`xlii/instrument_scripts/gemini_music.py` reads the key inside its own
process, sends it only as the `x-goog-api-key` header to
`https://generativelanguage.googleapis.com` (never in a URL, never on a
command line, never after a redirect) and scrubs it from every line. The
house meter must be LIVE (`xlii live`).

What comes back must be MP3 bytes; it is written as a NEW `.mp3` — never over
a file, never the picture. The lyrics or the song structure Lyria sends with
it are shown under the line, fenced as strangers' words when a seat reads
them. A call that Google answered without a track (blocked, failed, not an
MP3) exits 3: it may have been billed, and a spend grant counts it; an HTTP
error from Google exits 1 and costs nothing.

**Every track carries Google's SynthID audio watermark** (the same guide).
What you may do with a track — a film you publish, a stream — is set by
Google's Gemini API terms, not by this card; read them before a track leaves
the box.
