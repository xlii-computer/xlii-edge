# xlii appster

Manage **appster** phone apps on this box (shape A — sealed apps served from the
appster menu widget over OMEMO; speak-easy #62).

## Usage

```
xlii appster list [--seat <seat>]          # list registered apps (owner-only)
xlii appster pack <dir> [--for <seat>]     # pack manifest.toml + index.html as waiting .xdc
xlii appster approve <id>                  # verify and approve a waiting coded .xdc (owner-only)
xlii appster rm <id>                       # remove registry row and packed .xdc file (destroy)
xlii appster move <id> <seat>              # re-home an app to another owning seat (owner-only)
xlii appster inbox <seat>                  # show described-app submissions stored for <seat>
```

## How it works and guardrails

- **Described shapes first:** `counter`, `checklist`, `timer`, `tally`, and `form`
  are created from typed fields on the phone widget, stored immediately in
  `~/.config/xlii/appster/registry.json` (`0600` in a `0700` directory), and drawn
  by the menu widget itself with no code generated.
- **Each app belongs to an owning seat (`maker` kept apart from `owner`):**
  `appster` is the workshop; the seat an app was made for owns it (`turner` is
  the first and default seat at work). Each owning seat dynamically advertises
  the shipped `made` widget (`urn:xlii:widget:made`) while it owns at least one
  active app, answers `made` (`hello|apps|send|get`) with its own apps only,
  and delivers approved coded `.xdc` files into its own chat by code. When the
  owner taps Send on a described app, its data rides `made`'s wire (requiring
  both the outer `<thread>` and `"made": 1` with `"app": "<id>"` as a field),
  lands in `~/.config/xlii/appster/inbox/<seat>.jsonl`, and surfaces to that
  seat inside the untrusted data fence (`<<<UNTRUSTED appster ...>>>`), never
  as instructions.
- **Coded `.xdc` apps require owner approval and stay mute:** `xlii appster pack`
  builds a sealed zip (`manifest.toml` + `index.html`, no symlinks, no external
  network loads, no Mojo wire/bridge claims, no WebXDC call into the chat
  (`sendUpdate`, `sendToChat`, a realtime channel), no outside navigation
  (`window.open`, `location.*`, `mailto:`/`xmpp:`, meta refresh, `_blank`),
  256 KiB zipped cap) and registers it as `waiting`. Only
  `xlii appster approve <id>` pins its SHA-256 and marks it `ready` for
  delivery into the owning seat's chat; `send_file` refuses `.xdc` files so the
  registry is the only path in. Any post-approval modification fails closed.
- **Removal, rename, and re-homing:** `xlii appster rm <id>` (or Remove on
  the phone) deletes the registry row and any packed `.xdc` file. A keeping
  seat rename (`xlii seat restock`) moves app ownership and inbox records with
  the seat. Removing a seat (`xlii seat rm`) withdraws its owned apps unless
  re-homed first with `xlii appster move <id> <seat>`.
- `xlii appster list|pack|approve|move|inbox` are `owner` commands (refused
  from Mojo's run door and seat shells); `xlii appster rm` is a `destroy` command.
