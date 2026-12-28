---
id: tags
name: tags
style: instrument
description: Audio tags — read every tag of an audio file; on the owner's approve, change title, artist, album and the rest in place on mp3, flac and m4a (one file or a folder), every other frame kept, the sound never touched, a backup first and undo from it
categories: [media, audio, instrument]
effect: local-system
trust: subscription
risk: act
probe:
  binary: ffprobe
transport:
  kind: argv
actions:
  - id: read
    description: Every tag of an audio file (title, artist, album, album_artist, track, date, genre, comment, …) as key — value lines
    risk: observe
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.tags", "read", "${file}"]
    params:
      file: {required: true, kind: file, description: "Audio file (mp3, flac, m4a, ogg, opus, wav)"}
  - id: set
    description: Change the named tags of ONE mp3, flac or m4a in place — rehearsed on a copy first, a backup written before the file is touched, every other tag's value and the sound kept; an unset field is left alone. The answer names the backup
    risk: act
    untrusted_output: true
    plan: true
    output: interpret
    timeout: 120
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.tags", "set", "${file}", "--budget", "120",
           "--backups", "${XLII_DESK}/.xlii/agents/${XLII_SEAT}/tag-backups",
           "--title=${title}", "--artist=${artist}", "--album=${album}", "--album-artist=${album_artist}",
           "--track=${track}", "--date=${date}", "--genre=${genre}", "--comment=${comment}", "--clear=${clear}"]
    params:
      file: {required: true, kind: file, description: "Audio file to retag (mp3, flac, m4a)"}
      title: {default: "", description: "New title; unset leaves it"}
      artist: {default: "", description: "New artist"}
      album: {default: "", description: "New album"}
      album_artist: {default: "", description: "New album artist"}
      track: {default: "", description: "Track number, 3 or 3/12"}
      date: {default: "", description: "Year or date, 1997 or 1997-05-21"}
      genre: {default: "", description: "New genre"}
      comment: {default: "", description: "New comment (the plain one; described comments such as iTunNORM stay)"}
      clear: {default: "", description: "Fields to empty, comma separated (comment,genre) — the only way a tag is cleared"}
  - id: batch-set
    description: The same tag change on every mp3, flac and m4a directly in ONE folder (never its subfolders), in name order, at most 200, each with its own rehearsal and backup; stops at the first failure and says which files were done
    risk: act
    untrusted_output: true
    plan: true
    output: interpret
    timeout: 1800
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.tags", "batch-set", "${folder}", "--budget", "1800",
           "--backups", "${XLII_DESK}/.xlii/agents/${XLII_SEAT}/tag-backups",
           "--title=${title}", "--artist=${artist}", "--album=${album}", "--album-artist=${album_artist}",
           "--track=${track}", "--date=${date}", "--genre=${genre}", "--comment=${comment}", "--clear=${clear}"]
    params:
      folder: {required: true, kind: folder, description: "Folder whose audio files (not its subfolders) take the change"}
      title: {default: "", description: "New title (rarely the same on a whole folder)"}
      artist: {default: "", description: "New artist"}
      album: {default: "", description: "New album"}
      album_artist: {default: "", description: "New album artist"}
      track: {default: "", description: "Track number"}
      date: {default: "", description: "Year or date"}
      genre: {default: "", description: "New genre"}
      comment: {default: "", description: "New comment"}
      clear: {default: "", description: "Fields to empty, comma separated"}
  - id: undo
    description: Put a file back byte for byte as a backup of it holds it (the path an edit's answer named) — only when it is the same file and nothing has changed it since; also rolls back an edit that was cut off mid-write. Writes a backup of what it replaces
    risk: act
    untrusted_output: true
    plan: true
    output: interpret
    timeout: 120
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.tags", "undo", "${file}", "${backup}", "--budget", "120",
           "--backups", "${XLII_DESK}/.xlii/agents/${XLII_SEAT}/tag-backups"]
    params:
      file: {required: true, kind: file, description: "The audio file to put back — the one the backup is of"}
      backup: {required: true, kind: file, accept: [".json"], description: "A backup JSON from tag-backups/"}
---

# tags

`read` lists every tag ffprobe sees on an audio file — the container's, and
the first audio stream's, where Ogg keeps them — as `key: value` lines. It
reads only; a seat calls it freely.

