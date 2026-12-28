---
id: grok-video
name: grok-imagine video
style: instrument
description: Film scenes rendered by grok-imagine on the owner's xAI key — start a scene from a prompt, a length and reference pictures in the production folder (paid, the owner's line every time), poll its status until the clip lands as a new file, pull a clip's last frame for the next scene, stitch the approved takes over the original audio (or, with no track, with each take's own sound) into a new film
categories: [video, images, instrument]
effect: external-write
trust: always-confirm
risk: act
plan: false
probe:
  module: httpx
transport:
  kind: argv
  limits: {duration: 15, crossfade: 2}
actions:
  - id: start
    description: Render one scene — the prompt, 6 to 15 seconds, up to 14 reference pictures from the production folder (7 on grok-imagine-video) — and record the request in the folder's renders/; paid, so the owner's /play line every time, with the price in its preview
    risk: capture
    plan: true
    output: interpret
    timeout: 120
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.grok_video", "start", "${folder}", "--desk", "${XLII_DESK}", "--prompt=${prompt}",
           "--refs=${refs}", "--image=${image}", "--duration", "${duration}", "--model", "${model}", "--aspect", "${aspect}",
           "--resolution", "${resolution}", "--by", "${XLII_SEAT}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder on this desk, .xlii/agents/iris/film/<name> (never ~/.xlii/agents/); the refs and every render live in it"}
      prompt: {required: true, description: "The scene: who, where, what moves, the camera, the light"}
      refs: {default: "", description: "Reference pictures in the production folder, comma-separated (cast/sample_cast.png,places/bar.png) — PNG, JPEG or WebP, each inside the folder"}
      image: {default: "", description: "The picture that leads the scene in — the last frame of the scene before (refs/scene-1-<id>.png), inside the folder; grok-imagine takes it as one more reference, counted in the model's limit"}
      duration: {default: "10", kind: number, description: "Seconds, 6 to 15 (grok-imagine-video takes at most 10)"}
      model: {default: "grok-imagine-video-1.5", description: "grok-imagine-video-1.5 (14 refs, 15 s) or grok-imagine-video (7 refs, 10 s)"}
      aspect: {default: "16:9", description: "16:9, 9:16, 1:1, 4:3, 3:4, 3:2, 2:3, 21:9 or 5:2"}
      resolution: {default: "720p", description: "480p or 720p"}
  - id: status
    description: Where a render is — its answer starts running, done, failed or expired; done saves the clip as a NEW file, renders/<request>.mp4 in the production folder, and says its length
    risk: observe
    output: interpret
    timeout: 300
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.grok_video", "status", "${folder}", "--desk", "${XLII_DESK}", "--request", "${request}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder the render was started in, .xlii/agents/iris/film/<name>"}
      request: {required: true, description: "The request id start answered"}
  - id: last-frame
    description: The final frame of a clip in the production folder as a NEW .png beside it — the next scene's reference
    risk: act
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.grok_video", "last-frame", "${folder}", "--desk", "${XLII_DESK}", "--clip", "${clip}",
           "--output", "${output}", "--at=${at}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder, .xlii/agents/iris/film/<name>"}
      clip: {required: true, kind: file, description: "A clip in the production folder, named from the desk (.xlii/agents/iris/film/<name>/renders/<request>.mp4)"}
      output: {required: true, kind: dest, description: "NEW .png in the production folder, named from the desk (.xlii/agents/iris/film/<name>/refs/scene-02-last.png)"}
      at: {default: "", data: true, description: "Seconds into the clip (a number, parsed as data): the last frame before then — where the stitch cuts the take to its scene (the film passes its scene's length from scenes.json); left out, the clip's own last frame"}
  - id: stitch
    description: The film — the takes end to end in order over the original audio, into a NEW .mp4 in the production folder exactly as long as the audio; with a cut list each clip fills its segment to the frame; audio=clips is a film with no track, each take keeping its own sound (silence where a take has none); spends nothing
    risk: act
    output: interpret
    timeout: 1800
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.grok_video", "stitch", "${folder}", "--desk", "${XLII_DESK}",
           "--clips=${clips}", "--scenes=${scenes}", "--audio=${audio}", "--cuts=${cuts}", "--output", "${output}",
           "--crossfade", "${crossfade}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder, .xlii/agents/iris/film/<name>; every input is read from it and the film is written into it"}
      clips: {default: "", description: "The approved takes in order, comma-separated, relative to the folder (renders/a.mp4,renders/b.mp4) — or give scenes="}
      scenes: {default: "", description: "Instead of clips: a manifest in the folder listing them in order — JSON (a list of names, or of {clip: …}) or text, one per line"}
      audio: {required: true, description: "The original track, a copy inside the production folder (relative to it: audio/song.mp3) — the picture is laid over it and the film is its length; or clips: no track, each take keeps its own sound and the film is the cut list's length"}
      cuts: {default: "", description: "The cut list in the folder (cuts.json): one clip per segment, each cut or held to its segment's length"}
      output: {required: true, kind: dest, description: "NEW .mp4 in the production folder (.xlii/agents/iris/film/<name>/film.mp4)"}
      crossfade: {default: "0", kind: number, description: "Seconds of crossfade at each cut, 0 (hard cuts) to 2; each scene still starts on its cut"}
