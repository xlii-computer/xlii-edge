---
id: yt-dlp
name: yt-dlp (YouTube details and subtitles)
style: instrument
description: A YouTube video's details and its subtitles through the owner's yt-dlp — info is a look (title, channel, chapters, description, subtitle languages; a playlist of up to 50 read flat), transcript writes the subtitles and a timestamped plain-text transcript into a NEW folder in the playing seat's own area; a fixed argv, no config, no plugins, no exec, nothing downloaded but subtitles; every answer fenced as strangers' words
categories: [video, youtube, research, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
untrusted_label: "YouTube text (titles, descriptions, subtitles)"
probe:
  binary: yt-dlp
transport:
  kind: argv
actions:
  - id: info
    description: One video's details (or a playlist's, read flat, at most 50 videos) — title, channel, date, duration, views, chapters, tags, description and which subtitles it has; nothing is downloaded
    risk: observe
    untrusted_output: true
    timeout: 120
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.ytdlp", "info", "--url", "${url}", "--by", "${XLII_SEAT}"]
    params:
      url: {required: true, description: "A YouTube link: youtube.com/watch?v=…, youtu.be/…, /shorts/…, or a playlist?list=… (youtube.com, m., music., youtu.be only)"}
  - id: transcript
    description: A video's subtitles (its own first, else YouTube's automatic captions) cleaned into transcript.txt — plain text with a [m:ss] stamp every 30 s — in a NEW folder in your own area; the answer is the transcript, fenced
    risk: act
    untrusted_output: true
    timeout: 300
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.ytdlp", "transcript", "--url", "${url}", "--langs", "${langs}", "--into", "${into}", "--desk", "${XLII_DESK}", "--by", "${XLII_SEAT}"]
    params:
      url: {required: true, description: "One video's link (never a playlist, a channel or a live stream)"}
      langs: {default: "en", description: "Subtitle languages in order of preference, comma separated, at most 5 (en, en-GB, de) — never a pattern"}
      into: {required: true, description: "A NEW folder in your own area — ~/.xlii/agents/<you>/desk/study/<name>, or relative to your desk; it must not exist yet"}
---

# yt-dlp — a YouTube video's details and subtitles

The yt-dlp card (proposals/google-ecosphere.md §3.5, G2). Each action is one
fixed verb of `xlii/instrument_scripts/ytdlp.py`, run in xlii's own
interpreter, which runs the owner's `yt-dlp` (2025.02.19 or newer) on a fixed
argument list — never a shell, never a flag from the caller:

```
yt-dlp --ignore-config --no-plugin-dirs --no-exec --no-cache-dir --no-cookies
       --no-batch-file --downloader native --no-progress
       --dump-single-json --no-playlist -- https://www.youtube.com/watch?v=<id>
```

- **The link.** http(s), a YouTube host (`youtube.com`, `www.`, `m.`,
  `music.`, `youtu.be`), no login and no port. The script reads the video id
  out of it (`watch?v=`, `youtu.be/`, `/shorts/`, `/live/`, `/embed/`) and
  hands yt-dlp the link REBUILT from that id, after `--`. A channel page, a
  search page or anything else is refused by name; a playlist only to `info`
  (read flat, at most 50 videos — a longer one is refused).
- **Never live.** A live stream, one not aired yet, or one still being
  processed is refused.
- **What runs.** No config file is read (`--ignore-config`, and a throwaway
  HOME that is also its working folder), no plugin is loaded
  (`--no-plugin-dirs`), no `--exec` hook runs, no cookie is read or written,
  no cache is kept, and yt-dlp's own downloader fetches everything
  (`--downloader native`: never aria2c, curl, wget or ffmpeg). Its env is
  PATH, HOME and the locale; it has its own process group, a CPU and a wall
  clock, and its answer is capped. A yt-dlp too old for `--no-plugin-dirs` is
  refused by name: update it.
- **YouTube's challenge.** yt-dlp 2025.11.12 and newer may run a JavaScript
  runtime to answer YouTube's download challenge; the card names it —
  `--js-runtimes deno` (on a yt-dlp that has the flag) — so no other runtime
  is guessed, and never passes `--remote-components`: no challenge script is
  fetched from the network. deno runs as yt-dlp's child, under the same caps.
- **A day's looks.** Seats' `info` and `transcript` calls share a day cap,
  `ytdlp_looks_per_day` in the global config (50); your own `/play` line and a
  job you posted are not counted.
- **`info`** writes nothing (every file it might write is refused by the
  kernel) and answers JSON: title, channel and its id, upload date, duration,
  views, likes, comments, chapters, tags, the description (5,000 characters at
  most) and the languages of the video's own subtitles.
- **`transcript`** asks for subtitles only (`--skip-download --write-subs
  --write-auto-subs --sub-format vtt`): for each language you ask for, the
  video's own track (`en` also takes `en-US`), else YouTube's automatic one —
  picked in code from the video's own list, so yt-dlp gets exact keys, never
  a pattern. yt-dlp writes them into a private temp folder (each file 16 MB at
  most); the script reads them and writes cleaned text into the NEW folder you
  name, in your own area (`~/.xlii/agents/<you>/…` or
  `<desk>/.xlii/agents/<you>/…`, every level from the area down opened
  without following a link; your own `/play` line or a job's, any seat's area
  but porter's): `transcript.txt` (and `transcript.<lang>.txt` for each further
  language) — plain text, a `[m:ss]` stamp at least every 30 seconds, the tags
  and the rolling repeats of automatic captions gone. The folder must not
  exist yet; nothing is written over. Only cleaned text is kept — no raw
  subtitle file — and a speaker's own brackets become
  parentheses, so the only `[m:ss]` in a transcript is a stamp. The answer
  carries the transcript (cut at 100,000 characters, saying after which stamp)
  inside the fence.

A video's title, description, chapters, tags and subtitles are a stranger's
words: they reach a seat's brain only inside an `<<<UNTRUSTED yt-dlp …` fence.
A video's audio or the video itself is porter's — the `yt-dlp-intake` card,
into porter's quarantine, on your approve.
