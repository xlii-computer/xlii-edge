---
id: cutlist
name: Cut list
style: instrument
description: A film's cut list from its audio — bar lines and section changes for music, pauses for speech, every scene a length the film's renderer can cover (6–15 s for grok-imagine, 4–8 s for Veo with engine=gemini-video), written as a NEW cuts.json; the audio is only read. A film with no track is cut from its length alone (length=, even scenes of about 10 s), from a narration script (script=, cut at sentence ends), or from the owner's clips (footage=, one scene per clip)
categories: [media, audio, video, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  binary: ffmpeg
transport:
  kind: argv
  limits: {min: 60, max: 60, meter: 12}
actions:
  - id: cuts
    description: Hear a track and write its cut list — one segment per scene covering the audio start to end, each 6–15 s (or the range engine= names), with a label and the rule that placed its cut — to a NEW .json; or, with length= and no audio, split a film with no track into even scenes
    risk: act
    output: interpret
    timeout: 900
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.cuts", "cuts", "${audio}", "${output}",
           "--mode", "${mode}", "--min", "${min}", "--max", "${max}", "--meter", "${meter}",
           "--length=${length}", "--script=${script}", "--footage=${footage}", "--engine", "${engine}", "--model", "${model}", "--seat", "${XLII_SEAT}", "--desk", "${XLII_DESK}"]
    params:
      audio: {default: "", kind: file, accept: [".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma", ".aif", ".aiff", ".mp4", ".m4v", ".mkv", ".webm", ".mov", ".avi"], description: "The track the film is cut to (an audio file, or a video whose sound it is); leave it out and give length= for a film with no track"}
      length: {default: "", description: "A film with no track: its whole length in seconds (up to 1800), split into even scenes of about 10 s — give it instead of audio, never with it"}
      script: {default: "", kind: file, accept: [".txt", ".md"], description: "A narrated piece with no audio yet: its script, read at a narrator's pace and cut at sentence ends — give it instead of audio or length"}
      footage: {default: "", kind: folder, description: "A film of your own clips (.mp4, .mov, .m4v): one segment per clip, in name order, each as long as the clip — give it instead of audio, length or script"}
      output: {required: true, kind: dest, description: "NEW cuts.json to write, e.g. .xlii/agents/dj/film/cuts.json"}
      mode: {default: "auto", enum: ["auto", "music", "speech"], description: "auto hears which it is; music cuts on bar lines, speech on pauses"}
      min: {default: "", kind: number, description: "Shortest scene in seconds, 0.5 to 60 — left out: the engine's (grok-imagine 6, Veo 4), else 6"}
      max: {default: "", kind: number, description: "Longest scene in seconds, 0.5 to 60 — left out: the engine's (grok-imagine 15, Veo 8), else 15; at least twice min for a track, at least min for a length"}
      engine: {default: "", enum: ["", "grok-video", "gemini-video"], description: "The film's renderer: the cut list takes its model's scene range (grok-video 6–15 s, gemini-video 4–8 s); min and max may only narrow it"}
      model: {default: "", description: "The engine's model (its default when left out): grok-imagine-video takes 5–10 s scenes"}
      meter: {default: "4", kind: number, description: "Beats to the bar (4 for 4/4, 3 for a waltz)"}
---

# Cut list

The audio is a film's timeline (proposals/grok-film.md). `cuts` hears a
track and writes **cuts.json**, the list scribe writes one scene per
segment from and the owner approves before anything renders:

```
{"version": 1, "source": "song.mp3", "duration": 30.0, "mode": "music",
 "tempo": 126.16, "meter": 4,
 "segments": [{"start": 0.0, "end": 7.645, "label": "bars 1–3 · section 1",
               "why": "the start of the audio"}, …]}
```

