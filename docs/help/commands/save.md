# /save

Save a copy of a file somewhere normal: your Downloads, another of your
places, or a folder you name. A file a seat sent to the tape (the DJ's clip, a
picture Iris made) lives in a temporary folder that goes when the face closes;
`/save` puts a copy where another app can find it.

Available in the **code** and **chat** REPLs, on the TUI, and on the face in
talk or lab.

## Usage

```
/save Pendulum-The-Island-0m00-0m30.mp3            # a copy in Downloads
/save Pendulum-The-Island-0m00-0m30.mp3 music      # a copy in Music
/save dj/clips/Pendulum-The-Island-0m00-0m30.mp3 ~/Mixes
/save ~/Desktop/notes.txt documents
```

The place is one of your places — `downloads` (the default), `documents`,
`pictures`, `music`, `videos`, `desktop` — or a folder that already exists
(`~` works; a relative folder is taken from the desk). `/save` never makes a
folder. A name with spaces needs no quotes: `/save my clip.mp3` is one file,
and `/save my clip.mp3 music` saves it to Music.

**Which file a name means.** A path is that file and nothing else. A bare
name means this sitting's delivered file first — the bytes you were sent —
then the desk's shell folder, the desk, the desk's `.xlii/artifacts/` (the
way `/seat look` looks), then the seats' own areas, as the Artifacts panel
names them (`dj/clips/…`). When a delivered file wins over a file of the same
name elsewhere, the answer ends with `(the delivered copy)`. A name two seats
both have is refused with both named; give the `dj/clips/…` form.

**A copy, never a replacement.** If the name is taken, the copy is
`name-2.mp3`, then `name-3.mp3` (`archive-2.tar.gz` keeps its suffix
whole); nothing in the folder is overwritten, and a link at that name is never
followed. The file copied must be a regular file, not a link. The copy keeps
its times but never the execute bit.

**Where it never writes.** Your home folder itself, any hidden folder in it
(`~/.ssh`, `~/.config/…`; `~/.local/bin` and `~/.config/autostart` are named
when refused), any `.xlii/` folder, xlii's config folder and a seat's own
area.

The answer is one line: `saved · ~/Music/Pendulum-The-Island-0m00-0m30.mp3`.

## On the face

Every file card on the tape has a **Save** button: a menu of your places that
exist on this box, **This project** (the desk's folder) and **Folder…**, which
loads a `/save` line into the input for you to finish. The card then shows
`saved · <where>` under the name. The card also names where the file lasts
(`dj · clips/…`) instead of the temporary folder; what Save copies is still
the file you were sent. Once that temporary copy is gone, the lasting file
stands in only if it is still exactly the file that was sent (same size and
checksum).

On a remote face (the phone, a browser on the tailnet), Save downloads the
file to that device instead; only a file the sitting put on a card can be
downloaded, behind the same pairing as the face itself. A preview pairing
(pictures to look at) has no Save.

## Asking a seat

"Put it in my Music folder" to the DJ (or Iris for a picture) puts a `/save`
line on the tape; your approve runs it. A seat never copies a file out itself.
