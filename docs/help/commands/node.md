# node (CLI)

Stamp a **limb** of this house. Same Mojo, named body — not a second throne.

```
xlii node setup                 # names it node1, node2, …
xlii node setup node1 --remote node1
xlii node setup --remote node1 --gig kimi
```

Limbs are **nodeN**, not hostnames. One JID per body (`node1@`) — same as
`throne@`, not a second `*desk` account. Phone DMs that JID. `/remote-control
open` on Face (no TOTP) or phone `/admin <code>` then `/remote-control` makes
that Conversations contact Mojo + `$` lab until drop or 5 minutes idle.
Management key never leaves the throne. `--new-key` / `--mint-xai` are reserved
options (dedicated SSH key; capped child key).

Face: **Xlii → Install node…** (`install://`).

## Recording a node's Anthropic key

```
xlii node setup cloudbox --anthropic-key-id apikey_01Abc…   # the id, from the Console's API keys page
xlii node setup cloudbox --forget-anthropic-key
```

Anthropic keys are made in the Console, never by API, so the throne cannot
know which key a node holds unless you tell it. Record the key's **id** (it
starts with `apikey_`; a pasted key is refused and nothing is stored). The id
is what `xlii dark <node> --cut` sets inactive when a node has to be cut off.
The xAI child key needs no such step: `--mint-xai` records its id itself.

## Installing xlii on the node

```
xlii node install node1 --remote grokbot --dry-run   # probe and plan; change nothing
xlii node install node1 --remote grokbot             # build, copy, install, roster
```

`node install` puts this throne's xlii on another machine over its `sftp://`
remote. It runs only at the desk, from a terminal: a seat, a job or the phone
is refused before anything is sent. Then:

1. **Probe**, read-only: the box's system, Python, `pipx` or `uv`, free space,
   and the xlii already there.
2. **Plan**: what will happen, in words. `--dry-run` stops here.
3. **Build** a wheel from this checkout (`uv build`).
4. **Copy** it to `~/.cache/xlii-install/` and check its sha256 on the box.
5. **Install** with the box user's own `pipx` (or `uv tool`), never `sudo`.
6. **Roster** it with `xlii node setup` if this throne doesn't know it yet.

It asks before each step that changes the box, and stops on a no. Run it
again with the same wheel and it installs nothing. Nothing of the throne's
crosses: no key, token or vault value is part of anything sent. On the box,
finish with `xlii onboard`, so its own keys go into its own vault.

Doctor's `node_check` runs the same read-only probe and explains it. Doctor
offers the `node install` line and never runs it.
