---
id: radio
name: Radio
style: instrument
description: dj's station on your own network — a setlist or a folder played through one encoder to every listener; a phone or any browser opens its page at http://<this box>:8740/ (player, Next, Stop, Ask dj), VLC or a car the bare stream at /radio; anyone in your tailnet tunes in, nothing outside it; on only when asked
categories: [media, audio, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  binary: ffmpeg
transport:
  kind: argv
actions:
  - id: start
    description: Put the station on — a setlist (dj's, by name, or an .m3u) or a folder of music, shuffled on ask; answers where to tune in. One station per box
    risk: act
    output: raw
    timeout: 60
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "start", "--desk", "${XLII_DESK}",
           "--list=${list}", "--folder=${folder}", "--shuffle=${shuffle}", "--port=${port}", "--talk=${talk}",
           "--live-dj=${live_dj}", "--songs=${songs}", "--length=${length}", "--vibe=${vibe}"]
    params:
      list: {default: "", description: "A setlist: its name (sunday → .xlii/agents/dj/setlist/sunday.m3u) or a path to an .m3u"}
      folder: {default: "", kind: folder, description: "A folder of music, played by path (an album in order) — give it instead of list"}
      shuffle: {default: "", enum: ["", "yes"], description: "yes plays the tracks in a random order"}
      port: {default: "", kind: number, description: "The port, 1024 to 65535 — left out: radio.port in config.json, else 8740"}
      talk: {default: "", enum: ["", "yes"], description: "yes: the station with no music — the page, Ask dj, Talk and spoken answers only (walkie-talkie); leave list and folder out"}
      live_dj: {default: "", enum: ["", "off", "on", "chatty", "cruise", "chill"], description: "Live-DJ between-track interludes (opt-in preset or on/off; overrides any #EXTXLII header in the .m3u)"}
      songs: {default: "", description: "Randomized songs-between-breaks range, e.g. '4-6' or '9-11'"}
      length: {default: "", description: "Randomized spoken break duration range in seconds, e.g. '5-10' or '10-20'"}
      vibe: {default: "", enum: ["", "mixed", "liner-notes", "night-shift", "historian", "crate"], description: "Host style for interludes"}
  - id: stop
    description: Take the station off the air
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "stop", "--desk", "${XLII_DESK}"]
  - id: now
    description: What's playing — the track by its tags and how far in, what is up next, who is listening by their tailnet names; dj answers "what's on" from this, never from memory
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "now", "--desk", "${XLII_DESK}"]
  - id: next
    description: Skip the playing track — the next one (the queue's first, else the list's next) starts at once for every listener
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "next", "--desk", "${XLII_DESK}"]
  - id: play
    description: Switch the music NOW — a setlist, a folder (an album or an artist) or a track replaces the station's list and anything queued, and starts at once for every listener; shuffle=yes on ask. For "after this", use queue
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "play", "--desk", "${XLII_DESK}", "--item=${item}",
           "--shuffle=${shuffle}", "--live-dj=${live_dj}", "--songs=${songs}", "--length=${length}", "--vibe=${vibe}"]
    params:
      item: {required: true, description: "A setlist name (sunday), an .m3u, a folder of music (an album, an artist) or one track"}
      shuffle: {default: "", enum: ["", "yes"], description: "yes plays it in a random order (a whole artist, say)"}
      live_dj: {default: "", enum: ["", "off", "on", "chatty", "cruise", "chill"], description: "Optional Live-DJ interlude preset or on/off"}
      songs: {default: "", description: "Optional songs-between-breaks range, e.g. '4-6' or '9-11'"}
      length: {default: "", description: "Optional spoken break length range in seconds, e.g. '5-10' or '10-20'"}
      vibe: {default: "", enum: ["", "mixed", "liner-notes", "night-shift", "historian", "crate"], description: "Optional host vibe"}
  - id: clear
    description: Drop everything queued up next; the station's list plays on
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "clear", "--desk", "${XLII_DESK}"]
  - id: queue
    description: Put a setlist, a folder or a track up next, after anything already queued; the list resumes after
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "queue", "--desk", "${XLII_DESK}", "--item=${item}"]
    params:
      item: {required: true, description: "A setlist name (sunday), an .m3u, a folder of music, or one track"}
  - id: https
    description: The station's https page, which the mic needs — the tailnet's own certificate for this box from tailscale cert, kept in ~/.config/xlii/radio/tls/ (0600); the page then also answers at https://<this box>:8743/. The name goes into public Certificate Transparency logs; the station stays tailnet-only
    risk: act
    output: raw
    timeout: 150
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "https", "--desk", "${XLII_DESK}"]
  - id: find
    description: Search the library — the station's own setlist or folder, dj's setlists and every track the ledger has played — for setlists, album folders and tracks whose names or tags hold every word; each with the path queue item= takes
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "find", "--desk", "${XLII_DESK}", "--query=${query}"]
    params:
      query: {required: true, description: "Words of an artist, an album, a title or a setlist name"}
  - id: like
    description: A setlist like a setlist, a track or an artist — built from the station's play ledger and the files' tags (the same artists, the most played-through first, never a track skipped in its first 30 s three times this week), shown and kept as dj's setlist like-<name>; it plays NOTHING — start list=like-<name> or queue item=like-<name> is the owner's word
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "like", "--desk", "${XLII_DESK}", "--item=${item}", "--folder=${folder}"]
    params:
      item: {required: true, description: "A setlist name (sunday), an .m3u, a track, or an artist's name"}
      folder: {default: "", kind: folder, description: "A folder of music to pick from too, beside the tracks the ledger has played"}
  - id: live-dj
    description: Turn Live-DJ between-track spoken interludes on or off on the running station, or adjust the randomized song-count range (e.g. 4-6, 9-11), break length range (e.g. 5-10, 10-20), or vibe
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "live-dj", "--desk", "${XLII_DESK}",
           "--mode=${mode}", "--songs=${songs}", "--length=${length}", "--vibe=${vibe}"]
    params:
      mode: {default: "", enum: ["", "off", "on", "chatty", "cruise", "chill"], description: "Preset or on/off (chatty 2-4, cruise 4-6, chill 9-11)"}
      songs: {default: "", description: "Randomized songs-between-breaks range, e.g. '4-6' or '9-11'"}
      length: {default: "", description: "Randomized spoken break duration range in seconds, e.g. '5-10' or '10-20'"}
      vibe: {default: "", enum: ["", "mixed", "liner-notes", "night-shift", "historian", "crate"], description: "Host style for interludes"}
  - id: break-next
    description: Queue a fresh Live-DJ spoken interlude right after the track playing now (never cuts the song)
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "break-next", "--desk", "${XLII_DESK}"]
  - id: station
    description: View or update the station's face — its custom name (or reset to the shortened Tailscale default), news/weather switches, and on_the minute digit (0-9). Works on or off the air
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "station", "--desk", "${XLII_DESK}",
           "--name=${name}", "--reset-name=${reset_name}", "--news=${news}", "--weather=${weather}", "--on-the=${on_the}"]
    params:
      name: {default: "", description: "Custom station name (up to 40 characters) for dj's ident"}
      reset_name: {default: "", enum: ["", "yes"], description: "yes clears the custom name back to the box's shortened Tailscale default"}
      news: {default: "", enum: ["", "yes", "no"], description: "Turn station news switch on (yes) or off (no)"}
      weather: {default: "", enum: ["", "yes", "no"], description: "Turn station weather switch on (yes) or off (no)"}
      on_the: {default: "", description: "Minute digit 0-9 for news/weather cadence (1 = :01, :11, :21 …)"}
  - id: news-feeds
    description: Read-only view of the daemon's configured public RSS news and podcast feeds and fresh pool counts (curation lives on the paperbot card's news-feeds verb behind owner approval)
    risk: observe
    plan: false
    untrusted_output: true
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "news-feeds", "--desk", "${XLII_DESK}"]
  - id: pool-sources
    description: Register, unregister, list, or refresh plugin cards that declare a daemon pool_source (weather first via open-meteo; off by stock default; owner's line every time)
    risk: act
    plan: true
    untrusted_output: true
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "pool-sources", "--desk", "${XLII_DESK}",
           "--op=${op}", "--plugin=${plugin}"]
    params:
      op: {default: "list", enum: ["list", "on", "off", "refresh"], description: "Operation on registered daemon pool plugin sources"}
      plugin: {default: "", description: "Plugin card id for op=on or op=off (e.g. open-meteo)"}
  - id: status
    description: Whether the station is on, what is playing, who is listening, where to tune in
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.radio", "status", "--desk", "${XLII_DESK}"]
---

