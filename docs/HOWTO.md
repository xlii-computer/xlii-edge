# xlii — HOWTO (the complete walkthrough)

A start-to-finish walkthrough: from a fresh machine to a personal AI substrate
you've made your own — projects, persona "custom agents", a plugin library, the
coding rail, the optional TUI, the Grok Build bridge, and the (in-development)
multi-machine fabric.

This is the **guided** doc, one of four:

- **[README](../README.md)** — the one-screen pitch + 60-second start. Read it first.
- **[GUIDE](GUIDE.md)** — what xlii is, install, first-time setup, the command map, the design thesis.
- **HOWTO** (this file) — the task-by-task walkthrough.
- **[REFERENCE](REFERENCE.md)** — architecture, full config schema, every `XLII_*` env var, the agent tool catalog, security, hooks, troubleshooting.

**Two helps, two moments.** Outside a session, `xlii help` lists the CLI
subcommands (how to set up & manage xlii). Inside a `code`/`chat` session, `/help`
lists that REPL's slash commands (how to drive the session). Run `xlii <command>
--help` for any one subcommand's full flags. (See [GUIDE §two helps](GUIDE.md#the-two-ways-to-ask-for-help).)

> Conventions: shell commands assume the `xlii` binary is on your `PATH`. If you
> didn't symlink it, prefix with `./venv/bin/` (e.g. `./venv/bin/xlii status`).

---

## The first hour (start here)

If you only have an hour, **do not read this file end-to-end**. Follow the linear
spine:

**→ [GOLDEN-PATH.md](GOLDEN-PATH.md)** — install → doctor → code → plan → plugin →
chat → switch → export.

Recovery mantra for the whole product: **`xlii doctor`**. In-session guide:
`/howto` or `/howto first-session`. Daily slash kit: `/help` (then
`/help compose` · `/help power` · `/help all`).

Everything below is the encyclopedic walkthrough once the first hour sticks.

---

## 0. What you're setting up

xlii gives you two REPLs and a curated layer underneath them:

- **`xlii code`** — a project-scoped coding agent (read/write files, run tests,
  parallel read-only workers, plan mode + the coding rail).
- **`xlii chat`** — persona-based conversation with durable, searchable memory.
  Each persona is a *portable custom agent*: instructions + memory + a tool/doc
  loadout + a pinned model.

Underneath: a user-written **plugin** library, reference **docs**, cross-persona
**refs**, an encrypted credential **vault**, and a bridge that exposes your
curated workspaces to **Grok Build** over MCP.

The thesis: **vendor provides primitives; you compose the system.**

---

## 1. Prerequisites

- **Python 3.11+**, Linux or macOS.
- An **xAI account** with a **management API key** (created in the xAI console
  under Team Settings) and at least one team you have admin access to.
- *(Optional, for the multi-machine fabric — §12)* **Tailscale** on each machine
  and an XMPP server. Skip until you want it.

You do **not** create chat API keys by hand — xlii provisions and rotates them
for you from the one management key.

### The management key — the one privileged credential

The management key can create, rotate, and revoke other API keys and manage your
collections. It is the only secret that matters, and xlii keeps it **encrypted
in the vault** — never in plaintext on disk, never in a child process's
environment. Store it once (the input is hidden):

```bash
xlii auth mgmt set
```

An exported `XAI_MANAGEMENT_API_KEY` is still read when the vault has none, but
every program your shell starts inherits an export — `xlii doctor` hints to move
it.

Everything else (the chat keys xlii mints) lives in `~/.config/xlii/config.json`
at mode `0600`.

---

## 2. Install

```bash
git clone <your-repo-url> xlii
cd xlii
python3 -m venv venv
./venv/bin/pip install -e .
```

Put it on your `PATH` (optional but convenient):

```bash
sudo ln -s "$(pwd)/venv/bin/xlii" /usr/local/bin/xlii
```

Optional extras (install only if you want that feature):

```bash
pip install -e ".[mcp]"   # the Grok Build / DeepContexts MCP bridge (§11)
pip install -e ".[dev]"   # pytest + ruff + Textual ([dev] pulls [tui])
```

TUI / Textual tests need `[tui]`. `[dev]` already pulls that extra, so
`pip install -e ".[dev]"` (or equivalently `".[dev,tui]"`) is the install for
the suite including those tests.

Confirm the install is healthy at any time:

```bash
xlii doctor          # checks install + project health, prints fixes
xlii doctor --online # also tests Collection reachability
```

---

## 3. First-time setup

One command provisions everything:

```bash
xlii setup
```

It writes `~/.config/xlii/config.json` (chmod 600), auto-discovers your `team_id`,
creates **1 primary + 8 worker** chat keys via the Management API (tune with
`--workers N`), sets a 180-day expiration on each, and auto-detects the best
orchestrator and worker models. It is idempotent — safe to re-run; add `--force`
to re-provision.

Verify (always end setup with doctor — not only `status`):

```bash
xlii doctor          # install health + fixes
xlii status          # keys, team_id, models
```

You should see doctor green (or actionable fixes), management key found,
`team_id` cached, chat keys in the pool, models configured.

### Managing your install (switch / repair / housekeep)

The first-run interview (`xlii onboard`, then "first-time setup", or
`xlii onboard --interview`) is a short run of cards: the screen clears, one
question shows with numbered choices, and you answer with a number (the word
works too), `later`, or `stop`. What you answer is written before the next
card. Right after the brain, one card asks how you want to use xlii: the face
(the desktop app, recommended), full screen in the terminal, the plain
terminal, or the face in a browser. Plain `xlii` then opens what you picked.
If the desktop app isn't installed on that machine yet, it opens the face in
your browser until it is. When you pick the face on a Linux desktop, one more
card asks whether to put Mojo on your taskbar: a yes adds her launcher, the
`Super+Space` hotkey (MATE and GNOME; other desktops get the line to set) and
her tray icon at login, and starts the tray icon now. It is the same as
`xlii mojo-box --install --autostart`; `xlii mojo-box --uninstall` takes it
off. It needs GTK for Python (`python3-gi`), and says so when that is missing.
Mojo's hand is not part of this: her own shell stays off until you turn it on
in Config. The last card lists what was set and the commands
that change each thing later: `xlii onboard --switch` (how xlii opens),
`/home <provider>`, `/model`, `/config`, `/seat` and `/onboard`.

`xlii setup` is the one-shot provisioner; the lifecycle lives in `xlii onboard` —
an interactive menu covering install, switch (brain / default memory / launch
prefs), repair (rediscover team, reprovision pool), update checks, a plan-only
leave inventory, and housekeeping. Flags skip the menu: `--switch`, `--repair`,
`--update`, `--leave`, `--housekeep`. To tidy without the wizard:

```bash
xlii housekeep       # scan projects, prune registry, gc preview
```

### (Optional) pricing for cost tracking

Add a `pricing` map to `~/.config/xlii/config.json` with USD-per-million-token
rates from your xAI dashboard:

```json
"pricing": {
  "grok-4.20-reasoning":         {"input_per_million": 5.00, "output_per_million": 15.00},
  "grok-4-1-fast-non-reasoning": {"input_per_million": 0.10, "output_per_million": 0.40}
}
```

Without it, token counts still show; cost is simply omitted (xlii never fabricates
a price). Inspect coverage anytime with `/cost` in a REPL.

---

## 4. Your first project (`xlii code`)

Inside any directory you want the agent to work in:

```bash
xlii init                 # name defaults to the directory basename
xlii init my-app          # explicit collection label
```

`init` uploads the project to an xAI Collection for RAG. A guard warns (and,
non-interactively, aborts) before bulk-uploading a home/system/oversized tree —
`--yes` skips it once you're sure. Don't want anything uploaded? Use local mode
(§10).

**Storage backends.** Collections is the default memory; `xlii init --local`
keeps a project offline (nothing uploaded); Pinecone is a first-class
alternative chosen at onboard time (shared index, per-project namespace). See
`/howto storage-backends` and
[GUIDE · Open home](GUIDE.md#open-home--compose-brain-memory-and-extras).

Open the coding REPL:

```bash
xlii code            # current directory
xlii code my-app     # a registered project by name, or a path
```

**The launch gate.** To protect on-disk state, xlii won't open a second `code`
session for a project that already has one running (it would race syncs) — it
refuses with a hint. Override deliberately with `--launch` (`-y`) or `--force`.
For quick, non-project work there are two ephemeral modes:

```bash
xlii code --preview        # open a REPL with NO .xlii, no snapshot, no sync (throwaway)
xlii code --init           # initialize a local-only .xlii here, then launch (no Collection)
```

Inside, just talk to it. Type **`/help`** for the **daily** command kit (one
screen). More surface on demand: `/help compose` · `/help power` · `/help all`.

Daily starters:

- `/plan` → read-only investigation → a numbered plan → `/execute` to run it.
- `/attach doc <name>` → durable knowledge (aliases: `/doc`; also `ref` / `bookmark`).
- `/status` → **mode · trust · surface** first, then project/attachments detail.
- `/yolo` / `/safe` → trust ladder (bash confirmation gate).
- `!<shell>` or bare shell in code → local command (no model turn when shell-primary).
- `/help power` → rail, loop, swarm, admin, and the rest when you need them.

Files on disk are the source of truth; changed files mirror to the Collection at
the end of every turn (when sync is enabled).

---

## 5. Your first persona (`xlii chat`)

A persona is a named personality with its own durable memory.

```bash
xlii chat --new sample_persona  # creates the prompt, opens $EDITOR
xlii chat                       # most-recently-used (or 'default')
xlii chat sample_persona        # a specific persona
xlii chat --list                # list personas
```

Each persona is a Collection-backed project under the hood: recent turns load
inline as history, older turns stay RAG-searchable forever via `search_project`.
Switch mid-session with `/persona <name>`; `/edit` opens the prompt; `/forget`
wipes its transcript (with confirmation).

---

## 6. Personas as portable custom agents (the loadout)

This is the part that makes a persona more than a prompt. The top of a persona's
`.md` can carry a **frontmatter loadout** — tools, knowledge, memory links, and a
pinned model — that's applied on every chat. Open it with `/edit`:

```
---
plugins: [open-meteo, hackernews]   # subscribe these plugins (invoke via /get)
docs: [my-conventions]              # auto-attach these reference docs
refs: [research-notes]              # pull in another persona's memory
model: grok-4                       # pin this persona's orchestrator model
temperature: 0.4                    # pin its temperature
---
You are a meticulous research assistant who...
```

On `xlii chat`, the loadout reconciles into the session: the plugins get
subscribed, the docs attached, the refs pulled in, and the model/temperature
pinned — no manual `/plugin`/`/doc`/`/ref`. It's **additive** (anything you attach by
hand still sticks). `/loadout` shows declared vs. active. `xlii chat --new`
scaffolds the block (commented out) so you can see the shape.

Because the loadout lives in the file, `xlii export` / `xlii import` carries the
**whole agent** — instructions, accumulating memory, and loadout — to another
machine or another person. That's the part a vendor-hosted custom assistant can't
be: yours, portable, and it remembers.

> Model tip: reasoning models follow persona/style rules less reliably than
> non-reasoning ones. Pin `model: grok-4` for direction-following personas; save
> reasoning models for research/code personas.

---

## 6b. Switching surfaces, workspaces & marks

You don't have to leave a session to change what you're doing.

- **`/code` ↔ `/chat`** — switch between the coding surface and a chat persona
  **in place**, without restarting. Each surface keeps its **own detached thread**
  (your code conversation isn't dragged into the persona's memory, or vice-versa),
  and a project's code persona is always project-local. `/chat --id NAME` jumps
  straight to a specific persona.
- **`/workspace` (alias `/ws`)** — a workspace is a named, durable set of
  attachments (the refs/docs you've attached, plus the model/temperature). Save
  the loadout you're using now, switch tasks, and `/workspace load` it back later:
  `/workspace save api-work`, `/workspace list`, `/workspace load api-work`.
- **`/mark` + `/recall`** — tag a turn worth keeping with `/mark <name>` (add
  `--window N` to capture the surrounding span). `/marks` lists them; `/marks --all`
  browses the **cross-persona** library. `/recall <mark>` re-attaches that turn as
  a reference; `/recall <persona>:<mark>` reaches *across identities* — pull a great
  answer your research persona gave into your current coding session.

These work in both REPLs (marks/recall/workspaces are shared); `/loadout` shows
what's currently declared vs. active.

---

## 7. The knowledge layer — docs, refs, plugins

The canonical session verb is **`/attach`** (Fold A). Cost shapes stay distinct:

| Command | Cost shape |
|---------|------------|
| `/attach doc <name>` | Inlined into the system prompt every turn |
| `/attach ref <mark>` | Live pointer to a saved turn (alias: `bookmark`) |
| `/detach <name>` | Remove any of the above |

Aliases keep muscle memory: `/doc` → attach doc, `/undoc` → detach, `/recall` /
legacy `/ref` for inlining a marked turn.

### Reference docs (`/attach doc` · alias `/doc`)

Static rules/specs/conventions inlined into the system prompt.

```bash
xlii doc --new my-conventions   # opens $EDITOR
xlii doc --list
```

Then in a REPL: `/attach doc my-conventions` (or `/doc my-conventions`),
`/detach my-conventions`. Attachments are durable — they survive REPL restarts
(stored in `<project>/.xlii/session.json`).

### The providers' own docs (`provider_docs`)

Mojo, Howie (`/howto`) and explore workers look up how a brain's API actually
runs in that provider's official docs, not the open web: xAI (the default),
Anthropic, OpenAI and Google (Gemini), each through its own public docs
server, with no key. Ask by name ("how does Anthropic's prompt caching
expire?") and the agent searches that provider's docs, then reads the page.
Offline, or to hide it, set `"provider_docs": false` in `config.json` (an
older `"xai_docs"` key still works).

### Refs (`/attach ref` · recall family)

Keep a marked turn as a live pointer: `/mark spark` then `/attach ref spark` /
`/detach spark` — previewable on demand, zero per-turn cost. (Attaching a whole
persona's memory is banned — personas are sealed islands; cross-persona search
is pending fabric work.)

### The media inbox (`/media`)

Files other mouths sent your persona — a phone screenshot texted to Mojo over
XMPP is persisted on the node (`~/.xlii/chat/<persona>/media/`, with a sidecar
recording caption · sender · time), carried home by `xlii fabric pull`, and
surfaced in any session:

```
/media              # newest first: name · size · age · sender · caption
/media attach 2     # drop one into the Tray — the NEXT turn's agent sees it
```

`media://` is the matching address scheme. Distinct stores, on purpose:
`artifacts://` is what xlii MADE, the Tray (`/locker`) is what THIS session
staged, `media://` is what ARRIVED.

### Plugins (`/plugin` + `/get`)

A plugin is a markdown file describing an API. Write one in a minute; subscribe to
it per project/persona; invoke by natural-language intent.

```bash
xlii plugin --new openweather   # create from template; opens $EDITOR
xlii plugin --list
xlii plugin --install-stock     # install the bundled stock plugins
xlii plugin --lint              # validate frontmatter + manifests
```

In a REPL:

```
/plugin                    # plugins subscribed in this project
/plugin all                # the whole catalog
/plugin subscribe openweather
/get the weather in Berlin # finds + invokes a matching subscribed plugin
```

