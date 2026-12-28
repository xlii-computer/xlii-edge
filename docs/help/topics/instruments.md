# Instruments — local programs as plugin cards

An **instrument** is a plugin card (`style: instrument`) for a program on this
box — mpv, VLC, ffmpeg, GIMP, Inkscape, LibreOffice, FreeCAD, OBS. Same file, lint,
vault and palette as an API plugin; instead of a URL the card names a
**probe** (a binary on PATH or a desktop entry), a **transport** (`argv` runs
a list, never a shell; `ipc-socket` speaks JSON lines to one process per
sitting; `tcp` sends lines to a local port) and a **risk** class per action:
`observe` reads, `act` changes something with a way back, `capture` turns on a
camera, microphone or screen recorder and needs a `trust: always-confirm` card.

**The ledger.** `xlii doctor --instruments` (or Doctor's `instrument_scan`
from a seat) evaluates every card's probe without running anything, lists the
network shares the machine reaches (mounts, systemd automounts, gvfs, the file
manager's bookmarks), and saves the result under the config dir. Every seat's
`[house]` brief carries it, so Stork and Howie propose from what is really
here. With `propose_remotes` Doctor also proposes a `/remote add` line per
bookmarked host; you approve it on the tape. The ledger also reads which pip
extras of xlii import in its own interpreter (`pdf-render`, `tui`, `web`,
`daemon`, `remote`, `mcp`, `files`, `pdf`, `pinecone`, `webdav`, `smb`), and
says which interpreter read them: a venv without `pymupdf` shows `pdf-render
extra: not installed · <xlii's python> -m pip install 'pymupdf>=1.24'` — the
extra's own requirements, never `xlii[…]`, which an editable or older install
cannot resolve; a uv-made venv without pip gets `uv pip install --python
<xlii's python> …`, and a venv with neither gets the reason instead of a line.
With `propose_extras` (`true`, or a list of the extras asked for) Doctor puts
the line on the tape as a proposal row with its `!`: approve runs it through
your own shell door, where `python -m pip install` is graded as the package
manager it is (a network command, confirmed at your tier like `pip install`);
on the REPL or TUI front door, where no row can land, Doctor hands you the line
instead. `xlii doctor --instruments` prints the same lines in their terminal
form, without the `!`. Doctor never runs pip. `pdf-render` brings `pymupdf`,
the renderer a later card will draw PDF pages with where poppler is absent (no
card yet); the `pypdf` card reads text and splits pages on every install.
The `mugshots` card draws seat faces from mugshots.bot (keyless, `v=1`
pinned): `lineup` a name, pick a number, `portrait` it as a `.png` — drawn on
this box by `rsvg-convert`, `inkscape` or ImageMagick — and Iris proposes it
as the seat's icon. The `magick` card is Iris's sketchbook: `draw` takes an
ImageMagick 7 recipe — the arguments after `magick`, without the output — and
draws charts, badges, buttons and shapes to a new `.png`. Every token is
checked before ImageMagick runs (no `@file`, `text:`, `msl:`, URL, path or
second output; pictures only as `input1`..`input3`, named `$1`..`$3`), and
ImageMagick runs under the card's own security policy. It needs the `magick`
entry point of ImageMagick 7; a box with only `convert` leaves it absent.
Three cards only read (P5.0): `mediainfo info file=…` says what a song, a
video or a picture is — the container and every stream, as `key: value`
lines — and `exiftool read file=…` lists every metadata tag (camera, lens,
dates, software, IPTC, XMP), both for the DJ and Iris. Location tags (GPS,
a phone video's place) are counted and named, never shown: the answer says
`location data: present (…) — not shown` (a caption or comment that names
a place in its own words is shown as written); read coordinates in your own
terminal, and `strip-exif` a copy before a picture leaves the box. The
`sqlite3` card (Biff's, and yours from `/play`) reads a database file — a
seat's only in its own area, and not while a writer's `-wal` or `-journal`
beside it holds changes: `tables db=…` lists the schema, `query db=… sql=…` runs one
SELECT, WITH or reading PRAGMA (at most 200 rows). No sqlite3 program
runs: the statement runs inside xlii on Python's own sqlite3 module, on an
immutable read-only URI, and SQLite asks an authorizer about every step of
it — only this database's tables and views (never a virtual table), its own CTEs, a list of plain
functions and the reading pragmas pass; a write, ATTACH, a transaction or
any other function is refused by name, so nothing is written. Each card
runs with no file it may write, and what it returns reaches a seat's brain
fenced, as strangers' words.
The `grok-video` card renders film scenes on grok-imagine with your own xAI
key (grok-film G1, 2026-10-15). Everything lives in one production folder on
the desk, `.xlii/agents/iris/film/<name>/` (never `~/.xlii/agents/`, no
symlink from `.xlii` down): `start` takes a prompt, 6 to 15 seconds and up to
14 reference pictures from that folder (7 and at most 10 s on
`grok-imagine-video`), each read once and sent as a re-drawn PNG, all refused
before any request otherwise; it is paid, so it is always your `/play` line,
one render per line, and its preview shows the scene, the length, the refs and
`≈ $X for N s`. `status request=<id>` answers `running`, `done` or
`failed <reason>` first — a durable job's wait step polls it until
`done|failed` — and `done` saves `renders/<id>.mp4` as a new file; done and
failed are final. `last-frame` pulls a clip's final frame into a new `.png`
with ffmpeg for the next scene. Nothing renders while the house is DARK.
`stitch` (grok-film G2) makes the film once every take is approved and spends
nothing: `clips=renders/a.mp4,…` (or `scenes=` a list in the folder),
`audio=` the track copied into the folder, `cuts=cuts.json` and a new
`output=…/film.mp4`. The takes play in order over the original audio, each
cut or held to its segment within half a frame, the film exactly as long as
the audio; the first take sets the size and frame rate, `crossfade=` (0 to
2 s) fades across the cuts. Every input must be a real file inside the
folder (no symlink, no hard link) and the track a plain audio or video file;
nothing is written over; a 300-scene film takes no more memory than an
eight-scene one. It needs ffmpeg and the free space for the film.
`audio=clips` is a film with no track: each take keeps its own sound
(silence for a take with none), and the film is as long as the cut list.
`image=` names the picture that leads a scene in (the film's last frame of
the scene before); grok-imagine takes it as one more reference.

The film task (`/tasks --durable film`) puts the cards together. Give it what
you already have: `track=` a song or a recorded narration (or `length=` for a
film with no audio), `brief=` the idea or the script, and `canon=` a folder of
your own pictures of the cast and the places. Each canon picture is copied
into the production folder's `refs/` under its file name (`sample_cast.png` →
`refs/sample_cast.png`), and scribe names it in the scenes. Iris draws only the
pictures that are not there, and never draws over one of yours. Ask Mojo or
Iris for a video and they ask for these first.

A film's timeline comes from exactly one of: `track=` (cut to the music, or
to a recorded voice's pauses), `length=` (even scenes), `script=` a narration
script (read at a narrator's pace, 150 words a minute, cut at sentence ends),
or `footage=` a folder of your clips (one scene per clip). Clips in your
`canon=` folder land in `footage/` and can be scenes of their own. Every scene
has a kind: **generated** (rendered from its prompt, the only kind that is
paid), **footage** (one of your clips), **still** (a picture held for the
scene) or **title** (text on black). The clips, stills and titles are made
for free before any render is asked, and you see them with the scenes. When the film is stitched, the
job's last line is the receipt — `film <name> done — 3 scenes · 1 reroll · 4
renders ≈ $3.12 at list price · 30.000 s — .xlii/agents/iris/film/<name>/film.mp4`
— and the face lays it on the tape with the film's card. Each take lands on
the tape as a card that plays before its keep-or-reroll question, so you watch
it first; a no renders that scene again, and only that scene.

The `radio` card (proposals/radio.md R0) puts dj's music on the air on your
own network: `/play radio start list=sunday` (a setlist dj saved) or
`folder=~/Music/Album`, `shuffle=yes` on ask, then `status` and `stop`. Anyone
in your tailnet tunes in at `http://<this box>:8740/radio` — a phone browser,
VLC — and this box at `http://127.0.0.1:8740/radio`. One encode serves every
listener. It never listens beyond your tailnet; a device shared in from
someone else's tailnet needs `radio.allow` in `config.json`, `radio.deny`
keeps one out, `radio.only_mine` keeps it to your own devices. It never
starts by itself, and goes off when the house is DARK or nobody has listened
for 30 minutes. dj drives it: ask for the Sunday list, "skip this", "play that
album next" or "what's on?" (`now`: the track by its tags, what is up next,
who is listening). An install from before 2026-10-24 gives dj the card with
`/seat restock dj`.

The `gemini-video` card (google-ecosphere G1, built 2026-10-19) renders the
same scenes on Google's Veo with your Gemini key (`xlii auth set gig
GEMINI_API_KEY`): grok-video's actions — `start`, `status`, `last-frame` — and
its production folder and checks, so the film task takes either
(`engine=gemini-video`). `start` asks Veo for one scene (`predictLongRunning`):
a length the model takes (8 s on Veo 3, 5 to 8 on Veo 2, 4, 6 or 8 on Veo
3.1), `image=` the first frame, and on Veo 3.1 `last_frame=` and up to 3
`refs=`; each picture read once and sent re-drawn; your line every time, its
preview showing the price (Google's list price per second, read 2025-10 — to
verify; `xlii models list --provider gemini --all-models` shows the ids your
key sees). `status` polls the operation and saves `renders/<id>.mp4` as a new
file, downloading it with the key only from Google's own host (a link
elsewhere must be https to a public host, and gets no key). Join the takes
with `grok-video stitch`: it reads any MP4 and needs no xAI key.

The `gemini-image` card draws (`generate`: Imagen 4 by default, or
`gemini-2.5-flash-image`) and edits (`edit`: Gemini's native image editing of
a picture you have) on the same key — Iris's pictures with no xAI key. Both
are your line with the price in the preview (or a spend grant naming
`gemini-image:generate` / `:edit`); the picture edited is read once and only
its pixels sent; the result is always a new `.png`.

The `gemini-speech` card (antigravity-google-parity §3.2, built 2026-10-28)
speaks on the same key through the voices registry's `gemini` engine
(`xlii/voices.py`): `speak` reads a text in one of Gemini's 30 prebuilt
voices into a new `.wav`; `script` checks a two-host script (`Name: words`
turns) and keeps it in a seat's brief folder on the desk,
`.xlii/agents/<seat>/brief/<name>/script.txt`, answering its pin; `dialogue`
speaks the pinned script in two voices (multi-speaker passes, joined) into a
new `brief.wav` beside it. `speak` and `dialogue` are your line with the
price in the preview (or a spend grant); the `audio-brief` task runs the
three in order.

The `gemini-music` card (antigravity A3, built 2026-10-28) makes music on
Google's Lyria with the same key: `generate-clip` a 30-second clip or loop
(Lyria 3 Clip, `lyria-3-clip-preview`, $0.04), `generate-track` a full song
of a couple of minutes (Lyria 3.5, `lyria-3.5`, $0.08; `lyria-3-pro-preview`
too), from a prompt and optionally one picture to score (`image=`, read once
and sent re-drawn as a PNG). One `POST /v1beta/interactions` per line; the
track comes back as MP3 and is written as a new `.mp3`, with the lyrics or the
song's structure Lyria sent shown under it. Both are your line with the price
in the preview (or a spend grant naming `gemini-music:generate-clip` /
`:generate-track`); prices are Google's paid tier, read 2026-10-28 (Lyria has
no free tier). Every track carries Google's SynthID watermark; what you may
do with one is Google's Gemini API terms'. No seat holds the card by default.

The `cutlist` card is the DJ's cut list for a film (grok-film G0, built
2026-10-15): `cuts audio=<track> output=.xlii/agents/dj/film/cuts.json`
hears the track and writes a new `cuts.json`, one segment per scene, each
6–15 s, covering the audio from start to end. Music cuts where sections
change, on the beat they change on, with the bar lines found from the
music itself rather than from the first beat aubio heard; a silent intro or
outro gets its own cut where the music starts and ends. Speech cuts in the
middle of pauses; `mode=auto` picks speech when pauses cover a tenth of the
track. A piece under 6 s merges with a neighbour, one over 15 s splits at
the bar line or pause nearest its middle, and every segment says why its
cut is there. The length that counts is what the file decodes to; a track
over 30 minutes, a list format that reads other files, or a file that
decodes to silence is refused. A seat writes the list only in its own
area. It needs ffmpeg, and `aubio` (aubio-tools) for music. For a film with
no track, `cuts length=30 output=…` reads no audio: the length is split into
even scenes of about 10 s (whole seconds when the length is), mode `even`.
`engine=gemini-video` (the film task passes its engine) takes the scene range
from the renderer instead — Veo's 4 to 8 s — and a length's even split needs
only `max` at least `min` (`min=5 max=8` splits 30 s as 7, 7, 8, 8 and refuses
9 s, naming 8 or 10); a track keeps the rule that `max` is at least twice
`min`.

The `gemini-sandbox` card (proposals/google-ecosphere.md, built
2026-10-18) puts Google's own tools in any seat's hands on your Gemini key —
the gigwork gemini preset's (`xlii auth set gig GEMINI_API_KEY`, or the card's
`set-key` form). `exec` sends exact Python (on stdin, never a command line) to
Google's remote sandbox and refuses any answer from code it did not send; a
CSV, TSV, JSON or text file of at most 256 KiB can ride along, and a chart
comes back as a new `.png`. `ground` answers from Google Search with the
searches and the sources, `ground-url` reads up to 20 public pages as well.
What it sends leaves the box and bills the key (a fraction of a cent a call
on `gemini-2.5-flash`); the key goes only in the `x-goog-api-key` header,
nothing goes while the house is DARK, and every answer reaches a seat fenced.
A seat you asked directly plays `exec` and `ground` itself; on a background
ticket they need a spend grant you approved; `ground-url` is always your line,
its preview showing every page, and a seat names plain pages only.
Google asks that a grounded answer be shown with its sources and its "Search
suggestions" chip: the answer lists the sources and says when the chip came.
When a seat's `ground` lookup named sources, the face draws them as small
link chips under the seat's reply (antigravity A3) — the card's own list,
read by code; Google's suggestions HTML itself is never drawn.

The `gemini-study` card (proposals/antigravity-google-parity.md A4, built
2026-10-28) asks Gemini about a long video, a recording or a big PDF for a
seat on any brain, on the same key: `ask file=… question=…` uploads the file
to Google's Files API (up to 2 GB; a PDF up to 50 MB and 1000 pages), waits
until Google has processed it, and answers — `timestamps=yes` gives each
point its `MM:SS` moment or its page, `detail=low` reads a long video at a
third of the tokens. The copy on Google is deleted after the answer, after a
refusal, an error, a lost answer or the clock alike, and the answer's last
line says what happened to it. It is your line every time (or a spend grant
naming `gemini-study:ask`): the preview names the file, its length and the
most the ask can cost, and Google's own token count must fit that ceiling
before the question goes — over it, nothing is billed. The upload is named
`xlii-study-…`, never after your file; `files` lists any copy a failed
cleanup left and `forget` deletes one.

The `osv` card asks OSV.dev, Google's open vulnerability database, about a
project's locked dependencies — keyless, free, only while the house is LIVE.
`scan` reads `uv.lock` and `package-lock.json` (the desk's, or `path=`) and
lists each vulnerable package and version with its advisory ids, severity
(GitHub's word, a CVSS 3 score) and the version that fixes it; `query
package=… version=…` asks about one. Only packages from PyPI and npm leave
the box — the project itself, paths, git checkouts and other indexes are
named and held back. Every advisory reaches a seat fenced.

The `yt-dlp` card (proposals/google-ecosphere.md §3.5, built 2026-10-19)
reads a YouTube video through your own yt-dlp (2025.02.19 or newer). `info
url=…` is a look: title, channel, date, duration, chapters, tags, the
description and which subtitles the video has (a playlist read flat, 50
videos at most). `transcript url=… into=<a NEW folder in your own area>`
fetches subtitles only — the video's own track, else YouTube's automatic one
(`langs=en,de`) — and writes only cleaned text, `transcript.txt`: a `[m:ss]`
stamp every 30 seconds, a speaker's own brackets made parentheses. Seats'
looks share a day cap, `ytdlp_looks_per_day` (50; your own line is not
counted); a yt-dlp 2025.11.12 or newer runs YouTube's challenge on deno
(`--js-runtimes deno`), never fetching a script (`--remote-components` is
never passed). The link must be YouTube's
(`youtube.com`, `m.`, `music.`, `youtu.be`), http(s), one video; yt-dlp gets
the link rebuilt from its id, with no config file, no plugins, no `--exec`,
no cookies and its own downloader, never a live stream. Everything it says
reaches a seat fenced, as strangers' words. The `youtube` card reads the
public side: `channel-rss channel_id=UC…` needs no key; `search`, `video`,
`channel`, `playlist-items` and `comment-threads` use your YouTube Data API
key (`xlii auth set youtube YOUTUBE_API_KEY`) and cost quota units — 100 a
search, 1 for the rest, 10,000 a day by default.
The Google Workspace cards (proposals/google-ecosphere.md G3, built
2026-10-19) each sign in on their own with the one Desktop OAuth client you
stored with `gdrive.set`: `xlii auth google drive|gmail|calendar` prints the
exact scopes, opens Google's consent page, and keeps that card's grant in its
own reserved vault slot (`xlii:google:<card>`), which no card can read.
`gdrive export file=<path, id:<id> or link>` reads a Google Doc as Markdown or
text, a Sheet as CSV, and Slides as text (16,000 characters shown, or a new
file with `to=`). `gmail` lists (`inbox`, `search query=…`) and reads
(`read-thread id=…`) threads as text with links written out, and
`create-draft` saves one draft in Gmail's Drafts. Google's compose grant can
send, but the card has no send action and xlii refuses every Gmail send
request. `gcal upcoming` and `agenda` read your primary calendar, and
`propose-event` adds one event with no guests (it needs
`xlii auth google calendar --events`). Drafts and events are always your
line, previewed exactly. Every read reaches a seat fenced. The stock `secretary`
seat holds `gcal` (speak-easy #67), `courier` holds `gmail` and `gdrive`, and
Biff and the scribe hold `gdrive` (antigravity A3); a card whose part of your
account is not connected adds nothing to its seat's brief, and a seat installed
before then keeps its own loadout until `/seat restock`.

**Traffic cards** are porter's alone (proposals/porter.md). `transmission`
speaks Transmission's RPC on loopback. Every add and remove is your `/play`
line, and every download lands in porter's inbox. `prowlarr` (W2, built
2026-10-16) searches your own Prowlarr on loopback with its API key from the
vault (`xlii auth set prowlarr PROWLARR_API_KEY`). `search query=… category=music`
answers one line per result, `r1`…`rN`, with the title, size, seeders,
indexer and the info-hash's first 8 hex — never a link — fenced as
strangers' words. The r-ids belong to that one search, live a day, and a new
search replaces them. `/play transmission add result=r3 search=s7` resolves
one in code and adds it under every transmission rule. A result Prowlarr
serves only as a `.torrent` is fetched at your approve and never before (a
grab, capped by `porter_grabs_per_day`). Porter proposes the line only when
you named the r-id ("get r3", "s7 r3") from the search you saw.
`sockseek` (W3, built 2026-10-17) is Soulseek through your own sockseek,
logged in as `porter` (another name: `xlii auth set soulseek
SOULSEEK_USER`) with a password porter makes once and keeps in the vault, in
a config file that exists only for the run.
`search query=…` answers `r1 · <filename> · 9.2 MB · 320 kbps · 4:12 ·
<user>` for audio, video and books (the same r-ids as Prowlarr's: a new
search of either replaces them). `/play sockseek get result=r3 search=s7`
downloads that one file into porter's inbox in the background; `status
id=…` says running, done or failed, `cancel id=…` stops it, and `for=dj`
hands the file to dj once it passes the check. Nicotine+ stays yours.
`yt-dlp-intake` (G2, built 2026-10-19) brings a YouTube video's audio
(`/play yt-dlp-intake audio url=…`, as YouTube serves it, no conversion) or
the video (`download url=… quality=720`) into porter's inbox on your approve,
under the same size and day caps — one video, never a playlist or a live
stream; `for=dj` hands it on once it passes the check.
`transfer` (W4, built 2026-10-17) moves single files over your own sftp and
ftp connections (`xlii remote add`). `ls` and `stat` are looks, their names
fenced. `/play transfer pull from=sftp://nas/music/a.mp3` lands the file in
porter's inbox under the transmission caps, and `for=dj` hands it on through
the same check. `/play transfer push file=<path> to=sftp://nas/up/a.mp3`
creates that name only if nothing has it, never over a file. ssh is file
moves only, and no other seat writes to a remote.

**Playing one.** Subscribe the card on the desk (`/plugin subscribe mpv` —
local-system cards need `/admin unlock` first) and the ordinary `plugin_call`
plays it. Stock cards ship with `xlii plugin --install-stock`. The instrument
is a child of the sitting: it dies with the desk, never after it.

**The DJ.** The stock `dj` seat plays your library through mpv: one folder
per set with `play-folder`, then `skip`, `pause`, `louder`, `what is this` as
talk. Bind it to a desk's startup task with arguments —
`/project startup dj-morning folder=/mnt/sample_share/Audio/Music --auto` — or run a
set by hand: `/seat run dj Play anything from /mnt/sample_share/Audio/Music/O/Osbourne, Ozzy`.

**Paths are checked at the door.** A param declared `kind: folder`, `file`
or `path` must exist before anything is sent. A player accepts any string
and reports success — the miss would come back as silence — so a typo is
refused with the nearest real name (`no such folder: …/Muzic -- A-Z/… — under
/mnt/sample_share/Audio there is no 'Muzic -- A-Z'; closest: 'Music -- A-Z'`) and the
seat plays the right one. URLs (`sftp://`, `http://`) pass through.

**Setlists.** The queue is mpv's own playlist: `queue` appends a file or a
folder to what is playing, `playlist` reads it back in order. `save-list
name=friday` keeps the queue as `.xlii/agents/<seat>/setlist/friday.m3u` on the
desk — xlii reads the playlist off the socket and writes the file; the seat
names it and nothing else, and a name with a slash is refused. The desk-bound
`list_dir` shows the folder, `load-list` plays a setlist back (`mode=append`
queues it), and a playlist you already keep on a share loads the same way. A
card declares such a save with `save: {property, to, format}`; the lint holds
`to` under `${XLII_DESK}/`, so a save lands on the desk and nowhere else.

**Listing a share.** The desk-bound `list_dir` cannot see a mount. A seat that
plays an instrument, and Doctor, get `share_ls`: one folder under a share the
ledger names, folders first, 200 names at most, read-only, anything outside
those shares refused. Given only a share root, the DJ lists its way to one
artist or album folder and plays that — never the whole library.

**FreeCAD.** The `freecad` card plays `freecadcmd` (proposals/freecad.md F0).
`version` and `look file=<a .FCStd>` only read. `export` writes a new STEP,
STL or BREP of the solids, and `box` writes a new `.FCStd` holding one box
from three millimetre sizes. The script FreeCAD runs ships with xlii; the
values ride in a JSON sidecar. FreeCAD opens a copy, with its home pointed
at a throwaway directory, and the file you named is unchanged. `import`
reads a STEP, STL or BREP into a new `.FCStd`: one `Part::Feature` named
`Solid`, or one `Mesh::Feature` named `Mesh` for an STL. It does not open
a document that already exists. `export`, `import` and `box` are your
`/play freecad …` line. No seat carries the card yet.

**FreeCAD's window.** `freecad-live` is that same window (proposals/freecad.md
F1). It attaches to a listener on `127.0.0.1` port `10015`, or opens FreeCAD
with the macro that ships with xlii, and leaving xlii does not close the
window. `look` names the document on screen. `box` adds one `Block` as a
single undo step, so Ctrl+Z in FreeCAD removes it. `export` writes a new
STEP, STL or BREP and does not save over the document. The listener accepts
those four verbs. When `freecad` is not on PATH, the open is
`flatpak run org.freecad.FreeCAD` with the same macro, and only if that
app is installed. The headless card still wants `freecadcmd` on PATH.
No seat carries this card either.

**A folder of documents.** The stock task `fcstd-step` (proposals/freecad.md
F2) plays the headless card. `files` names every `.FCStd` one level down in
a folder and the new `.step` each would become, and does not start FreeCAD.
Then `export` writes that STEP, and each file is your yes. A document that
fails leaves the STEP files already written where they are. No seat carries
the task.

Cards live beside API plugins in `~/.config/xlii/plugins/`; the `style` field
tells them apart. The design and phases: `proposals/instruments.md`.
