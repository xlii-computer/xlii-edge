---
id: reaper
name: REAPER
style: instrument
description: Digital audio workstation (a stub) — opens a REAPER project or an audio file in REAPER's window
categories: [media, audio, daw, instrument]
effect: local-system
trust: subscription
risk: act
probe:
  binary: reaper
transport:
  kind: argv
actions:
  - id: open
    description: Open a REAPER project (.rpp) or an audio file in REAPER's window — xlii does not wait on it or close it
    risk: act
    detach: true
    argv: ["reaper", "-nosplash", "${path}"]
    params:
      path: {required: true, kind: file, accept: [".rpp", ".mp3", ".wav", ".flac", ".m4a", ".ogg", ".opus", ".aif", ".aiff"], description: "A project (.rpp) or an audio file (mp3, wav, flac, m4a, ogg, opus, aif, aiff)"}
---

# REAPER

A stub: one command-line door. `open` starts REAPER in its own window on a
project or an audio file and answers at once — `opened reaper (pid N)`. xlii
does not wait on it and never closes it; the work in it is the owner's.

Only a `.rpp` or an audio file opens, never a URL: REAPER runs a `.lua`,
`.eel` or `.py` handed to it as a ReaScript, so the door refuses every other
suffix by name.

Not built yet: **render** (`reaper -renderproject <project.rpp>`) comes with
the RPP writer. A project names its own output (`RENDER_FILE`,
`RENDER_PATTERN`), so the door will parse those and refuse a project whose
render lands outside the seat's own `.xlii/agents/<seat>/sessions/` area, and
the render will be an owner-approved line. Live control over REAPER's web
interface (`http://host:8080/_/<command>`) is later still.
