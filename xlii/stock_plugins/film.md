---
id: film
name: Film desk
style: instrument
description: The film task's desk work — copy the owner's track (or, for a film with no track, none) beside the cut list in the house's film folder, show the cut list with the render each segment needs, check scribe's scenes against it into scenes.json, check before any render that nothing changed and the film's names are free, stage the kept takes for the stitch, and write the receipt line once it is made; every file it decides by is pinned by its sha256; spends nothing
categories: [video, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  module: json
transport:
  kind: argv
actions:
  - id: gather
    description: Copy the owner's track into the house's film folder (.xlii/agents/house/film/<name>/audio/) as a NEW file, check the cut list there, make Iris's production folder; answers the pin of the cut list and the track (their sha256). With no track, the cut list must be a length's even split and the pin says track:none
    risk: act
    output: raw
    timeout: 300
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "gather", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--track=${track}", "--cuts=${cuts}"]
    params:
      name: {required: true, description: "The film's name: .xlii/agents/house/film/<name>/ and .xlii/agents/iris/film/<name>/ on this desk"}
      track: {default: "", kind: file, accept: [".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma", ".aif", ".aiff", ".mp4", ".m4v", ".mkv", ".webm", ".mov", ".avi"], description: "The owner's track — the film is cut to it and laid over it; left out for a film with no track (each take keeps its own sound)"}
      cuts: {required: true, kind: file, accept: [".json"], description: "The cut list the cutlist card wrote in the house's film folder"}
  - id: cuts
    description: The cut list as the owner approves it — each segment's start and end and the whole-second render that covers it on the film's engine, the estimate for one take of every scene, and how many refs a scene may name; refused if the cut list changed since gather pinned it, or holds a segment longer than the engine's longest render
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "cuts", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--pin", "${pin}", "--engine", "${engine}", "--model", "${model}"]
    params:
      name: {required: true, description: "The film's name"}
      pin: {required: true, description: "What gather answered: cuts:<sha256>,track:<sha256> (track:none for a film with no track)"}
      engine: {default: "grok-video", enum: ["grok-video", "gemini-video"], description: "The renderer: grok-video (grok-imagine) or gemini-video (Veo)"}
      model: {default: "", description: "The render model, the engine's default when left out (its longest render caps a segment's)"}
  - id: scenes
    description: Check scribe's scenes (JSON, one per cut, read on stdin) against the pinned cut list — in order, the cut's start, end and render length exactly, a prompt, refs named refs/<name>.png — and write them to scenes.json in the house's film folder; answers its sha256
    risk: act
    output: raw
    stdin: reply
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "scenes", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--pin", "${pin}", "--engine", "${engine}", "--model", "${model}"]
    params:
      name: {required: true, description: "The film's name"}
      pin: {required: true, description: "What gather answered"}
      engine: {default: "grok-video", enum: ["grok-video", "gemini-video"], description: "The renderer: grok-video (grok-imagine) or gemini-video (Veo)"}
      model: {default: "", description: "The render model, the engine's default when left out"}
      reply: {required: true, data: true, description: "Scribe's answer, as it came: on stdin, parsed as JSON and nothing else"}
  - id: check
    description: Before any render — the cut list, the track and the scenes still the ones checked, Iris's folder sane, film.mp4 and stitch/ not there yet; shows the scenes and which reference pictures are there
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "check", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--pin", "${pin}", "--scenes", "${scenes}"]
    params:
      name: {required: true, description: "The film's name"}
      pin: {required: true, description: "What gather answered"}
      scenes: {required: true, description: "The sha256 the scenes step answered"}
  - id: stage
    description: The kept takes in order as takes.json in the house's film folder, and the pinned cut list, track and takes copied into the production folder's stitch/ for the stitch; answers the staged track's path, or clips for a film with no track (the stitch keeps each take's own sound)
    risk: act
    output: raw
    timeout: 300
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "stage", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--pin", "${pin}", "--takes=${takes}", "--scenes=${scenes}"]
    params:
      name: {required: true, description: "The film's name"}
      pin: {required: true, description: "What gather answered"}
      takes: {required: true, description: "The request ids of the rendered scenes in order, as JSON (the film task's each block answers it)"}
      scenes: {default: "", description: "The sha256 the scenes step answered: which scenes are renders and which takes were made here (left out: every scene is a render)"}
  - id: local
    description: The takes nothing renders, made before anything is paid — an owner's clip copied as its scene's take, a still or a title made into a one-second clip (ffmpeg) — each a NEW file in takes/; answers every take's path on the desk, or local takes:none
    risk: act
    output: raw
    timeout: 600
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "local", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--scenes", "${scenes}"]
    params:
      name: {required: true, description: "The film's name"}
      scenes: {required: true, description: "The sha256 the scenes step answered"}
  - id: canon
    description: The owner's reference pictures — each picture in the folder copied into Iris's refs/ as a NEW file named by its file name (its type read from its bytes); anything else skipped and named; answers the names scribe writes the scenes with, or canon:none when no folder was given
    risk: act
    output: raw
    timeout: 300
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "canon", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--canon=${canon}", "--footage=${footage}"]
    params:
      name: {required: true, description: "The film's name"}
      canon: {default: "", kind: folder, description: "The owner's folder of material: pictures of the cast and places (into refs/) and clips (.mp4, .mov, .m4v, into footage/); left out when there is none"}
      footage: {default: "", kind: folder, description: "The footage driver's folder of the owner's clips (into footage/); left out when the film is not cut from footage"}
  - id: missing
    description: The reference pictures the checked scenes name that are not in Iris's folder — the only ones the film job asks her to draw; answers draw:<names> or draw:none
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "missing", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--scenes", "${scenes}"]
    params:
      name: {required: true, description: "The film's name"}
      scenes: {required: true, description: "The sha256 the scenes step answered"}
  - id: captions
    description: The captions the film would carry, shown word for word before any is put on (productions P5) — from the narration script (captions=script, timed as its cut list was) or the owner's subtitle file (subtitles=, .srt or .vtt); answers ready with the SubRip text and its sha256, or none when the film asked for none; writes nothing
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "captions", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--pin", "${pin}", "--captions=${captions}", "--subtitles=${subtitles}", "--script=${script}"]
    params:
      name: {required: true, description: "The film's name"}
      pin: {required: true, description: "What gather answered"}
      captions: {default: "", enum: ["", "script"], description: "script: captions from the film's narration script; left out with no subtitles: no captions"}
      subtitles: {default: "", kind: file, accept: [".srt", ".vtt"], description: "The owner's subtitle file (.srt or .vtt), every caption inside the film's length"}
      script: {default: "", kind: file, accept: [".txt", ".md"], description: "The film's narration script (the one its cut list was read from), for captions=script"}
  - id: caption
    description: Put the approved captions on the film — the captions step's answer, as the owner said yes to it, on stdin; its sha256 checked, written as stitch/captions.srt and laid on film.mp4 as a text track in a NEW film-captioned.mp4 (picture and sound copied, never re-encoded), then read back from the file and refused, the file set aside, unless it says what was approved
    risk: act
    output: raw
    timeout: 300
    stdin: approved
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "caption", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--pin", "${pin}"]
    params:
      name: {required: true, description: "The film's name"}
      pin: {required: true, description: "What gather answered"}
      approved: {required: true, data: true, description: "The captions step's answer as the owner approved it: on stdin, its sha256 checked"}
  - id: engines
    description: Every render engine a film can name — grok-video and gemini-video with their default model, scene lengths and price, and Meta's Muse Video shown as unavailable (a preview with no public API), with where that was checked
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "engines"]
  - id: receipt
    description: The production's last line, after the stitch — the film's path and length, the scenes, the rerolls, and what the renders spent at list price, read from the folders; refused by name when there is no film
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.film", "receipt", "--desk", "${XLII_DESK}", "--name", "${name}",
           "--pin", "${pin}"]
    params:
      name: {required: true, description: "The film's name"}
      pin: {required: true, description: "What gather answered"}
