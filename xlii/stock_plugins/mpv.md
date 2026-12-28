---
id: mpv
name: mpv
style: instrument
description: Media player — plays audio or video from a path or URL (sftp:// works; a YouTube or other site link streams straight through yt-dlp, no download); a DJ's desk over one socket
categories: [media, player, instrument]
effect: local-system
trust: subscription
risk: act
probe:
  binary: mpv
transport:
  kind: ipc-socket
  launch: ["mpv", "--idle=yes", "--force-window=no", "--audio-display=no", "--input-ipc-server=${XLII_INSTRUMENT_SOCK}"]
  socket: "${XLII_INSTRUMENT_SOCK}"
actions:
  - id: play
    description: Load and play a path or URL (replaces what is playing)
    risk: act
    send: {command: ["loadfile", "${path}"]}
    params:
      path: {required: true, kind: path, description: "File path or URL — file, http(s), sftp, or a youtube.com / site link (streamed via yt-dlp)"}
  - id: queue
    description: Append a path or URL to the playlist
    risk: act
    send: {command: ["loadfile", "${path}", "append-play"]}
    params:
      path: {required: true, kind: path, description: "File path or URL"}
  - id: play-folder
    description: Play everything under ONE folder (recursively), shuffled — the DJ's set. A whole share root takes minutes to walk before the first track; name a folder.
    risk: act
    send: {command: ["loadfile", "${path}", "replace", 0, "shuffle=yes,directory-mode=recursive,loop-playlist=inf"]}
    params:
      path: {required: true, kind: folder, description: "An existing folder of music (share_ls finds one) — a typo is refused with the nearest name"}
  - id: shuffle
    description: Shuffle the current playlist
    risk: act
    send: {command: ["playlist-shuffle"]}
  - id: pause
    description: Pause playback
    risk: act
    send: {command: ["set_property", "pause", true]}
  - id: resume
    description: Resume playback
    risk: act
    send: {command: ["set_property", "pause", false]}
  - id: stop
    description: Stop playback and clear the playlist — the player goes idle and closes with the desk
    risk: act
    send: {command: ["stop"]}
  - id: skip
    description: Next track in the playlist
    risk: act
    send: {command: ["playlist-next"]}
  - id: volume
    description: Set the volume (0–130)
    risk: act
    send: {command: ["set_property", "volume", "${level}"]}
    params:
      level: {required: true, description: "0–130; 100 is unity"}
  - id: now-playing
    description: The title of what is playing
    risk: observe
    untrusted_output: true
    send: {command: ["get_property", "media-title"]}
  - id: playlist
    description: What is queued — mpv's playlist (filename, current, playing), in order
    risk: observe
    untrusted_output: true
    send: {command: ["get_property", "playlist"]}
  - id: load-list
    description: Play a playlist file (.m3u / .m3u8 / .pls) — a setlist saved by save-list, or one on a share; mode append queues it after what is playing
    risk: act
    send: {command: ["loadlist", "${path}", "${mode}"]}
    params:
      path: {required: true, kind: file, description: "Playlist file; a desk-relative path (.xlii/agents/dj/setlist/friday.m3u) resolves under the desk"}
      mode: {default: replace, enum: [replace, append, append-play], description: "replace (default) · append · append-play"}
  - id: save-list
    description: Keep what is queued right now as a setlist — .xlii/agents/<seat>/setlist/<name>.m3u on the desk, written by xlii; load-list brings it back
    risk: act
    save: {property: playlist, to: "${XLII_DESK}/.xlii/agents/${XLII_SEAT}/setlist/${name}.m3u", format: m3u}
    params:
      name: {required: true, description: "The setlist's name — letters, digits, space, dot, dash, underscore; no slashes"}
---

# mpv

The player. One JSON socket (`--input-ipc-server`) is the whole door: every
action above is one line down it, and the answers come back the same way.
mpv streams `sftp://` and `http(s)://` itself, so a NAS library needs no copy.

Listed by `xlii doctor --instruments` and Doctor's `instrument_scan`; played
through `plugin_call mpv <action>` once the card is subscribed on the desk
(proposals/instruments.md P1). `play-folder` refuses a folder that is not
there and names the closest one; `share_ls` lists a share to find it.

**Setlists.** The queue is mpv's playlist; `queue` appends a file or folder to
it, `playlist` reads it. `save-list name=friday` keeps it as
`.xlii/agents/<seat>/setlist/friday.m3u` on the desk — xlii reads the playlist
off the socket and writes the file, the seat only names it; the desk-bound
`list_dir` and `read_file` see the folder. `load-list` plays one back, or
queues it with `mode=append`.