**Music** — `aubio` hears the beats, the onsets and the tempo. Its beats
are made a grid first: a dropped beat is filled in, a doubled one dropped,
and a tracker that fell into half time and slipped by half a beat is read
at the true tempo. The bar lines are every `meter`-th beat from the phase
whose section changes are strongest, so a first beat heard mid-bar does not
shift every cut. A section change is a bar line where the median momentary
loudness (ffmpeg's `ebur128`) of the bar after differs from the bar before
by 1.5 LU or more, or by 1.0 LU while the onset rate doubles or halves; it
moves to a beat beside it (within half a bar) that is clearly stronger. A
silent intro and outro are their own cuts ("the music starts", "the music
ends"). **Speech** — ffmpeg's `silencedetect` finds the pauses (−35 dB for
0.3 s); cuts land in their middle. **auto** picks speech when pauses cover a
tenth of the audio or more, music otherwise; audio with no steady beat or
almost no onsets (a held tone) is cut into equal parts (`fixed`).

**The legal-length rule**, every mode: the segments cover the audio from
0 to its end with no gap; one under `min` merges with a neighbour; one over
`max` splits at the bar line or pause nearest its middle that leaves both
sides legal, else gives up a legal piece at its start or its end, else
splits into equal parts ("no beat or pause fit; even split"). Audio shorter
than `min` is one segment marked `short`. `min` and `max` count whole
milliseconds, 0.5 to 60 s, `max` at least twice `min` (a beat or a pause can
leave any remainder; only that rule lets every one be cut legally).

**The cut list follows the renderer** (google-ecosphere G1, 2026-10-19).
`engine=grok-video|gemini-video` (and `model=`, else the engine's default)
takes the range from the video card that renders the film
(`xlii/instrument_scripts/film_engines.py`): grok-imagine 6–15 s
(`grok-imagine-video`: 5–10), Veo 4–8 s on every model. The longest scene is
the longest render; the shortest is the shortest render, or half the longest
when that is less — Veo 3 renders 8 s only and Veo 2 5 to 8, so a 4 s scene is
rendered at the model's shortest and the stitch cuts the take to its scene
(the film's cut list prices the render). `min=` / `max=` may narrow the
engine's range, never widen it. The film task passes its engine — a film
posted with a `model=` its `engine=` does not have is refused when it is
posted (the card's `check_params`, run on a line every value of which the
task's own params fill); dj's own cut lists keep 6–15 s.

The track is only read: ffmpeg decodes it to a WAV in a private temp folder
(aubio reads WAV only), removed when the verb ends — on a refusal, past the
deadline or on SIGTERM too. The length that counts is the decoded one: a
file whose header claims less, or that decodes to over 30 minutes, is
refused; so is one that decodes to under half a second or to silence. Every
program runs in its own process group inside one 840 s deadline (under the
door's 900 s) and is killed with it. The list is a NEW `.json` (ASCII, the
source's name with any undecodable byte replaced), never over anything, and
a seat writes it only inside its own area (`.xlii/agents/<seat>/` on the
desk or at home). The answer is one line: the mode, the segment count, the
length and the tempo. ffmpeg is needed always, `aubio` (aubio-tools) for
music.

**A film with no track** (2026-10-18): `length=<seconds>` instead of `audio=`
reads no audio and runs no program. The length is split into the scene count
nearest 10 s a scene that keeps every scene within `min`/`max`, as evenly as it
goes — whole seconds when the length is whole seconds (a render is whole
seconds, so none is paid past its scene): 30 → 3 × 10 s, 47 → 9, 9, 9, 10, 10.
The list has the same shape, mode `even`, source `no track`, each segment
labelled `part N of M`; a length under `min` holds no scene and is refused,
and so is `mode=music|speech` with it (there is nothing to hear). Give the
audio or the length, never both. An even split proves itself, so a length
needs only `max` at least `min`: a range tighter than twice (Veo 2's true
5–8 s, given as `min=5 max=8`) splits every length some count of scenes
covers — 30 → 7, 7, 8, 8 — and refuses one in a gap, naming the lengths that
split (9 s: "8 s or 10 s can").

**A script** (productions P4): `script=<file.txt>` is a narrated piece with no
audio yet. Its sentences (split on `. ! ?` and line ends; `#` headings and
blank lines say nothing) are read at a narrator's pace — 150 words a minute,
at least a second a sentence, a breath after each — and cut at sentence ends
by the same legal-length rule as speech: short sentences run together, a long
stretch splits at the sentence end nearest its middle. Mode `scripted`, source
`script`, each segment labelled with what is said over it. No program runs.

**Footage** (productions P4): `footage=<folder>` is a film of your own clips
(`.mp4`, `.mov`, `.m4v`). One segment per clip, in name order, each as long as
ffprobe reads it — no render length applies, the take is the clip. Mode
`footage`, source `footage`, each segment labelled `footage/<name>`.

Give exactly one of `audio`, `length`, `script` and `footage`.

dj plays it: `plugin_call cutlist cuts audio=<track>
output=.xlii/agents/dj/film/cuts.json` — the door makes the seat's own
folder the first time. Without a track:
`plugin_call cutlist cuts length=30 output=.xlii/agents/dj/film/cuts.json`.
