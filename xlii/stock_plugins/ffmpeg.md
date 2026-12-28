---
id: ffmpeg
name: ffmpeg
style: instrument
description: Media toolbox — probe, clip, fade, normalize, pull the audio, convert and thumbnail; every verb writes a NEW file, a copy, and the source is never touched
categories: [media, video, audio, instrument]
effect: local-system
trust: subscription
risk: act
probe:
  binary: ffmpeg
transport:
  kind: argv
  limits: {fade_in: 60, fade_out: 60}
actions:
  - id: probe
    description: Streams, codecs and duration of a media file, as JSON
    risk: observe
    untrusted_output: true
    argv: ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", "${input}"]
    params:
      input: {required: true, kind: file, description: "Media file"}
    output: raw
  - id: clip
    description: Cut a stretch of a song or video, start to end, into a NEW file — the source stays as it is
    risk: act
    output: interpret
    argv: ["ffmpeg", "-n", "-hide_banner", "-loglevel", "error", "-i", "${input}", "-ss", "${start}", "-to", "${end}", "${output}"]
    params:
      input: {required: true, kind: file, description: "Source file (an original, or a clip of your own)"}
      start: {required: true, description: "Where the cut starts — 3:38, 03:38 or 00:03:38.5"}
      end: {required: true, description: "Where it ends — 4:20; later than start"}
      output: {required: true, kind: dest, description: "NEW file to write; the extension picks the format (.mp3, .wav, .m4a, .mp4)"}
  - id: fade
    description: Fade a clip in and out over a number of seconds into a NEW file
    risk: act
    output: interpret
    argv: ["ffmpeg", "-n", "-hide_banner", "-loglevel", "error", "-i", "${input}", "-af",
           "afade=t=in:d=${fade_in},areverse,afade=t=in:d=${fade_out},areverse", "${output}"]
    params:
      input: {required: true, kind: file, description: "A clip — fading reads the whole file, so keep it to a clip"}
      fade_in: {default: "2", kind: number, description: "Seconds of fade-in, 0 to 60"}
      fade_out: {default: "3", kind: number, description: "Seconds of fade-out, 0 to 60"}
      output: {required: true, kind: dest, description: "NEW file to write"}
  - id: normalize
    description: Even out the loudness (EBU R128) into a NEW file
    risk: act
    output: interpret
    argv: ["ffmpeg", "-n", "-hide_banner", "-loglevel", "error", "-i", "${input}", "-af", "loudnorm", "${output}"]
    params:
      input: {required: true, kind: file, description: "Audio or video file"}
      output: {required: true, kind: dest, description: "NEW file to write"}
  - id: extract-audio
    description: The sound of a video as a NEW audio file
    risk: act
    output: interpret
    argv: ["ffmpeg", "-n", "-hide_banner", "-loglevel", "error", "-i", "${input}", "-vn", "${output}"]
    params:
      input: {required: true, kind: file, description: "Video file"}
      output: {required: true, kind: dest, description: "NEW audio file; the extension picks the format (.mp3, .m4a, .wav)"}
  - id: convert
    description: Convert a media file to another container or codec, by the output's extension, into a NEW file
    risk: act
    output: interpret
    argv: ["ffmpeg", "-n", "-hide_banner", "-loglevel", "error", "-i", "${input}", "${output}"]
    params:
      input: {required: true, kind: file, description: "Source file"}
      output: {required: true, kind: dest, description: "NEW file to write; the extension picks the format"}
  - id: thumbnail
    description: One frame of a video as a NEW image
    risk: act
    output: interpret
    argv: ["ffmpeg", "-n", "-hide_banner", "-loglevel", "error", "-ss", "${at}", "-i", "${input}", "-frames:v", "1", "${output}"]
    params:
      input: {required: true, kind: file, description: "Video file"}
      at: {required: true, description: "Timestamp, e.g. 00:01:30"}
      output: {required: true, kind: dest, description: "NEW image file (png, jpg)"}
---

# ffmpeg

No daemon, no socket: every action is one command line. `probe` reads.
Every other verb writes **a new file — a copy — and never touches its
source**, by two locks: the instrument door refuses an `output` that is the
input, that already exists, or that sits inside a folder the action reads;
and ffmpeg runs with `-n`, so it refuses to overwrite even if asked. A clip
can be cut again from a clip — always to a new name.

`clip` cuts start to end (`3:38` → `4:20`) and re-encodes by the output's
extension, so the cut lands on the second you named. `fade` fades in and
out over whole seconds (numbers only, so nothing else reaches the filter);
it reads the whole file, so use it on a clip. `normalize` evens the
loudness; `extract-audio` pulls the sound from a video.

A seat may write into its own area on the desk,
`.xlii/agents/<seat>/…` (the DJ's clips go to `.xlii/agents/dj/clips/`):
the door makes that folder the first time. Anywhere else the folder must
already exist. Played through `plugin_call ffmpeg <action>` on a desk that
subscribes the card, or a seat that carries it in its loadout
(proposals/instruments.md P1).