If a plugin needs a credential, store it in the encrypted vault rather than a
plain env var:

```bash
xlii auth set openweather OPENWEATHER_API_KEY   # value is prompted, never echoed
xlii auth list                                  # plugins + var names (never values)
xlii auth clear openweather
```

The vault is a Fernet-encrypted file at `~/.config/xlii/vault.enc`, with the
master key in your OS keyring (passphrase fallback; `XLII_VAULT_KEY` for
headless/CI).

### Porter and Transmission (the traffic seat)

Porter is the one seat that downloads (`xlii seat add porter --stock`). Its
`transmission` card speaks Transmission's RPC on loopback only, every add and
remove is your `/play` line, every download lands in
`~/.xlii/agents/porter/inbox/<id>/`, and `remove` keeps the data.

```bash
sudo apt install transmission-daemon
sudo systemctl stop transmission-daemon      # it rewrites settings.json on exit
```

**Check the daemon you already have.** Debian's `transmission-daemon`
package starts a system service whose `settings.json` binds the RPC to
`0.0.0.0` — every address on the box — and once its whitelist is off, or
it allows your subnet, anyone on your LAN can reach it and add torrents.
Bind `rpc-bind-address` to `127.0.0.1` and set `rpc-authentication-required`
to `true`, as below. The system service also runs as its own user
(`debian-transmission`), which cannot write porter's 0700 inbox, so every
add would fail to write. Run it as your own user instead. `xlii doctor` reads
the daemon's `settings.json` when porter is on the roster (read-only: the
daemon itself is never asked). It warns when the LAN can reach the RPC: the
RPC is bound beyond loopback and its whitelist is off or lets in another
address, or it asks for no login. A wide bind behind a loopback-only
whitelist gets a milder note.

Porter's inbox is 0700 and yours, so run the daemon as your own user (a user
unit, or `User=` in a drop-in for the system unit), and in its `settings.json`
keep the RPC on loopback with a login:

```
"rpc-enabled": true,
"rpc-bind-address": "127.0.0.1",
"rpc-port": 9091,
"rpc-whitelist-enabled": true,
"rpc-whitelist": "127.0.0.1,::1",
"rpc-authentication-required": true,
"rpc-username": "porter",
"rpc-password": "<a password>"
```

Then put the same login in the vault (the values are prompted, never echoed):

```bash
xlii auth set transmission TRANSMISSION_RPC_USER
xlii auth set transmission TRANSMISSION_RPC_PASSWORD
```

The caps are yours, in `~/.config/xlii/config.json`: `porter_adds_per_day`
(10), `porter_gb_per_add` (20) and `porter_seed_ratio` (1.0); the RPC address
is `transmission_rpc_host` / `transmission_rpc_port` (127.0.0.1 / 9091, and
any host that is not loopback is refused). Porter's ledger is
`~/.xlii/agents/porter/ledger.jsonl`.

When a seat wants the files, the add names it:

```
/play transmission add magnet='magnet:?xt=urn:btih:…' for=dj
```

The preview says where they go. Your approve also posts a durable job,
`fetch-for` (`xlii job ls`, `jobs://`): it checks once a minute, for up to two
days, until Transmission says the torrent is done, then hands off. Each file
is checked in code: its suffix (audio, video, images, pdf/epub, plain text),
its first bytes against that suffix, no archives, executables, scripts,
shortcuts or disk images, no links, within `porter_gb_per_add`. A file that
passes is copied into `~/.xlii/agents/dj/downloads/`, where dj plays it. The
rest stay in the inbox, named in porter's ledger (the job's last line only
counts them). The inbox itself is never changed. If the daemon refuses the
login while the job waits, the job waits on `auth`: `xlii job runner status`
says whether the runner can open the vault. A durable runner must be going: the face while it is
open, the daemon, or `xlii job runner`. For a torrent added without `for=`,
the same check runs by hand:
`/play transmission handoff hash=<40 hex> to=dj`.

### Porter's search: Prowlarr

Porter searches torrents through your own Prowlarr, over its API on
loopback. The search is a look. Transmission downloads, and only on your
`/play` line. Prowlarr is yours to install and run: it is not shipped with
xlii.

