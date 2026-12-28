# xlii door

`xlii door` reaches the **open xlii face on this machine**. A line sent through
it runs as a turn in that face, as if you had typed it there: with its seats,
tools and memory, and painted on its tape marked `box`. That is how the Mojo
box (`proposals/mojo-at-hand.md`) asks an open xlii to do something, from any
workspace.

```
xlii door state             # is a face open here? its project, idle or working
xlii door state --json      # the same, for scripts (exit 1 when no face)
xlii door ask "have dj play some van morrison"
xlii door show              # bring its desktop window forward, from the tray too
xlii door quit              # end it the way its Exit does: save, then close
```

The Mojo box also sends `{"daemon": "start"}`, `{"daemon": "restart"}` and
`{"daemon": "stop"}` through the door. A face unlocked with `/admin unlock`
starts (or restarts) the keyed daemon with its session key, so the secret
never leaves xlii.

The door is a socket only your own user can open
(`$XDG_RUNTIME_DIR/xlii/face.sock`, mode 0600 in a 0700 folder), so there is
no token to keep and no port. One face holds it at a time. With no face open,
`ask` says so; `xlii ask --persona mojo "<line>"` is the one-off turn instead,
without seats.

## What still holds

- A DARK house refuses (`/live` to answer).
- A locked face refuses.
- A line sent while the face is mid-turn waits behind that turn and says so.
- Anything the face asks your yes for (a plan line, a paid play) still waits
  for your approve, in the face.

## Gotchas

- **Tests and embedded faces never open the door:** only a face started by
  `xlii serve --face` (the desktop app's) does.
- **`XLII_FACE_DOOR`**: a path to use instead of the default, or `off` to keep
  the door shut.

See also: `/describe mojo-box`, `/describe sessions-projects`.
