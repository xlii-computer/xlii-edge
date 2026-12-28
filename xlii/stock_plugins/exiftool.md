---
id: exiftool
name: exiftool
style: instrument
description: Every metadata tag of a picture, a video or a song — camera, lens, exposure, dates, software, IPTC and XMP, maker notes — read by ExifTool as bounded Group:Tag lines; reads only, nothing is written, GPS and other location data said present but never shown
categories: [media, image, video, audio, instrument]
effect: local-system
trust: subscription
risk: observe
probe:
  binary: exiftool
transport:
  kind: argv
actions:
  - id: read
    description: Every tag ExifTool reads in a file, group-qualified (IFD0:Make, ExifIFD:ExposureTime, XMP-dc:Creator), as key — value lines; a location data line says whether GPS or other location tags are there and names them, never their values
    risk: observe
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.media_meta", "exif", "--", "${file}"]
    params:
      file: {required: true, kind: file, accept: [.mp3, .flac, .m4a, .aac, .ogg, .oga, .opus, .wav, .aif, .aiff, .wma, .mka, .ac3, .ape, .wv, .mp4, .m4v, .mov, .mkv, .webm, .avi, .wmv, .mpg, .mpeg, .ts, .m2ts, .mts, .3gp, .flv, .ogv, .png, .jpg, .jpeg, .gif, .webp, .bmp, .tif, .tiff, .heic, .heif, .avif, .cr2, .cr3, .nef, .arw, .dng, .raf, .orf, .rw2, .pef, .srw], description: "Picture (also camera raw), video or audio file"}
---

# exiftool

`read` lists every metadata tag ExifTool finds in a file — EXIF, IPTC, XMP,
ICC, QuickTime, ID3, a camera's maker notes — as `Group:Tag: value` lines.
It only reads.

**The line is fixed.** `xlii/instrument_scripts/media_meta.py` runs
`exiftool -config "" -j -G1 -- <file>` and nothing else: `-config ""` comes
first, so ExifTool loads no `.ExifTool_config` (a config file is Perl code);
no `-@` argument file, no `-if` or `-p` (Perl expressions and format files),
no `-execute`, no `-o`, `-w` or `-tagsFromFile` — no param reaches the line
but the file, and the file always after `--`, so a name that starts with `-`
stays a name. It runs with a throwaway HOME, an env of PATH, HOME and the
locale only (no caller `PERL5OPT` or `PERL5LIB`), no file it may write
(`RLIMIT_FSIZE` 0), 20 s. The answer is at most 150 lines and 16 KiB, every
value cut at 200 characters; binary tags show as ExifTool's
`(Binary data N bytes …)`.

**GPS is said, never shown.** A picture's coordinates are where someone
stood — often the owner's home — and an answer goes to a brain and onto the
tape. Every tag that speaks of a location is held back: a name with GPS,
Location, Latitude, Longitude, Geotag, Coordinates, ISO6709, Landmark,
PlaceName or Coverage (XMP-dc's place) in it, ©xyz, a name ending in City,
Country, State, Province, Region or Location (HometownCity, DestinationCity,
Province-State), and CountryCode. The `location data:` line says `present
(N tags: GPSLatitude, …) — not shown`, or `none found`. A free-text tag — a
description, a caption, a comment — can still name a place ("taken at 12
Main St"): no filter reads prose, so those are shown as written. The owner
reads coordinates on his own terminal (`exiftool -gps:all <file>`); before a
picture goes anywhere, the pillow card's `strip-exif` writes a copy without
its metadata.

What comes back is strangers' words: the action is `untrusted_output`, and
the brain reads it fenced.