---

# Film desk

The desk work of the film task (`/tasks --durable film`, proposals/grok-film.md
G3), as one card the durable job plays as the house. Nothing here spends or
reaches the network.

**Two folders.** What the job decides by lives in the house's film folder,
`.xlii/agents/house/film/<name>/`: the cut list (the cutlist card writes it
there), a copy of the owner's track, scribe's scenes once checked, the kept
takes. Iris's production folder, `.xlii/agents/iris/film/<name>/` (the one the
`grok-video` and `gemini-video` cards pin), holds her reference pictures, the renders, the film,
and `stitch/` — the copies the stitch reads.

**Pinned, not trusted.** A seat with write hands can write the desk's `.xlii`,
so no file is trusted for where it is: `gather` answers the sha256 of the cut
list and the track, `scenes` the sha256 of `scenes.json`, and every later verb
checks them and refuses a file that changed since, by name. The film task's
each block reads `scenes.json` with the same pin.

- **`gather`** copies the track into the house's `audio/` (a NEW file; the same
  bytes already there are kept), checks the cut list, makes Iris's folder.
- **`cuts`** shows the cut list: each segment and the render that covers it on
  the film's `engine` and `model` — the shortest length the model takes that
  covers the segment, rounded up to whole seconds (grok-imagine 6 to 15; Veo 3
  8 only, Veo 2 5 to 8, Veo 3.1 4, 6 or 8; the stitch cuts the take to its
  segment) — and how many refs a scene may name. A segment longer than the
  engine's longest render is refused (a cut list made for another engine).
