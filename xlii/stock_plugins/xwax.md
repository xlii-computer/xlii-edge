---
id: xwax
name: xwax
style: instrument
description: Digital vinyl deck — opens xwax on one or two crates (music folders it scans) for DJing with timecode records; it opens, it is not driven
categories: [media, audio, dj, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  binary: xwax
transport:
  kind: argv
actions:
  - id: open
    description: Open xwax in its own window on a crate (and an optional second one) with one deck on an ALSA device — xlii does not wait on it or close it
    risk: act
    detach: true
    argv: ["xwax", "-l", "${crate}", "-l", "${crate2}", "--alsa", "${device}"]
    params:
      crate: {required: true, kind: folder, description: "A music folder xwax scans into a crate (the owner names it)"}
      crate2: {default: "", kind: folder, description: "A second crate; unset opens one"}
      device: {default: "default", description: "ALSA device for the deck — default, or plughw:0"}
---

# xwax

xwax is a deck player for DJs who play digital files from **timecode vinyl**:
the turntables drive the playback, xwax plays the track under the needle.
Its window shows the crates — folders it scans for tracks (`-l`, run through
`xwax-scan`) — and lets you search and sort them (artist, BPM, the folder's
own order) and load a track to a deck. Some people like DJing in it.

What it is not: an organizer. It does not move, rename or retag a file; it
has no remote control, so there is nothing for xlii to drive once it is open
— no now-playing, no skip. Tags are the `tags` card; cutting is `ffmpeg`;
playing a set from a seat is `mpv`.

`open` starts xwax in its own window on the crates the owner names, with one
deck on an ALSA device (`--alsa default` unless `device` names another, such
as `plughw:0`), and answers at once: `opened xwax (pid N)`. xlii does not
wait on it and never closes it; quit it from its window. Options per the
xwax 1.10 manual: `-l <path>` adds a crate, `--alsa <device>` adds a deck.
