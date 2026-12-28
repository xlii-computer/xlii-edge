# /lock

`/lock` shuts this Face's input. Serve stays up. Mojo stays. It is **not**
`/kill` and not public-serve idle-reap.

Unlock is the **overlay** on this glass (you cannot type `/unlock` into a dead
box — except the overlay's own field). Stolen phone cannot hostage the desk:
unlock here, or reboot.

## Levels (`~/.config/xlii/face.toml` `[glass]`)

| Place | Unlock |
|-------|--------|
| `home` | just the verb |
| `cafe` | TOTP (same secret as the phone's `/admin <code>`) or `[glass] pin` |
| `black` | same as café, plus opaque overlay |

Face TOTP fail counter is **not** the daemon elevation lockout.

Idle auto-lock uses `[glass] idle_s` (0 = off).

Not `/admin`: the admin gate (privileged commands, high-risk plugins) has its
own idle auto-lock — `admin_idle_minutes` in `config.json`, 15 by default —
and its own badge on the status bar. Locking the glass does not drop admin,
and admin locking does not lock the glass.

Occupancy: when `me@` has the mouth, this Face accepts **lock** and **unlock**
only.

See also: `/remote-control`, `/unlock`, `/admin`.