# Radio

dj's music as a station on your own network (proposals/radio.md R0). Ask
for it — `/play radio start list=sunday`, or `folder=~/Music/Album` — and
anyone on your tailnet tunes in at `http://<this box>:8740/radio`: a phone
browser, VLC, a car's player. This box hears it at
`http://127.0.0.1:8740/radio`.

**One encode for everyone.** Each track goes through one `ffmpeg` at real
time into MP3, and the station hands the same bytes to every listener: ten
listeners cost what one does. A listener that falls a megabyte behind is
dropped, never waited on. The setlist plays round and round.

**Who can listen.** The station listens on `127.0.0.1` and this box's
tailnet address — never on every interface, never through Tailscale Funnel,
never on the public internet. Every tailnet caller is looked up in Tailscale
by its address: any device in your tailnet plays (your other machines, an
office's on the same tailnet). A device someone shared INTO your tailnet from
their own plays only when it is named on `radio.allow`. In `config.json`:

```
"radio": {"port": 8740, "idle_minutes": 30,
          "allow": ["their-laptop"], "deny": ["the-old-tv"], "only_mine": false}
```

`deny` keeps a device out; `only_mine: true` lets in your own devices only.
A refused caller gets a 403, and the station's log
(`~/.config/xlii/radio/station.log`) names who and why.

**Only when asked.** The station never starts by itself — not at boot, not
after a restart. `stop` ends it; so does the house going DARK, and so does
nobody listening for `idle_minutes`. `status` says what is playing and who
is listening.

**dj drives it** (R1). `now` is the track by its tags (`Artist — Title`, the
file's name when it has none), how far in, what is up next and who is
listening by their tailnet names. `next` cuts the playing track and the next
one starts at once for everyone. `queue item=<setlist|folder|track>` puts it
up next, after anything already queued; the list resumes after. Both go
through the station's own loopback door with a token only the state file
holds. The face's tape gets a now-playing line when a track starts, at most
one a minute.

**On a phone** (R2). The station has its own page at
`http://<this box>:8740/`: a player, what is on and what is coming, and
**Next**, which shows on your own devices only. Nothing to install. `start`
and `status` say its address. Behind the page is the same tailnet door as
the stream, and the station refuses Next from any other device. On the
face, `/panel radio` (or Home → Radio) is the same card: it plays the
stream on this box, shows what is on, and its Next, Now and Stop buttons
run this card's actions.

**Taste** (R3). The station keeps a play ledger,
`~/.config/xlii/radio/plays.jsonl`. Each track that ends gets one row: what
it was (tags and path), how far in, and whether it played through, was
skipped or would not play, and whether it was queued by hand. The station
process writes it, under the config folder no seat may touch, so dj reads
it but cannot change it. `like item=<setlist|track|artist>` builds a
setlist from that ledger and the tags. It takes the same artists, puts the
most played-through first, and leaves out any track skipped in its first
30 seconds three times this week, naming it. It shows the list, keeps it as
dj's setlist `like-<name>`, and plays nothing. `start list=like-<name>` or
`queue item=like-<name>` is your word.

**Buttons, not a turn** (2026-10-25). While the station is on, the face's
status bar shows it: listen / mute (this device only — the station plays on
for everyone else), next, and stop. dj's player on the box's speakers shows
there too, with pause, resume, next and stop. They run as code the moment
you press them, while a seat is mid-turn or the network to the brain is
down. The phone page has the same: a big Play / Pause for the phone itself,
and Next and Stop on your own devices.

**The request line** (R4). The phone page has an **Ask dj** box. A
request from one of your own devices, or from a device or person you name
on `radio.requests`, runs dj in its own process with four hands and
nothing else: find in the library, queue, next, now. There is no shell, no
files, no other card and no worker. dj's one line comes back in the box,
and only the device that asked sees it. Everyone else on the tailnet can
listen but not ask. Each request is a paid turn on your key, so a device
gets `requests_per_hour` (6) and your own devices 30, one at a time.
`request_line: false` turns the box off. `find query=` is the same
library search for dj's normal turns. In `config.json`:

```
"radio": {"requests": ["office-pc"], "requests_per_hour": 6, "request_line": true,
          "library": ["/mnt/nas/Music"]}
```

**Finding your music.** `find` (and the request line's `radio_find`)
searches your whole collection by folder names: artist and album folders,
any word order, punctuation ignored, so "hank williams" finds
`Williams Jr., Hank`. A NAS is too slow to walk on every request, so the
station builds an index of the folders when it comes on the air (once a
day, in the background; a big share takes a few minutes) at
`~/.config/xlii/radio/library.json`. The folders it indexes are
`radio.library`; with none named, it uses the mounted share the station's
own folder is on, and your Music folder. Until the index is ready, `find`
says so. Beside the index, `find` also searches the playing setlist or
folder, dj's setlists and what has played.

**What may go on the air.** Once the `library` card has a collection
registered (its catalog is on this box), the station plays only files under
a collection marked for the air, `/play library add name=… root=…
on_air=yes`, and not in a subfolder that collection's `exclude` names. That
holds whoever hands it the path: `start`, `play`, `queue`, a setlist, the
request line, the phone. A file under a collection that is not marked, or
under no collection at all, is refused with a line that says why and gives
the whole line that marks it; so is everything while the catalog cannot be
read. A collection keeps its `exclude` when it is added again: marking it
later with a line that names none leaves the folders it kept back off the
air. A link is judged
by the file it leads to. A house with no catalog, or with nothing registered
in it, plays as it always did. If a mark changes while the station is on, it
skips what is no longer for the air, and stops when five tracks in a row are
refused: start it again. The speakers (`mpv`) are not the station and play
any collection.

**Talking to dj** (R5). A phone browser gives a page the microphone only
over https, so the station can serve its page with your tailnet's own
certificate. Run the card's `https` action once. If Tailscale refuses
your user, it tells you the one command to run first,
`sudo tailscale set --operator=$USER`. Then stop and start the station.
The page also answers at `https://<this box>:8743/`, with a **Talk**
button: tap, say it, tap again. The clip becomes words through xlii's
voice-note path (speech-to-text on your xAI key, else your Gemini key or a
local Whisper — `stt.engine`) and runs as a request,
and the box shows what you said and dj's answer. On the plain http page,
the button's place links to the https page. The certificate's name goes
into the public Certificate Transparency logs, as every https name does;
the station stays reachable from your tailnet only.

**dj answers out loud** (R6). Under the Ask dj box, each phone picks how dj
answers:
- **Text** is the box.
- **Spoken**: the phone says dj's answer and the music dips, then comes back.
  Only that phone hears it.
- **Walkie-talkie**: no music on that phone; you talk and dj talks back.

The voice is the phone's own speech by default, which is free and stays on
the phone. For dj's own voice, set
`"voice": {"engine": "xai", "voice": "eve"}`: xAI's text-to-speech on your
key, in any voice xAI lists (helix, orion, rex and the rest: 26 when this was
written), or the 8-character id xAI gives a voice of your own (letters and
digits, at least one digit). A station that starts on the xAI voice asks xAI
for its list, at most once a day; a name that is not on it speaks as eve, and
the station's log says so once. Beside the voice, `"speed": 1.1` takes 0.7 to
1.5, and `"tone": "…"` is up to 200 characters of your own words for how dj
sounds in the Live-DJ breaks (any engine). In a break on the xAI voice dj may
use a few of xAI's speech tags for delivery (`[pause]`, `[laugh]`, `<loud>`,
`<fast>`, `<build-intensity>`, `<emphasis>`); they are taken out wherever a
break's words are shown or kept. Or set `"voice": {"engine": "gemini", "voice":
"Puck"}` (one of Gemini's 30 prebuilt voices, on your Gemini key; a WAV the
stream's encoder takes like any track). Or set `"voice": {"engine":
"elevenlabs", "voice": "…"}`: ElevenLabs' text-to-speech in a voice id from
your own account (`python -m xlii.voices list --engine elevenlabs` asks
ElevenLabs for yours), on your ElevenLabs key, read from the vault alone:
`xlii auth set elevenlabs ELEVENLABS_API_KEY`. It stops for the day at
`"daily_chars_cap"` characters (10,000 unless set; 0 for no cap) or at
`"daily_usd_cap"` dollars (estimated). With any of these voices, your
devices also get
**On air**: dj's answer goes into the stream for every listener, a DJ break.
It cuts the track playing, and the list goes on. A break is never counted
as a skip. `start talk=yes` is a station with no music, for walkie-talkie
alone.

**Live-DJ interludes** (`live-dj`, `break-next`). Opt-in between-track spoken
breaks that pre-buffer while the current song finishes and slide cleanly
between tracks without cutting the song. Pick a randomized song-count range
(`songs=4-6`, `songs=9-11`, or presets `chatty`, `cruise`, `chill`) and a
randomized spoken duration range (`length=5-10`, `length=10-20`), plus a host
vibe (`mixed`, `liner-notes`, `night-shift`, `historian`, `crate`). Spoken
breaks are logged to `~/.config/xlii/radio/interludes.jsonl` so dj does not
repeat anecdotes on the same playlist, and Live-DJ re-shuffles the playlist on
each full loop. An `.m3u` playlist can carry an optional `#EXTXLII:` comment
header (`#EXTXLII: live-dj=yes songs=4-6 length=5-20 vibe=night-shift shuffle=yes`)
that other players ignore while xlii uses it as that playlist's default.

**Station face** (`station`). Keeps the station's custom name (up to 40
characters, falling back to the box's shortened Tailscale address + `TS`, e.g.
`100.8 TS`, or `xlii radio` offline), news and weather switches, and `on_the`
minute digit (`0`–`9`) in `~/.config/xlii/radio/station_face.json`. Works on or
off the air, rides the dj remote's state (carrying `not_yet` for any switched-on
kind that has no source wired yet), and hands the active ident to Live DJ.
News and weather switches report honestly when no public news feeds or station
weather location are wired yet; nothing private or from courier's inbox goes on
air.
