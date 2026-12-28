# /admin

`/admin` is the desk's privilege gate. Commands that declare a capability
(`/project startup --auto`, `/howto fix` applying a repair, …) and high-risk
plugins (local-system · destructive · always-confirm) refuse until the session
is **elevated** with the admin secret. The same secret keys the XMPP daemon's
launch, so one passphrase governs the whole privilege axis.

```
/admin              · /admin status   — elevated? key set? the auto-lock window
/admin unlock [s]   — verify the secret → elevate this session
/admin lock         — drop elevation now
/admin set-key [s]  — set the first key, or rotate it (rotating needs elevation)
/admin clear-key    — remove the key (needs elevation)
```

Leave the secret off the line and the face asks for it in a masked prompt (the
TUI in a masked modal, the terminal with a hidden prompt). A line that does
carry it shows as `/admin unlock [redacted]` on the tape, and the face and the
TUI keep it out of their ↑/↓ input history.

`/admin lock` answers `admin locked (elevation dropped)`; `/admin clear-key`
answers `admin key cleared — admin locked`.

## It locks itself

Elevation is per session and never saved: a new session starts locked. It
also **locks itself after 15 minutes with no input from you** — the tape says
so once:

```
admin locked — 15 min idle
```

Any line you send (a command, a question, a click on the face, a palette
pick in the TUI, an answer to a confirm or a prompt) restarts the clock. A
line sent after the window passed does not revive it: the lock comes first,
then `/admin unlock` again. What is not you at the desk does not restart
it: the face's keepalive, a pane an agent's door opens, a preview viewer on the
tailnet glass, or the phone glass (its input goes to Mojo, never the gated
commands).

The window is `admin_idle_minutes` in `config.json` (whole minutes; `0` =
never auto-lock — `/admin lock` still ends it). On the face it is also
**Config → admin auto-lock** (never · 5 · 15 · 30 · 60 min idle).

The lock drops what elevation carried: the session's daemon launch key goes
with it, exactly as `/admin lock` drops it.

## The badge

The face's status bar carries a small mark beside the connection word:

| Shows | Means | A click puts in the input |
|-------|-------|---------------------------|
| `admin` + shut lock | locked — gated commands and high-risk plugins refuse | `/admin unlock` |
| `admin` + open lock + `12:04` | elevated, with the time left on the idle window | `/admin lock` |
| `admin` + open lock | elevated, no auto-lock (`admin_idle_minutes = 0`) | `/admin lock` |

It is always there — locked is the reminder. When a command or a plugin is
refused for lack of elevation the mark pulses. A click only fills the input;
nothing runs until you press Enter — and Enter on `/admin unlock` opens the
masked prompt, so the secret is never typed into the input. The phone glass
does not show it (the phone has its own elevation). In a narrow window the
word goes and the lock and the clock stay, so the connection word beside it
is never pushed off the bar.

The TUI shows the same mark compactly in the right corner of its status row
(`admin 🔒` · `admin 🔓 12:04`); it flashes on a refusal, and a click fills the
input the same way.

## Not the face lock

`/lock` shuts this face's *input* (the glass overlay, `[glass] idle_s` in
`face.toml`). `/admin` gates *privileged actions*. The two have separate
clocks and separate secrets.

See also: `/lock`, `/plugin`, `/yolo`.
