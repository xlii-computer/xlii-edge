---
id: ffmpeg
name: ffmpeg
style: instrument
description: Media toolbox — probe, convert, trim and thumbnail audio and video from the command line
categories: [media, video, audio, instrument]
effect: local-system
trust: subscription
risk: act
probe:
  binary: ffmpeg
transport:
  kind: argv
actions:
  - id: probe
    description: Streams, codecs and duration of a media file, as JSON
    risk: observe
    argv: ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", "${input}"]
    params:
      input: {required: true, kind: file, description: "Media file"}
    output: raw
  - id: convert
    description: Convert a media file to another container or codec by the output's extension
    risk: act
    argv: ["ffmpeg", "-y", "-i", "${input}", "${output}"]
    params:
      input: {required: true, kind: file, description: "Source file"}
      output: {required: true, description: "Destination file; the extension picks the format"}
  - id: thumbnail
    description: One frame of a video as an image
    risk: act
    argv: ["ffmpeg", "-y", "-ss", "${at}", "-i", "${input}", "-frames:v", "1", "${output}"]
    params:
      input: {required: true, kind: file, description: "Video file"}
      at: {required: true, description: "Timestamp, e.g. 00:01:30"}
      output: {required: true, description: "Image file to write (png, jpg)"}
---

# ffmpeg

No daemon, no socket: every action is one command line. `probe` reads;
`convert` and `thumbnail` write the file they name and nothing else. Played
through `plugin_call ffmpeg <action>` on a subscribed desk (proposals/instruments.md P1).
