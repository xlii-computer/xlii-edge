---
id: transfer
name: Remote file moves (sftp, ftp)
style: instrument
description: Porter's file moves over the owner's configured sftp and ftp connections — ls and stat are looks whose names come back fenced; pull brings one file into porter's quarantine inbox on the owner's approve, and a coded hand-off copies it to a seat; push sends one file to a remote name that does not exist yet, on the owner's approve; never a remote shell
categories: [traffic, remote, files, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  module: ftplib
transport:
  kind: argv
actions:
  - id: ls
    description: List one folder of a remote — folders and files with their sizes; a name with a control character is left out and counted, links in a name are replaced; nothing is copied
    risk: observe
    untrusted_output: true
    timeout: 60
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transfer", "ls", "--address", "${address}", "--by", "${XLII_SEAT}"]
    params:
      address: {required: true, description: "sftp://<connection>/<folder> or ftp://<connection>/<folder> — a connection the owner configured (xlii remote add); the folder is under its login home, sftp://<connection> alone is the home"}
  - id: stat
    description: Whether a remote path is a folder or a file, and a file's size against the pull cap — nothing is copied
    risk: observe
    untrusted_output: true
    timeout: 60
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transfer", "stat", "--address", "${address}", "--by", "${XLII_SEAT}"]
    params:
      address: {required: true, description: "sftp://<connection>/<path> or ftp://<connection>/<path>"}
  - id: pull
    description: Copy one remote file into porter's inbox (a fresh folder) — the owner's approve; refused over the day cap (shared with adds and gets) or porter_gb_per_add (the server's size first, then the bytes as they arrive); nothing there is opened
    risk: act
    plan: true
    timeout: 3600
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transfer", "pull", "--from", "${from}", "--by", "${XLII_SEAT}", "--for", "${for}"]
    params:
      from: {required: true, description: "The remote file — sftp://<connection>/<path> or ftp://<connection>/<path>, as the owner or the asking seat named it"}
      for: {default: "", description: "The roster seat the file is for (dj) — a durable fetch-for-remote job then copies it into that seat's downloads/ if it passes the hand-off check; never porter or a traffic seat"}
  - id: push
    description: Send one local file to a remote name that does not exist yet — the owner's approve; a name that exists is refused, never written over; for a seat's ask the file comes from that seat's own downloads/ or desk/ or a porter_push_from folder, for an ask no seat made from porter_push_from only (never a hidden folder, the config dir or porter's area)
    risk: act
    plan: true
    timeout: 3600
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transfer", "push", "--file", "${file}", "--to", "${to}", "--asker", "${asker}", "--by", "${XLII_SEAT}"]
    params:
      file: {required: true, kind: file, description: "The local file to send, as the owner or the asking seat named it"}
      to: {required: true, description: "The exact remote file to create — sftp://<connection>/<folder>/<name> or ftp://…; its folder must exist, and no part of it is hidden"}
      asker: {default: "", description: "Set by porter's proposal, never by hand: the seat whose ask it is (its file comes from that seat's own downloads/ or desk/, or porter_push_from), or house for an ask no seat made (porter_push_from only); empty is the owner's own /play line"}
  - id: handoff
    description: Copy a finished pull's file into a seat's downloads/ if it passes the hand-off check (the suffix allowlist, first bytes matching the suffix, the size cap, inside the inbox, no links) — else it is held in the inbox, named; the inbox is never changed; the owner's approve
    risk: act
    plan: true
    timeout: 900
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transfer", "handoff", "--id", "${id}", "--to", "${to}", "--by", "${XLII_SEAT}"]
    params:
      id: {required: true, description: "The pull's id (<yyyymmdd>-<hhmmss>-<6 hex>), as the pull named it"}
      to: {required: true, description: "The roster seat the copy goes to (dj) — never porter or a traffic seat"}
---

# Remote file moves (sftp, ftp)

Porter's card for files in and out over the owner's remote connections
(proposals/porter.md W4). Each action is one fixed verb of
`xlii/instrument_scripts/transfer.py`, run in xlii's own interpreter, over the
remote filesystem's own handlers (`xlii/remote_handlers/`): the connection is
one the owner configured with `xlii remote add`, its secret in the vault.

- **Looks.** `ls address=sftp://nas/music` and `stat address=…` read a
  remote. Its names are a stranger's words, even on the owner's own node: a
  name with a control character is never shown (it is counted), links in a
  name are replaced, and the answer reaches a seat's brain only fenced.
- **A pull is an intake, the owner's approve.** `pull from=sftp://nas/music/a.mp3`
  copies that one regular file into `~/.xlii/agents/porter/inbox/<fresh id>/`
  — never straight into a seat's folder — as one plain file (created
  exclusively, 0600, never through a link). The size the server says is
  checked against `porter_gb_per_add` before a byte is read, and the bytes
  again as they arrive; `porter_adds_per_day` counts pulls with
  Transmission's adds and Soulseek's gets. Nothing in the inbox is opened.
- **The hand-off** (W1's check). `pull … for=dj` posts a durable
  `fetch-for-remote` job that copies the file into
  `~/.xlii/agents/dj/downloads/` only if it passes the check — the suffix
  allowlist, its first bytes, the cap, inside the inbox, no links — and tells
  dj, counts only. `handoff id=… to=…` is the same check by hand.
- **A push never writes over a remote file.** `push file=<path>
  to=sftp://nas/backups/a.mp3` creates that name only if nothing has it: over
  sftp with an exclusive create (`O_EXCL`); over ftp, which has none, the file
  is sent under a temporary name and renamed onto the name only while it is
  still free (a file another client makes at that name in the instant before
  the rename can still be replaced on servers whose rename overwrites). Its
  folder must exist, and no part of the destination is hidden (`.ssh`,
  `.bashrc`, `.htaccess` are never created).
- **Where a pushed file may come from.** Porter's proposal carries `asker=`:
  for a seat's ask (a live seat's `ask_seat`, a seat's `assign_seat`) only
  that seat's own `~/.xlii/agents/<seat>/downloads/` or `desk/`, or a folder
  the owner listed in `porter_push_from` (global config, empty by default);
  for an ask no seat made (the owner's `@porter`, Mojo, a job — porter cannot
  tell the owner's own words from a relay) only `porter_push_from`. A line
  the owner types without `asker=` may also name a seat's area or a plain
  path under the home. Everywhere: no hidden folder below the allowed root
  (`~/.ssh`, `.config`, a desk's `.xlii`, `.git`), never the config dir, the
  vault or porter's area, no link on the path, no hard link — and a refused
  file answers one fixed line, whether or not it exists.
- **ssh is file moves only.** No verb opens a remote shell or runs a command:
  over ssh, only the SFTP subsystem.
- **The secret** is read from the vault in the script's own process, never
  rides argv or the environment, and is scrubbed from every line printed.
- **dav:// and smb://** are read through `remote://` as before; porter does
  not move files over them yet.