`set`, `batch-set` and `undo` write. They are the one exception to the rule
every other card keeps (owner, 2026-10-11: "it never overwrites the orginal
source file. its always a copy … ever. period."): tags are edited in the file
where it is (owner, 2026-10-12: "in place with approval"), and only tags —
never the sound. Each is `plan: true`: a seat proposes it as one
`/play tags …` line (`propose_play`) and the owner's approve runs it.

**Formats written:** mp3 (ID3v2.3 and v2.4), flac and m4a. ogg, opus and wav
are refused by name, so is an ID3v2.2 tag, an mp3 wrapped in RIFF/WAVE and
an m4a with more than one `mdat`. `read` still covers all six.

**What is kept.** The edit goes through mutagen, frame by frame: the ID3
version stays what it was (2.3 stays 2.3; a date is TYER there, TDRC on
2.4), and every frame, atom or Vorbis key not named keeps its value —
Serato's GEOB cues and beatgrids, POPM ratings, UFID MusicBrainz ids, RVA2,
chapters, lyrics, pictures, described comments such as iTunNORM, M4A tmpo,
rtng and freeform `----` atoms, FLAC BPM and ReplayGain keys. Values, not
always bytes: mutagen re-renders what it writes (frame order, an M4A data
atom's width, a counter's width, trailing NULs), and a frame it cannot read
back stops the edit. An existing ID3v1 tag takes the named fields and keeps
the rest byte for byte; none is added. `comment` is the plain comment (no
description); `clear=comment,genre` is the only way a field is emptied. An
mp3 with no ID3v2 tag gets a v2.3 one.

**How a file is written.**

1. The file is opened once and locked for the whole verb, and split into
   its tag block, its sound and any trailing tag (mp3: the ID3v2 block, the
   frames, a trailing ID3v1; flac: the metadata blocks, the frames; m4a: the
   one `mdat` payload and what is around it).
2. The edit is rehearsed on a copy in the backups folder. The copy's sound
   must hash the same, every frame not named must read back with the same
   value (and be there by id, as the bytes say), and the named fields must
   read back as asked — else nothing is written.
3. A backup JSON goes to `.xlii/agents/<seat>/tag-backups/` on the desk
   (made 0700; an approved line runs as the owner, so it lands in
   `.xlii/agents/owner/tag-backups/`): the old tag block and trailing tag,
   the sound's hash and length, the file's inode, its hash before and after,
   the fields before and after. The verified copy is kept beside it as
   `<backup>.full.<ext>` until the file is done, and the backup line is
   printed before the file is touched.
4. The file itself is written in place from that copy — same inode, so hard
   links see it and mode and owner stay; never a rename; SIGINT, SIGTERM and
   SIGHUP wait until it is done. If another program changed its tag block
   since it was read, nothing is written. The result must equal the
   rehearsal byte for byte, else what is there is recorded and the file is
   put back at once. The mtime moves, as with any tagger (Mp3tag, Picard):
   rsync and DJ programs see the change.
5. The write starts only with three times the rehearsal's time left of the
   card's wait (`--budget`); `batch-set` shares one budget across its files.

If a write is cut off anyway (a kill, a power cut), the `.full` copy and the
backup stay: `set` on that file refuses and names the line that finishes it
— `undo file=<the file> backup=<that backup>` rolls the cut-off edit back
from the copy.

The answer is one line — `<file>: title 'old' → 'new' · backup <path>`, the
real file named when the given name is a link, and how many names see the
change when it has hard links. `undo file=<the file> backup=<that path>`
puts the file back byte for byte, only when it is still the same file
(inode) and nothing changed it since the edit (a cue Serato added since is
never undone away), and writes a backup of what it replaces first.
`batch-set` takes the mp3, flac and m4a directly in one folder, in name
order, at most 200, each with its own rehearsal and backup; a link out of
the folder and a format it does not write are skipped and named; it stops at
the first failure and names the files done.

Writing needs mutagen, the optional `[audio]` extra (`pip install
'xlii[audio]'`; Doctor offers the line). mutagen is GPL; xlii is MIT, so it
is never required and never bundled. `read` needs only ffprobe.
