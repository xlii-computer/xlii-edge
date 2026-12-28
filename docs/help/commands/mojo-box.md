# xlii mojo-box

`xlii mojo-box` is **Mojo one key away**: a small box from any workspace. You
type a line and her answer lands under it, and the box stays open for your next
line, so you can answer when she asks something.

```
xlii mojo-box                     # open the box
xlii mojo-box --tray              # keep Mojo's icon in the tray
xlii mojo-box --install           # the launcher + a hotkey (Super+Space)
xlii mojo-box --install --autostart   # …and the tray icon at login
xlii mojo-box --install --autostart-face   # …and xlii itself, hidden in the tray
xlii mojo-box --uninstall
```

## Live or one-off: green or blue

- **Green, live:** an xlii face is open on this machine (`/describe door`). Your
  line runs as a turn in that open session, with its seats, tools and memory,
  so "have dj play some van morrison" reaches dj. The turn shows on the face's
  tape marked `box`.
- **Blue, one-off:** no face is open. The line runs as `xlii ask --persona mojo`,
  a turn with Mojo's memory but no seats.

The box's dot and the line under its title say which one you'll get before you
type. The tray icon (`--tray`) is the same green or blue, checked every few
seconds, and its menu has **Ask Mojo**, **Show xlii**, **Quit xlii** (while
one is open), **Start daemon** or **Stop daemon** (and **Restart daemon** while it runs), and **Quit Mojo box**. **Open in xlii** in the box, and **Show
xlii** in the tray, open the face on your home desk, or bring an open one
forward, even one hidden in the tray. Clicking Show again while it is still
starting waits for it rather than opening a second.

## xlii in the tray

Every desktop xlii closes to the tray: its ✕ (and the window manager's close)
hides the window, and the session runs on. **Show xlii**, the menu's xlii
entry again, or `xlii door show` bring it back. To truly end the session:
`/exit` or `/quit`, the menu's Exit, or the tray's **Quit xlii**. It saves and
closes, and the box turns blue. `xlii-desktop --no-tray` keeps the old ✕ that
quits.

`xlii code --tauri --hidden` starts it with the window already hidden. The
box turns green and answers through it. `--autostart-face` starts it that way
at login, on your home desk (`~/.config/autostart/xlii-face-hidden.desktop`).

## The daemon in the corner

The icon's corner dot is the daemon, the XMPP mouth your phone talks to: lit
(amber) while it runs, hollow when it is off. The tooltip says whether XMPP is
connected. The tray menu has **Start daemon** or **Stop daemon**, and
**Restart daemon** while it runs.

Your daemon is keyed (the secure default): starting it needs the admin secret.
**Start daemon** goes through the open xlii first: after `/admin unlock` there,
it starts with that session's key and the tray never sees the secret. With no
xlii open, or one not unlocked, a password box asks for the admin secret once.
It goes to `xlii daemon start --key-stdin` on stdin, is never put on a command
line, and is never saved. **Stop daemon** needs no key.

**Restart daemon** is the one to use after you change its password or its env
files: it stops the daemon, waits until the old process has exited, and starts
a new one. It checks the key first, so a restart that could not start again
leaves the running daemon alone. **Start daemon** on a daemon that is already
running changes nothing and says so ("not restarted").

The daemon logs in with the password in the vault (`xlii:xmpp`, the one
`xlii jid add` stored) first, then the variable `daemon.toml` names
(`password_env`, from your shell or `~/.config/xlii/fabric.env`). Its log says
which one it used, warns when both are set and differ, and says once, as an
error, when the server refuses it.

From a terminal, `xlii daemon start [--key-stdin]`, `xlii daemon restart
[--key-stdin]`, `xlii daemon stop` and `xlii daemon status` do the same
(`--json` for scripts).

## Install

`--install` writes the launcher (`~/.local/share/applications/xlii-mojo-box.desktop`)
and a hotkey: a custom keybinding on MATE and GNOME, Super+Space unless you
pass `--hotkey "<Super>m"`. Running it again rewrites its own keybinding and
never adds a second one. On other desktops (COSMIC, KDE, …) it prints the line to
set in your keyboard settings. `--autostart` adds the tray icon to your login
(`~/.config/autostart/xlii-mojo-box-tray.desktop`). `--uninstall` removes all
of it, the hidden face's autostart included.

## Gotchas

- **GTK 3 for Python:** the box runs on whichever Python has PyGObject: xlii's
  own, else the system's. Without it, `xlii mojo-box` says what to install
  (`python3-gi gir1.2-gtk-3.0` on Debian, Ubuntu and Pop).
- **One box:** a second press of the hotkey opens the running box (or the tray's)
  rather than another.
- **Each line is a paid turn** on your home brain, live or one-off.
