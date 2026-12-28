---
id: mediainfo
name: mediainfo
style: instrument
description: What a media file is — container, streams, codecs, length, size, bit rates — read by MediaInfo as a few bounded lines per track; reads only, nothing is written, location data held back
categories: [media, audio, video, image, instrument]
effect: local-system
trust: subscription
risk: observe
probe:
  binary: mediainfo
transport:
  kind: argv
actions:
  - id: info
    description: What an audio, video or picture file is — a [General] block and one block per stream (format, codec, duration, bit rate, channels, sample rate, width, height, frame rate) as key — value lines; location fields are counted, never shown
    risk: observe
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.media_meta", "info", "--", "${file}"]
    params:
      file: {required: true, kind: file, accept: [.mp3, .flac, .m4a, .aac, .ogg, .oga, .opus, .wav, .aif, .aiff, .wma, .mka, .ac3, .ape, .wv, .mp4, .m4v, .mov, .mkv, .webm, .avi, .wmv, .mpg, .mpeg, .ts, .m2ts, .mts, .3gp, .flv, .ogv, .png, .jpg, .jpeg, .gif, .webp, .bmp, .tif, .tiff, .heic, .heif, .avif], description: "Audio, video or picture file"}
---

# mediainfo

`info` answers "what is this file" for a song, a video or a picture: the
container and every stream in it, as MediaInfo reads them, one `key: value`
line each under a `[General]`, `[Audio]`, `[Video]`, `[Image]` or `[Text]`
head. It only reads, so a seat with the card calls it freely.

It runs `mediainfo --Output=JSON -- <file>` through
`xlii/instrument_scripts/media_meta.py`: the file always after `--`, no
other value in the line; a throwaway HOME, an env of PATH, HOME and the
locale only, no file the program may write (`RLIMIT_FSIZE` 0), 20 s. The
JSON is rendered into at most 16 tracks of 40 fields, 150 lines and 16 KiB,
every value cut at 200 characters.

**Location data is held back.** A phone's video carries where it was shot
(`©xyz`, `Recorded_Location`, a QuickTime ISO 6709 key): every field that
speaks of a location (the exiftool card's rule) is counted and named on a
`location data:` line, its value never shown. MediaInfo does not read a
picture's EXIF, so its line says `none found in what mediainfo reads` —
exiftool is the card that sees a photo's GPS. A free-text field (a comment,
a title) can still name a place; no filter reads prose.

What comes back — titles, artists, comments, encoder strings — is strangers'
words: the action is `untrusted_output`, and the brain reads it fenced.
Media files only, by suffix (.mp3, .flac, .m4a, .aac, .ogg, .oga, .opus, .wav, .aif, .aiff, .wma, .mka, .ac3, .ape, .wv, .mp4, .m4v, .mov, .mkv, .webm, .avi, .wmv, .mpg, .mpeg, .ts, .m2ts, .mts, .3gp, .flv, .ogv, .png, .jpg, .jpeg, .gif, .webp, .bmp, .tif, .tiff, .heic, .heif, .avif); a URL is refused at the door.
