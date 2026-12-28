---
id: yt-dlp-intake
name: yt-dlp intake (porter's YouTube downloads)
style: instrument
description: Porter's YouTube intake through the owner's yt-dlp — a video's audio or the video itself into porter's quarantine inbox (a fresh folder) on the owner's approve, under porter's size and day caps; one video, never a playlist or a live stream; a coded hand-off copies the file to a seat
categories: [traffic, youtube, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  binary: yt-dlp
transport:
  kind: argv
actions:
  - id: audio
    description: A video's audio — one audio-only stream as YouTube serves it (m4a, else webm; no conversion) — into porter's inbox (a fresh folder), the owner's approve; refused over porter_gb_per_add (YouTube's size first, then the kernel's cap on the file) or the day cap; nothing there is opened
    risk: act
    plan: true
    timeout: 3600
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.ytdlp_intake", "audio", "--url", "${url}", "--by", "${XLII_SEAT}", "--for", "${for}"]
    params:
      url: {required: true, description: "One video's link (youtube.com/watch?v=…, youtu.be/…), as the owner or the asking seat named it"}
      for: {default: "", description: "The roster seat the file is for (dj) — a durable fetch-for-youtube job then copies it into that seat's downloads/ if it passes the hand-off check; never porter or a traffic seat"}
  - id: download
    description: A video at most quality lines tall — video and audio merged into one mp4 where ffmpeg is on PATH, else one file — into porter's inbox (a fresh folder), the owner's approve; refused over porter_gb_per_add or the day cap; nothing there is opened
    risk: act
    plan: true
    timeout: 3600
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.ytdlp_intake", "download", "--url", "${url}", "--quality", "${quality}", "--by", "${XLII_SEAT}", "--for", "${for}"]
    params:
      url: {required: true, description: "One video's link, as the owner or the asking seat named it"}
      quality: {default: "720", enum: ["360", "480", "720", "1080"], description: "The tallest picture, in lines"}
      for: {default: "", description: "The roster seat the file is for — a durable fetch-for-youtube job then copies it into that seat's downloads/ if it passes the hand-off check; never porter or a traffic seat"}
  - id: handoff
    description: Copy a finished intake's file into a seat's downloads/ if it passes the hand-off check (the suffix allowlist, first bytes matching the suffix, the size cap, inside the inbox, no links) — else it is held in the inbox, named; the inbox is never changed; the owner's approve
    risk: act
    plan: true
    timeout: 900
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.ytdlp_intake", "handoff", "--id", "${id}", "--to", "${to}", "--by", "${XLII_SEAT}"]
    params:
      id: {required: true, description: "The intake's id (<yyyymmdd>-<hhmmss>-<6 hex>), as the intake named it"}
      to: {required: true, description: "The roster seat the copy goes to (dj) — never porter or a traffic seat"}
---

# yt-dlp intake — porter's YouTube downloads

Porter's card for a YouTube video's media (proposals/google-ecosphere.md
§3.5, G2; proposals/porter.md's rules). A video's audio or picture is a
stranger's file: it lands in porter's quarantine, never in a seat's folder.
Each action is one fixed verb of `xlii/instrument_scripts/ytdlp_intake.py`.

- **The owner's approve.** `audio` and `download` are `plan: true`: porter
  proposes one with `propose_play` — one step, the link named in the ask it
  was given — and the owner's `/play` line runs it, with a preview code
  renders from the line (nothing is sent to YouTube for it).
- **One video.** The link is read the way the `yt-dlp` card reads it (a
  YouTube host, a video id, rebuilt) — never a playlist, a channel or a live
  stream, and at most 4 hours long. A look first (yt-dlp's details, the chosen
  format) reads YouTube's own size: over `porter_gb_per_add` is refused
  before a byte comes in.
- **The intake.** Under porter's ledger lock, `porter_adds_per_day` (one day
  cap with Transmission's adds, Soulseek's gets and the transfer card's pulls)
  and a fresh `~/.xlii/agents/porter/inbox/<id>/` (0700). yt-dlp runs with
  the same fixed flags as the `yt-dlp` card (no config, no plugins, no
  `--exec`, no cookies, its own downloader), `--max-filesize` at the cap and
  the kernel's cap on every file it writes (`RLIMIT_FSIZE`), a throwaway HOME,
  its own process group and a clock, writing `<video id>.<ext>` into that
  folder. `audio` takes one audio-only stream as YouTube serves it (m4a, else
  webm) — no conversion. `download` merges the best video and audio within
  `quality` into one mp4 when ffmpeg is on PATH (yt-dlp's merger), else takes
  the best single file. A merge holds each stream to half of
  `porter_gb_per_add` (`--max-filesize`), so the mp4 stays within the cap; while
  ffmpeg merges, the two streams and the mp4 sit side by side — up to twice the
  cap on disk for that moment. Done is exactly one plain file of an allowed
  suffix in the folder; anything else is failed by name and left as it is.
- **The hand-off** (W1's check). `audio … for=dj` posts a durable
  `fetch-for-youtube` job that copies the file into
  `~/.xlii/agents/dj/downloads/` only if it passes the check — the suffix
  allowlist, its first bytes, the cap, inside the inbox, no links — and tells
  dj, counts only. `handoff id=… to=…` is the same check by hand.
- **The ledger.** One JSON line per intake (`yt`), its end (`yt-done`,
  `yt-failed`), refusal over a cap, fetch-for job and hand-off, in porter's
  ledger.