Install it from its native package (the `.tar.gz` from prowlarr.com, run
as your own user, or a distribution package such as the AUR's) or as a
container:

```bash
docker run -d --name prowlarr -p 127.0.0.1:9696:9696 \
  -v ~/.config/prowlarr:/config lscr.io/linuxserver/prowlarr:latest
```

Keep it on loopback. In Prowlarr, under Settings → General, set Bind
Address to `127.0.0.1` (or publish the container's port on `127.0.0.1`
only, as above) and leave Authentication on. Copy the API Key from the
same page. Add your indexers under Indexers → Add Indexer. Then put the
key in the vault (prompted, never echoed):

```bash
xlii auth set prowlarr PROWLARR_API_KEY
```

The address is yours, in `~/.config/xlii/config.json`: `prowlarr_host` /
`prowlarr_port` (127.0.0.1 / 9696, and any host that is not loopback is
refused) and `prowlarr_url_base` if you gave Prowlarr a URL Base. Porter
holds the `prowlarr` card beside `transmission`:

```
@porter find "Some Album" — music
```

Porter answers one line per result, `r1 · <title> · 1.4 GB · 120 seeders ·
<indexer> · hash c12fe1c0…`, with no links. The r-ids belong to that one
search: a new search replaces them, and they expire after a day. To fetch
one, name it with a verb ("get r3", "grab r3 for dj") or with its search
("s7 r3"). Porter proposes `/play transmission add result=r3 search=s7`, and
the preview names the result, its search, the full info-hash, the size and
the tracker hosts. Porter proposes only from the search you saw. If it
searched again in the same turn, it tells you the new results instead. Your
approve adds it under every rule above (paused, the size cap by
Transmission's own reading, the inbox, the ledger, `for=`). A result that
Prowlarr serves only as a `.torrent` is fetched from Prowlarr at your
approve and never before. That fetch is a grab: Prowlarr asks the indexer
with your passkey, and the indexer counts it. Grabs are capped at
`porter_grabs_per_day` (20). The fetched file is read by porter's bounded
reader, and its info-hash must match the one the search named. Prowlarr
may redirect to an indexer's own site (the indexer's "redirect" setting);
porter never follows that redirect. When you type the line yourself after
two searches that day, name the search: `add result=r3 search=s7`.

### Porter's Soulseek: sockseek

Porter reaches Soulseek through [sockseek](https://github.com/fiso64/sockseek)
(formerly sldl), a one-shot command-line client. It is yours to install: take
the release for your machine from its releases page (`sockseek_<version>_linux-x64.tar.gz`
on a 64-bit Linux box), unpack it, and put the `sockseek` binary on your PATH
(`~/.local/bin/` is fine). xlii does not ship it.

There is nothing to sign up for: Soulseek makes an account the first time a
name logs in. Porter logs in as `porter`, makes up its own password the
first time, and keeps it in the vault (`soulseek`, `SOULSEEK_PASSWORD`). If
someone else already owns the name `porter`, the search says Soulseek
refused the login; give porter another name:

```
xlii auth set soulseek SOULSEEK_USER
```

Never give porter the name Nicotine+ uses. Soulseek allows one login
per account: when the same account logs in a second time, the server logs the
first one out (sockseek's own words: "kicked this client, probably because the
same account logged in elsewhere"; its README asks for "a separate Soulseek
account" beside a running client). Nicotine+ stays your own client, the place
you share from. sockseek shares nothing: porter's run config says so too
(`shared-files = 0`, `shared-folders = 0`).

The login never rides a command line. For each run, porter writes it into a
config file under `~/.xlii/agents/porter/soulseek/` (0600, in a 0700 folder)
and removes the file when the run ends; sockseek reads that file alone, never
your own `~/.config/sockseek/sockseek.conf`. While it runs, sockseek listens
for peers on `soulseek_listen_port` in `~/.config/xlii/config.json` (49998,
sockseek's own default, so it does not collide with Nicotine+'s 2234; forward
it on your router for faster downloads, or set 0 to run with no listener).

```
@porter find "Artist - Song" on soulseek
```

Porter answers one line per audio, video or book result, `r1 · <filename> ·
9.2 MB · 320 kbps · 4:12 · <user>`. These r-ids share one list with
Prowlarr's: a new search of either replaces them. Name one to fetch it ("get
r3"), and porter proposes `/play sockseek get result=r3 search=s7`; the
preview names the file, its size, bitrate, length and the user sharing it.
Your approve downloads that one file from that user into porter's inbox, in
the background, under the same caps as a torrent (`porter_adds_per_day`
counts gets and adds together; `porter_gb_per_add`). If more bytes arrive
than the search said, the download is stopped. `/play sockseek status
id=<id>` says `running`, `done` or `failed`; `/play sockseek cancel id=<id>`
stops it, and what arrived stays in the inbox. With `for=dj`, your approve
also posts a durable job, `fetch-for-soulseek`, which waits for the download
and then hands the file to dj through the same check as a torrent's.

Porter runs one Soulseek thing at a time on its account: while a download
runs, a new search or get is refused by name (a second login would log the
first out). Wait for it, or cancel it. Nothing is queued.

### Porter's remote file moves: transfer

Porter moves single files across your own remote connections, the ones you
add with `xlii remote add` (sftp, ftp and ftps; the secret goes in the vault
as before). Add `transfer` to porter's loadout with `/seat restock porter` (it installs the card too).

```
@porter what's in sftp://nas/music
@porter pull sftp://nas/music/a.mp3 for dj
@porter push ~/.xlii/agents/dj/downloads/a.mp3 to sftp://nas/backups/a.mp3
```

`ls` and `stat` are looks: names come back fenced as strangers' words, with
links replaced and any name with a control character left out (counted).
Every move is your approve. Porter proposes `/play transfer pull
from=sftp://nas/music/a.mp3 for=dj` only when your ask named that address.
The file lands in porter's inbox, never straight in dj's folder, under the
same caps as a download (`porter_gb_per_add`, checked on the server's size
first and then on the bytes as they arrive; `porter_adds_per_day` counts
pulls, adds and gets together). `for=dj` posts a durable `fetch-for-remote`
job that hands the file to dj through the same check as a torrent's.

`/play transfer push file=<path> to=sftp://nas/backups/a.mp3` creates that
remote name only if nothing has it. A name that exists is refused, never
written over. Over sftp the create is exclusive. FTP has no exclusive create,
so porter sends the file under a temporary name and renames it into place
only while the name is still free. A file another client makes at that name
in the moment before the rename can still be replaced on most servers. The
folder must already exist, and porter never creates a hidden name there
(`.ssh/…`, `.bashrc`, `.htaccess`).

Where a pushed file may come from depends on who asked. When a seat hands
porter the ask (dj, through `ask_seat`), the file comes from that seat's own
`~/.xlii/agents/dj/downloads/` or `desk/`, or a folder you listed in
`porter_push_from`. When no seat asked (your own `@porter`, Mojo, a job),
porter cannot tell your words from a relay, so it proposes only from
`porter_push_from`. List folders there in `~/.config/xlii/config.json`:

```
"porter_push_from": ["~/Music/to-share", "~/Projects/site/dist"]
```

It is empty to begin with. A `/play transfer push …` line you type yourself
(no `asker=`) may also name a seat's area or a plain path under your home.
A path through a hidden folder (`~/.ssh`, `~/.config`, a desk's `.xlii` or
`.git`), the config dir and the vault, porter's own area, a link and a hard
link are always refused, and a refused file gets one line whether or not it
exists.

ssh is file moves only: porter never runs a command on another box. Writing to
a remote is porter's alone now. Another seat's shell is refused `ssh`, `scp`,
`sftp`, `rsync host:`, `ftp`, `lftp`, `smbclient`, `rclone`, `curl -T`, the
xlii commands that write a remote, and `xlii remote add` or `rm` (a connection
is porter's trust root). A seat cannot write a desk whose files live on a
remote either. The shell rule is a best-effort tripwire; a seat's hire is the
real wall. Your own `/remote publish` (`/ftp`) and `xlii remote
publish` work as before.

### The stack seat: other people's stacks through their CLIs (`xlii stack`)

The `stack` seat manages hosting, DNS, databases and deploys through each
provider's own CLI, one card per CLI: AWS (`aws`), Supabase (`supabase`)
Cloudflare (`cloudflare`, through `wrangler`) and GitHub (`github`, through
`gh`). Code sorts every call
before it runs; the seat never decides:

- **read** (describe, list, get) runs at once: `/play aws read
  command="ec2 describe-security-groups"`.
- **change** (open a rule, take a snapshot, start an instance, add a DNS
  record, deploy) is a plan: the seat proposes the line and your approve runs it.
- **destroy** (terminate, delete, revoke, stop, and anything that hands out a
  credential, a permission, a shell or a copy of a whole database: `iam …`,
  `sts assume-role`, `ssm send-command`, `route53domains …`) is never on a
  card. You run it at your own terminal: `xlii stack destroy "aws ec2
  terminate-instances --instance-ids i-0abc"` asks for your admin secret,
  fresh, then the operation typed back.

A call the table does not know counts as a change. Each CLI's own login
(`aws configure`, `aws sso`) and the flags that switch identity or read local
files (`--profile`, `--endpoint-url`, `--region`, `--output`, `file://`) are
refused.

**Set up AWS.** Install AWS CLI v2 (AWS's own installer). In the console,
give the house its own IAM user (never root, never your own login) with
**SecurityAudit** and **ViewOnlyAccess**, and create an access key for it.
Then `xlii seat add stack --stock`, `/plugin subscribe aws` and `/plugin call
aws.set` (the secret goes through the form, straight to the vault, namespace
`aws`). `xlii stack status` shows each CLI, the key held (its last four
characters), and who AWS says the key is. Add narrow permissions to that user
as the jobs need them; your own `~/.aws` and `AWS_*` variables never reach the
`aws` program.

**Set up Supabase.** Make an access token for the house alone at
supabase.com/dashboard/account/tokens (a Supabase token reaches the whole
account and cannot be narrowed, so its table is strict: `db dump`, `db query`
and every key or secret read or written are destroy). `/plugin subscribe
supabase` and `/plugin call supabase.set`; the database password is optional,
only for `db push`, `db lint` and `migration list`, and it reaches the CLI by
environment, never its command line. The seat manages hosted projects by
`--project-ref`: `supabase login`, `link`, `init`, `start`/`stop` and the
other local Docker commands are refused. A change that the CLI would confirm
takes `--yes`, since its prompt cannot be answered from the seat.

**Set up Cloudflare.** `npm install -g wrangler`. Make an API token for the
house alone (dash.cloudflare.com → My Profile → API Tokens → Create Token, the
**Edit Cloudflare Workers** template, your account and only the zones it
needs; add D1, R2 or Pages edit if you use them), separate from any other
Cloudflare token. `/plugin subscribe cloudflare` and `/plugin call
cloudflare.set` (the account id is optional unless the token reaches more than
one account). `d1 execute`, `d1 export`, every secret written and any delete
are destroy; reading a stored value out (`kv key get`, `r2 object get`) is a
change; `wrangler login`, `auth`, `dev`, `tail` and `tunnel run` are refused.

**Set up GitHub.** `gh` from cli.github.com (or your distribution). Make a
**fine-grained** token for the house alone (github.com → Settings → Developer
settings → Personal access tokens → Fine-grained tokens): only the
repositories it works on, read permissions for looks, write only where a job
changes something. `/plugin subscribe github` and `/plugin call github.set`.
`gh api` is sorted by method (GET read, POST/PATCH/PUT change, DELETE
destroy). **Every merge is destroy** (`pr merge` and the merge endpoints): gh
cannot say a pull request's base before it runs, and a merge into `main` is
yours alone. So are any delete, `repo archive`, a repository's visibility,
every secret and key, a commit written straight to a branch, collaborators,
rulesets, branch protection, webhooks and any GraphQL mutation. `workflow
run`, `run rerun` and `pr create` are changes, and the line says they start a
billed CI run. gh runs from `/` with an empty config of the house's own, so
each call names its repository with `-R owner/repo`; `gh auth`, aliases,
extensions, `browse`, `codespace`, clones, downloads and `--web` are refused.

**Several keys per card (named accounts).** A card holds one default key
and any number of named ones: `/plugin call github.set account=sample-org`
stores a second GitHub token beside the first (vault namespace
`github@sample-org`), and so on for `aws`, `supabase` and `cloudflare`. A
fine-grained GitHub token belongs to one owner (your user, or one org), so
keep one per owner. A call names its account (`/play github read
account=sample-org command="repo list"`); on GitHub it also picks one by itself
from `-R owner/repo` when that owner's key is stored, and otherwise the
default runs it. The change and destroy lines carry the account
(`xlii stack destroy "github@sample-org pr merge 4 -R sample-org/site"`), and `xlii stack
status` lists every account each card holds. A key from someone you work
for goes under its own name, so it never runs your own repositories.

Every call and refusal is a line in `~/.xlii/stack-audit.jsonl`, with
secret-looking values redacted, and the account it ran on.

### Film scenes on grok-imagine (`grok-video`)

Iris renders video scenes on your own xAI key (the one `/imagine` uses) with
the `grok-video` card, in a production folder on the desk,
`.xlii/agents/iris/film/<name>/`. Every render spends, so it is your line:

```
/play grok-video start folder=.xlii/agents/iris/film/one prompt='…' refs=refs/sample_cast.png,refs/bar.png duration=8
/play grok-video status folder=.xlii/agents/iris/film/one request=<id>
/play grok-video last-frame folder=.xlii/agents/iris/film/one clip=.xlii/agents/iris/film/one/renders/<id>.mp4 output=.xlii/agents/iris/film/one/refs/scene-01-last.png
/play grok-video stitch folder=.xlii/agents/iris/film/one clips=renders/<a>.mp4,renders/<b>.mp4 audio=song.mp3 cuts=cuts.json output=.xlii/agents/iris/film/one/film.mp4
```

Iris proposes the `start` line, one render per line; its preview shows the
scene, the length, the refs and `≈ $X for N s` (xAI's list price per second,
2026-10-15). A scene is 6 to 15 seconds with up to 14 reference pictures on
`grok-imagine-video-1.5` (the default; `grok-imagine-video` takes 7 and at
most 10 s), and every ref must be a picture inside the folder. The folder is
always on the desk, never under `~/.xlii/agents/`. `status` is free: its first
word is `running`, `done` or `failed` (then the reason), and `done` saves
`renders/<id>.mp4` as a new file. `last-frame` (needs `ffmpeg`) makes the
next scene's first reference. Nothing renders while the house is DARK.
`stitch` spends nothing: the approved takes, in order, over the original track
(a copy in the folder) into one new `.mp4` exactly as long as the track, each
take cut or held to its segment of `cuts.json` within half a frame;
`crossfade=0.5` fades across the cuts. `audio=clips` is a film with no track:
each take keeps its own sound (silence where one has none), the film as long
as the cut list. `clips`, `audio` and `cuts` are named
inside the folder; `output` is named from the desk. `image=` names the picture
that leads a scene in (the film passes the last frame of the scene before);
grok-imagine takes it as one more reference.

### Film scenes and pictures on Google (`gemini-video`, `gemini-image`)

The same film road on Google's Veo, on your Gemini key (`xlii auth set gig
GEMINI_API_KEY` — the key a Gemini gig brain and `gemini-sandbox` use; Veo
needs the key's project on Google's paid tier). `gemini-video` has
`grok-video`'s actions and folder:

```
/play gemini-video start folder=.xlii/agents/iris/film/one prompt='…' image=refs/scene-1-op-1.png duration=8
/play gemini-video status folder=.xlii/agents/iris/film/one request=<id>
/play gemini-video last-frame folder=.xlii/agents/iris/film/one clip=.xlii/agents/iris/film/one/renders/<id>.mp4 output=.xlii/agents/iris/film/one/refs/scene-02-last.png
```

`image=` is the first frame (every Veo model takes one); on Veo 3.1
`last_frame=` interpolates to a last frame and `refs=` takes up to 3
reference pictures. The default model, `veo-3.0-fast-generate-001`, renders
8 s with sound at about $0.15 a second; `veo-3.0-generate-001` ($0.40),
`veo-3.1-fast-generate-preview`, `veo-3.1-generate-preview` (4, 6 or 8 s) and
`veo-2.0-generate-001` (5–8 s, no sound, $0.35) are the others — list prices
read 2025-10, to check on Google's pricing page;
`xlii models list --provider gemini --all-models` shows which ids your key
sees. The preview shows the price before your yes. Join the takes with
`grok-video stitch` — it reads any MP4 in the folder and needs no xAI key.

`gemini-image` draws and edits pictures for Iris on the same key:

```
/play gemini-image generate prompt='the fox in a bar, 35mm, warm light' output=.xlii/agents/iris/sketches/fox.png
/play gemini-image edit file=~/Pictures/fox.png prompt='give the fox a red scarf' output=~/Pictures/fox-scarf.png
```

`generate` is Imagen 4 by default (about $0.04 a picture; `model=gemini-2.5-flash-image`
is the other road), `edit` is Gemini's own image editing. Both are your line
with the price in the preview, the picture is read once and only its pixels
sent, and the result is always a new `.png`.

### Music on Google (`gemini-music`)

`gemini-music` makes music on Google's Lyria, on the same Gemini key:

```
/play gemini-music generate-clip prompt='a bright chiptune loop in C major, instrumental only' output=~/Music/xlii/loop.mp3
/play gemini-music generate-track prompt='a slow Sunday soul song, two minutes, [Verse] … [Chorus] …' output=~/Music/xlii/sunday.mp3
/play gemini-music generate-clip prompt='score this: tense, low strings' image=.xlii/agents/iris/film/one/refs/set.png output=.xlii/agents/iris/film/one/score.mp3
```

`generate-clip` is Lyria 3 Clip: always 30 seconds, $0.04. `generate-track`
is Lyria 3.5 by default: a full song of a couple of minutes, its length and
structure steered by the prompt (timestamps such as `[0:00 - 0:10] Intro`,
`[Verse]` and `[Chorus]` tags, lyrics of your own), $0.08
(`model=lyria-3-pro-preview` is the older Lyria 3 Pro, also $0.08). Prices are
Google's paid tier, read 2026-10-28 on its pricing page; Lyria has no free
tier, so the key's project needs billing on. Google suggests trying a prompt
on the clip model first; it blocks prompts that ask for a named artist's
voice or copyrighted lyrics. `image=` scores the music to one picture — a
film's key frame, a set picture — read once and only its pixels sent.

Both are your line, the price and the prompt in the preview; a seat only
proposes them, and on a background ticket they need a spend grant
(`spend_on=[gemini-music:generate-clip]`). The track is written as a new
`.mp3`, never over a file. Every track carries Google's SynthID audio
watermark; what you may do with a track you publish is set by Google's Gemini
API terms. No seat holds the card by default — add it to a seat's loadout
(the dj, Iris) if you want one to propose music.

### Google's sandbox and Search for any brain (`gemini-sandbox`)

The `gemini-sandbox` card hands a computation or a lookup to Google's own
tools on your Gemini key, whatever brain the seat runs on. Store the key once
— the same one a hired Gemini gig brain uses:

```
xlii auth set gig GEMINI_API_KEY
```

(or the keys panel, or the card's `set-key` form; a key comes from
https://aistudio.google.com/apikey). Then:

```
/play gemini-sandbox exec code='import statistics; print(statistics.pstdev([2, 4, 4, 5]))'
/play gemini-sandbox exec code='…' data=.xlii/agents/biff/desk/prices.csv chart=.xlii/agents/biff/desk/trend.png
/play gemini-sandbox ground question='Who won Euro 2024?'
/play gemini-sandbox ground-url question='What changed?' urls=https://example.com/a,https://example.com/b
```

`exec` runs the exact code in Google's remote Python sandbox (numpy, pandas,
matplotlib, scipy, sympy; 30 s at most) and answers with its outcome and
output, or "the sandbox ran different code than was sent — no result" when
Google's model ran anything but the code given. A data file (`.csv`, `.tsv`,
`.json`, `.txt`, at most 256 KiB) rides the request; `chart=` keeps the
code's first chart as a new `.png`. `ground` answers from Google Search with
the searches it ran and its sources; `ground-url` reads up to 20 public pages
too (a link with a password in it, or to a local or private host, is refused). When a seat's
`ground` answer names sources, the face shows them as small link chips under
the seat's reply; each opens in your browser, and Google's own suggestions
HTML is never drawn.
Each call bills your key — a fraction of a cent on `gemini-2.5-flash`, and the
answer says its tokens and an estimate — and nothing goes while the house is
DARK. Biff, Sarah and Howie hold the card. Asked by you directly (`@biff …`,
`/chat sarah`), a seat plays `exec` and `ground` itself, sending only files
from its own area. On a background ticket nobody is there to say yes, so
those run only under a spend grant you approve ("give Biff the regression, up
to 10 cents": `spend_on=[gemini-sandbox:exec]`). `ground-url` is always your
line: a seat proposes it, its preview shows every page in full, and a seat's
pages carry no `?query` or `#fragment`.

### Ask about a long video, recording or PDF (`gemini-study`)

Gemini reads a whole lecture, meeting recording or manual and answers a
question about it — for a seat on any brain, on the same Gemini key:

```
/play gemini-study ask file=~/Videos/lecture.mp4 question='What are the three causes she names?' timestamps=yes
/play gemini-study ask file=~/Audio/standup.mp3 question='Who took which task?'
/play gemini-study ask file=~/Documents/manual.pdf question='How is the spindle aligned?' timestamps=yes
/play gemini-study files
```

The file goes up to Google's Files API (a video or a recording up to 2 GB, a
PDF up to 50 MB and 1000 pages), Gemini answers — `timestamps=yes` gives each
point its `MM:SS` moment, or its page in a PDF — and the copy on Google is
deleted straight after, whatever happened: the answer's last line says so.
`detail=low` reads a video's frames at a third of the tokens, for one up to
about 3 hours. It is your line every time: a seat proposes it, and the
preview names the file, its length and the most the ask can cost — on
`gemini-2.5-flash` about $0.12 for ten minutes of video and $0.20 for an
hour of audio, a ceiling with a half again on the file's tokens and room for
the longest answer; the ask itself bills nearer $0.07 and $0.12 (list price
read 2026-10). Name the file by its full path: a path relative to the desk
is priced at the model's whole window. Before the question goes, Google
counts the request, and a count over that ceiling is refused with nothing
billed. On a background ticket it runs only under a spend grant that
names `gemini-study:ask`. A seat sends only a file in its own area. `files`
lists any copy a failed cleanup left (Google drops each after 48 hours) and
`forget name=files/<id>` deletes one.

### Known vulnerabilities in your dependencies (`osv`)

The `osv` card asks Google's open vulnerability database, OSV.dev, about
every package your project locks — no key, no cost:

```
/play osv scan
/play osv scan path=~/src/site/package-lock.json
/play osv query package=urllib3 version=2.2.1
```

`scan` reads `uv.lock` and, where there is one, `package-lock.json` in the
desk (or the folder or lockfile `path=` names) and lists each vulnerable
package and version with its advisories, the severity (GitHub's word and a
CVSS 3 score) and the version that fixes it. Only packages from PyPI and npm
are sent — the project itself, paths, git checkouts and other indexes stay
home, and the report names them. Advisory summaries are strangers' words: a
seat reads them fenced.

### YouTube: details, transcripts and a study (`youtube`, `yt-dlp`, `yt-study`)

Three pieces, none of which needs a Google login. Install yt-dlp (2025.02.19
or newer — `pipx install yt-dlp`, or your package manager's); `xlii doctor
--instruments` shows it bound.

```
/play yt-dlp info url=https://youtu.be/sampleVid01
/play yt-dlp transcript url=https://youtu.be/sampleVid01 into=.xlii/agents/scribe/talk
/tasks --durable yt-study url=https://youtu.be/sampleVid01 name=lathes
```

`info` is the video's details as JSON (title, channel, chapters, the
description, which subtitles it has). `transcript` writes the subtitles as a
cleaned, timestamped `transcript.txt` (no raw subtitle file) into a NEW folder
in a seat's own area (from your line, any seat's but porter's; from a seat,
its own). Seats' looks share a day cap, `ytdlp_looks_per_day` in the global
config (50); yours are not counted. `yt-study` runs
both: the transcript kept in scribe's area outside its desk
(`~/.xlii/agents/scribe/study/<name>/`, where scribe's own tools never read
it raw), scribe handed the details and the transcript — fenced, as the
uploader's words, cut at 100,000 characters (about two hours of speech) and
saying where — to write `study/<name>/study.md` in its desk with `[m:ss]`
citations, and a quiz on it as `study/<name>/quiz.md` (the questions, then
the answers with their `[m:ss]` stamps). Then it asks whether to check the
study's claims on Google Search: yes has scribe list the checkable claims,
`gemini-sandbox ground` looks them up — one grounded search on your Gemini
key, a few cents — and scribe adds a "Checked on Google Search" section to
the study, each claim supported, contradicted or not found, with its source;
no (or no key, or the house DARK) leaves the study unchecked and says so.
Last it shows you the study, what the check found and the quiz's questions:
yes copies the study and the quiz onto the desk as `study-<name>.md` and
`quiz-<name>.md` (asked once more as the exact copy line, the rule for a
shell step after a seat's words), no leaves them in scribe's study. Without
the check it is free: no media is downloaded and no API quota is spent.

The `youtube` card reads YouTube's public side: `/plugin call
youtube.channel-rss channel_id=UC…` needs nothing; `search`, `video`,
`channel`, `playlist-items` and `comment-threads` need a YouTube Data API key
(a Google Cloud API key with the YouTube Data API v3 on —
`xlii auth set youtube YOUTUBE_API_KEY`). The API counts quota units: 100 a
search, 1 for each of the others, 10,000 a day by default. A channel's new
videos can wake a seat: `xlii watch add yt:UC… --kind social`, then
`xlii watch trigger add yt:UC… --post --owner news`.

A video's audio or the video itself is porter's: ask porter ("get the audio
of https://youtu.be/… for dj") and approve its line — `/play yt-dlp-intake
audio url=… for=dj` or `download url=… quality=720`. It lands in porter's
inbox under porter's caps, and dj gets a copy only if it passes the hand-off
check. A merged download holds each stream to half of `porter_gb_per_add`; while
ffmpeg merges them, up to twice the cap sits on disk for that moment.

A Hugging Face model is porter's too: set the shelf once
(`"hf_models_dir": "/mnt/nas/HF/models"` in `config.json`; empty means
`~/.xlii/models`), ask porter ("look at Qwen/Qwen3-8B", then "download
Qwen/Qwen3-8B"), and approve its line — `/play hf-intake download
repo=Qwen/Qwen3-8B`. The approve pins the commit and checks the shelf's free
space; a durable job (`jobs://`) downloads it into `<shelf>/.incoming/<id>/`,
resumes after a dropped network, checks every file's size against the Hub's
list and moves it to `<shelf>/Qwen/Qwen3-8B/`. Only safetensors, gguf and the
files beside them come in unless the line says `formats=all`. A gated repo
reads your token: `xlii auth set gig HF_TOKEN`.
### Speech, voice notes and a judge on your Gemini key (`gemini-speech`, `audio-brief`)

One Gemini key (`xlii auth set gig GEMINI_API_KEY`) also gives a house with
no xAI key three kernel pieces (proposals/antigravity-google-parity.md §3):

- **Voice notes and the radio's mic** are transcribed on Gemini
  (`gemini-3.8-flash`, the audio sent inline) when there is no xAI key. With
  an xAI key nothing changes: `auto` takes xAI first. `"stt": {"engine":
  "device"}` in `config.json` keeps the audio on the box with a local Whisper
  — `whisper` (openai-whisper) or `whisper-cli` (whisper.cpp, with
  `"whisper_model": "~/models/ggml-base.en.bin"`).
- **Speech out.** The `gemini-speech` card reads a text in one of Gemini's 30
  prebuilt voices into a new `.wav` (`/play gemini-speech speak
  text='The shop opens at nine.' output=~/Music/open.wav voice=Puck`), your
  line with its price. dj can speak on it too: `"radio": {"voice": {"engine":
  "gemini", "voice": "Puck"}}` — a WAV a phone plays and a break the stream
  carries; the default voice is still the phone's own.
- **A judge.** `"evaluator_backend": "gemini"` (and `"watch": {"evaluator":
  "gemini"}` for the watch's scoring) puts `/panel grid`, lint rubrics, the
  claim check and headline scoring on `gemini-2.5-flash-lite` — the same
  verdicts Jev and Clef give (a yes/no belief, a choice, a score on your
  legend), with `calibration` saying per question whether the numbers came
  from the token logprobs or the judge's own stated probabilities (Google
  refuses logprobs on some models). Onboarding offers it beside Jev and Clef.

**A two-host audio brief of a folder.**

```
/tasks --durable audio-brief name=shop-week folder=~/notes
/tasks --durable audio-brief name=lathes folder=~/notes/lathes minutes=8 hosts=HostA,HostB voices=Aoede,Charon
```

The folder's `.md` and `.txt` files are read (two levels deep, 40 files,
120,000 characters in all), scribe writes a script of two hosts talking it
through — every line `Name: words` — and the card checks it and keeps it as
`.xlii/agents/scribe/brief/<name>/script.txt` on the desk. You read the
script: no sends it back to scribe (twice at most), yes goes on to the
spoken line — `/play gemini-speech dialogue …`, your yes with its price (the
2.5 TTS preview's list price, about $0.015 a minute of speech) — and the two
voices speak exactly that script (its sha256 checked) into a new
`brief.wav` beside it. A brief longer than about five minutes is spoken in
passes, joined into one file. Google lists `gemini-2.5-flash-preview-tts` to
shut down on 2026-11-17; `model=gemini-3.8-flash-tts` is the replacement it
names (not yet tried live here).

### Google Drive, Gmail and Calendar (`gdrive`, `gmail`, `gcal`)

Three stock cards reach your own Google account. Each one signs in on its own
and holds only its own grant. xlii ships no Google client, so you bring one,
once.

**1. One OAuth client, once per Google account.**

1. Open **console.cloud.google.com** and create or pick a project.
2. **APIs & Services → Library**: enable the **Google Drive API**, the
   **Gmail API** and the **Google Calendar API**. Enable only the ones you
   will connect.
3. **APIs & Services → OAuth consent screen**: user type *External*. Fill in
   the app name and your email, and add yourself under **Test users**.
4. **Credentials → Create credentials → OAuth client ID**, application type
   **Desktop app**. Copy the client ID and the client secret.
5. In xlii: `/plugin subscribe gdrive`, then `/plugin call gdrive.set` and
   paste both, or run `xlii auth set gdrive GDRIVE_CLIENT_ID` and
   `xlii auth set gdrive GDRIVE_CLIENT_SECRET` in a terminal. They go to the
   vault.

**2. Connect each card you want, in a terminal.**

```
xlii auth google drive               # or /remote gdrive connect
xlii auth google gmail
xlii auth google calendar            # read only
xlii auth google calendar --events   # read, and add events
xlii auth google status
```

Each command prints the exact scopes it will ask for, then opens Google's
consent page. xlii catches Google's reply on a local port and keeps that
card's grant in its own vault slot (`xlii:google:drive`, `…:gmail`,
`…:calendar`). No card can read those slots, and each card's script asks only
for its own. A Drive connection made before this keeps working. Its token
moves to the new slot the first time it is used.

| Card | Scope | What it allows |
|------|-------|----------------|
| `gdrive` | `drive.readonly` | See and download every file in your Drive. Nothing is changed. |
| `gmail` | `gmail.readonly` | Read all your mail and its settings. Nothing is changed. |
| `gmail` | `gmail.compose` | Create drafts. **Google's grant also allows sending.** The card has no send action, and xlii refuses every Gmail send request. |
| `gcal` | `calendar.readonly` | See your calendars and their events. |
| `gcal` | `calendar.events` (`--events` only) | View and edit events on all your calendars. The card only adds one event at a time, on your approve, with no guests. |

On the consent page you may untick a box. The card then says what was not
granted, and the actions that need it refuse until you connect again.

**3. Use them.**

```
/play gdrive export file=Notes/Story            # a Doc as Markdown
/play gdrive export file=Budget as=csv to=budget.csv
/play gmail inbox
/play gmail search query='from:sample_sender newer_than:7d'
/play gmail read-thread id=<id from inbox>
/play gmail create-draft to=sample-sender@example.com subject='Re: Friday' body='Friday works.' thread=<id>
/play gcal upcoming days=7
/play gcal agenda date=tomorrow
/play gcal propose-event title='Dentist' start='2026-10-21 14:30' minutes=45
```

`gdrive export` reads a Google Doc as Markdown or text, a Sheet as CSV, and a
Slides deck as text. `file=` is a path in My Drive; to name a file by its id,
write `id:<the id>` or paste its `docs.google.com` link. It shows at most
16,000 characters, or keeps the whole export as a new file with `to=`. `gmail` lists and reads threads as text:
links are written out after their words, and attachments are named but never
fetched. `create-draft` saves one draft in Gmail's Drafts, and you send it
from Gmail. `gcal` reads your primary calendar in this box's time zone, and
`propose-event` adds one event with no guests.

`create-draft` and `propose-event` are always your line. A seat can only
propose them, and the preview under the proposal shows exactly the draft or
the event. Mail, calendar entries and file text are strangers' words, so a
seat reads them fenced, as data.

**Which seats hold them.** The stock courier holds `gmail`, `gcal` and
`gdrive`; Biff and the scribe hold `gdrive` (a Sheet read as CSV, a Doc as
Markdown). A card does nothing until you connect its part of your account: a
seat holding a card you never connected is told nothing about it — no line
in its brief, no hand on Mojo's list — and its call answers with the connect
command. A seat installed before 2026-10-28 keeps its own loadout;
`/seat restock courier` (or `biff`, `scribe`) shows what would change and,
on your yes, adds the new cards and keeps your edits to that seat
(`--replace` puts the whole seat back as shipped, your edits with it).
Neither turns on a switch the seat has off.

### Your own X account (`x`)

The `x` card is your own X account on a sign-in of its own: who is signed
in, the posts that mention you, and one post or reply at a time, **your line
every time**. The `xtwitter` card stays the public-read half (search and
lookups on an app-only token), and it can never act as an account.

**1. Bring your X app, once.** At
https://developer.x.com/en/portal/projects-and-apps open your app's **User
authentication settings**. Turn on **OAuth 2.0**, pick **Native App** (or
Web App, which also gives a client secret), and add the callback URL
exactly `http://127.0.0.1:8737/callback`. X matches it letter for letter,
port included. Then store the client id with `/play x set X_CLIENT_ID=…`
(add `X_CLIENT_SECRET=…` for a Web App).

**2. Sign the account in, in a terminal**, logged in to X as the account
that should answer:

```
xlii auth x            # read: who you are, your mentions
xlii auth x --post     # read + post (tweet.write)
xlii auth x status
```

It prints the scopes and the callback, opens X's consent page, and keeps the
sign-in in its own vault slot (`xlii:x`), which no card can read. Use
`--port N` if 8737 is taken, and register that port on the app instead.

**3. Use it.** `/play x me`, `/play x mentions`, `/play x reply to=<post id or
link> text='…'`, `/play x post text='…'`. A reply or a post is proposed with
a preview that shows exactly the text and the post it answers. Your approve
posts it. The token reaches only `users/me`, your own mentions and one post:
no DMs, likes, follows, deletes or media.

`xlii auth x --disconnect` forgets the sign-in and asks X to revoke it.

### The morning brief (`morning-brief`)

```
/tasks --durable morning-brief
/tasks --durable morning-brief hours=8 mail='is:unread newer_than:12h'
```

Today's events on your primary calendar (`gcal agenda`) and the night's mail
(`gmail search`, `in:inbox newer_than:1d` unless `mail=` says otherwise) are
read by their cards; courier summarizes the mail in its own words, one line a
thread, never pasting a message; news writes the one-page brief — today, the
mail as courier gave it, and what the watchers fetched in the last `hours=`
(12) from the watch store — on its desk as `brief.md`, and the job's answer
is the brief. Every card's answer reaches the seats fenced; nothing is sent,
drafted or replied to. A card you have not connected is left out and the
brief says so. It needs the courier and paperbot seats
(`xlii seat add courier --stock`, `xlii seat add paperbot --stock`). As a
durable job it runs off the session; `/tasks run morning-brief` runs it in
the session, the answers fenced the same way.

**What the walls are, and what they are not.** The no-send rule, the
one-card-one-token rule and the request checks hold for xlii's own code path:
the cards, their scripts and xlii's Google sign-in. They are not an
operating-system boundary. Any program running as you can unlock the vault and
read a token, and Gmail's compose grant can send. What keeps a seat on xlii's
path is its hire: read-only by default, no shell. Running one of these
scripts by hand, or a one-line Python that names the vault or the Google
sign-in, counts as network use in the shell gate, so it needs your approval.

**Testing-mode sign-ins last 7 days.** While your consent screen's publishing
status is *Testing*, Google ends each sign-in after seven days. The card then
says to connect again. To keep it, set the status to *In production*. Google
shows an "unverified app" screen for your own client, and you continue past
it.

**Revoke.** `xlii auth google gmail --disconnect` (or `drive`, `calendar`)
forgets that card's grant on this install. To end xlii's access at Google,
remove it at https://myaccount.google.com/permissions. That removes it for
every card at once, because they share one client.

### Let a seat spend while you are away (`/grants`)

A seat on a background ticket has no one to say yes, so it spends nothing.
To let it, ask Mojo to hand it the work with a budget ("give Iris scene two,
up to $3"): Mojo calls `assign_seat … spend_cap_usd=3 spend_on=[grok-video:start]`
and you get one approve before the ticket posts:

```text
iris may spend up to $3.00 on grok-video start for this ticket ("Render scene two"), until the ticket ends (at the latest 2026-10-19 14:05) — approve $3.00 for iris? [y/N]
```

Only your yes writes the grant; a no, or a Mojo turn with no one to ask,
posts nothing. The grant covers that ticket and that seat only, and only what
it names (`generate_image`, `edit_image`, or a card's paid action such as
`grok-video:start`, `gemini-video:start`, `gemini-image:generate` or
`gemini-image:edit`, at the price the card itself computes for the line). Each
spend says what is left; a call the provider refused gives its money back,
and one whose answer was lost is counted, since it may have been charged.
When the ticket ends one line shows what it spent. The grant lives only in the
face or REPL where you approved it: close that, and it is gone. `/grants` lists
the live grants, `/grants revoke <id>` stops one.

### Let a seat build while you are away (`/grants`)

A conductor seat (sarah) hands work to lanes. The `pool` lane is xlii's own
worker on your xAI keys: xlii checks every tool call it makes, so it edits on a
background ticket with nothing to approve (`/seat edit sarah --router-lanes
pool,…`). An outside agent harness (cursor, claude, kimi, grok, agy) runs its
own tools with no xlii gate, so on a background ticket it reads and plans and
edits nothing. To let one build, open the project the build belongs in and tell
Mojo you want it ("have sarah build it with claude"): Mojo calls `assign_seat …
harness_edits=true` and you get one approve before the ticket posts:

```text
sarah may run an agent harness that edits files, unwatched, starting in /home/you/Projects/ToolRoom for this ticket ("Build the first pass of ToolRoom") — the harness runs its own tools and xlii does not check them — until the ticket ends (at the latest 2026-12-07 13:05) — approve an unwatched harness for sarah? [y/N]
```

Only your yes holds the grant; a no posts nothing. It covers that ticket, that
seat and that folder, and ends with the ticket. The folder is where the
harness starts, not a wall around it. The seat must be a conductor hired to
write (`/seat edit sarah --hire write`). When the ticket ends one line shows
how many harness steps ran. `/grants` lists it; `/grants revoke <id>` stops
the next step. Without a grant, the other way to have the seat build is your
own turn in `/chat sarah`.

If a build reaches the seat without the grant, its edit step is refused and a
row appears under its reply:

```text
/seat rerun 74e11705de3d47e18aa42864af0668e1 --harness --at /home/you/Projects/ToolRoom
```

Approve it and you are asked the same question; on yes the same task runs
again with the grant. You can type the line yourself too (`/jobs` lists ticket
ids). `--at` names the project folder; without it the ticket works at the desk
you have open, and a desk that is not a project (Home, scratch) is refused
with "open the project the build belongs in".

### Use Mojo from the taskbar like a system agent (Mojo's hand)

Out of the box Mojo talks and hands work to seats; she has no shell of her own.
Mojo's hand gives her one at your own desk: `bash`, `read_file`, `glob` and
`grep`, so "what phone-sync tools do I have installed?" is one look and
"install scrcpy" is one command you approve. Turn it on in Config
(**Mojo's hand**, off by default) or set `"mojo_operator_hand": true` in
`config.json`.

The hand is armed only where you are sitting: the Mojo box (`Super+Space`),
xlii's own window on this machine, and `/mojo` in a terminal. A message from
your phone, the tailnet glass, a seat, a background ticket and a job never
hold it, on the same Mojo thread.

Code grades every command, whatever Mojo says it is for:

| Tier | Examples | What happens |
| --- | --- | --- |
| read-only | `which`, `ls`, `cat /etc/os-release`, `dpkg -l`, `systemctl status ssh` | runs at once |
| modifies-project | `touch`, `mkdir`, an unknown program | asks |
| network | `curl`, `git pull`, `pip install` | asks |
| modifies-system | `sudo …`, `apt install`, `ufw allow` | asks, every time |
| irreversible | `rm -rf` outside the desk, a force-push | asks, every time |

An ask from the box comes up as a small approval window that xlii draws
itself, above the box: the tier, the exact command, why it was graded so,
and **Approve**, **Deny** and **Open xlii**. The box says a prompt is waiting
and never answers one; answering in xlii's own window dismisses the approval
window. A prompt nobody answers in two minutes is a no. A `sudo` command, once
approved, opens a terminal where you type your password to `sudo` yourself;
xlii never sees or stores it.

The checkbox under the box's input, **run project and network commands for
this request without asking**, is a yes you give before pressing Send. It
covers `modifies-project` and `network` for that one request, and the box
unchecks it after every send. It never covers `modifies-system` or
`irreversible`: those show the command every time.

Some places the hand never reads, with no prompt to click through: xlii's own
config folder (the vault, its key, grants), `~/.ssh`, `~/.gnupg`, cloud and
package credentials (`~/.aws`, `~/.config/gcloud`, `~/.netrc`, `~/.npmrc`,
`~/.pypirc`), browser profiles and keyrings, and `.env` files outside the
desk you are on. A line that reads everything under a folder holding one of
those (`grep -r token ~`, `tar czf x.tgz ~/.config`) is refused the same way.
Mojo says it was refused; you read those yourself.

While Mojo works the box shows what is running (`Running: dpkg -l | grep
kdeconnect`) and a **Stop** button (`xlii door cancel` from a terminal), which
stops her turn and denies any open prompt. **Esc** and **Close** hide the box
and keep the conversation for the next `Super+Space`; **Clear** wipes it. With
no xlii open the box is blue and answers one-off, without seats or the hand;
**Wake xlii** starts one hidden in the tray and the box turns green.

This is best effort, not a sandbox. An approved command runs as you. A program
already running as you needs no approval from xlii to act, and on X11 it can
fake a click. What the walls do stop: an agent's own tool call approving
itself, pre-approving itself, reaching Mojo through the door, or reading your
secrets through her hand.

### Teach every brain a tool habit (`/guidance`)

When a model keeps fumbling a tool the same way (it reaches for `snap` on a
Debian box, runs bare `pytest`, proposes an install before checking `which`),
write the habit down once. Tool guidance is three small Markdown files of
bullets, yours alone to write:

| Layer | File | Who gets it |
| --- | --- | --- |
| Desk | `~/.config/xlii/tool_guidance.md` | every turn on this machine that has tools: code, Mojo, seats, workers |
| Project | `<project>/.xlii/tool_guidance.md` | turns bound to that project, and its workers |
| Seat | `~/.config/xlii/tool_guidance/<seat>.md` | that seat's own turn |

```text
/guidance                                  what is mounted: each file, its size against its cap, its lines
/guidance add "check which and dpkg -l before proposing an install"
/guidance add "use .venv/bin/python -m pytest, never bare pytest" --project
/guidance add "read the buglog card before blaming stock code" --seat howie
/guidance edit [--project | --seat <name>]  open the file in your editor (a commented starter the first time)
/guidance accept                           read this project's file and let it into this project's turns
```

A line you add has secrets scrubbed, and a line already there is not added
twice. The files go into the part of the system prompt that does not change
between turns, so they cost nothing extra once the provider has cached it. Each
file reaches a prompt up to 4,000 characters and the three together up to
8,000; a worker gets 1,500 (the project file first, then the desk file),
because a worker starts fresh on every pass. `xlii doctor` warns when a file
nears its cap.

Guidance is for flow and never for permission: what a tool may do is decided
in code, and a line here lifts no refusal. No agent writes these files: the
file tools refuse them on a code turn, a seat's ticket and a worker alike, and
a shell line that writes one is refused where it names the file. A project's
file can arrive with a cloned repo, so it is in no prompt until you have read
and accepted it with `/guidance accept`, and it falls out again when it
changes. `/guidance` and `xlii doctor` name a file that is waiting on you.

A gripe can end as a habit. Close the row with what to do instead, then
graduate it:

```text
/buglog gripe mojo ran bare pytest and wrote into my real config
/buglog close b42 run tests only with .venv/bin/python -m pytest
/buglog graduate b42 --guidance --project
```

You are shown the file and the one line (`- run tests only with
.venv/bin/python -m pytest (b42)`), and only your yes writes it; the row then
says which layer it went to. Howie and Doctor do the same from their side:
when one of them reads a row and finds the code did what it is built to do
and a model drove a tool wrong, the answer is a proposed `/guidance add …`
line on the tape that cites the row, for you to approve or edit. Neither
writes the file.

Three starters, to prune to what your own desk has actually fumbled:

```markdown
<!-- ~/.config/xlii/tool_guidance.md (desk) -->
- Debian/Parrot: packages come from apt, never snap.
- Before proposing an install, check `which <name>`, `~/.local/bin` and `dpkg -l` read-only.
- Read a file with read_file and search with grep_files; bash is for running things.
- Call plugin_get on a card before the first plugin_call to it.

<!-- ~/.config/xlii/tool_guidance/howie.md -->
- Check `xlii doctor` for an alt install and read the buglog row's card before blaming stock code.
- Quote usage from command_help, never from memory.

<!-- ~/.config/xlii/tool_guidance/doctor.md -->
- Pair a symptom against health_check before suggesting a new install.
- A program the ledger already lists is not proposed again.
```

### Make a film cut to your track (`/tasks --durable film`)

The whole film as one durable job — it survives a closed face and a reboot
(with `xlii job runner install`), and nothing spends without your yes:

```
/tasks --durable film name=fox track=~/Music/song.mp3 brief="a fox walks into a bar at dusk; warm light, slow camera"
```

`track=` is a file on this box: a full path, `~/…`, or a path from the desk.
It is checked when you post — a placeholder like `track=<song.mp3>` or a file
that is not there is refused by name, and nothing is posted.

**A film with no music:** give `length=` (seconds) instead of `track=`. The
length is split into even scenes of about 10 s (30 → three of 10 s), and each
take keeps its own sound — silence where a take has none:

```
/tasks --durable film name=fox length=30 brief="a fox walks into a bar at dusk; warm light, slow camera"
```

Give `track=` or `length=`, one of them. Optional: `crossfade=0.5`,
`model=grok-imagine-video` (cheaper, 10 s at most), `max_rerolls=3`, and with a
track `mode=music|speech` and `meter=3` for the cut list. **On Google Veo:**
`engine=gemini-video` (and `model=` a Veo model, else `veo-3.0-fast-generate-001`)
renders every scene on your Gemini key; the cut list follows the engine —
scenes of 4 to 8 s, each rendered at the shortest length the model takes
(8 s on Veo 3) and cut to its scene. The film is made in
`.xlii/agents/iris/film/fox/` on the desk (a name is used once).

What you will be asked (`/jobs`, the face's row, or `xlii job show d-…` then
`xlii job approve|deny d-…`):

1. **The cut list** — each scene's start and end on the track and the render
   that covers it, with the estimate for one take of every scene. Yes goes on;
   no ends the job (post again with `mode=` or `meter=` for other cuts).
2. **The scenes and the pictures** — scribe's scene for each cut (checked by
   code against the cut list before you see it) and the reference pictures Iris
   drew. No sends it back to scribe, twice at most.
3. **Each render, with its price** — `≈ $0.64 for 8 s` — one line per scene,
   the scene's prompt in it. Every reroll asks again.
4. **Each take** — keep it, or no to render that scene again (`max_rerolls`
   times). The last frame of a kept take becomes the next scene's first
   reference.

If a render asks you again saying it **may already have been sent**, the
runner stopped right after sending it: the ask lists what is in
`.xlii/agents/iris/film/<name>/renders/` from then. Approve only if you want a
second render. Before anything renders, the job checks that the cut list, your
track and the scenes are still the ones you approved (a file that changed —
by anyone — stops the film by name), and that `film.mp4` is not already there.

Then the takes are stitched over your track (with no track, each with its own
sound), free, and Iris sends you the film. Roughly: one take of every scene
costs the track's length rounded up per
scene × $0.08 a second on `grok-imagine-video-1.5` ($0.05 on
`grok-imagine-video`) — a 30-second track in three scenes is about $2.50,
plus each reroll. `xlii job show` keeps the count: `paid lines (the owner's):
4 asked · 4 approved (≈ $3.12)`. It needs `ffmpeg` (and `aubio` for music),
your xAI key, and the house LIVE.

---

## 8. Plan mode

The lightest discipline: investigate read-only, propose a plan, then execute.

```
› /plan
[plan] › refactor the auth module to use the new token format
... agent reads files, greps, returns a numbered plan ...
[plan] › /execute        # now it has write tools and carries the plan out
```

`/cancel` drops plan mode without executing.

Approved plans are saved to `.xlii/plan-last.md` when you `/execute` (or `/execute rail`).
Use that file as the goal for the autonomous loop:

```
[plan] › /execute
› /loop --from-plan --judge tests,xai-verify --max 5
```

---

## 8b. Autonomous loop (walk away to green)

The macro-loop runs **full agent turns** in a cycle: build → test → judges → fix →
repeat until tests and judges pass or a stop rule fires. It sits *over* the normal
tool loop; you start it once and walk away.

```
› /loop "add retry to fetcher" --judge tests,anthropic --max 5 --budget 1.50
› /loop --from-plan --judge tests,xai-verify
› /loop status
› /loop resume
› /loop cancel
```

Headless (same flags):

```bash
xlii loop "fix the tests" --judge tests --max 5
xlii loop --from-plan --judge tests,anthropic --commit final
```

**Judges** are named profiles in `~/.config/xlii/config.json`, layered from cheap
to thorough — pass any combination to `--judge`:

- `tests` — the default **shell oracle** (`kind: shell`): runs your test command
  (`--test`, default `pytest -q`) and blocks on failures. Free, fast, deterministic.
- `xai-verify` / `xai-peer` — **same-vendor** cold reviewers (`kind: same_vendor`):
  a fresh Grok reads the diff/commit range and renders a PASS/FAIL verdict.
- cross-vendor profiles (e.g. `anthropic`) — **outside eyes** (`kind: cross_vendor`)
  via your `secondary_ai`/`judges` config. These add an **honesty guard**: if the
  diff weakened or deleted tests to pass, the loop alarms instead of declaring
  victory. Cross-vendor (and `--budget`) judging is the L2+ tier.

**Stop rules:** `max_cycles` (`--max`), judge `--budget` (USD cap, L2+), repeat
failure signature, the test-weakening alarm (cross-vendor), `/loop cancel`.

**Commits:** `--commit each` commits when tests pass each cycle; `--commit final`
commits once when the loop completes (default: no commits).

**Read budget:** judges may emit a `READ_REQUEST:` block; the loop fetches line
ranges once per judge per cycle (`--read-budget 3` default).

**Parallel writers (the swarm).** `--swarm N` runs N writer-workers per build
phase, each in its **own git worktree** outside the project (so they can't see or
clobber each other), then integrates them sequentially:

```bash
xlii loop "port the module to async" --swarm 3 --merge auto
xlii loop --from-plan --swarm 2 --merge llm --merge-judge anthropic
```

`--merge auto` is git-only and **fails closed** on overlapping edits; `--merge llm`
brings in a merge-agent (refereed by `--merge-judge`, a cross-vendor profile) to
resolve conflicts. The per-loop `--swarm N` is capped by the live `/swarm` ceiling
(your global concurrent-worker limit).

Persisted state: `.xlii/loop-active.json` — resume after interrupt with `/loop resume`.

---

## 9. The coding rail

Stricter than plan mode: it gates a task through six stages and locks writes **at
the tool layer** until the design stages are done — the agent physically cannot
jump to editing files before the plan is locked.

| Stage | Name | Tools |
|---|---|---|
| 0 | Requirements Lock | read-only |
| 1 | Architecture & Plan | read-only |
| 2 | Edge Cases | read-only |
| 3 | Pseudocode | read-only |
| 4 | Implementation | writes unlocked |
| 5 | Self-Review | writes unlocked |

```bash
xlii code --rail        # start on the rail
```
```
› /rail                 # or toggle mid-session
› add rate-limiting to the API gateway
[RAIL 0/5 Requirements Lock] (read-only) ...
› /rail next            # advance a stage  (/rail back to step back)
› /rail status          # show the current stage + directive
› /rail off             # leave the rail
```

A pending `/plan` can be promoted onto the rail with `/execute rail`.

---

## 9b. Styled output & the full-screen TUI

By default `xlii code` prints plainly. Opt into the **styled presentation layer**
and every action — your shell commands, the agent's tool calls, and its answer —
renders as one consistent block grammar (a dim header rule, a `⎿` gutter, a small
green/red status accent):

```bash
export XLII_SHELL_STYLE=styled    # this shell only; unset (or =raw) to revert
xlii code
```

Now a `git status` you type, a `pytest` the agent runs via `bash`, and the
answer all share one look. A couple of knobs (full list in
[REFERENCE](REFERENCE.md#environment-variables)):

- `XLII_SHELL_MAXLINES=N` — cap captured output (default 40, head+tail so the
  verdict survives; `0` = never truncate). The model always still sees the full text.
- `XLII_NO_TOOLBAR=1` — hide the bottom status bar.
- `!!cmd` — raw passthrough (inherits the terminal) for `vim`, `less`, pagers —
  the escape hatch styled capture can't drive.

### The full-screen TUI

For a spatial, app-like view, launch the optional [Textual](https://textual.textualize.io/)
front-end (install the extra once: `pip install -e ".[tui]"`):

```bash
xlii code --tui
```

You get a **framed** transcript of the same blocks:

- a **status strip** under the header — `MODE · cwd · refs/docs`, the same
  mode·cwd·attachments the inline toolbar shows; it recolors as you `/plan`,
  `/yolo`, or `/rail`;
- your **last question pinned** above the transcript, so it stays in view as a
  long answer scrolls past;
- a **work heartbeat** (a spinner + elapsed, e.g. `working 12s`) above the input
  while a turn runs, so the screen never goes dead;
- a **context meter** in the header — `used / cap · N% cached` (e.g. `102K / 1M`)
  — showing how full the model's context window is.

Type to run a shell command, `?` to ask the agent, and **`/` for any slash
command**: the moment you type `/`, a quick-reference popup lists the matches —
Up/Down to pick, Tab to complete, Enter to run, Esc to dismiss. Slash commands
have full parity with the inline `code` REPL (`/help`, `/plan`, `/ref`,
`/status`, …). `/clear` wipes the transcript; `/exit` (or Ctrl-D) leaves.

### `/tui` and the nested-session guard

To enter the TUI from a session you're **already** in, type `/tui` — it opens the
full-screen view **in the same process** with your live agent and state, then
drops back to the prompt when you exit. Prefer this over launching a second
`xlii code --tui` from inside a running session: two sessions for the same
project share on-disk state and race syncs, so xlii **refuses** a same-project
nested launch (pass `--force` to override). `/tui` is the safe way.

### The TUI in a browser tab (`xlii serve`)

**Security first, because it IS the feature's first fact: `xlii serve` has no
authentication.** Anyone who can reach the port gets the REPL, and the REPL
passes bare input to the project shell — **the port is a shell on the host**.
The default bind is `127.0.0.1`. To use it from another device, bind a
**tailnet interface address** (the same posture §13 documents for Prosody) —
never `0.0.0.0`, and never a public interface. A loud banner restates this on
every start.

With that said: because the TUI is Textual, the whole surface — transcript,
panes, dock, f-keys, task builder — can be served to a browser with zero UI
rework via [textual-serve](https://github.com/Textualize/textual-serve).
Install the extra and serve the current project:

```bash
pip install -e ".[web]"     # or: pip install 'xlii[web]'
cd ~/projects/myproj
xlii serve                  # http://127.0.0.1:8042/
```

A worked tailnet example (iPad on the couch → desktop):

```bash
# on the desktop, in the project directory — bind this machine's tailnet IPv4
xlii serve --host tailnet --expose
# on the iPad: open http://throne:8042/ in Safari/Chrome (MagicDNS name)
```

Flags: `--host` (default `127.0.0.1`), `--port` (default `8042`), `--preview`
(serves `xlii code --preview --tui` — a read-only exploration session, natural
for a shared screen).

Known limits, plainly: **one app subprocess per browser tab** — each tab is its
own session, so don't open two tabs on the same project (same reason as the
nested-session guard above: shared on-disk state races). The host machine runs
everything; the keyboard-first UX is unchanged (it *is* the TUI, in xterm.js).
Sessions don't survive the server stopping. For a richer, non-terminal web
workbench, see `proposals/browser-ui.md` — this command is deliberately the
zero-rework slice.

### The face (`xlii serve --face` · `xlii code --tauri`)

The chat-first surface: lands on your persona (`[M]` — same memory the phone
writes, fused with this project's journal + wiki). Slash in `[M]` is the
chat-safe kit (`/help`, `/reset`, `/cls`, `/tier`, … — same list as `xlii
chat`). `/plan` from talk is a gateway: it flips to `[$]` and enters plan
there — talk never self-starts a planner (research desks are not code
projects). Bare `/plan` is cold; `/plan --from-mojo` rolls recent talk
into the planner. `[$]` is the full code REPL — every slash, shell lines, modes,
with gated actions surfaced as approve/deny buttons instead of terminal
prompts. `/cls` (aliases `/clear`, `/clear-screen`) wipes the transcript;
`/reset` forgets the talk. Theme, F-keys, bold type, and chat tier stick in
`config.json` across launches. The launch splash is a random pick from
`~/.config/xlii/splash/`, plus your seats' portraits. Drop in your own
pictures, or empty the folder for no image. An edge build ships one picture
drawn for its zodiac sign and animal from the XLII mark. It joins your folder,
the next sign replaces it, and once you delete it, it stays gone.
Face skins are `dark` / `light` / `slate` /
`mojo`, or a pack id (`pack:y2k` bronze cbuttons, `pack:classic` Winamp 2
visor). Drop a folder in
`~/.config/xlii/skins/<name>/` (or `xlii skin install <dir>` after `xlii skin
check`) and it appears in the picker; the selfwiki page `skin-packs` is the
authoring loop. One live session per process; reconnecting resumes it.

```bash
xlii serve --face            # prints http://127.0.0.1:<port>/?token=…
xlii code --tauri            # the same page in a native window (desktop/)
```

Local runs are loopback + token only — no pairing gate. On the public body the
SAME page serves at `/face/` behind the pairing wall (`serve --public`) and is
the granted landing after login. Set `[serve.public] face_default = false` to
land on the xterm.js TUI instead.
Uploads drag-drop into the session (the Tray in `[$]`, the next ask in `[M]`);
generated files render inline. A ```` ```mermaid ```` block in any answer
(a flowchart, sequence, ER, Gantt, mind map — any Mermaid 12 diagram) is drawn
as a picture in the theme's colors, with its source a click away under
"source"; one that does not parse stays as code with a line saying why. Ask a
seat to "draw it as a mermaid flowchart" to get one. Wire contract: `docs/ws-event-protocol.md`.

---

## 9c. Full-screen programs (vim, less, htop, …)

Shell-primary input runs your bare commands as captured subprocesses — great for
`ls`, `git status`, `pytest`, but wrong for anything that wants to *own* the
terminal. A captured `vim` or `htop` would freeze. xlii handles this with a
**curated registry** of interactive programs: when you run one, it's handed a real
TTY (inherited stdin/stdout) instead of being captured, runs full-screen, and
hands control back when you quit.

Common tools are recognized out of the box — `vim`/`nvim`, `less`/`more`, `nano`,
`htop`/`top`, `tmux`, `mc`, `ranger`, `fzf`, `lazygit`, and bare REPLs (`python`,
`node`, `irb` — matched only when launched with no script argument). Wrappers like
`sudo`, `env`, and `nice` are peeled to inspect the real program inside.

Manage the list with `/interactive`:

```
/interactive list              # show built-in defaults + your additions
/interactive add k9s           # always hand k9s a real terminal
/interactive remove k9s        # drop it again
```

User additions persist in `~/.config/xlii/interactive.txt` (one program basename
per line). For a one-off — or a program you don't want to register — prefix with
**`!!`** to force raw passthrough for that single command:

```
!!vim notes.md                 # always inherits the terminal, no registry needed
```

(The plain `!cmd` form runs at the project root and is captured under
`XLII_SHELL_STYLE=styled`; `!!cmd` is the always-raw escape hatch.)

---

## 9d. Gitpanel — stash with a message, journal-aware commits

The **Gitpanel** (Panel menu → Git, or Alt-G) is xlii's worktree cockpit — not a second
porcelain git. Footer actions **seed `/gitpain …` on the command line** (review-before-run);
nothing mutates the repo until you press Enter. For full git (rebase, reflog, every flag),
type `git` in the shell.

**Stash with a comment** — the habit gitpain enforces:

```
/gitpain stash pause: auth race investigation
/gitpain stash -m "explicit -m works too"
/gitpain stash journal              # draft the message from journal + diff
```

The panel **Stash…** action claims the input line for your one-line message (required).
**Stash incl. untracked…** adds `-u`. Stashes appear in a **Stashes** section (`stash@{n}`
+ your message); select one for pop/apply/drop prefills.

**Commit drafts** that can see session context (code REPL + project journal only):

```
/gitpain commit summary             # AI from staged/unstaged diff
/gitpain commit journal             # diff + journal summary + optional loop goal
```

After review, Enter runs the commit. With the code journal recording, a post-commit line
may appear: `committed <hash> — <subject>`.

**Sweep** after a merge round — one verb instead of a manual ritual:

```
/gitpain sweep
```

Lists merged local branches, stale worktrees, and merged remotes, then seeds the exact
cleanup commands on the command line for review.

`/git` still works as a deprecated alias; prefer `/gitpain` and the Gitpanel.

---

## 10. Local-only mode + snapshots (the "no upload" path)

For directories whose contents you don't want uploaded — NAS, media libraries,
PDFs, archives, anything binary or private:

```bash
xlii init --local              # no Collection, no upload, no sync
xlii init --local --snapshot   # also cache a paths+sizes index for fast structural search
```

`search_project` then runs against a local FTS index instead of the cloud
Collection. For a one-off in a throwaway dir, `xlii scratch` spins up an ephemeral
local-only project under `~/.xlii/scratch/` and drops you into chat.

---

## 11. The Grok Build bridge (DeepContexts over MCP)

A **DeepContext** is a portable snapshot of an xlii workspace (attachments + any
custom project tools) that an external agent — notably **Grok Build** — can attach
as long-term memory and capabilities, modify, and sync back.

In a REPL, curate one with `/context save <name>` (`/context list` to see them).
Then expose your contexts over an MCP server so Grok Build can attach them:

```bash
pip install -e ".[mcp]"     # one-time: the MCP extra
xlii mcp deep-contexts      # stdio MCP server (point Grok Build at it)
```

It surfaces resources (`xlii://contexts`, `xlii://contexts/{name}`) and tools
(`xlii_list_contexts`, `xlii_load_context`, `xlii_get_live_context`,
`xlii_sync_context` for write-back, and `xlii_call_project_tool`).

---

## 12. Headless: `xlii ask` for scripts and automation

Run a single agent turn and capture just the reply — no REPL:

```bash
xlii ask "summarize today's changes in this repo"
xlii ask --workspace my-app "what does the auth module expose?"
xlii ask --yolo "run the tests and tell me what failed"   # auto-approve bash for trusted, non-interactive use
```

Only the final reply goes to **stdout** (the live UI streams to stderr), so it
pipes cleanly. It's stateless by default — nothing is persisted or synced. This
is also the agent-fallback the multi-machine daemon (§13) calls.

**Multi-turn scripting (`--session`).** Pass a caller-chosen id to make
consecutive calls one continuing conversation — the last turns seed the next
turn's context, and each new turn is written back under the project's
`.xlii/ask-sessions/`:

```bash
xlii ask --session standup "what changed in this repo since yesterday?"
xlii ask --session standup "and which of those touched the auth module?"   # remembers
xlii ask --session standup --new-session "fresh topic: release notes"      # resets first
```

Ids are free-form (pick anything stable: a cron job name, a hook name). The
daemon (§13) derives one per sender — `xmpp:<your-jid>[:<workspace>]` — so a
phone conversation keeps its thread per workspace, and different whitelisted
JIDs never share context. Session state is bounded (last ~20 turns seed the
context) and lives per-project; it never syncs anywhere on its own.

---

## 13. The multi-machine fabric (XMPP/OMEMO) — prerequisites & status

> **Status: experimental — trusted tailnets only.** Both halves ship today behind
> the optional `[daemon]` extra (`pip install "xlii[daemon]"`): the `xlii ask`
> one-shot and the always-on inbound **daemon** (`xlii daemon`). It's hardened but
> still experimental, so run it only on a private network, never a public
> interface. Hardening that has landed — atomic OMEMO state (a crash can't corrupt
> the crypto ledger),
> reconnect-on-drop (a wifi blip no longer kills it), and **device trust is
> secure-by-default**: pair a phone with `xlii pair` (scan the QR, send the
> one-time code). `xlii daemon trust <jid> <fingerprint>` remains the manual
> fallback. It runs **arbitrary commands
> from inbound messages**, so run it only on a trusted tailnet, never a public
> interface — and `xlii daemon` prints that warning every time it starts.

**Fork in the road.** Phone on your tailnet? Use the **tailnet door** — five
minutes, no Prosody. Off-tailnet, or you want message-layer E2EE independent of
the network? The XMPP path below is unchanged. `xlii notify` (send-only) is
untouched either way.

### Phone on your tailnet (recommended)

The Face sitting is the gate. The tailnet door is WhoIs identity on a live HTTP
POST — there is no mailbox, so a message planted while Face is down cannot fire
later (the car-bomb class XMPP has to police).

```bash
# both machines: follow tailscale.com/download, then:
tailscale up
```

On the desk:

```toml
# ~/.config/xlii/face.toml
[tailnet]
allowed_devices = ["phone"]   # MagicDNS name or `tailscale status` hostname
```

```bash
xlii serve --face --host tailnet --expose
# or leave Face on loopback (xlii code --tauri): /remote-control open
# brings the tailnet /remote-turn listener up, and lock/drop/idle tear it down
```

From the phone (same tailnet), with the sitting open:

```bash
curl -sS -X POST http://throne:PORT/remote-turn \
  -H 'content-type: application/json' \
  -d '{"text":"what is this project?"}'
```

No `?token=` on this door. HTTPS on the MagicDNS name: `tailscale serve`. Bind
`--host tailnet` still requires `--expose` (conscious choice). `100.x` literals
are a last resort — prefer the name `throne` (or whatever `tailscale status`
prints).

`/remote-control open --for phone` binds the sitting to that one node.
`/remote-control open --glass --for phone` serves the desk's own HTML face
on that listener (WhoIs on every request). The phone spends a webcode into
a grant cookie; drop tears the port down. Bare `open` stays door-only
(`POST /remote-turn`).

**From the phone alone (a headless body).** On a body with a tailnet glass
(`face.toml [tailnet] allowed_devices`), DM the daemon `/admin <code>` then
`/webcode`: the mint *is* the open — one elevation buys the code and a live
glass sitting (kept if already live, a door promoted to glass, the bound
device kept). The code is glass-only (the public serve page never drains
it) and lives no longer than the sitting's 5-minute idle. `/webcode public`
mints for the public page instead; a body with no tailnet glass mints for
the public page as before. A phone `/remote-control` re-open of an idle
glass sitting stays glass. When the sitting idles out, the phone is told to
re-run that ceremony, not to find a desk.

**Phone ladder** — one brain, three rungs. Pick by where the phone is:

| Rung | When | What you get | Gates |
|------|------|----------------|-------|
| XMPP DM | anywhere | text in, text out | daemon whitelist + OMEMO |
| Tailnet glass | on the tailnet | the desk's own face (thumb posture) | sitting `--glass`, WhoIs `--for`, webcode grant |
| Public thin page | off-net browser | chat + wizards on the VM | `serve --public` pairing — still [mobile-face.md](../proposals/mobile-face.md) |

Glass in under five minutes on an already-paired device: DM `webcode` (or
mint from the desk) → open the MagicDNS URL the Face printed → enter the
code → talk. Thumb **mark** drops a bookmark the desk can `/attach bookmark`;
thumb **lock** hangs up the sitting.

### Off-tailnet / message-layer E2EE (XMPP, as before)

The hard part is the infrastructure, and you can set it up now — it's independent
of xlii. The goal: your phone (at work) sends an encrypted DM that your desktop
(at home) acts on, over your private tailnet.

**a) Tailscale** on both machines, so they share a private network without opening
any public ports:

```bash
# follow tailscale.com/download for your OS, then:
tailscale up
```

**b) An XMPP server (Prosody)** on the desktop, bound to the **tailnet** interface
only (never the public one). Roughly:

```bash
sudo apt install prosody        # or your distro's package
# in /etc/prosody/prosody.cfg.lua: set interfaces to the tailnet IP from (a),
# enable mod_omemo_all_access / PEP, and create two accounts:
sudo prosodyctl adduser you@desktop.tailnet      # your phone logs in as this
sudo prosodyctl adduser daemon@desktop.tailnet   # the daemon's own identity
```

Two **separate JIDs** matter: the daemon and your phone are different OMEMO
identities and must not share crypto state.

**c) An OMEMO client on your phone** — [Conversations](https://conversations.im)
(Android) is the reference. Add the `you@desktop.tailnet` account (server =
desktop's tailnet IP), verify OMEMO keys, and you can message the daemon account
once it's running.

With (a)–(c) in place you have everything the fabric needs.

### The transport ladder and the onion door (`xlii tor`)

Your own traffic to your own box can ride four rungs. Each one carries less
about you than the one below it:

| Rung | Reaches the box from | Who can see that you talk |
| --- | --- | --- |
| loopback | this machine only | nobody |
| tailnet | your devices, anywhere | Tailscale's coordinator (which devices, when) |
| **onion** | anywhere, with no public IP, port forward, DNS or coordinator | nobody; the address is itself a key |
| public | anyone | everyone on the path |

The glass (the live face) belongs on the tailnet: it is interactive and the
onion is slow. Message-shaped rails (a turn, a webcode, the fabric) can ride
any rung.

**Provider traffic never rides Tor.** Calls to xAI, Anthropic, Google and the
rest go out directly. Providers block or challenge Tor exits (X stops working
under anonsurf), and your API key names you to them anyway, so Tor would buy
no privacy there and only break things. The onion is only for *you* reaching
*your* box.

**xlii runs its own tor, not the system's.** On Parrot, `/etc/tor/torrc` is
anonsurf's configuration, which routes the whole machine through Tor when
anonsurf is on. xlii's tor is a separate instance you start as your own user,
with no root needed. It publishes one onion in front of a loopback port and
runs no SOCKS proxy, no transparent proxy and no DNS:

```
xlii tor setup --door 8780        # writes ~/.local/share/xlii/tor/torrc for that port
tor -f ~/.local/share/xlii/tor/torrc    # you start it; xlii never does
xlii tor status                   # version, bootstrap, and the .onion once published
xlii tor auth new phone           # a client key: the line (and a QR) for the phone, shown once
xlii tor auth ls                  # who holds a key
xlii tor auth revoke phone        # take it away; tor reloads if it is running
xlii tor service install          # optional: run it as a user unit, so it survives a reboot
```

With any key minted, the onion serves only clients that hold one. Orbot can
hold a key (⋮ → **v3 Onion Client Authentication** → **+**: two fields, the
onion and the key, each printed on its own line with its own QR), but that
key only helps apps that go through Orbot.

Then start the face on the door's port and say that an onion fronts it:

```
xlii serve --face --port 8780 --onion-fronted
```

It refuses to start unless the local tor publishes a bootstrapped onion that
forwards to that exact port, so "I thought I was private" cannot happen
silently. Its startup line, and `/status`'s `transports` line, say **onion**.
It also prints the phone's link (the onion with this run's token) and a QR of
it. Keep that link to yourself; a restart makes a new one.

**On the phone, use Tor Browser** (Android, by The Tor Project). Scan the QR
with the camera, copy the link, paste it into Tor Browser after it connects.
Firefox and Chrome refuse `.onion` names, even with Orbot's VPN on. Tor
Browser runs its own tor, so a key kept in Orbot does not reach it: tested
2026-11-03, the face loads in Tor Browser on a door with **no** client keys
(the token is then the only gate), and does not load on a keyed one.

**Tor Browser for Android cannot use onion client keys** (an open Tor Browser
issue since 2019, #31672; confirmed on Tor's forum in May 2026). Desktop Tor
Browser can: it shows a key icon in the address bar and asks for the key. So:

- **A phone on Tor Browser:** leave the door without client keys. What keeps
  it private is that nobody has the address, and the face's token, which is
  new on every start. Share neither.
- **A desktop on Tor Browser:** keys work. `xlii tor auth new laptop`, then
  paste the key when Tor Browser asks for it.
- **A phone that must use a key:** route a browser through Orbot as a SOCKS
  proxy (`127.0.0.1:9050`, with Orbot holding the key). That needs a Firefox
  build that lets you change `about:config` (allow `.onion`, set the proxy),
  so it is for the patient, and xlii does not set it up for you.
An onion carries no per-device identity, so `/remote-control open --for
<device>` is refused on this door (open it without `--for`; the grant and the
sitting still gate it). Doctor checks the rung once it is set up: tor not
running or not bootstrapped, a service folder others can read, the onion
forwarding to a port where nothing listens, and a door with no client keys.

### Onion pages: share a page from your own box (`xlii page`)

A second onion, separate from the face's door, can serve pages you publish:
a proposal, a plan, a write-up. It's like sharing an artifact, but the page
lives on your machine and the link reaches it over Tor.

```
xlii tor setup --door 8780 --pages 8790 --force    # then restart xlii's tor
xlii page serve                                     # keep it running
xlii page publish ./proposal                        # prints the link and the fingerprint
```

Each publish is a snapshot with a fingerprint (a sha256 over its files);
`--update <slug>` adds the next version at the same link, and every version
stays at its own fixed link. The link is long and random, so it is the key:
share it only with whom you mean to. Publishing stops if the page names you
(your home path, user, host, the house's addresses, `redact_also`). Hidden
files and whatever `.gitignore` excludes are left out, and publish lists what
will break on the onion: links starting with `/` (write `src="app.js"`, not
`src="/app.js"`) and anything loaded from another site, like Google Fonts or a
CDN. `--check` shows all of it and publishes nothing. The server only reads:
no listing, nothing at `/`, GET and HEAD only, and a strict
content policy on every page. See `xlii page` in the reference.

For a deal, give each client their own link: `xlii page deal <slug> --client
sample-org`. The page's plain link then closes, and `--revoke sample-org` shuts that one
client out. A client's page ends with its version, its fingerprint and a link
to one form (comment, ask for changes, accept). What they send lands in
`xlii page inbox` as a record for you to read. Your tape gets one note per
answer, never the client's text, and nothing on the box acts on an answer by
itself. An accept can carry the client's SSH signature over the version's
fingerprint. Pin their public key once with `xlii page key <slug> sample-org
~/sample-org.pub` and confirm its `SHA256:` with them over another channel; the
inbox then says whether the signature is good, and if not, why. Once a
client accepts, `xlii page pay <slug> --amount … --address …` shows them what
to pay, a reference and your receive address as text and a QR. The page shows
it and takes nothing, and the block belongs to the accepted version.

In the face, the **Onion pages** panel (`/panel onion`, or Home → Onion pages)
shows all of this in one place:
- the top line: tor's state, your door and pages onions, and whether the
  page server is up;
- every page, with its version, deal, answers and payment;
- inside a page: its versions, clients, answers and payment block.

Its buttons prefill `/page …` lines in the input, for example `/page deal
<slug> --client`, `--revoke`, `/page inbox --show <id>`, `/page key` and
`/page pay`. You read the line and send it. `/page` in a session runs the same
commands as `xlii page`, except `serve`, which stays in a terminal. The panel
never shows a client's link or an answer's text; the command you run does.

### Paranoid mode: a remote brain that learns as little as possible

A privacy proxy (any OpenAI-compatible server on loopback) is an ordinary
gig brain. Every xlii gate still applies to it:

```json
"gigwork": {"providers": {"paranoid": {
  "kind": "openai_compat", "base_url": "http://127.0.0.1:8899/v1",
  "api_key_env": "PARANOID_KEY", "model": "<its model>", "key_optional": true,
  "redact": true}}}
```

`"redact": true` works on any gig brain, not only a proxy. Every turn that
brain runs gets a **copy** with the identity strings xlii already knows
swapped for placeholders: your home path becomes `<home>`, your username
`<user>`, this machine's name `<host>`, and the house's addresses and anything
you list under `redact_also` in `config.json` become `<id:N>` (the JIDs
in the `xmpp` and `jobs` blocks, the house server's domain, and the
addresses in `email_accounts`). The map stays
on your desk:
- When the brain names `<home>/proj/notes.md` in a tool call, the tool reads
  the real file.
- The reply is shown with the real strings.
- The tape and the journal keep your own words.

The swap is the same every turn, so the cached prompt prefix survives. If a
known string is still in the payload after the swap, the turn is refused and
nothing is sent.

Before the first redacted turn, `/redact` shows the swap list: each
placeholder, the real string it stands for and where xlii found it (this box,
the house's addresses and its server's domain, or `redact_also`), and which
brains are marked. The list is shown here only; it is the map, and the map
never leaves the desk.

A redacted turn ends with a dim **redacted · N placeholders** row. Its
button runs `/redacted`, which prints exactly what left, byte for byte, with
the placeholders highlighted.

What this does not cover: only that brain's traffic is redacted. Web fetches,
plugins, the daemon and porter go out as before. Collections uploads belong
to the xAI home brain, which cannot be marked `redact` (the flag is on gig
rows only).

### Send-only notifications today (`xlii notify`)

The lowest-risk half ships now: **outbound, no inbound channel.** With the
`[daemon]` extra installed and a `~/.config/xlii/notify.toml` (a `[notify]`
section with your sender `jid`, the `recipient` JID = your phone, and a
`password_env`), push an OMEMO-encrypted message to your phone:

```bash
xlii notify "build finished on the desktop"
```

Wire it into a hook so a long `xlii code` turn buzzes your phone when it's done —
copy the example and make it executable:

```bash
cp examples/hooks/post-turn/notify-on-work.py .xlii/hooks/post-turn/
chmod +x .xlii/hooks/post-turn/notify-on-work.py
```

(The inbound command **daemon** that *acts* on messages from your phone is the
experimental, still-hardening piece below — `xlii notify` carries no such risk.)

### Panic mail (no keyboard)

Email is **not** chat. It is a deny door: kill this daemon, or destroy this
install, when you cannot type. Silent drop if any gate misses (no bounce).

```toml
# daemon.toml
[panic]
from = ["you@your-mail.example"]
```

```text
xlii daemon panic-phrases --set "phrase one" "phrase two" "phrase three"
```

Subject must be one of those three. Body `kill` stops the daemon (and masks
systemd restart). Body `destroy throne` / `destroy all` asks for round 2
(TOTP on a fob that is not the stolen phone). Face and `xlii daemon` check
unseen mail **on wake**. A laptop that never runs xlii again is full-disk
encryption's job — we do not unsay GitHub.

### Running the command daemon (`xlii daemon`)

> **This runs arbitrary commands from inbound messages.** Only ever run it on a
> trusted tailnet, never a public interface. `xlii daemon` prints that warning on
> every start. Treat the whitelist + OMEMO trust as the security boundary.

House meter: `xlii dark` / `xlii live` flip DARK (refuse all model HTTP) while
the daemon keeps running; at the desk use `/dark` / `/live`, from the phone
text the daemon the same two (below). Inbound ask under DARK gets
`[house DARK]` with zero HTTP.

**1. Write `~/.config/xlii/daemon.toml`.** Only `[daemon].jid` and
`[whitelist].allowed_jids` are required; everything else has secure defaults:

```toml
[daemon]
jid = "node1@desktop.tailnet"         # this body's own account from §13(b). Give
                                      # EACH machine its own JID (throne@…, node1@…)
                                      # so your phone's roster shows which body it is
node_name = "node1"                   # this body's fabric name (throne, node1, …):
                                      # set as XMPP presence status + answered by
                                      # /whoami, and the provenance tag for `fabric pull`
password_env = "XMPP_DAEMON_PASSWORD" # env var holding its password (default)
# state_file / verbs_dir / audit_log default under ~/.config/xlii + ~/.local/share
progress_after_s = 0                  # >0: ONE "still working…" message if a
                                      # dispatch runs longer than N seconds
                                      # (a typing indicator shows regardless)

[whitelist]
allowed_jids = ["you@desktop.tailnet"]  # only these JIDs are answered; all else
                                        # is silently dropped (empty ⇒ refuse to start)

[trust]
# owner_jids = ["you@desktop.tailnet"]  # (old name: admin_jids) who may kill /
                                        # webcode / remote-control / /admin, and use the
                                        # agents' pages in the phone app. Empty ⇒ the
                                        # first allowed JID is the owner.
                                        # Anyone else allowed is a guest: talks and runs
                                        # verbs, never the control verbs or an agent's
                                        # page (dj's remote excepted), never blind-trusted.

[rate_limit]                  # defaults shown; per-JID sliding window + lockout
max_per_minute = 10
lockout_threshold = 5
lockout_duration_s = 300

[agent_fallback]
enabled = true                # unknown command → one-shot `xlii ask`
default_workspace = ""        # "" = most-recently-active project; or a project alias
handoff_echo = "line"         # when Mojo hands a seat your ask: the seat answers in its
                              # own chat; Mojo's chat gets one line ("line") or the
                              # whole answer too ("whole")

[policy]
max_agent_turns_per_day = 200 # per JID, UTC day; 0 = no cap. Verbs are exempt —
                              # a lost phone can't quietly burn a day of spend
```

**Approvals from the phone.** An agent turn that reaches a gated action (a
shell command, a paid call) does not run it and does not fail silently: the
reply ends with `[approval a3f2c1] agent wants to: … — reply yes, or /approve
a3f2c1 (no, or /deny a3f2c1) — expires in 10m`. `/approve <id>` (owner only)
re-runs the turn with that one action allowed, once; `/deny <id>` closes it;
an unanswered ask expires to deny. When only one ask is open, a plain `yes`
(or `y`, `ok`) answers it, and `no` turns it down. With several open, the
daemon asks which one. Every ask and answer is in the audit log.

**The house switch from the phone.** Text a machine's daemon `/dark` and it
goes dark at once: no model calls, no turns, the change logged in its house
audit with who sent it. Waking it is harder on purpose: `/live` works only
after `/admin <code>` (your TOTP), so someone who gets into your chat account
can stop a machine but can't start one. A machine with no TOTP armed can be
woken only at its own desk. A dark meter file wins even over a process started
with `XLII_HOUSE_METER=live`.

**The house is the throne plus its nodes.** On the machine that rosters nodes
(`xlii fabric nodes`), `/dark` darkens that machine and then orders every
roster node dark through the node's own daemon. The reply lists each node:
confirmed dark, answered something else, did not answer, or has no daemon
address. `/dark <node>` orders one node and leaves the throne as it is. The
same happens from the desk (`xlii dark`, `/dark` in a session, the face's Dark
switch): the desk asks the running daemon to send the orders, and says so when
the daemon is not running. Set it up once per node:

1. On the throne, record the node's daemon address:
   `xlii fabric add-node <node> --remote <remote> --daemon <node's jid>`
   (a node minted with `xlii node setup` is found on the house ledger without
   it). Restart the throne's daemon.
2. On the node, name the throne in `daemon.toml` and restart its daemon:

   ```toml
   [house]
   throne = "throne@home.example"
   ```

   That address may send `/dark` and nothing else: no chat, no `/live`, no
   webcode. Someone who gets into the throne's chat account can stop your
   nodes and do nothing more.
3. Pin each daemon's device on the other (`xlii daemon trust <jid>
   <fingerprint>`, on both machines). Until then the node reads as "did not
   answer".

`/live` is never passed on. A node is woken at its own address: `/admin
<code>` there, then `/live`.

**Cutting a node off.** For a node that may be compromised:
`/dark <node> --cut` from the phone (after `/admin <code>`), or
`xlii dark <node> --cut` in a terminal (it shows what it will revoke and asks).
After the dark order, and whether or not the node answered, the throne:

- deletes the node's xAI child key (the one `xlii node setup <node>
  --mint-xai` made) with the management key;
- sets the node's Anthropic key inactive through Anthropic's Admin API. That
  needs two things recorded beforehand: the key's id
  (`xlii node setup <node> --anthropic-key-id apikey_…`, from the Console's
  API keys page; the id, never the key) and an Admin API key in the vault
  (`xlii auth set xlii:anthropic ANTHROPIC_ADMIN_API_KEY`);
- drops the node's house XMPP accounts on the server.

Only what is on record for that node is touched. A step that cannot run says
why and what to do by hand, and the others still run. The node stays on the
roster with its SSH remote, so you can still reach the machine. Every cut is
one line in the house audit (`~/.xlii/house-audit.jsonl`).

Replies come back as XMPP message styling, which Conversations and most
clients render: `*bold*`, `_italic_`, `` `code` `` and blocks. Tables arrive
as aligned text in a block, not as `|` rows.

**2. Export the password** (never put it in the file):

```bash
export XMPP_DAEMON_PASSWORD='…'   # the password you set with prosodyctl adduser
```

**3. Pair your phone's OMEMO device (one time).** Start the daemon once so it
mints its own identity, then on the desk:

```bash
xlii daemon                 # leave it running
xlii pair                   # QR + grouped code; Ctrl-C cancels the window
```

In Conversations, scan from **the contact's details → OMEMO → Scan barcode**
(not the main-app QR camera — that ignores OMEMO verify URIs). That adds the
daemon JID and pre-verifies the desk's fingerprint. Send the grouped code as
your first OMEMO message. The desk pins that phone device `TRUSTED`, the window
closes, and you never restart or edit the config.

`xlii pair` prints a black-on-white terminal QR and also writes a PNG under
`$XDG_RUNTIME_DIR/xlii-pair-qr.png` — open it full-screen if the terminal code
won't scan. `--invite you@new.account` also appends that JID to `allowed_jids` on
grant. `xlii daemon trust <jid> <fingerprint>` is the manual fallback if you
already have a fingerprint in hand.

On a node whose daemon runs as a system service, ssh in as the daemon's user
and run `xlii pair` there. The service has no `$XDG_RUNTIME_DIR`, so both
sides find the window in that user's `/run/user/<uid>` (the per-uid temp dir
when the user has no login session).

### Naming each body & pulling its memory to the throne (`xlii fabric`)

You are one identity; your **laptop is the throne** (it holds the management key —
the center) and every other machine is just another **body** of the same persona.
Give each body a distinct JID and a `node_name` (above) so texting `throne@…` vs
`node1@…` from your phone shows *which* body is answering — and send `/whoami` to
any of them to hear it (`[node] node1 · persona: mojo · node1@…`).

A keyless body accrues its persona turns locally (it has no management key, so its
memory never leaves the box). To bring that memory home, the throne **pulls** it and
archives it to the shared Collection — after which every surface recalls it. Point
the throne at a body via an existing remote-fs connection (`xlii remote add`, §
sftp) and register it:

```bash
xlii remote add node1 --protocol sftp --host node1.tailnet --user xlii   # once
xlii fabric add-node node1 --remote node1 --persona mojo                 # roster it
xlii fabric nodes                                                        # list
xlii fabric pull --node node1        # drain node1's turns → throne → Collection
xlii fabric pull                     # all nodes; add --dry-run to preview
xlii fabric new node1 lab-app        # folder on that node; Files here
xlii fabric sync-projects            # one project menu on every Face
```

`fabric new` makes the folder **on that node** and points Files here at it
(`sftp://…`). No xAI Collection. Work it remote, same as the VM driving an
app box. On this desk, **Sync to cloud** / `/sync` is opt-in searchable
memory — only if this box has the management key.
`sync-projects` merges node registries into one Projects panel (a section
per node). Home never travels.
Face: Project → **New on node1…** / **Sync fabric projects…**.
REPL: `/project remote <node> <name>` · `/project sync-fabric`.

Pulls are **idempotent** (a turn already pulled is skipped) and provenance is kept
in each pulled turn's filename (`…-node1-…`). Opening chat or talking to mojo on
the throne also pulls when the interval has elapsed (`fabric_pull_interval_s`,
default 15 minutes; `0` = off). `xlii fabric pull` is the force-now and resets
that clock. Recalled turns carry the body: inline history is tagged `[via node1]`,
search hits say `(via node1)`. Run `pull` on the throne — a body without the
management key ingests the turns locally but can't archive them. *(This is the
SFTP transport; an XMPP-native pull over the OMEMO link is the planned durable
path — see the fabric proposal.)*

**4. Run it** (foreground; wrap in systemd/tmux for always-on):

```bash
xlii daemon                       # uses ~/.config/xlii/daemon.toml
xlii daemon --config /path/to/other.toml
```

**5. Drive it from your phone.** Send an OMEMO-encrypted DM to
`daemon@desktop.tailnet` from your whitelisted account:

- `kill` — the one built-in verb; the daemon replies "shutting down" and exits
  cleanly. (Note `kill` only works as the *first word* and *unprefixed* — `[proj]
  kill` is treated as a prompt, so the shutdown switch can't be smuggled behind a
  workspace prefix.)
- **A custom verb** — drop an executable script at
  `~/.config/xlii/verbs/<name>.sh`; messaging `<name> arg1 arg2` runs it and the
  script's stdout becomes the encrypted reply. E.g. a `status.sh` that echoes
  `uptime` lets you text "status" and get the box's load back.
- **Anything else** falls through to the agent: "grep me the auth module" runs
  `xlii ask` in the default workspace and texts you the answer. Prefix with
  `[alias]` to target a specific project: `[isaac2] where's the rate limiter?`
  The fallback is a **continuing conversation per sender and workspace** (X1):
  the daemon derives a session id `xmpp:<your-jid>[:<workspace>]`, so a
  follow-up like "and where is it called?" has the context of your last
  messages. Different whitelisted JIDs never share a conversation. Long answers
  arrive **chunked** as ` (1/3) (2/3) …` messages instead of being cut off.
- **A photo or file** — send an image or PDF (with or without a caption) and the
  daemon fetches it (decrypting the OMEMO `aesgcm://` link), then hands it to the
  agent turn so Mojo actually *sees* it: "what's wrong with this part?" over a
  photo, "summarize this" over a PDF. Images need a vision-capable model; the file
  is fetched to a temp path, shown to the turn, then deleted. (This is the
  headless `xlii ask --attach <path>` seam, which scripts can use too.)
- **A voice note** — hold the mic and talk. The audio file rides the same
  encrypted path as a photo, is transcribed — the xAI speech-to-text API
  when the house has an xAI key, else Gemini on your Gemini key, else a local
  Whisper (`stt.engine` in `config.json` names one: `xai`, `gemini` or
  `device`; OGG/Opus/M4A straight from the phone — no transcoding), and the transcript
  *becomes your message*: speaking to Mojo is the same as texting it, and the
  transcript (not a placeholder) is what accrues to its memory. A voice note
  that fails to transcribe stays attached and the turn still runs.
- **Files come back too** (media-out). Every agent turn gets a delivery
  channel: the daemon grants the turn an *outbox* (`xlii ask --outbox`), the
  agent's `send_file` tool queues files into it, and after the turn the daemon
  encrypts each one, uploads it to the server's file share (the same 443 path
  your photos ride in on), and sends the `aesgcm://` link — your client renders
  it inline. So *"make me a sign that says SHOP OPEN, send it as an image"*
  works end-to-end: the persona surface may generate images exactly when it has
  a mouth to deliver them, and the render lands in your chat. A file that fails
  to deliver is reported as a message; the text reply always still arrives.

**6. (Optional) Lock destructive commands behind a second factor.** OMEMO +
device pinning is strong, but "encrypted ≠ fully trusted" — a *borrowed unlocked
phone* or a hijacked session could still fire a destructive verb. So the
daemon can require a **TOTP** (the 6-digit code from an authenticator app) before
it runs `webcode` (which grants a shell on the terminal), `kill`, or phone
`/remote-control`. The code comes from a **separate** app, so a compromised
chat device alone can't destroy anything. Face `/remote-control open` skips
the code — you're at the glass. Same 5-minute idle either way.

```bash
xlii daemon totp                       # prints a base32 secret + an otpauth:// URI
# scan the URI into Google Authenticator / Aegis / 1Password, then:
export XLII_DAEMON_TOTP_SECRET='THE-BASE32-SECRET'   # env-only; add to a 0600 env file
xlii daemon                            # restart — the gate is now armed
```

Once armed, elevate from your phone with `/admin <code>`. Only owner JIDs
can use it — a guest gets "not permitted" and its guesses never count toward
the lockout — and the daemon's unknown-command hint does not list it. This is
the daemon's verb: the desk's own `/admin` (the vault admin secret) is a
different gate, and `unlock` / `set-key` sent from the phone get the usage
line, never an attempt. The other way round, `/admin <code>` typed at the desk
or the Face answers that the code goes to the daemon, and the code is kept off
the console and the tape.

```
/admin 748291      → "[daemon] elevated."   (idle 5 min; inbound from you refreshes)
/admin             → "[daemon] admin elevated · 4:12 left" or "[daemon] admin locked"
/webcode           → now mints the code     (unelevated → "elevation required")
/remote-control    → opens sitting ($ lab)  (Face-open sitting skips /admin)
/admin lock        → spends the elevation now
```

Asking for the status does not refresh the idle window. Unarmed, `/admin`
answers "admin is not armed — run `xlii daemon totp` on the box".

The elevation is spent on one destructive act (`kill` / `webcode` /
phone-minted `/remote-control`), or lapses after 5 minutes idle. Fumble it
and the daemon protects itself: a 2nd bad code in a minute is a grace ("one more
attempt"), a **3rd locks the whole daemon** — it refuses everything until you
`ssh` in and `systemctl restart xlii-daemon` (the lock is in-memory, so the
restart is the recovery). With no secret set, `/kill`, `/webcode`, a
phone-minted `/remote-control` and `/approve` of a destructive ask are
refused with a reply naming `xlii daemon totp` — the owner JID alone is not
the second factor. Each code works once: the same code sent again, from any
JID, is a bad code.

Custom verb scripts (`~/.config/xlii/verbs/<name>.sh`) are owner-only. With
`[trust] owner_jids` empty, the owner is the first JID in `allowed_jids`;
every other allowlisted JID is a guest (chat only).

A guest's chat is talk and web search, with Mojo and with every agent; the only
cards that play for a guest are atlas's maps and dj's radio. The chat starts from
none of your conversations and is not added to them, and it opens nothing of
yours: no mail, calendar, files, reminders or accounts. A sitting you opened with
`/remote-control` is yours alone: a guest's text still goes to Mojo.

Every inbound message — accepted, rejected, rate-limited, or dispatched — is
appended to `~/.local/share/xlii/daemon-audit.log` (own-only perms; plaintext
bodies land here, so treat it as sensitive).

**The headline loop, end to end:** phone (at work) texts `[myproj] add a retry to
the fetch helper` → desktop (at home) runs the agent in that project → texts back
the diff summary. Same fabric, `kill` to stop it.

---

## 13b. Semantic memory, the address space & publishing

Three surfaces that grew up after the early walkthrough — each has a CLI twin
(for scripts) and a slash-command twin (inside a session).

**The project wiki** is durable, human-curated semantic memory with a
verified/unverified trust split — the opposite of the auto-synced RAG Collection.

```bash
xlii wiki new architecture      # a page, born unverified
xlii wiki list                  # pages + trust markers
xlii wiki verify architecture   # promote to verified (manual)
```

Inside a session, `/wiki distill <name> <addr>…` drafts a page from sources and
`/wiki verify <name> --promote` runs the AI verification pass.

**The journal** (Project Shadow) is a silent background recorder — it passively
captures how the project was actually worked, so you can ask about it later:

```bash
xlii journal install            # opt in to bash-wide capture (one ~/.bashrc block)
xlii journal serve              # run the summarizer daemon (detached)
```

Then `/journal` shows status and toggles the code/wiki journals, and
`/mojo "why did we switch to SQLite?"` answers from what actually happened —
Mojo replies with its own memory fused with this project's journal + wiki. (The
old `/askjo` still works as a hidden alias.)

**The address space** unifies local files, conversation turns, and remote hosts
under one set of verbs, so the same commands work across roots:

```bash
xlii ls .                       # browse the local root
xlii ls conv://.                # browse the current conversation
xlii cat conv://./turn.md       # read a turn
xlii cp conv://./turn.md ./keep.md   # copy across roots
```

The same seven verbs work across every root: `xlii ls` · `xlii cat` · `xlii stat`
to read, `xlii cp` · `xlii mv` · `xlii mkdir` to write, and `xlii rm` (guarded by
`--yes`) to remove.

**Publishing to a remote host** (FTP/FTPS/SFTP) rides the same space. Add a
connection once (its secret goes to the encrypted vault), then mirror a directory
into a docroot:

```bash
xlii ftp add box --host example.com --user me --protocol sftp
xlii ftp test box               # connect + list the login home
xlii ftp publish ./site box:/var/www/html   # skips size-unchanged files
```

Inside a session the twin is `/ftp` (`/ftp connect box`, `/ftp publish …`). See
the [REFERENCE](REFERENCE.md#the-virtual-filesystem-address-space) for every
address form and flag.

---

## 13c. Instant apps — build & publish in one gesture (`xlii make`)

If you have an apps host set up (a keyless box serving static sites, reached over
an `xlii remote` connection named `appbox`), `xlii make` turns a description into
a **live URL** in one step: it scaffolds a throwaway local project, has the agent
build a self-contained static app into it, then publishes it so it serves at
`https://<name>.<domain>`.

```bash
xlii make calc "a tip calculator with a dark theme"
#   scaffolds ~/serve-sandbox/calc  (a local-only project)
#   the agent builds a self-contained index.html into it (build output on stderr)
#   publishes it → sftp://appbox/srv/apps/calc.xlii-code.com/
#   prints:  https://calc.xlii-code.com     ← only the URL goes to stdout
```

The app name is a DNS label — it's the subdomain **and** the folder. Rerun `make`
with the same name to rebuild and redeploy (stale files are pruned). Useful flags:
`--no-publish` (build locally only, prints the path), `--domain` / `--conn` /
`--root` (override the apps host defaults), `--dir` (where local app folders
live), `--no-yolo` (approve bash during the build instead of the hands-off
default). Because stdout is just the URL, `make` scripts cleanly — a phone-side
`make.sh` daemon verb can wrap it and text you back the link.

The build follows the `app-operator` house rules (dependency-free HTML/CSS/JS,
responsive, dark) and runs on the inference key alone — no management key needed,
since a static build touches no Collection.

---

## 14. Maintenance

```bash
xlii keys list                 # chat keys + days-to-expiration
xlii keys rotate               # new secret, same key id
xlii keys revoke --prefix worker --yes
xlii models list               # models the team can access
xlii models list --provider gemini   # any gigwork row's live list (--all: every row)
xlii models list --check       # native rows: where the live list disagrees with the caps table
xlii models recommended        # heuristic best-of-class picks
xlii models set --orchestrator grok-4 --worker grok-4-fast
xlii projects                  # every registered project
xlii gc --dry-run              # find orphan Collections (deleted projects); drop --dry-run to delete
xlii export ./backup           # personas, docs, plugins, registry (secrets excluded)
xlii import ./backup           # restore on another machine
xlii doctor                    # health check + fixes
```

`xlii config` writes a fresh config template if you ever need one.

---

## 15. Uninstall / reset

```bash
rm -rf ~/.config/xlii/         # config, vault, personas, docs, plugins
rm -rf ~/.xlii/                # chat state, scratch projects, transcripts
rm -rf .xlii/                  # per-project state (run in each project dir)
xlii bootstrap --revoke --prefix worker --yes   # revoke worker keys server-side
xlii bootstrap --revoke --prefix primary --yes
# delete orphaned Collections via the xAI dashboard, or `xlii gc`
```

---

For the full command/flag reference see the [GUIDE](GUIDE.md); for architecture
notes see [REFERENCE](REFERENCE.md). For the phased plan see
[`ROADMAP.md`](../ROADMAP.md). Historical design proposals are archived out of
the public tree.