---

# grok-imagine video

Each scene of a film is one render on xAI's video API
([Reference-to-Video](https://docs.x.ai/developers/model-capabilities/video/reference-to-video)),
on the owner's own xAI key — the one `/imagine` uses, read by
`xlii/instrument_scripts/grok_video.py` inside its own process, never on a
command line, and scrubbed (with any 8-character piece of it) from every line
before it is cut or printed. The house meter must be LIVE (`xlii live`): when
it is DARK, `start` and `status` refuse.

**A production is a folder on the desk:** `.xlii/agents/iris/film/<name>/`,
exactly — never under `~/.xlii/agents/` (a durable job polls as the house, and
the house cannot open a seat's area there), and no symlink anywhere from
`.xlii` down. It holds the cast and the places Iris drew (`refs/`), each
render's record and clip (`renders/`), and the last frames. Every file an
action reads or writes must be inside that folder by its real path — a ref
given as `../elsewhere.png`, an absolute path out, or a symlink that leads out
is refused by name, before anything is sent.

**`start` is the owner's line, every time, one render per line.** A render
spends (xAI's list price on 2026-10-15, https://docs.x.ai/developers/models:
$0.080 a second on `grok-imagine-video-1.5`, $0.050 on `grok-imagine-video`;
reference inputs are not priced there, so the estimate says approx). The card
marks it `plan: true`: a seat never runs it — it proposes the exact
`/play grok-video start …` line, alone (a line with a render beside any other
step is refused, proposed or typed: the face shows a preview only for a line
of one step), and the face shows under it a preview the script renders from
the line itself: the scene (up to 1000 characters), the length, the model, the
refs by their path in the folder and `≈ $X for N s`. Before any request: 6 to
15 whole seconds (at most 10 on `grok-imagine-video`), no more refs than the
model takes (14 on 1.5, 7 on the base model); each ref is read once (no
symlink, no hard link, at most 10 MiB), decoded as a PNG, JPEG or WebP picture
within 25 MP and drawn again as a PNG — those bytes are what is sent, never
the file's other bytes; `renders/` is made and proved writable. The record
(`renders/<request>.json`, written atomically) holds the prompt's SHA-256, the
length, the refs, the model and the time — never the key; an earlier record
under the same id is set aside, never written over. The answer names the
request id; a render that started but could not be recorded says
`started <id> but not recorded: <why>`, on stderr and in the durable job's log
too, so a paid render is never lost.

**`status` is free to check** — it reads, and a durable job's wait step polls
it (`until done|failed`): `/play grok-video status folder=… request=<id>`. The
first word of its answer is always `running` (with a percentage when the API
gives one), `done` or `failed`, then a reason from a fixed list —
`invalid_argument`, `permission_denied`, `failed_precondition`,
`service_unavailable`, `internal_error`, `moderation`, `no_video`, `not_mp4`,
`too_large`, `expired`, `unknown_request` (a 404: another key's request),
`existing_file_differs`, `unknown`. The server's own words come after, quoted
and capped. `done` streams the clip from the temporary URL (https to a public
host or the API's own origin, never with the key, no redirect off the host,
at most 512 MiB) into `renders/`, checks it is an MP4 and publishes
`renders/<request>.mp4` as a NEW file; a file already there is adopted only if
it is the same clip. `done` and the server's failures are final: a later
`status` answers from the record and asks nothing. A look that cannot be made
(no key, DARK, the network, a download that broke) exits with its reason and
changes nothing; a wait step reads it as `xlii-unavailable`.

**`last-frame`** pulls the final frame of a clip in the folder into a NEW
`.png` in the folder with ffmpeg (`-sseof -1 … -update 1`, `-n`) — the next
scene's first reference, so the cuts flow. With `at=<seconds>` (a number,
parsed as data) it is the last frame before then (`-ss <at−0.25> -t 0.25 …
-update 1`) — where the stitch cuts a take longer than its scene; the film
task passes each scene's length. It needs `ffmpeg` on PATH.

**`stitch`** makes the film once every take is approved — it spends nothing,
and Iris plays it herself:
`plugin_call grok-video stitch folder=.xlii/agents/iris/film/<name>
clips=renders/<a>.mp4,renders/<b>.mp4 audio=audio/<track> cuts=cuts.json
output=.xlii/agents/iris/film/<name>/film.mp4` (or `scenes=<manifest>`
instead of `clips=`: JSON — a list of names, or of `{"clip": …}` — or text,
one per line). `clips`, `scenes`, `audio` and `cuts` are read relative to the
folder; `output` is a NEW `.mp4` named from the desk. Every input must be a
real file inside the folder, reached with no symlink on the way and with no
other name (a hard link is refused), the track too: the folder holds
everything its film needs, so the film task copies the track and dj's
`cuts.json` into it first. Each clip must be an MP4; the track must probe as
mp3, wav, flac, ogg, mp4/m4a/mov, matroska/webm, aac, aiff, asf or avi (a
playlist named `.mp3` is never opened). With `cuts=` there is one clip per
segment, and each clip is cut, or its last frame held, to its segment on a
frame grid counted from the start of the film, so no cut lands more than half
a frame from the list; without it each clip keeps its picture's own length.
The first clip sets the size and the frame rate (snapped to 23.976, 24, 25,
29.97, 30, 48, 50, 59.94 or 60 when within 0.1 %); the others are scaled into
it (letterboxed, never stretched). The picture is held or trimmed to the
audio's frames exactly and the sound is the track's alone, so the film is as
long as the audio. `crossfade=` (0 to 2 s) fades across each cut, each
scene still starting on its cut, and the picture never leaves 4:2:0. The
clips are cut eight at a time (fewer above 720p; 4K footage is taken) into
one encode, so a 300-scene film needs no more memory than an eight-scene
one; a stitch still running in the folder is named and refused, and one that
was killed leaves nothing that stops the next; free space for the decoded track and the
film is checked first. ffmpeg runs `-n` with only the `file` protocol, each
clip through the MP4 demuxer with a pixel cap, inside one 29-minute budget,
every process killed on a timeout, a SIGTERM or a SIGHUP (and by Linux if the
stitch itself dies); the inputs are linked into a private `.stitch-*` folder
and read from there, and the film is made there and linked into place as a
new file — never over anything, never over an input. It must have exactly the
audio's frames or nothing is published. The answer: the film, its length and
frames, the clip count and the drift from the cut list in ms.

**A film with no track** (`audio=clips`, 2026-10-18): no track is read. The
film is as long as the cut list (without one, the clips end to end) and its
sound is each take's own — grok-imagine takes can carry generated audio. Each
take's first audio stream is decoded and cut, or padded with silence, to its
segment on the film's frame grid; a take with no audio stream is silence for
its span, so the film has one continuous audio track exactly as long as its
picture. A crossfade fades the sound across each cut the way it fades the
picture. The answer says how many takes had no sound of their own.

Run by hand (`python -m xlii.instrument_scripts.grok_video`), the script is
the network to the shell gate, and a task's slash step that plays `start`
asks the owner every time, `--yes` or not.
