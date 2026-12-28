---
id: gemini-video
name: Veo video
style: instrument
description: Film scenes rendered by Google Veo on the owner's Gemini key — start a scene from a prompt, a length, a first frame (the last frame of the scene before), a last frame and reference pictures in the production folder (paid, the owner's line every time), poll its status until the clip lands as a new file, pull a clip's last frame for the next scene; grok-video's action names and shapes, so the film task renders on either (engine=gemini-video)
categories: [video, images, instrument]
effect: external-write
trust: always-confirm
risk: act
plan: false
auth_env_vars: [GEMINI_API_KEY]
auth_vault: gig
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
  - id: start
    description: Render one scene on Veo — the prompt, a length the model takes (8 s on Veo 3, 5 to 8 on Veo 2, 4/6/8 on Veo 3.1), a first frame and on Veo 3.1 a last frame and up to 3 reference pictures from the production folder — and record the operation in the folder's renders/; paid, so the owner's /play line every time, with the price in its preview
    risk: capture
    plan: true
    output: interpret
    timeout: 120
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_video", "start", "${folder}", "--desk", "${XLII_DESK}", "--prompt=${prompt}",
           "--refs=${refs}", "--image=${image}", "--last-frame=${last_frame}", "--duration", "${duration}", "--model", "${model}",
           "--aspect", "${aspect}", "--resolution", "${resolution}", "--by", "${XLII_SEAT}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder on this desk, .xlii/agents/iris/film/<name> (never ~/.xlii/agents/); every picture and every render live in it"}
      prompt: {required: true, description: "The scene: who, where, what moves, the camera, the light (and, on Veo 3, the sound)"}
      refs: {default: "", description: "Reference pictures in the production folder, comma-separated (refs/sample_cast.png,refs/bar.png) — asset references, up to 3 on Veo 3.1; Veo 2 and 3 take none"}
      image: {default: "", description: "The first frame, a picture in the production folder — the last frame of the scene before (refs/scene-1-<id>.png); every Veo model takes one"}
      last_frame: {default: "", description: "The last frame, a picture in the production folder: Veo 3.1 moves from image= to it (needs image=)"}
      duration: {default: "8", kind: number, description: "Seconds the model takes: 8 on Veo 3, 5 to 8 on Veo 2, 4, 6 or 8 on Veo 3.1"}
      model: {default: "veo-3.0-fast-generate-001", description: "veo-3.0-fast-generate-001 (sound, $0.15/s), veo-3.0-generate-001 (sound, $0.40/s), veo-3.1-fast-generate-preview, veo-3.1-generate-preview (refs, last frame) or veo-2.0-generate-001 (no sound, $0.35/s) — list prices to verify"}
      aspect: {default: "16:9", description: "16:9 or 9:16"}
      resolution: {default: "720p", description: "720p, or 1080p on Veo 3 and 3.1"}
  - id: status
    description: Where a render is — its answer starts running, done or failed; done downloads the clip as a NEW file, renders/<request>.mp4 in the production folder, and says its length
    risk: observe
    output: interpret
    timeout: 300
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_video", "status", "${folder}", "--desk", "${XLII_DESK}", "--request", "${request}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder the render was started in, .xlii/agents/iris/film/<name>"}
      request: {required: true, description: "The request id start answered"}
  - id: last-frame
    description: The final frame of a clip in the production folder as a NEW .png beside it — the next scene's first frame
    risk: act
    output: interpret
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.gemini_video", "last-frame", "${folder}", "--desk", "${XLII_DESK}", "--clip", "${clip}",
           "--output", "${output}", "--at=${at}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder, .xlii/agents/iris/film/<name>"}
      clip: {required: true, kind: file, description: "A clip in the production folder, named from the desk (.xlii/agents/iris/film/<name>/renders/<request>.mp4)"}
      output: {required: true, kind: dest, description: "NEW .png in the production folder, named from the desk (.xlii/agents/iris/film/<name>/refs/scene-02-last.png)"}
      at: {default: "", data: true, description: "Seconds into the clip (a number, parsed as data): the last frame before then — where the stitch cuts the take to its scene (the film passes its scene's length from scenes.json); left out, the clip's own last frame"}
---

# Veo video