- **`scenes`** reads scribe's answer **on stdin** — its param is `data: true`,
  declared by the script too (`DATA_PARAMS`), so a durable job hands it over
  without asking — parses it as JSON and nothing else, and checks every scene
  against the cut list by name: one per cut, in order, the cut's start, end and
  render length exactly, a prompt (4000 characters at most), refs named
  `refs/<name>.png|jpg|jpeg|webp` — on grok-imagine with room for the scene
  before's last frame (one of its references), on Veo up to the model's
  reference pictures (the last frame leads the scene in as its first frame);
  `scenes.json` records the engine and the model, and each scene's `length`
  (its end less its start) — the film's `last-frame at=`, so the frame that
  leads the next scene in is the one the stitch shows last.
- **`check`** runs before any render is asked: the pins hold, Iris's folder is
  a real folder with plain `refs/` and `renders/`, and `film.mp4` and `stitch/`
  are not there yet (a film planted early is refused before anything is paid).
  It shows the scenes and which pictures are there.
- **`stage`** writes the kept takes to `takes.json` and copies the pinned cut
  list, track and takes into `stitch/` (an earlier file there is set aside,
  never written over) — the stitch reads only inside Iris's folder.
- **`canon`** (productions P1) copies the owner's reference pictures — a
  folder of the cast and the places — into Iris's `refs/`, each as a new file
  named by its file name (`Sample Cast.JPG` → `refs/Sample-Cast.jpg`, the type
  read from the bytes). Not a picture, a link or over 20 MiB is skipped and
  named; at most 40. Its answer lists the names, and scribe writes the scenes
  with them.
- **`canon`** also takes clips (productions P4): an `.mp4`, `.mov` or `.m4v`
  in the canon folder — or in the footage driver's `footage=` folder — is
  copied into `footage/` by its file name, a scene of its own.
- **`local`** (productions P4) makes the takes nothing renders, before any
  render is asked: a `footage` scene's clip copied to `takes/scene-<n>.<ext>`,
  a `still` (a picture from `refs/` or `footage/`) or a `title` (its text drawn
  white on black) made into a one-second clip that the stitch holds for the
  scene. Its answer names every take's path, so the face lays each on the tape.
  `scenes.json` keeps the scenes' kinds and a `renders` list — the generated
  scenes only — which is all the film's render loop walks; `stage --scenes`
  puts every take in its scene's place.
- **`missing`** lists the refs the checked scenes name that are not in the
  folder as a picture — the only ones Iris is asked to draw. A canon picture
  is never drawn over.
- **`receipt`** is the job's last line, after the stitch (productions P3):
  `film <name> done — 3 scenes · 1 reroll · 4 renders ≈ $3.12 at list price ·
  30.000 s — .xlii/agents/iris/film/<name>/film.mp4`. Everything in it is read
  from the folders: the kept takes, every render record (an earlier record set
  aside is not a second render; a start that may have been sent unrecorded is
  counted apart), each render's list price on the film's engine. No film there
  and the step fails by name, with the path. The face lays that line on the
  tape when the job finishes, with the film's own file card.
- **`captions`** and **`caption`** (productions P5) put text on the picture,
  only when the film asked for it at intake. `captions=script` captions the
  narration script, each sentence shown while it is said (timed as the cut
  list was; a long sentence in pieces of two lines); `subtitles=<file.srt>`
  is the owner's own file. `captions` writes nothing and shows every caption
  word for word with its sha256; `caption` takes exactly that answer back on
  the owner's yes, checks the sha256, and lays the text on `film.mp4` as a
  text track in a new `film-captioned.mp4`. The picture and the sound are
  copied, so the captioned film is as long as the plain one. The track is
  read back and must match what was approved, cue for cue. No caption is
  made from words the owner did not see.

**Directing on Muse** (productions P6). scribe, who writes the scenes, runs
on `gig:meta-muse` (Muse Spark, the `META_MUSE_API_KEY` key): Spark's fenced
JSON passes `scenes` on grok-video and on gemini-video alike. Any seat can
direct on any brain the owner has keyed; `scenes` checks the answer, not
the brain. For stills, Iris also holds `muse-image` (Muse Image, $0.01 a
picture), beside `gemini-image` and the free cards.

**Engines** (productions P7). `engines` lists what a film can render on —
grok-video and gemini-video, with their default model, scene lengths and
price — and Meta's Muse Video as unavailable: a preview with no public API
(checked 2026-10-25 on dev.meta.ai). Naming it as an engine is refused by
that reason before anything is read or spent.

**A film with no track** (2026-10-18). `gather` with no `track` copies
nothing: the cut list must be the even split of a length (the cutlist card's
`length=`, mode `even`), the house's `audio/` must hold no file, and the pin
says so — `cuts:<sha256>,track:none`. Every later verb holds the job to that:
a file that turns up in `audio/` afterwards is refused by name, never stitched
under the film. A track with an even cut list is refused too (a film with a
track is cut to it). `stage` then answers `clips`, which the stitch reads as
`audio=clips`: each take keeps its own sound.
