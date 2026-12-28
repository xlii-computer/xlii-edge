# jid (CLI)

Mint **house XMPP addresses** from the throne. You create JIDs. A node does
not self-enroll. In-band signup stays off.

```
xlii jid house --domain home.xlii-remote.com --admin-remote cloudbox
xlii jid add me --role me
xlii jid add throne --role throne
xlii jid add daemon --role daemon
xlii jid add node1 --role node --node node1
xlii jid add --role node --node node1          # → node1@ (one JID per body)
xlii jid add sarah --role seat                 # a roster seat's own address
xlii jid ls
xlii jid show node1
xlii jid rm sarah                              # server (via the admin remote), ledger, vault
```

`--admin-remote` is an `xlii remote` name that can `sudo -n prosodyctl register`
on the Prosody host (owned house, e.g. xlii-remote.com). Empty admin remote:
the command is printed for your own server. Passwords go in the vault
(`xlii:xmpp`), never `config.json`.

`--adopt` records an account that already exists (the three machines we
stood up by hand). Face glass is `{node}desk@`, never `daemon@`.

Face: **Xlii → XMPP addresses…** (`jidmake://`). Install node seeds
`xlii jid add` for both mouths, then `xlii node setup`.

## Seat addresses

A roster seat can have its own address (`--role seat`; `--seat <name>` when
the localpart differs from the seat's name), so it can be reached, shown as
free or busy, and answer as itself (proposals/seat-jids.md). The same mint
from a session is `/seat jid <name> [localpart]`; `/seat show` lists the
address. The ledger in `config.json` is the one record of it, the password is
in the vault, and the tape never shows it: on your own server the register
line prints `PASSWORD` in its place, and `xlii jid show <local> --reveal` in a
terminal gives it once. Removing a seat leaves its address; `xlii jid rm`
takes it off the server, the ledger and the vault, after a y/N.

When the daemon runs, each seat address with its password in the vault is
logged in on its own session in the daemon's one process, and its presence
shows the seat's state: unavailable while the house is DARK or the seat is
benched (`/seat bench <name>`, `/seat bench <name> off`), busy while a ticket
of the seat's is claimed on the job board, free otherwise. A seat with no
password in the vault is named in the daemon's log and left out.

A DM to a seat's address from a JID on the daemon's allowlist runs that
seat on it, in its own process (`xlii seat run <seat>`: its own hire and
caps, as on this box), and the answer comes back from the seat's address.
OMEMO only, as the house. A phone the house already trusts for you is
trusted by every seat; pin a new device on the house once. Anyone else, and
another seat's address, gets nothing run; a DARK house, a benched seat or a
busy one answers with one line instead. A run past 15 minutes frees the
address and says so.

A seat runs one ask at a time, in the order they came; a fourth waiting ask
is told busy. A message the server held while the seat's address was offline
is never run: when the address comes back, the seat answers once with how
many came, when, and what they said, and you send again what you still
want.
