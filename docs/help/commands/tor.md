# xlii tor

`xlii tor` sets up **xlii's own tor**: a separate instance you start as your
own user, with no root. It publishes one onion service in front of a loopback
port and does nothing else. It runs no SOCKS proxy, no transparent proxy and
no DNS, so your provider traffic (xAI, Anthropic, Google, …) never rides Tor.
It is the onion rung of the transport ladder (HOWTO §13), for your own
traffic to your own box.

```
xlii tor status
xlii tor setup --door 8780
tor -f ~/.local/share/xlii/tor/torrc
xlii tor auth new phone
xlii tor auth ls
xlii tor auth revoke phone
xlii tor service install
xlii tor service status
xlii tor service uninstall
```

- **status** shows the tor this box can reach: its version, how far it has
  bootstrapped, and every onion it publishes. It tries xlii's own instance
  first, then the system tor on `127.0.0.1:9051`, or the one
  `XLII_TOR_CONTROL` names (`unix:/path` or `host:port`). It signs in with
  SAFECOOKIE only, so a program squatting on the control port is never sent
  anything made from the cookie. With no tor it says `tor: unavailable`.
- **setup --door PORT [--pages PORT]** writes `~/.local/share/xlii/tor/torrc` and the private
  folders tor wants (0700); `--pages PORT` adds a second onion for `xlii page`
  (its own address, never the door's). It refuses to replace an existing torrc without
  `--force`, and it never starts tor: you run the line it prints. On Parrot,
  this is not anonsurf's `/etc/tor/torrc` and does not touch it.
- **auth new NAME** mints one x25519 client-auth key. The public half goes into
  the door's `authorized_clients/`; from the first key on, the onion serves
  only clients that hold one. The private half is printed once and not kept
  on this box, in the two fields Orbot asks for (⋮ → **v3 Onion Client
  Authentication** → **+**): the **onion** address and the **key** (x25519,
  base32). Each gets its own QR when the `qrcode` library is installed. Orbot
  cannot scan, so point the phone's camera or Google Lens at one QR, copy,
  paste into its field, then do the other. The whole line
  (`<onion>:descriptor:x25519:<key>`) follows, for a desktop tor's
  `ClientOnionAuthDir`. It needs the onion to be published first (start the
  tor once).
- **auth ls** lists who holds a key. **auth revoke NAME** deletes that key and
  asks tor to reload; a tor that is not running reads the folder on its next
  start.

Then serve the face behind it: `xlii serve --face --port 8780 --onion-fronted`
refuses to start unless a live onion forwards to that port, and says
**onion** at startup and in `/status`. Doctor checks the rung once it is set
up.

**service install** runs xlii's tor as a systemd user unit
(`~/.config/systemd/user/xlii-tor.service`), so the onion comes back after a
reboot: it writes the unit, then enables and starts it. It refuses while xlii's
tor is already running by hand (two tors cannot share one data folder) and
names the line that stops it. A user unit starts with your login session; to
start it at boot before you log in, run `loginctl enable-linger $USER` once.
**service uninstall** stops and removes it; the onion keeps its address.
Linux only. Parrot's system tor and anonsurf are never touched.
