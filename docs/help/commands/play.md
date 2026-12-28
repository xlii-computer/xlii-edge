# /play

Play an instrument — one step, or a plan of steps that run in order and stop
at the first that fails. The line a seat proposes on the tape (Iris's GIMP
edits) is a `/play` line, and your approve runs it.

Available in the **code** and **chat** REPLs.

## Usage

```
/play <instrument> <action> [k=v …] ; <action> [k=v …] …
/play gimp list-images
/play gimp open path=~/Pictures/beach.png ; auto-levels ; crop-selection ; export path=~/Pictures/beach-final.jpg
/play inkscape export-png input=logo.svg output=logo@2x.png dpi=192
```

Values with spaces or a `;` are quoted (`path="~/My Pictures/a.jpg"`). The
card need not be subscribed in this folder; typing or approving the line is
the consent, so there is no second y/N.

The shipped `pillow` (identify · resize · thumbnail · convert-format · crop · strip-exif · montage) and `pypdf` (page-count · metadata · extract-text · split · merge) cards play the same way with nothing to install — their verbs run in xlii's own interpreter and never write over the input. So does `mugshots` (lineup · portrait · sheet): seat faces from the owner's [mugshots.bot](https://mugshots.bot) — the 100 bots (or `pack=animals`) a name rolls, one drawn as a new `.png` for a seat's look, version-pinned so the same recipe draws the same face again; `sheet bookings=8,14,27,41,63` shows a lineup of five big enough to choose from (Iris recommends them), and `portrait booking=8` takes the number printed under a face. The `magick` card's `draw` (ImageMagick 7 only) draws a recipe — ImageMagick's arguments without `magick` and the output — to a new picture, every token checked before the program runs and the program held to the card's own security policy; pictures come in only as `input1`..`input3`, named `$1`..`$3`. The `slopcannon` card (paid, opt-in: `/admin unlock` then `/plugin subscribe slopcannon`) installs SLOPCANNON's own music-video skill from slop.cc and plays its driver; its `run` is the owner's approve every time, starts detached and stops at each of the service's gates (rights, quote, first-scene review) — `last` says which. The `gemini-sandbox` card (exec · ground · ground-url) hands work to Google's own tools on your Gemini key (`xlii auth set gig GEMINI_API_KEY`): `exec` runs exact Python in Google's sandbox (`code=…`, an optional `data=` file and `chart=` new `.png`) and refuses an answer from any other code; `ground` answers from Google Search with its sources, `ground-url` reads named public pages too (always your line: its preview shows every page); it bills the key a fraction of a cent a call, needs a spend grant on a background ticket, and sends nothing while the house is DARK. The `gemini-study` card (ask · files · forget) asks Gemini about a long video, recording or PDF on the same key: `ask file=… question=… timestamps=yes` uploads it to Google's Files API, answers with moments or pages, and deletes the copy on Google after, whatever happened; always your line, its preview naming the most the ask can cost. The `osv` card (scan · query) asks OSV.dev about every package `uv.lock` and `package-lock.json` lock — keyless, PyPI and npm packages only — and names each advisory, its severity and the version that fixes it. The Google cards play on their own Google grants (`xlii auth google drive|gmail|calendar`, the one OAuth client stored with `gdrive.set`): `gdrive export file=Notes/Story` reads a Doc as Markdown, a Sheet as CSV (`as=csv`) or Slides as text; `gmail` (inbox · search · read-thread · create-draft) reads threads and saves a draft in Drafts, your line every time with the exact draft previewed, and never sends; `gcal` (upcoming · agenda · propose-event) reads your primary calendar and adds one event with no guests on your line. The `grok-video` card (start · status · last-frame · stitch) renders film scenes on grok-imagine with your xAI key inside one production folder on the desk, `.xlii/agents/iris/film/<name>/`: `start` is paid and always your line, one render per line (a `/play` line with a render beside another step is refused), its preview naming the scene, the length (6–15 s), the refs and `≈ $X for N s`; `status` answers `running`, `done` or `failed <reason>` first and saves the finished clip as a new file; `last-frame` pulls a clip's final frame into a new `.png` for the next scene; `stitch` lays the approved takes over the original audio into one new `.mp4`, as long as the audio, each take cut to its segment of the cut list.

The DJ's audio cards: `tags read` lists an audio file's tags; `tags set file=… title=…` (and `batch-set folder=…` for every mp3, flac and m4a directly in one folder) changes the named tags in place — rehearsed on a copy, the sound and every other tag kept, a backup written first — and `tags undo file=… backup=<the path its answer named>` puts the file back byte for byte; the DJ proposes these, your approve runs them, and writing needs the optional `xlii[audio]` extra (mutagen); `xwax open` opens the xwax deck window on the crates you name; `reaper open` opens a REAPER project (`.rpp`) or an audio file in REAPER — any other file, or a URL, is refused.

Iris's hands (instruments P4.3): for a resize, a thumbnail, a format change, a
crop, EXIF stripped, a sheet, or a page pulled from a PDF, she plays the
`pillow` and `pypdf` cards herself — her loadout subscribes them beside GIMP,
in a house run and in her `/chat iris` room alike — and names the file she
wrote; GIMP stays the `propose_play` road for a painted edit in your window. A
picture you drop on the face is staged under the desk's `.xlii/uploads/` and
its place rides the turn, so she has a path to hand a verb. An Iris installed
before this shipped keeps her older loadout and charter (an install never
overwrites your seats): `/seat restock iris` shows what differs and, on your
yes, brings the new cards and the new charter (your choice where you edited
it), keeping her brain, lane and voice; `/seat restock iris --replace` (or
`xlii seat add iris --stock --refresh`) puts her back as shipped — your own
edits to that persona and row go with it. Neither turns on a switch she has
off (`/seat edit iris --images on` does). A verb's own line comes back to the seat that played it
(`output: interpret`: the size from `identify`, the `wrote …` receipt); a
document's words do not — `extract-text`, `image-to-text` and a PDF's metadata
are shown to you and the seat gets the receipt (`output: raw`), the same guard
every untrusted body gets.

Three found-program cards cover the same ground with the programs a desk may
have: `imagemagick` (identify · resize · crop · convert-format · composite ·
montage · strip-metadata; binds `magick` or the v6 `convert` names, and runs
the v6 names as `magick <tool>` where only v7 is installed), `poppler`
(pdf-to-images · pdf-to-text · page-count; a box without `pdfinfo` lists the
card *without page-count* and refuses that one action by name) and `tesseract`
(image-to-text · list-langs; reads only). Every writer writes a NEW file beside
an untouched input: for every argv card the door refuses an output that is the
input (by file identity — a symlink or a hard link does not slip), one that
already exists, one inside the folder a verb reads, and a folder that already
holds an earlier run's pages. An input is admitted by its header, never its
name (a PostScript file named `.png` never reaches Ghostscript), numbers have
ceilings, and `montage` never lets the program glob — xlii lists the folder
itself, images only, in name order. What the scan bound is what plays: bound to
`magick`, every tool runs under it.

## GIMP

GIMP is played through its Script-Fu server, live in the window you are
looking at, and every step lands in GIMP's own undo history — Ctrl+Z is the
brake. If GIMP is running with its server on (Filters ▸ Development ▸
Script-Fu ▸ Start Server…, port 10008), xlii attaches; if GIMP is not running,
xlii opens it with the server on; if GIMP is open without the server, the
answer says where to switch it on. xlii never closes a GIMP window.

Actions: `list-images`, `list-layers` (looks — a seat calls these herself),
`open`, `add-layer` (a file becomes the top layer; the stack underneath
stays), `auto-levels`, `desaturate`, `flatten` (the step that collapses the
stack, onto a background color, white by default), `crop-selection` (the
region you marked), `crop`, `scale`, `rotate`, `layer-name`,
`layer-opacity`, `layer-mode`, `layer-show`, `layer-hide`, `layer-up`,
`layer-down`, `export` (a flat file of the whole image; the stack in the
window stays), `export-layer`, `export-selection` (the marked region; it
says so when nothing is marked), `save-xcf` (the stack, a path ending in
`.xcf`). The newest open image is the target unless `image=<n>` from
`list-images` names another. A layer step uses the active layer unless
`layer=<n>` from `list-layers` names one.

## Plans from a seat

A card marked `plan: true` (GIMP, Inkscape) cannot be edited by a seat
directly: the seat calls `propose_play`, one `/play` line lands on the tape
with **Approve** and **Edit**, and your approve runs it.