Each scene of a film is one render on Google's Veo
([video generation](https://ai.google.dev/gemini-api/docs/video)), on the
owner's own Gemini key — the one the gigwork `gemini` preset and the
`gemini-sandbox` card read: the vault's `gig` namespace, `GEMINI_API_KEY`
(the environment second). Store it once — `xlii auth set gig GEMINI_API_KEY`,
the keys panel, or this card's `set-key` form. Veo needs the key's project on
Google's paid tier. `xlii/instrument_scripts/gemini_video.py` reads the key
inside its own process, sends it only as the `x-goog-api-key` header to
`https://generativelanguage.googleapis.com` (never in a URL, never on a
command line, never after a redirect off that host) and scrubs every piece of
it from every line. The house meter must be LIVE (`xlii live`).

The card is `grok-video`'s twin: the same production folder,
`.xlii/agents/iris/film/<name>/` on the desk (never `~/.xlii/agents/`, no
symlink from `.xlii` down — grok-video's own checks), the same action names,
the same answers. The film task renders on either: `/tasks --durable film …
engine=gemini-video`.

**`start` is the owner's line, every time, one render per line.** A render
spends — Google's list price per second (read 2025-10, **not re-read on this
build — verify** on https://ai.google.dev/gemini-api/docs/pricing):

| model | lengths | first frame | last frame | refs | sound | $/s |
|---|---|---|---|---|---|---|
| `veo-3.0-fast-generate-001` (default) | 8 s | yes | — | — | yes | 0.15 |
| `veo-3.0-generate-001` | 8 s | yes | — | — | yes | 0.40 |
| `veo-3.1-fast-generate-preview` | 4, 6, 8 s | yes | yes | 3 | yes | 0.15 |
| `veo-3.1-generate-preview` | 4, 6, 8 s | yes | yes | 3 | yes | 0.40 |
| `veo-2.0-generate-001` | 5–8 s | yes | — | — | no | 0.35 |

The ids and what each takes are read from Google's docs as of 2025-10;
`xlii models list --provider gemini --all-models` shows the ids your key can
see. Aspect 16:9 or 9:16; 1080p on Veo 3 and 3.1 (Google's default, 720p, is
never sent). A seat never runs `start` — it proposes the exact
`/play gemini-video start …` line, alone, and the face shows a preview the
script renders from the line: the price, the length, the model and whether
it makes sound, the first and last frame, the refs and the scene. Before any
request: a length the model takes, no more refs than it takes, a last frame
only with a first frame and only on a model that takes one; each picture is
read once (no symlink, no hard link, at most 10 MiB), decoded as a PNG, JPEG
or WebP within 25 MP and drawn again as a PNG — those bytes are what is sent;
`renders/` is made and proved writable. The request is
`POST /v1beta/models/<model>:predictLongRunning` with one instance (`prompt`,
`image`, `lastFrame`, `referenceImages` as asset references) and
`aspectRatio`, `durationSeconds` and `sampleCount: 1`. Google answers an
operation, `models/<model>/operations/<id>`; `<id>` is the request id, and
the record `renders/<id>.json` (written atomically) holds the operation, the
prompt's SHA-256, the length, the pictures, the model and the time — never
the key. A render that started but could not be recorded says
`started <id> but not recorded: <why>` with its operation; one whose answer
was lost says it may have been sent (exit 3) and keeps its intent in
`renders/`.

**`status` is free to check** — a durable job's wait step polls it
(`until = ["done", "failed"]`). It reads the operation
(`GET /v1beta/<operation>`); its first word is `running`, `done` or `failed`,
then a reason: Google's error by name (`invalid_argument`,
`permission_denied`, `failed_precondition`, `resource_exhausted`,
`service_unavailable`, `internal_error`, `deadline_exceeded`, `cancelled`),
`moderation` (Google filtered the clip, with its reasons), `no_video`,
`not_mp4`, `too_large`, `unknown_request` (a 404: another key's operation),
`existing_file_differs` or `unknown`. `done` downloads the clip — the API's
own `files/…:download` link with the key, or an https link to a host whose
every address is globally routable (no private, CGNAT or reserved address),
connected to the address that was checked, without the key; a redirect is
followed by the same rules, and once a hop has left Google's host the key is
never sent again, even back on it; at most 512 MiB — checks it is an MP4 and
publishes `renders/<id>.mp4` as a NEW file. A clip Google sends inline in its
answer is read up to 96 MiB of answer; a bigger one is `failed too_large`,
final. Done and Google's failures are final; a
look that cannot be made exits 1 and changes nothing.

**`last-frame`** is grok-video's own verb: the final frame of a clip in the
folder as a NEW `.png` with ffmpeg — the next scene's `image=`. `at=<seconds>`
takes the last frame before then instead: a Veo take runs longer than its
scene (8 s for a 7 s scene) and the stitch cuts it there, so the film task
passes the scene's length and the next scene starts from the frame the film
actually shows.

**The stitch** is grok-video's (`/play grok-video stitch …`): it reads any MP4
in the production folder, spends nothing and needs no xAI key, so a film
rendered on Veo is stitched the same way.

Run by hand (`python -m xlii.instrument_scripts.gemini_video`), the script is
the network to the shell gate.
