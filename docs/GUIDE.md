# xlii (42) — Guide & command reference

**xlii** — the personal AI substrate (internal package + CLI `xlii`, user-facing **XLII**).

A terminal-native, user-curated AI environment built on xAI **Grok + Collections**. Two REPLs (project coding + persona chat), a knowledge layer you compose yourself (personas, reference docs, plugins), a self-provisioning multi-key swarm, and an optional full-screen TUI — all in one CLI you live in.

The thesis, in one sentence:

> **The vendor provides primitives; the user composes the system.**

> **Status: alpha.** Works end-to-end against a real xAI account. The architecture is settled; specific features are still in flux. Expect rough edges.

This is the full guide: what xlii is, install + first-time setup, the command map, and the design thesis. For the short pitch, start at the [README](../README.md).

### The docs

| Doc | For |
|-----|-----|
| **[README](../README.md)** | The one-screen pitch + 60-second start. The storefront — start there. |
| **Guide** (this file) | What xlii is, install + first-time setup, the command map, the design thesis. The full tour. |
| **[OVERVIEW.md](OVERVIEW.md)** | A **shareable breakdown** — what xlii is, market positioning, who it's for, honest assessment. Good for onboarding collaborators or explaining the project cold. |
| **[HOWTO.md](HOWTO.md)** | The start-to-finish **walkthrough** — fresh machine → working substrate: first project, your first persona, plugins, the rail, the TUI, the Grok Build bridge. |
| **[REFERENCE.md](REFERENCE.md)** | The **extended reference** — architecture, the full config schema, every `XLII_*` env var, the agent tool catalog, the security model, hooks, plugin authoring, troubleshooting. |

The roadmap lives in [`ROADMAP.md`](../ROADMAP.md). Historical design proposals are archived out of the public tree.

---

## Why this exists

There's a category gap in AI tooling:

- **Claude Code, Codex, Cursor** — vendor-curated coding agents. The tool palette is what the vendor ships, extended via MCP servers (heavyweight, professionally maintained, not yours).
- **ChatGPT, Claude.ai, the Grok app** — vendor-hosted SaaS chatbots. Memory exists but is vendor-controlled. No file ops, no multi-machine, no curation.
- **Frameworks (LangChain, …)** — developer toolkits to *build* one product. Not a shell you live in.
- **Self-hosted RAG apps (Khoj, MemGPT)** — memory-focused, usually one machine, one purpose.

xlii sits in the unoccupied gap: **a substrate that rewards investment.** Like Emacs, but for AI tooling. You write a few personas, a few reference docs, a few plugins for APIs you actually use, and the system becomes uniquely yours. Power users will love it; casual users will bounce — and that's fine.

---

## Headline capabilities

- **Two complementary REPLs.** `xlii code` for project work (read/write files, run tests, parallel workers, mandatory verification). `xlii chat` for persona-based conversation with persistent memory. Switch between them **in place** mid-session (`/code` ↔ `/chat`) — each keeps its own detached thread. `/mojo` is the front door to the **mobile journal** (that one traveling persona; unnamed it is called mojo). xlii is the substrate. Same entity you reach by texting the node over XMPP. Over the fabric, the daemon runs its turns as that persona too (`[agent_fallback] persona`), so one journal answers from every surface. `/name` is just the spelling.
- **A knowledge layer you compose** — four slash commands working in concert:
  - `/attach ref <mark>` — attach another persona's memory to the current session (cross-session recall)
  - `/attach doc <name>` — attach a reference doc into the system prompt (rules, conventions, specs)
  - `/get <intent>` — find and invoke a subscribed plugin matching a natural-language intent
  - `/plugin …` — manage the plugin library (list, subscribe, unsubscribe, remove)
  - `xlii doctor --instruments` — the ledger of what this box can play: plugin cards of the **instrument** style (a local program with a probe and a local transport instead of a URL — GIMP, Inkscape, mpv, VLC, ffmpeg, LibreOffice, OBS) whose probe passes, plus the network shares the machine reaches. Doctor's `instrument_scan` is the same door from a seat; the result rides every seat's `[house]` ledger, and with `propose_remotes` Doctor proposes a `/remote add` line for each host your file manager's bookmarks name — you approve it on the tape. A card's `argv`, `ipc-socket`, `tcp`-line and GIMP's framed Script-Fu transports play through the ordinary `plugin_call` once the card is subscribed, and **`/play <instrument> step ; step …`** runs one step or a whole plan in order, stopping at the first failure. GIMP is played live in your window (xlii attaches to its Script-Fu server, or opens GIMP with the server on, and never closes it); each step lands in GIMP's undo history. A card marked `plan: true` (GIMP, Inkscape) is never edited by a seat directly: the stock `iris` seat looks with `list-images` and `list-layers`, then proposes the whole edit with `propose_play` as one `/play` line on the tape, and your approve runs it in front of you; the stock `dj` seat and the `dj-morning` task (`/project startup dj-morning folder=/mnt/sample_share/Audio --auto` — task arguments bind with the task) are the first instrument in use ([proposals/instruments.md](../proposals/instruments.md)). A card param declared `kind: folder|file|path` is checked at the door: a local path that is not there is refused with the nearest real name before the program is asked (a player says success for a folder that does not exist and you hear silence), and a seat playing an instrument — or Doctor — gets `share_ls`, one folder under a share the ledger names, read-only, so the DJ can pick an album under a root instead of walking the library. Setlists: `queue` stacks albums on mpv's playlist, `playlist` reads it, `save-list name=friday` has xlii write it as `.xlii/agents/<seat>/setlist/friday.m3u` on the desk (a card's `save:` may only land under `${XLII_DESK}/`), and `load-list` plays one back. A seat may also have its OWN private project area: the `agent_desk` capability gives it `~/.xlii/agents/<seat>/desk/` as both its read desk and its only write scope (scoped `write_file`/`edit_file`, `hire` stays read, no shell), durable across runs — the stock `scribe` seat curates notepads and stories there and writes nowhere else.
- **User-curated plugins.** Each plugin is a markdown file describing an API. Write one in 60 seconds; subscribe from any project. No MCP server to spawn.
- **Multi-key swarm.** Self-provisioning chat keys; the orchestrator dispatches read-only worker agents in parallel, each on its own key.
- **Plan mode + the coding rail.** Plan mode = read-only investigation → numbered plan → approve → execute. The rail is stricter: six stages (Requirements → Architecture → Edge Cases → Pseudocode → Implementation → Self-Review) with writes locked at the tool layer until the design stages are done.
- **Workflow recipes.** `/howto workflow` maps familiar Cursor-style patterns onto xlii's native surfaces: `/plan`, `/rail`, `/loop`, `/swarm`, `/verify`, `/peer`, `/consult`, and `/cursor`.
- **Autonomous loop.** `xlii loop` (headless) / `/loop` (in-session) runs full build → test → fix cycles unattended until tests *and* judges pass or a stop rule fires. Judges range from a shell test oracle to same-vendor cold reviewers to cross-vendor outside eyes (with honesty guards against test-weakening). Optionally fan out parallel **writer-workers** in isolated git worktrees (`--swarm N`, merged sequentially) and auto-commit as it goes.
- **Independent review on demand.** `/verify` (cold-context check of uncommitted work vs. the task), `/peer` (blind review of a committed range — no author intent), and `/consult` (a second, cross-vendor model for an outside opinion).
- **Curated loadouts, workspaces & marks.** Personas carry a frontmatter loadout (plugins/docs/refs/model); `/workspace` saves named durable attachment sets; `/mark` + `/recall` build a cross-persona idea library you can pull turns from across identities.
- **Optional full-screen TUI.** `xlii code --tui` (or `/tui` in-session) renders shell runs, tool calls, and answers as one unified block grammar, with a `/` command popup, pinned question, context meter, and command history — see [HOWTO §TUI](HOWTO.md).
- **Graphical face skins.** The desktop face is an undecorated window: CSS-variable packs (dark/light/slate/mojo) plus file-based **skin packs** (`pack:<name>`) with 9-slice chrome. `xlii skin` lists, lints, and installs packs; authoring lives in the selfwiki.
- **Real terminal programs, handled.** A curated registry hands full-screen programs (`vim`, `less`, `htop`, `lazygit`, …) a real TTY instead of capturing them; `/interactive` manages the list, and `!!cmd` is the always-raw escape hatch.
- **Grok Build bridge.** Expose curated workspaces as **DeepContexts** over an MCP server (`xlii mcp deep-contexts`) so the Grok Build TUI can attach xlii as durable memory + capabilities.
- **xAI server-side tools as first-class.** `web_search`, `x_search`, `code_execute` (Python sandbox) callable as ordinary tools.
- **Provider docs as DNA.** The house brain reads the four providers' hosted docs MCP servers (`provider_docs`: xAI, Anthropic, OpenAI, Google) so it knows how the brains it drives actually run. xlii's own wiki/howto stay the garage engine's self-docs (docgen). Not a marketplace of MCP servers.
- **House team (seats + DARK).** Optional named seats behind the Face; Mojo assigns via the job board when a roster exists. **LIVE / DARK** is a file-backed meter that refuses all model HTTP when dark — distinct from Stop (this turn). `/howto house-team`.
- **Local-only mode + path snapshots.** "Midnight Commander on steroids" for directories you don't want uploaded — NAS, photo libraries, PDFs, archives. `--snapshot` caches a paths-and-sizes index for fast structural search.
- **Auto-syncing.** Files on disk are the source of truth; changed files push to the Collection at the end of every turn.
- **Hallucination guard.** A yellow warning when the model claims work was done but called zero tools.
- **Self-managing credentials.** One management key in env, all chat keys auto-created, auto-expiring (180 days), rotatable in place.
- **Cost tracking.** Per-turn token + USD totals, broken out orchestrator vs workers.

---

## Requirements

- **Python 3.11+**
- **Linux / macOS** (Windows untested)
- An **xAI account** with a **management API key** (xAI console → Team Settings) and at least one team you have admin access to (auto-discovered)
- `openai>=1.50` recommended (server-tool calls use the Responses API)

You do **not** need to manually create chat API keys — xlii provisions them for you.

---

## Install

```bash
git clone <your-repo-url> xlii
cd xlii
python3 -m venv venv
./venv/bin/pip install -e .          # add '.[tui]' for the optional Textual UI
sudo ln -s "$(pwd)/venv/bin/xlii" /usr/local/bin/xlii   # put it on PATH
```

---

## First-time setup

**1. Store your management key** in the encrypted vault (the input is hidden):

```bash
xlii auth mgmt set
```

It's the **only** privileged credential — it creates, rotates, and revokes other keys and manages your collections. xlii keeps it encrypted at rest (vault namespace `xlii:xai`) and never hands it to a child process. An exported `XAI_MANAGEMENT_API_KEY` is still read when the vault has none; `xlii auth mgmt` says which one answered.

The prompt shows nothing as you paste, so xlii asks xAI about the value before it stores it. A value xAI refuses is not stored, and a key already in the vault is kept. An accepted key is stored and read back to you by its length and last four characters, with the team xAI names for it. A team id you saved is never changed by a key paste: when the two differ, the answer says so. `xlii auth mgmt` shows the length and last four characters again at any time, and `xlii team show` asks xAI about the stored key.

The team id is not a key and has its own command, typed in plain sight: `xlii team set <team-id>` (it needs no management key; add `--verify` to test the stored key against that team).

**2. Run `xlii setup`:**

```bash
xlii setup            # tune the worker count with --workers N
```

One command writes `~/.config/xlii/config.json` (chmod 600), discovers your `team_id`, creates **1 primary + 8 worker** chat keys (180-day expiry) via the Management API, saves them, and auto-detects the best orchestrator/worker models.

**Parallel path (no management key):** `xlii setup --provider kimi` (or `ollama`, `openai`, …) writes a gigwork provider + `home.provider`, skips the xAI mint, and runs the companion naming ritual. See [Open home](#open-home--compose-brain-memory-and-extras) and `/howto home`.

**3. (Optional) pricing** — add per-model USD rates to the config's `pricing` block to get cost numbers (xlii never fabricates a price; without rates it shows token counts only). Full schema in [REFERENCE §Configuration](REFERENCE.md).

**4. Verify:**

```bash
xlii status           # management key found · team cached · 9 keys · models set
```

A full guided walkthrough from here — start at Home, then enter a folder — is in **[docs/HOWTO.md](HOWTO.md)**. Day-one map: **Home** is the building (roam / OS / never-sync); a **folder you make** is a room (`xlii code`); **mojo** is talk (`[M]`); **`[$]`** is the lab. `xlii chat` sits with **Mojo** too, not a third home.

**The first run as a conversation.** `xlii onboard --interview` looks at the machine first: agent CLIs, keys, a local Ollama, the programs the stock cards drive, a music folder, Tailscale. Then it asks about what it found. It says hello, asks which subscriptions you have, and asks for the home brain, the one question that can't wait. Paste a key, which goes to the vault and is checked with a free call, or pick a local model. It asks whether the house agents share that brain, and it offers the stock agents whose hands fit what's on the machine, one line each. Each answer is written before the next question, and everything else takes "later".

**Keeping the install tidy.** `xlii onboard` is the lifecycle wizard (install · switch · repair · update · leave) and can loop straight into housekeeping. On its own, `xlii housekeep` tidies the machine — rediscover projects, prune registry ghosts, and forget persona tapes — while `xlii scan` re-discovers `.xlii/project.json` trees on disk and registers unlisted projects.

---

## Places and postures

| | Command | Use case |
|---|---|---|
| **Home** | `xlii scratch [here\|NAME] [--tui]` | Where the day starts — roam from `$HOME`. Never-sync. `/sh` · explain · `/ops` when the machine is the job. Not a project. |
| **A folder** | `xlii code [TARGET]` · `xlii init` | A room you make. Lab memory and RAG stay here. Enter when you mean to work a tree. |
| **Talk `[M]`** | face talk · `/mojo` | **mojo** — one journal; walks into folders. |
| **Chat** | `xlii chat` · `/chat` | **Mojo**, without a desk (or the last persona you chatted with). Other personas you make are other rooms (`chat/<name>`). |
| **Lab `[$]`** | face lab · code REPL | Shell, `/sh`, `/ops`, edits. Teeth, not a second persona. |
| **Local-only folder** | `xlii init --local [--snapshot]` | A room you don’t want uploaded. `--snapshot` caches a paths+sizes index. |

> **Naming note:** scratch *sessions* (`xlii scratch` / `~/.xlii/scratch/<name>/`) are not the same as tool-output spill under `.xlii/scratch/tool-output/` inside a project — different things, same word.

Inside `code` (and scratch, which rides the code runner), input is **shell-primary**: a bare line runs as a live shell command in a tracked cwd (`cd` moves it), `?<text>` summons the agent, `!<cmd>` forces a shell command at the project root, and `/<cmd>` is a slash command. Inside `chat`, a bare line talks to the persona. (Details in [HOWTO](HOWTO.md); toggle shell-primary with `XLII_SHELL_PRIMARY=0`.)

---

## The hub, the tape, and the command line

Three things, on every surface, in the same roles: **the hub is the door to browse, the command line is the door to act, the tape is the record.** ([proposals/panel-hub.md](../proposals/panel-hub.md) is the design; this is the house rule.)

**The hub.** Every panel is reached from the Home Hub — the same catalog everywhere, only its placement differs. Desktop face: **F2** opens it as a tall rail from under the top menu; the tape and the input move over beside it, while the F-key bar and the footer stay full width underneath. Closed, it folds to a thin **icon strip** on the same edge: an expand button, the tape, and one icon per hub section (desk, now, project, saved, tools); a section icon opens the hub at that section, and the icon of the section whose panel is up is lit. ✕ in the hub head folds it back to the strip. Config has **hub icon strip** (off leaves only the expand button at the edge, so the mouse always has a way in) and **hub close on select** (off by default: the hub stays open after you pick a row; on, it folds back to the strip). Phone: swipe in from the left edge for a drawer; the scrim, ✕, or Escape closes it. TUI: F2, as before. The hub may be hidden; it can never be made unreachable — the key and the swipe have no off switch. On the desktop face the top menu shows while you use it: at rest the bar carries the tape's row (the folder, model, persona, jrnl, bash gate and tier chips) where the menu titles were, which frees a line; **≡** at its left shows the titles for at least ten seconds and for as long as you are in them, then the chips come back. The live/dark switch, agents, xmpp and version never hide. The footer shows **Ctrl+M · talk ⇄ lab**. In the TUI, **Options → Top menu** or the config panel's **tui top menu** row hides its menu bar. F2, the doorway keys, and the swipe never went through the bar, so nothing else changes.

**A panel takes over the tape — temporarily.** Pick a hub row and the panel replaces the tape in its slot. Opening writes nothing. Type anything and the tape comes back with the output visible: a question is never answered behind a panel. If what you typed was a question (bare talk in `[M]`, `?…` in either posture), exactly one trace lands on the tape at that point — a **`↩ <panel>`** button. Collapsing the panel leaves the same button. Repeated ask-and-look cycles leave a trail of buttons: a timeline of which panel was in use when, without narrating every open. Every button is a **pointer**, never a snapshot: click it (face) or pick **Reopen panel** (TUI) and the panel comes back **where you most recently left it** — one saved view per panel per folder, kept beside that folder's tape (`.xlii/panel_views.json`), so a reconnecting phone lands on the same view. Slash and shell commands bring the tape back too, but leave no button; they act, they don't ask.

**Hub rows are commands underneath.** Every row stands for a slash line — `/panel git`, `/panel files`, `/panel off` for the tape — and the face opens only what that line resolves to; the row's tooltip shows it. Using the hub teaches the commands, and the two doors cannot drift: `tests/test_panel_hub_h3.py` audits every row against the `/panel` vocabulary. (The TUI's `/panel` does not yet accept five of the hub's words — canvas, config, install, jidmake, plugins — and the audit pins that list until it shrinks.)

### Two kinds of agent

**Mojo keeps the desk.** Mojo is the watcher and journalist: keeps the tape, routes, stays one `/mojo` away. It is not the code brain.

**Code mode is nameless.** Its brain is the code rail — `build_code_system_prompt` + plan mode + project rules + gates — and there is no stock code seat. A roster seat can lend code mode a **voice**, and that is all it can lend:

- `/seat overlay <name> --text brief|warm|dry|formal` attaches one of the four **closed voice presets** as a delimited trailer *below* the rail; `/seat overlay <name>` alone toggles a seat that already has one, and `--off` detaches (it also works after the seat is deleted). The roster panel's **Code overlay** action prefills the same line. The answer chip reads `code · <seat>` while one is attached.
- The trailer contains only application-owned text: a preset key selects a fixed sentence, and free-form prose or seat names never enter the prompt. The section says the rail wins on any conflict; dispatched workers never receive it; nothing in it grants or changes permission — hire comes from the seat's own hire, enforced by the gates. This is structural (one injection point in `xlii/agent.py`, commented in place; the preset table is `VOICE_PRESETS` in `xlii/code_overlay.py`), not prompt pleading. Change your own install if you want the overlay to drive; a changed install shows in About.

**Focused agents** are the other kind: real seats with their own role, hire, and palette — mason, gauge, newton, iris, … — used through seat rooms and house tickets, never as overlays. The ship set is `stork` · `doctor` · `howie`; the rest are installable.

**Every seat opens shop.** A seat run — a front-door handoff or a house ticket — starts from a `[house]` ledger the substrate renders from disk before the model reads a word: the roster (name · brain · hire · palette flags), the configured gig providers with their key state (`set` or `unset`, never the value), the allow list, and one procedure line for that seat. It rides the ambient, not the turn store, so it is fresh after `/forget` and after a restart, and it costs no tool calls — a fact a function already has is never a question one model asks another. Stork drafts against it and refuses a `gig:<name>` brain that names no configured provider. What stork drafts arrives as a **proposal** on the tape — the exact `/seat add` line with **approve** (runs it as your own input) and **edit** (loads it into the input) — never as a silently seeded input; a house job carries its proposals on the result and the row appears when the job lands. Mojo sees the same provider ledger in its house addendum (`xlii/opening_shop.py`).

**Modes bind a resident agent.** `mode_seats` in `config.json` maps a mode to the seat that answers there: howto → `howie` by default (the front door's how-to lane reads the same binding, so bind it to your own seat if you like); code → none, by design. `howto` turns chip `howto · <resident>`.

---

**Where the hub sits.** On the desk the hub is a sidebar and it is yours to place: `hub side · left/right` in the config pane (`hub_side` in `config.json`, left by default) moves it to the other edge for a left-handed desk, and its inner edge drags to the width you want (remembered per browser, like the panel split). On the phone the drawer follows the same edge, swipe in from it. The hired seats stand on the opposite edge as a 38px rail: a line mark for each stock seat, the seat's initial for anyone else, the one you are chatting as lit, a click runs `/chat <name>`, and the top button opens the roster; Config **agent icon strip** removes the rail, and the phone hides it with the hub strip. `/panel home`, the **Home** row and the F-key all open this hub; there is no separate Home *pane* on the face any more (the TUI keeps its Home pane, which is its hub). **Every road into a panel is the same road.** `/panel <x>`, the menus, the F-keys, the roster and job pills, and an agent's `pane:` door all take over the tape's slot the way a hub row does; the tape returns on your next input (with the `↩ panel` row when it was a question), on a collapse, or on **◂ back** at the panel's root. The next panel while one is up replaces it in that same slot, and the tape still comes back there: Themes, then Config, then Install node is one column changing, never a second one beside the first. The Themes picker, drawn by the face itself, follows the same rule. A panel's header is its title, ✕ and ◂ back; there is no per-panel dropdown or pin on the face, and the tape's picker appears only when more than one project tape is open, to switch between them. So the two-slot rule holds: one tape, one panel, and a door beside them that never counts as a third. **Commands panel.** A row's main button seeds the command into the input for you to review and run. **Describe** runs `/describe` on it straight away (it only reads): the answer lands on the tape with a **↩ Commands** row above it that reopens the panel on the same command. **Attaching a file.** Drop a file anywhere on the face, or paste one (a screenshot included) into the input; *drop to attach* shows over the input while you drag. In talk it is staged for your next ask, in lab it goes on the attachment list. Either way a chip appears above the input — a thumbnail for an image, the name, *next ask* or *attached* — and stays until the file has gone with its ask; ✕ takes it off. **A picture made for you** (Imagine, Iris, a seat's job) lands on the tape as a card — never as a panel. **Preview** on the card (or a click on its picture), Tools → Preview, `/preview [file|folder]` and **View** on the Artifacts panel open it large over the tape with the folder's pictures under it: ← → page, Escape closes. From a click nothing moves and nothing is written (typed `/preview` is a command like any other: it brings the tape back, shows its line, and waits for a running turn). Its buttons are the card's — Focus for the next turn, On canvas for the pad (made pictures and attachments, which the pad can hold), Save into project…. **Save** on every file card (a picture, a clip, a document) puts a copy somewhere normal: a menu of your places (Downloads, Music, …), This project, or Folder…, which loads a `/save` line to finish; the card then reads `saved · ~/Music/…`, and it names where the file lasts (`dj · clips/…`) rather than the temporary folder that goes when the face closes. On a remote face Save downloads the file to that device. Ask a seat to put a file somewhere and it proposes the `/save` line for your approve. **Ctrl+M flips talk and lab** on the face, from anywhere, the same as the flip chip (terminals can't take it — Ctrl+M is Enter there). **Mode after commands.** Some moves change the mode for you: switching into a code project (the Projects panel, or `/project switch` in lab) lands in lab. Config's **mode after commands** decides what happens after a command: **follow** (the default) keeps what the command did, **talk** always brings you back to talking with the assistant, **lab** always back to the lab. It only undoes a flip the command made: your own flip with Ctrl+M or the chip stands, and `/code`, `/chat` and `/off` are yours to use. Lab is only chosen where Ctrl+M could reach it (not on the phone, not in a seat's room). **@seat — a direct ask.** Start a line with a seat's name to hand it the ask directly: `@dj play pink floyd`, `@scribe start a notepad on dune`. It runs exactly as `/seat run <seat> <ask>` — no routing through Mojo — on the face, the TUI and the REPL alike; typing `@` offers the roster's seats. A name that isn't a seat stays ordinary text. **A live seat can hand part of a job to another seat** (`ask_seat`): Biff asks Scribe for notes, Scribe's answer lands under Scribe's name, Mojo watches it land. One hop, no waiting, and only seats you made live can start one. **@seat mid-sentence is a CC to Mojo:** "can you have @sarah find out about program xyz" hands the ask to Sarah in your words, Mojo answers in one line, and Mojo keeps watch — a follow-up row when her job lands, and one nudge if it hasn't after **cc follow-up after** in Config (15 min by default; off never nudges). No model turn is spent on the watch. (`sample_user@dj.example` is an address, not a CC.) **On exit.** Config has two switches for the face, both off by default: **forget mojo on exit** runs `/forget` for the desk's Mojo when the face closes (its saved turns are deleted; other seats' talk is untouched), and **clear tape on exit** does what Clear stream does, so the tape starts empty next launch while the talk files stay. They run on Exit and on closing the window alike. **Local and Network / nodes.** Two hub rows map where your files live. **Local** is this box: the desk's folder, your home, and each local disk with its free space (`/panel local`; `/panel files` still opens the desk folder directly). **Network / nodes** is everything else this box reaches, grouped: mounted drives with free space, Google Drive once connected, your other xlii installs, Tailscale machines with online state, and the remaining remotes with when each was last reached. Every row opens into the file browser; the panel's buttons are Add remote…, Connect Google Drive and Probe all, and a Tailscale machine with no remote offers Add remote prefilled with its tailnet address ([proposals/node-network.md](../proposals/node-network.md)).


## The watch engine

xlii keeps watching while the agents sleep ([proposals/watch-engine.md](../proposals/watch-engine.md)). A **radar** lists what is watched — a ticker, a company — and code-only **watchers** fetch plugin actions for every entry on a cadence: Google News headlines every 30 minutes, a Yahoo Finance quote every 15 minutes inside the New York session. What comes back lands in a shared **observation store** under `~/.config/xlii/watch/`, append-only, one row per headline or quote with its source and time; a headline is one observation, ever. No model is called by any of this, so a quiet day costs nothing and the brain ledger gains no lines. The daemon runs a pass every minute, the face's idle tick does the same while the face is open, a lock and a per-source stamp keep the two from fetching twice, and DARK stops both. Each source has a daily cap; a network failure never burns it, a 429 ends that source's day. `xlii watch add NVDA --label Nvidia` puts a subject on the radar for 14 days (mention it again and it stays; `--pin` keeps it for good), `xlii watch list` shows the radar and each source's cadence, cap and last fetch, `xlii watch tick --force` runs one pass now, and `xlii watch show NVDA` reads what came in. `watch.kinds` and `watch.sources` in `config.json` turn kinds off and change a source's cadence or cap. Biff, the office seat, starts with **live** off (`/seat edit biff --live on`): once live, he puts a name you talk about on the radar himself, citing your words. Live is opt-in per seat (no stock seat ships live; a switch on its Config row). Every seat reads the store through the `observations` tool before it fetches anything itself, and the stock `paperbot` seat writes its digest from it (and from the daemon's public pool), so nothing is fetched twice. **Triggers** sit on radar entries and are checked by code after every pass: a price crossing a level (`xlii watch trigger add NVDA --cross 180 --direction above`) or a daily move of N% (`--move 5 --repeat`). A trip does what the trigger says — `brief` wakes the owning seat for one turn with the observations in the ask (on the face the brief lands under the seat's chip; tripped by the daemon while the face was closed, Mojo's watch reports it when you open it), `task` runs a task you wrote with `{{prev}}` = the trip record (JSON, also on stdin) and no model at all, `both` does the task then the brief; `--xmpp` also reaches the phone. A trigger fires once per occurrence and disarms after its trip unless `--repeat`; `xlii watch trips` shows what tripped and what was done, `xlii watch calendar` lists the dated events the store holds (thesis horizons, radar fades, filings, trips; `--ics` exports them), `xlii watch chart NVDA` draws the stored quotes as a PNG and a trigger's brief carries one; the **Radar** panel (`radar://`) shows the same with one-click lines prefilled for `/watch`, which takes every `xlii watch` verb inside a session. A live seat sets brief triggers itself when you ask to be told about something; a task trip is yours to set. The **forecast ledger** keeps a seat honest: a thesis (`xlii watch thesis add NVDA --above 200 --days 90 --prob 0.6`, or Biff's own `thesis op=add`) is graded by code from the store's quotes when its horizon passes, and `xlii watch calibration` shows stated probability against how often it happened.

## The buglog

xlii keeps one local book of **bugs**, **gripes** and **notes** for the whole machine, under `~/.config/xlii/buglog/` ([proposals/buglog.md](../proposals/buglog.md)). Each row records the project it happened in, who filed it, and whether it is a draft, kept, or closed. `/buglog the tab button did nothing` files a bug, `/buglog gripe …` and `/buglog note …` file the other two kinds, bare `/buglog` lists the open rows, `/buglog keep <id>` keeps a draft, and `/buglog close <id> [outcome]` closes one. The same open row filed again is counted, not written twice. The **Buglog** panel (`buglog://`, a hub row under tools) lists kept rows, then drafts, then the newest closed ones, with buttons that prefill those lines. Doctor holds the book and Howie reads it: Howie's `buglog` tool lists, Doctor's also adds drafts and closes the drafts the program filed (a row you filed or kept is yours to close), and every other seat is refused. Every seat run's `[house]` ledger says `bugs: N open, M drafts`, and `buglog.md` on Doctor's desk is the book as a page. The book never leaves the box by itself: `xlii buglog export <id>` prints one row as an issue body to paste or pipe to `gh issue create`, with credential shapes redacted from every text layer (when in doubt, redacted) and a closing `redacted: N spans` line. On the face, the footer ends with a dim **report** mark. A click opens a sheet with one line and this click's switches, and send files one draft with the look as text (version, mode, the seat and panel on screen, the last 20 tape rows) and your last ten actions, each marked `reply` or `no effect` when nothing answered within two seconds; the last turn receipt rides along when you tick **the answer was wrong**. A picture of the xlii window, one box sample and the typed seconds are off by default (`buglog` in `config.json`, the **report** rows in Config), and a switch that is off takes nothing. `/buglog` is the door on the terminal faces. When Howie finds a bug on a row you named, `/buglog goal <id>` queues it as an inbox goal on this checkout for a writer (never a `shape` test, never without his finding), and `xlii buglog link <id> <url>` writes the pull request back to the row. `/buglog graduate <id>` turns a closed bug and the outcome that fixed it into a page the next `/howto fix` for that symptom shows first (`--docs` on a checkout also adds it to the troubleshooting guide). A red test on a checkout of xlii is read by five stock tasks, `squad-cut`, `squad-card`, `squad-cite`, `squad-rule` and `squad-pair` (also `xlii buglog cut|card|cite|pair|rule-source`). cut sorts the red tests into a shape test inside your change, a test with a claim inside your change, and a red test outside it. card copies a test's source line and failing assertion. pair names the Doctor fix a symptom matches without running it. cite and rule end with a question read from the task file. Howie runs the same files through his `debug_squad` tool and answers **your edit** or **a bug**, never the patch.

**Sending a report.** Reports go to their own public repo,
[xlii-computer/xlii-reports](https://github.com/xlii-computer/xlii-reports),
separate from the release repo, so a report can come from any version, stock or
changed. `/buglog file <id>` (or `xlii buglog file <id> [--open]`) shows the
whole report: the redacted row, plus an install line with the version and its
divergence (`+alt.<hash>`, `+dev`), stock · alt · dev, the mutation sign and
the season. It also gives a link that opens that repo's new-issue page with
the report filled in. You press Submit, under your own GitHub account; xlii
sends nothing. A fix of your own rides the same issue: `/buglog file <id>
--with <path>…` adds a redacted diff per file (a card or task against the
stock copy it shadows, a checkout file against `HEAD`). It's an issue, not a
pull request, because the maintainers port every change into xlii themselves.

**Debug mode.** `/xlii-debug on` (or the last item of the face's Options) is
for a sitting where you are changing or building xlii. Every turn is told that
a repeated line is a fresh retest, to act on again, never "already done". The
history stays in view. A self-filed buglog draft is named at the end of its
turn with the `/buglog file` line that sends it. The status bar shows
**DEBUG** while it is on, and a click turns it off. It is never saved to
config: it ends when xlii does. `/xlii-debug off` ends it sooner.

## The two ways to ask for help

xlii has **two** distinct help surfaces, for two distinct moments. Knowing which is which saves a lot of confusion:

**`xlii help`** — run it from your **shell, outside a session**. A grouped tour of the CLI subcommands (PROJECT · CHAT · KNOWLEDGE · SETUP · MAINTENANCE) — *how to set up, launch, and manage xlii itself*: provisioning keys, creating projects and personas, plugins, `doctor`, `gc`. It answers **"what can I run, and how do I drive the tool?"** (`xlii <cmd> --help` gives the flags for any one command; bare `xlii` prints usage.)

**`/help`** — type it **inside a running `xlii code` or `xlii chat` session**. The slash commands for *that* REPL, pulled live from the registry — *how to drive the agent and the session you're in*: plan/rail modes, attachments and workspaces, `/sync`, `/tui`, the knowledge layer (`/attach ref` `/attach doc` `/plugin` `/get`). It answers **"what can I do in this session?"** The two REPLs have different sets, so `/help` only shows what applies where you are.

| | `xlii help` | `/help` |
|---|---|---|
| **Where** | your shell, before/around a session | inside a `code`/`chat` REPL |
| **Answers** | "how do I run & manage xlii" | "what can I do in this session" |
| **Scope** | global — all subcommands | per-REPL — `code` and `chat` differ |
| **Source** | curated CLI overview | the live slash registry |

Rule of thumb: **`xlii help` is the front door; `/help` is the controls once you're inside.** Both are reproduced — always current, generated from the code — in [Command reference](#command-reference) below.

---

## A tour of the surface

Brief orientation; the **[HOWTO](HOWTO.md)** walks each of these end-to-end, and the **[REFERENCE](REFERENCE.md)** covers internals.

- **`xlii scratch`** — home / roam. Bare = ephemeral from `$HOME`; `here` = local-only `.xlii` in the cwd; `NAME` = persisted under `~/.xlii/scratch/<name>/`. Always never-sync. `--tui` for the full-screen UI (parity with code/chat).
- **`xlii code`** — the project agent. Initialize with `xlii init` (or `xlii new NAME`), open with `xlii code`. Read/write/edit files, run `bash`, `grep`/`glob`, dispatch parallel read-only workers, query the project's RAG index with `search_project`. Plan mode (`/plan`) and the rail (`/rail`) gate risky work.
- **`xlii chat`** — persona conversations. Each persona is a markdown system prompt + its own Collection of past turns, so it remembers. `xlii chat --new NAME` to author one; switch mid-session with `/persona`, or jump between coding and chatting in place with `/code` ↔ `/chat`.
- **The knowledge layer** — `/attach doc` attaches rules/conventions into the prompt; `/attach ref` pulls another persona's memory into this session; `/plugin` curates your plugin library; `/get <intent>` finds and runs the right plugin. Plugins are markdown API descriptors you write.
- **Autonomous loop & review** — `xlii loop` / `/loop` builds → tests → fixes on its own until green (cross-vendor judges + optional parallel writers in git worktrees); `xlii pr sweep` / `xlii pr watch` turn GitHub PR review comments and failing checks into inbox goals that `xlii loop --drain-inbox` runs; `/verify`, `/peer`, and `/consult` give you cold-context, blind, and cross-vendor second opinions on demand.
- **Interactive programs** — full-screen tools (`vim`, `htop`, `lazygit`, …) get a real terminal automatically via a curated registry; tune it with `/interactive`, or force raw passthrough with `!!cmd`.
- **Local lint/format tools** — `/xtool ls` lists a project-sniffed catalog of linters and formatters (Ruff, Biome, cargo fmt/clippy, gofmt, …) grouped by language, with availability checked against your PATH and your project's language group listed first. `/xtool <tool-id> [target] [--fix]` seeds the exact `!<argv>` into the command line for review-before-run — it never executes, and destructive variants (`--fix`, `--write`) show their flag in the seeded line. The same catalog backs the TUI's **Tools → Shell tools…** menu: missing binaries are dimmed, legacy tools (flake8, black, eslint, prettier, …) sit under **More…**, and a pick made with a Dock file focused fills the `<path>` placeholder from that file.
- **Text hygiene** — `/hygiene scan [path…]` reports cross-platform / paste / harness text issues (CRLF, BOM, encoding) plus one **credibility** counter for hidden injection-class Unicode; `/hygiene strip [path…]` applies the default cleanse (LF · drop BOM · strip that junk). Alias `/sanitize`. Use after a foreign harness dump or a weird paste — then `/xtool` if you still want a language formatter.
- **DeepContexts / Grok Build bridge** — bundle a curated workspace and serve it over MCP (`xlii mcp deep-contexts`) so Grok Build can attach xlii as durable memory.
- **The TUI** — `xlii code --tui` for a full-screen Textual view, or `/tui` to enter it from a running session (no nested process). Behind the styled presentation layer (`XLII_SHELL_STYLE=styled`) shared with the inline REPL.
- **Multi-machine** — send-only encrypted notifications (`xlii notify`) and an experimental inbound command daemon (`xlii daemon`), behind the `[daemon]` extra. House XMPP addresses are minted with `xlii jid add` (the rider, not an agent over SSH). Named advisory farm jobs (`xlii job post` / `watch`) let a node pick up `explore` work from a members-only MUC on the hub (file board is the local mirror). Overlay (Tailscale) is optional. See [REFERENCE §Multi-machine](REFERENCE.md).
- **House seats** — optional named teammates live in `~/.config/xlii/roster.json`. Empty or missing roster = today's product (no chrome). Manage seats with `xlii roster` / `xlii seat` or `/roster` / `/seat` inside a REPL.
  For a code-mode voice, use `/seat overlay <name> --text warm`. The closed presets
  are `brief`, `warm`, `dry`, and `formal`; free-form instructions are refused.
  `/seat overlay <name> --off` detaches even if the seat was deleted.
  `/seat rm <name>` also clears that seat's bindings in the current config.

---

## Command reference

> Generated from the code by `python -m xlii.docgen` — **do not hand-edit** the
> tables between the GENERATED markers. CI (`scripts/check_docs.py`) fails if they
> drift or if any documented command stops existing.

### CLI subcommands — what `xlii help` lists

Run from your shell. `xlii <cmd> --help` for flags on any one.

<!-- BEGIN GENERATED: subcommands -->
| Command | Flags | What it does |
| --- | --- | --- |
| `xlii memory move [path]` | `--to` `--fetch` `--from-files` `--yes` | Move a project's memory from its xAI Collection to Google Drive. |
| `xlii memory restore [ref]` | `--into` | Restore a project from Google Drive (no ref: list them). |
| `xlii memory gc` | `--drop-index` | Delete namespaces owned by this install_id. |
| `xlii memory reindex` | `--repair-ledger` | Fail-closed re-embed this project's namespace. |
| `xlii init [name]` | `--path` `--collection-id` `--id` `--no-sync` `--yes` `--force` `--local` `--storage` `--snapshot` `--kind` | Initialize an xlii project. Positional NAME labels the collection. |
| `xlii new <name>` | `--path` `--local` `--storage` `--kind` | Create a new project directory and initialize it. |
| `xlii projects [filter] [query]` | `--open` `--yolo` `--no-sync` | List all registered xlii projects (filter by substring). |
| `xlii find <query>` | `--open` `--yolo` `--no-sync` | Find one registered project by exact name or unique substring. |
| `xlii sync [path]` | `--dry-run` | Push local changes to the project's collection. |
| `xlii status [path]` | — | Show config + project state. |
| `xlii gc` | `--dry-run` `--yes` | Find and delete orphan xAI collections. |
| `xlii project rm [name]` | `--yes` `--dry-run` `--keep-local` `--local-only` | Remove a project: delete its Collection(s) + registry entry + local .xlii/ (NEVER your source files). Sweeps orphan journal Collections too. |
| `xlii project scan` | `--roots` `--dry-run` `--yes` `--include-chat` | Find .xlii/project.json on disk and register unlisted projects. |
| `xlii scan` | `--roots` `--dry-run` `--yes` `--include-chat` | Find .xlii/project.json on disk and register unlisted projects. |
| `xlii scratch [name]` | `--no-chat` `--tui` `--tauri` `--resume` `--replace` `--yolo` `--force` | Scratch mode: an ephemeral, unbound, never-sync session (bare = from home; `here` = local .xlii in the cwd; NAME = ~/.xlii/scratch/NAME). |
| `xlii ask <prompt>` | `--attach` `--workspace` `--persona` `--no-accrue` `--no-sync` `--outbox` `--yolo` `--session` `--new-session` `--approval-mode` `--approval` | Run a single agent turn and print the reply (headless; for scripts + the XMPP daemon). |
| `xlii loop [goal]` | `--status` `--resume` `--workspace` `--judge` `--max` `--test` `--budget` `--from-plan` `--drain-inbox` `--commit` `--push` `--read-budget` `--swarm` `--merge` `--merge-judge` `--gap` `--yolo` | Autonomous build→test→fix loop (headless; walk away to green). |
| `xlii code [target]` | `--yolo` `--rail` `--discovery` `--ops` `--no-sync` `--no-startup` `--tui` `--tauri` `--replace` `--hidden` `--tray` `--keep-session` `--resume` `--force` `--preview` `--init` `--launch` | Project-scoped code agent REPL. Pass a project NAME (registry lookup) or PATH; default cwd. |
| `xlii chat [name]` | `--new` `--list` `--edit` `--delete` `--yolo` `--tui` `--yes` `--force` | Persona-based conversational agent with persistent memory (each persona has its own Collection). |
| `xlii make <name> <description>` | `--domain` `--conn` `--root` `--dir` `--no-publish` `--no-yolo` | Build a static web app from a description and publish it live (scaffold → the agent builds → publish to <name>.<domain>). |
| `xlii tool make <source> <output>` | `--name` | Compile a HAR into a new replay bundle |
| `xlii tool list <bundle>` | — | List a replay bundle's tools and closed arguments |
| `xlii tool call <bundle> <name> <arguments>` | — | Invoke one recorded tool entirely offline |
| `xlii config` | — | Create the config template at ~/.config/xlii/config.json (only if absent; never clobbers keys). |
| `xlii shell-init [shell]` | — | Print a shell wrapper so `cd` inside `xlii code` follows you out on exit (opt-in; add `eval "$(xlii shell-init)"` to your rc file). |
| `xlii setup` | `--workers` `--expire-days` `--force` `--journal` `--provider` `--model` | One-shot first-time setup: writes config, checks env mgmt key, provisions primary + workers. |
| `xlii onboard` | `--interview` `--switch` `--leave` `--housekeep` `--update` `--mode` `--repair` `--dry-run` `--json` `--system-brain` `--intent` `--provider` `--model` `--storage` `--workers` `--clear-keys` `--journal` `--launch-session` `--launch-face` `--resync-project` | Lifecycle wizard — install, switch, repair, update, leave, launch prefs. |
| `xlii team` | — | Discover, set, or verify the xAI team_id (needed before key provisioning). |
| `xlii team show` | — | Show cached team_id and management-key scope. |
| `xlii team discover` | `--force` `--verify` | Auto-detect team_id from the management key and save to config. |
| `xlii team set <team_id>` | `--verify` | Set team_id manually (from console.x.ai team settings). |
| `xlii team verify` | — | Check that the cached team_id works with the management key. |
| `xlii bootstrap` | `--count` `--prefix` `--expire-days` `--force` `--revoke` `--yes` | Provision worker API keys via the management API (lower-level than `setup`). |
| `xlii models list` | `--provider` `--all` `--check` `--all-models` | List models the team has access to, or any configured provider's. |
| `xlii models recommended` | — | Show heuristic best-of-class picks. |
| `xlii models set` | `--orchestrator` `--worker` `--chat` `--help-model` | Pin orchestrator, worker, chat, and/or help model(s). |
| `xlii models profile list` | — | Show built-in and custom profiles. |
| `xlii models profile set <name>` | — | Apply a profile to orchestrator, worker, chat, and help (persisted). |
| `xlii keys add <label>` | `--replace-all` `--stdin` | Store one chat key typed hidden, sealed in this machine's vault — a node's own key (no management key, no network). |
| `xlii keys test` | `--json` | Test this machine's home brain with its own key: one short ask; says ok, no key, key refused, out of credit or at limit, throttled or unreachable. |
| `xlii keys list` | — | List local chat keys with their server-side expiration. |
| `xlii keys rotate` | `--label` | Rotate the secret of one or all keys (same key_id, new value). |
| `xlii keys expire` | `--days` `--label` | Update expireTime on existing key(s). |
| `xlii keys revoke` | `--prefix` `--yes` | Delete keys by label prefix (server-side + local). |
| `xlii keys prune` | `--name` `--any-name` `--older-than` `--include-active` `--dry-run` `--yes` | Delete orphaned xlii-provisioned keys not in this machine's pool. |
| `xlii keys migrate` | `--dry-run` `--no-backup` | Move plaintext chat-key secrets from config.json into the encrypted vault (local, no network). |
| `xlii auth set <plugin_id> <env_var>` | — | Store a credential: xlii auth set <plugin-id> <ENV_VAR> (value prompted, not echoed). |
| `xlii auth mgmt [mgmt_action]` | — | The xAI management key's vault slot: set (value prompted, not echoed) / clear / status. |
| `xlii auth google <card>` | `--events` `--disconnect` | Sign one Google card in (drive, drive-files, gmail or calendar) with your Desktop OAuth client — prints the scopes, then opens Google's consent page; status lists them all. |
| `xlii auth x [x_action]` | `--post` `--port` `--disconnect` | Sign your X account in for the x card (OAuth 2.0 with PKCE) — prints the scopes and the exact callback, then opens X's consent page; status says who is signed in. |
| `xlii auth list` | — | List plugins + env var names in the vault (never values). |
| `xlii auth clear <plugin_id> [env_var]` | — | Remove a credential or a plugin's whole entry. |
| `xlii account [what]` | `--days` | xAI account: status, keys, usage, billing (read-only). |
| `xlii artifact image [prompt]` | `--path` `--redo` `--edit-prompt` `--ref` `--save` `--last` `--no-preview` `--inline` `--model` `--yolo` | Generate an image via xAI Imagine. |
| `xlii artifact video [prompt] [request_id]` | `--path` `--model` `--wait` | Generate a video via xAI Imagine (async: returns a resumable request id). |
| `xlii artifact edit [prompt]` | `--ref` `--path` `--model` `--yolo` | Edit / remix reference image(s) via xAI Imagine (paid). |
| `xlii artifact pdf [source]` | `--path` `--out` `--engine` `--open` | Render markdown/text to a local PDF in .xlii/artifacts/ (free, ungated). |
| `xlii plugin` | `--new` `--list` `--show` `--edit` `--delete` `--yes` `--lint` `--install-stock` `--force` | Manage plugins (markdown API descriptors used via /lib + /get). |
| `xlii doc` | `--new` `--list` `--edit` `--delete` `--yes` | Manage reference docs (markdown files attached via /doc in any REPL). |
| `xlii export <dest>` | — | Serialize personas, docs, plugins + registry to a directory you own (secrets excluded). |
| `xlii import <src>` | `--force` | Restore an `xlii export` tree (keeps existing files unless --force). |
| `xlii email accounts add <name>` | `--imap-host` `--imap-port` `--smtp-host` `--smtp-port` `--user` `--default` | Add an account (password prompted → vault). |
| `xlii email accounts list` | — | List configured accounts (no secrets). |
| `xlii email list` | `--account` `--unread` `--limit` | List recent messages from INBOX. |
| `xlii email search <query>` | `--account` `--unread` `--limit` | Search messages (IMAP TEXT). |
| `xlii email read <message_id>` | `--account` | Fetch and display a message by id. |
| `xlii email send` | `--account` `--to` `--subject` `--body` `--html` `--yolo` | Send a message (typed 'send' confirm unless --yolo). |
| `xlii ls <address>` | — | List the contents of an address (browse the VFS). e.g. `xlii ls .` or `xlii ls conv://.` |
| `xlii cat <address>` | — | Print the bytes of an address (read a VFS leaf). e.g. `xlii cat ./README.md` |
| `xlii cp <src> <dst>` | `--force` | Copy any readable address to any writable one (cross-root). e.g. `xlii cp conv://./turn.md ./backup.md` |
| `xlii mv <src> <dst>` | `--force` | Move/rename a file address (read+write+delete). Files only for now. |
| `xlii rm <address>` | `--yes` `--recursive` | Remove an address (a leaf, or an empty dir; -r for non-empty). |
| `xlii mkdir <address>` | — | Create a directory at an address (parents as needed). |
| `xlii stat <address>` | — | Show an address's kind/size. e.g. `xlii stat conv://./turn.md` |
| `xlii map [path]` | `--depth` `--detail` | Repo map: file tree + Python class/function signatures — orientation, offline, deterministic (same bytes as /map and the map tool). |
| `xlii remote add <name>` | `--host` `--port` `--user` `--protocol` `--key-path` `--insecure` `--base-url` `--auth` `--share` `--domain` | Add/replace a named connection (secret prompted, stored in the vault). |
| `xlii remote list` | — | List configured connections (no secrets shown). |
| `xlii remote rm <name>` | `--yes` | Remove a connection and its vault secret. |
| `xlii remote test <name>` | — | Smoke check: connect and list the login home. |
| `xlii remote publish <local> <dest>` | `--delete` `--no-check` | Mirror a local dir into a remote docroot (skips size-unchanged files; docroot is relative to the connection's login root; a leading / is stripped, never honored). |
| `xlii remote unpublish <dest>` | `--yes` | Recursively delete a published remote docroot (docroot is relative to the connection's login root; a leading / is stripped, never honored). |
| `xlii remote gdrive [action]` | — | Google Drive on the node network: connect (Google sign-in, read-only), status, disconnect. Add your OAuth client first with the gdrive card. |
| `xlii role list` | — | List available roles |
| `xlii role show <name>` | — | Show a role's loadout + identity |
| `xlii serve-inbox` | `--host` `--expose` `--port` `--token` `--insecure-no-token` `--workspace` | Localhost webhook that queues POST bodies into the goal inbox (B2.1) |
| `xlii serve` | `--host` `--expose` `--port` `--preview` `--public` `--base-url` `--faux-phone` `--ws` `--face` `--handshake` `--token` `--workspace` `--yolo` `--force` `--replace` `--onion-fronted` `--view` | Serve the full-screen TUI in a browser tab (requires the [web] extra; NO AUTH — localhost/tailnet only; use --public for code-gated public entry). |
| `xlii serve mint` | `--preview` `--email` `--state-dir` | Mint a single-use pairing code into the grant spool (public gate). |
| `xlii serve sessions` | `--state-dir` | List live public-serve sessions from the session mirror. |
| `xlii serve revoke <session_id>` | `--state-dir` | Revoke a live public-serve session (or all). |
| `xlii skin list` | — | List compiled skins and discovered packs. |
| `xlii skin check <path>` | — | Lint a pack directory (scope, absolute urls, extension/size). |
| `xlii skin install <path>` | — | Copy a local pack directory into ~/.config/xlii/skins/ (no network fetch). |
| `xlii help` | — | Show grouped command listing. |
| `xlii doctor` | `--online` `--instruments` `--migrate-legacy` `--dry-run` | Check install + project health and print fixes. |
| `xlii mcp deep-contexts` | — | Expose DeepContexts + live workspaces via MCP (for Grok Build attachment). Requires the [mcp] extra. |
| `xlii agy plugin` | `--project` | Export xlii DeepContext MCP, pre-push gate hook, and rules into .agents/plugins/xlii/ |
| `xlii daemon` | `--config` | Run the XMPP/OMEMO command daemon (experimental; requires the [daemon] extra). |
| `xlii daemon trust <jid> <fingerprint>` | `--config` `--distrust` | Pin a sender device's OMEMO fingerprint as trusted (for blind_trust=false). |
| `xlii daemon pair` | `--invite` `--ttl` `--no-wait` `--config` | Mint a one-time QR pairing window (pins a device; never flips blind_trust). |
| `xlii daemon totp` | — | Generate a TOTP secret for the daemon's elevation gate (add to your authenticator, export XLII_DAEMON_TOTP_SECRET). |
| `xlii daemon panic-phrases` | `--set` | Set the three panic-mail subject phrases (vault; not git). |
| `xlii daemon panic-check` | — | Fetch unseen panic mail now (same as daemon/Face wake). |
| `xlii daemon start` | `--key-stdin` `--json` | Start the daemon in the background, as the face's Start does. |
| `xlii daemon restart` | `--key-stdin` `--json` | Stop the daemon, wait for it to exit, start it again (a changed password or env). |
| `xlii daemon stop` | `--json` | Stop the background daemon. |
| `xlii daemon status` | `--json` | Is the daemon running — its pid and XMPP posture (exit 1 when off). |
| `xlii pair` | `--rail` `--invite` `--ttl` `--no-wait` `--qr-file` `--no-png` `--compact-qr` `--config` | Mint a one-time QR pairing window (pins an OMEMO device; never flips blind_trust). |
| `xlii fabric pull` | `--node` `--persona` `--dry-run` | Pull a node's accrued persona turns to the throne and archive them to the shared Collection (run on the throne — needs the management key). |
| `xlii fabric nodes` | — | List the configured fabric nodes. |
| `xlii fabric add-node <name>` | `--remote` `--chat-state` `--persona` `--alias` `--what` `--daemon` | Register a node: a name + an existing remote-fs connection (xlii remote add). |
| `xlii fabric rm-node <name>` | — | Remove a node from the roster. |
| `xlii fabric sync-projects` | `--dry-run` | Pull every node's project registry onto this throne, then push the shared catalog back. Throne Home never travels. |
| `xlii fabric new <node> <name>` | `--kind` | Mint a Collection-first project attributed to a fabric node. No box is the file home until someone adopts. |
| `xlii housekeep` | `--menu` `--scan` `--scan-yes` `--include-chat` `--prune-registry` `--forget` `--gc-dry-run` `--gc-yes` `--leave` `--doctor` `--online` `--dry-run` `--yes` | Housekeeping wizard — scan projects, prune registry, forget tapes. |
| `xlii jid house` | `--domain` `--admin-remote` | Set or show the XMPP house (domain + optional admin remote that can sudo prosodyctl). |
| `xlii jid ls` | — | List ledgered house JIDs. |
| `xlii jid add [localpart]` | `--role` `--node` `--seat` `--domain` `--password` `--adopt` | Mint a JID: register on the house Prosody when an admin remote is set, else print the command. |
| `xlii jid show <localpart>` | `--reveal` | Show one ledgered JID. |
| `xlii jid rm <localpart>` | `--yes` | Remove one house JID: the server (via the admin remote), the ledger and the vault. |
| `xlii job post` | `--job` `--task` `--context` `--accept` `--project` `--rev` `--budget` `--max-iters` `--kind` `--room` | Post an advisory job ad (throne). |
| `xlii job ls` | — | List durable task runs and open / claimed / done jobs. |
| `xlii job run-due` | `--id` | Run queued durable task runs (requeues any whose lease expired). |
| `xlii job runner` | `--every` `--grace` | Run durable task runs in the foreground, a pass a minute (install: a user service). |
| `xlii job runner install` | `--user` `--force` | Write and start a user service that runs `xlii job runner` and restarts it (systemd user unit; launchd agent on macOS). |
| `xlii job runner uninstall` | `--user` | Stop, disable and remove the runner's user service. |
| `xlii job runner status` | — | Whether the runner's service is installed and active, and the last pass. |
| `xlii job approve <id>` | `--request` `--no-run` | The owner's yes to a durable job waiting on you: it runs the step it asked about. |
| `xlii job deny <id> [reason]` | `--request` `--no-run` | The owner's no to a durable job waiting on you: a gate fails it by name; an owner step's question takes its no branch. |
| `xlii job show <id>` | — | Print one ticket (and result if done) or durable run. |
| `xlii job result <id>` | `--json` | Print a done job's text. |
| `xlii job watch` | `--once` `--poll` `--room` | Node loop: claim the next eligible ad and run it (explore, no bash). |
| `xlii job cancel <id>` | — | Withdraw a ticket (cooperative). Running node aborts within one iteration. |
| `xlii job bench <node>` | `--until` | Flip a node pickup → observe (cooperative). Daemon stays up. |
| `xlii job evict <node>` | — | Kick / revoke MUC membership (enforced, XEP-0045). Requires owner affiliation. |
| `xlii job accept <id>` | `--fp` | Accept a quarantined market result (bumps fingerprint rep; never auto-fuses). |
| `xlii job invite <fp>` | `--venue` | Open a deal room and invite a market badge (fingerprint). Terms first. |
| `xlii job close-deal <room>` | — | Close an open deal room so the daemon's deal door shuts to that peer. |
| `xlii node setup [name]` | `--remote` `--key-path` `--new-key` `--gig` `--mint-xai` `--swap-xai` `--revoke-xai` `--anthropic-key-id` `--forget-anthropic-key` `--xai-expire-days` `--journal` | Mint daemon + Face JIDs for a named limb and roster it when --remote is set. |
| `xlii node install <name>` | `--remote` `--dry-run` | Install this throne's xlii on a node over its SSH remote (probe, plan, copy, pipx). |
| `xlii notify <message>` | `--config` | Send an OMEMO-encrypted notification to your phone (requires the [daemon] extra). |
| `xlii journal key` | `--force` `--expire-days` | Provision an API key used exclusively by the journal (isolates its LLM spend for cost auditing). |
| `xlii journal install` | — | Opt in to bash-wide capture: add one marked source block to ~/.bashrc. |
| `xlii journal uninstall` | — | Remove the bash-wide capture block from ~/.bashrc and stop the daemon. |
| `xlii journal serve` | `--once` `--stop` | Run the journal daemon that summarizes bash-wide capture (detached, idempotent). |
| `xlii roster` | — | List house seats. |
| `xlii seat add <name>` | `--role` `--persona` `--hire` `--brain` `--cap` `--stock` `--refresh` | Add a seat. |
| `xlii seat show <name>` | — | Show one seat. |
| `xlii seat edit <name>` | `--role` `--persona` `--hire` `--brain` `--cap` | Edit seat fields. |
| `xlii seat rm <name>` | — | Remove a seat from the roster. |
| `xlii seat lend <action> <name>` | — | Offer a read seat to the house's other machines (on asks for a typed phrase). |
| `xlii seat lane <action> <name>` | `--cap` | Let a seat answer your phone at its own address (on asks for a typed phrase). |
| `xlii seat look <name> [role] [file]` | `--clear` | A seat's images: set icon, talk or lab from a file, show them, or clear one (seat-look L4); throne or mojo names the daemon's own photo. |
| `xlii seat qr [name]` | — | Show a seat's phone-contact QR (address + OMEMO key); no name = every seat with an address. |
| `xlii seat restock <name>` | `--apply` `--role` `--replace` | Show how a stock seat differs from stock, then apply keeping restock (keeps brain, lane, voice; --replace = full reset). |
| `xlii seat cap <name>` | `--day` `--credits` `--off` | Show or set quentin's stopping daily caps (dollars and Cannon Credits). |
| `xlii seat run <name> [task]` | `--json` `--stdin` `--palette` | Post a house ticket and run the named seat. |
| `xlii wiki list` | — | List the project's wiki pages with trust markers. |
| `xlii wiki show <name>` | — | Print a wiki page (with its sources). |
| `xlii wiki new <name>` | — | Create a wiki page from the template (born unverified). |
| `xlii wiki verify <name>` | — | Mark a page verified (manual promote; AI pass is /wiki verify in the REPL). |
| `xlii wiki rm <name>` | `--yes` | Delete a wiki page. |
| `xlii sweep` | `--empty` `--test` `--ghosts` `--keys` `--yes` | Throne housekeep: list collections / ghosts / keys; sweep empties, tests, dead keys. |
| `xlii dark [node]` | `--cut` | Set house meter to DARK (refuse model HTTP); on a throne, order the roster nodes dark too. |
| `xlii live` | — | Set house meter to LIVE (this machine only). |
| `xlii pr sweep [pr]` | `--marker` `--all-comments` `--workspace` | One poll pass: new PR events → .xlii/inbox files (never drains). |
| `xlii pr watch [pr]` | `--marker` `--all-comments` `--workspace` `--interval` `--drain` `--no-drain` | Foreground loop over sweep. Drains by default after a pass that queued work. |
| `xlii destroy-all` | `--dry-run` `--keys-and-local` `--with-app` `--local-only` `--aim` `--target` | Human-only deny ladder — dry-run default; keys-and-local wipes this body. Collections only: does not drop a Pinecone shared index. |
| `xlii watch list` | — | The radar and each source's cadence, cap and last fetch. |
| `xlii watch add <subject>` | `--kind` `--label` `--owner` `--days` `--pin` | Put a subject on the radar (a ticker for kind market). |
| `xlii watch rm <subject>` | `--kind` | Take a subject off the radar. |
| `xlii watch tick` | `--force` | Run one pass now (what the daemon does every minute). |
| `xlii watch trigger add <subject>` | `--cross` `--direction` `--move` `--filing` `--post` `--material` `--action` `--task` `--project` `--args` `--xmpp` `--repeat` `--owner` `--kind` `--label` | Set a trigger on a subject (it goes on the radar if it is not there). |
| `xlii watch trigger rm <id>` | — | Drop a trigger by id. |
| `xlii watch trigger list` | — | The triggers, armed or tripped. |
| `xlii watch trips` | `--hours` `--limit` | What tripped, newest last, and what was done. |
| `xlii watch thesis add <subject>` | `--above` `--below` `--move` `--down` `--beats` `--margin` `--days` `--prob` `--claim` `--owner` | Write a thesis: one condition, a horizon, a probability. |
| `xlii watch thesis rm <id>` | — | Drop an open thesis by id (a graded one stays). |
| `xlii watch thesis list` | `--owner` | The theses, open and graded. |
| `xlii watch thesis resolve` | — | Grade the theses past their horizon now (the runners do this each pass). |
| `xlii watch calendar` | `--days` `--back` `--limit` `--ics` | Dated events from the store: thesis horizons, radar fades, filings, trips; --ics exports them. |
| `xlii watch note` | `--mark` | The desk note Mojo reads: what crossed the desk since the last one, token-capped. |
| `xlii watch chart <subject>` | `--days` `--out` | Draw a subject's stored quotes as a PNG (Pillow, no model). |
| `xlii watch calibration` | `--owner` | Stated probability against how often it happened, and the Brier score. |
| `xlii watch show [subject]` | `--hours` `--source` `--limit` | Observations in the store, newest last. |
| `xlii buglog export <id>` | `--with` | Print one row as an issue body; secrets redacted, nothing sent. |
| `xlii buglog file <id>` | `--with` `--open` | The report and a link that files it on xlii-reports; nothing sent. |
| `xlii buglog link <id> <url>` | — | Write a pull request's or a filed issue's link back to an open row. |
| `xlii buglog cut <node...>` | — | Sort failing tests into the three buckets against the drift. |
| `xlii buglog card <node...>` | — | File, line, sentence, source line and the failing assertion. |
| `xlii buglog cite <name...>` | — | Where a name is defined, and every test that mentions it. |
| `xlii buglog pair <word...>` | — | A doctor finding that explains a symptom, or the miss. |
| `xlii buglog rule-source <node...>` | — | A test's source line and the document text it cites. |
| `xlii deps review [base]` | — | Report lockfile changes against a git base; one sentence per finding, worst first. Always exits 0. |
| `xlii tor status` | — | The tor this box reaches: version, bootstrap, published onions. |
| `xlii tor setup` | `--door` `--pages` `--force` | Write xlii's own torrc: one onion in front of a loopback port. |
| `xlii tor auth new <name>` | `--no-qr` | Mint a client's key: the line (and a QR) for the phone, shown once. |
| `xlii tor auth ls` | — | The clients that hold a key. |
| `xlii tor auth revoke <name>` | — | Take a client's key away (tor reloads when it runs). |
| `xlii tor service install` | — | Write xlii-tor.service, enable it and start it. |
| `xlii tor service uninstall` | — | Stop and remove the unit (the onion keeps its address). |
| `xlii tor service status` | — | Whether the unit is installed and running. |
| `xlii page publish <source>` | `--update` `--yes` `--check` | Snapshot a file or folder as a page; prints its link and fingerprint. |
| `xlii page ls` | — | The pages, their current version and fingerprint. |
| `xlii page unpublish <slug>` | — | Remove a page and every version of it. |
| `xlii page deal <slug>` | `--client` `--revoke` | A link per client: mint, revoke or list them (the bare link closes). |
| `xlii page inbox [slug]` | `--show` `--clear` | Clients' answers to your deals (comment, changes, accept) — read only. |
| `xlii page key <slug> [name] [key]` | `--from-answer` `--replace` | Pin a client's public SSH key on a deal, to check their signed accepts. |
| `xlii page pay <slug>` | `--amount` `--address` `--reference` `--clear` | Show clients what to pay on an accepted deal: amount, reference, address + QR. |
| `xlii page serve` | `--port` | Serve the pages, read-only, on loopback for the pages onion. |
| `xlii stack status` | — | Each stack CLI: installed, the key held, and who AWS says the key is. |
| `xlii stack destroy <call>` | — | Run one destroy-tier call: admin secret, then the operation typed back. |
| `xlii door ask <line>` | — | Run one line as a turn in the open face (its seats and tools) and print the reply. |
| `xlii door state` | `--json` | Is a face open here — its project, idle or working, the house meter. |
| `xlii door cancel` | — | Stop the box's running turn and deny its open prompts, as the face's Stop does. |
| `xlii door show` | — | Bring the open face's desktop window forward, from the tray too. |
| `xlii door quit` | — | End the open face the way its Exit does: save, then close. |
| `xlii mojo-box` | `--tray` `--install` `--autostart` `--autostart-face` `--hotkey` `--uninstall` | Ask Mojo one line from anywhere — your open xlii (green) or a one-off (blue). |
| `xlii brain [words]` | `--model` `--lenient` | The brain posture: say it, flip it (multi | one | paranoid), or designate a provider. |
| `xlii runs list` | `--kind` | List kept runs (owner-only; names and figures only, never coordinates) |
| `xlii runs rm <id>` | — | Delete one kept run from the box |
| `xlii cron add <task>` | `--at` `--every` `--daily` `--arg` `--max-firings` `--until` `--daily-cap` `--spend-cap` `--project-root` | Arm an owner timer (interactive confirm required) |
| `xlii cron list` | `--state` | List every timer, its next due time, and last result |
| `xlii cron show <id>` | — | Show one timer's record, capsule, caps, and last result |
| `xlii cron stop <id>` | — | Stop an armed timer |
| `xlii appster list` | `--seat` | List registered appster apps (owner-only) |
| `xlii appster pack <dir>` | `--for` `--id` `--name` `--about` | Pack manifest.toml + index.html into a waiting coded .xdc (owner-only) |
| `xlii appster approve <id>` | — | Verify and approve a waiting coded app so the phone can fetch it (owner-only) |
| `xlii appster rm <id>` | — | Delete an appster app's registry row and packed .xdc file |
| `xlii appster move <id> <seat>` | — | Re-home an appster app to another owning seat (owner-only) |
| `xlii appster inbox <seat>` | — | Show described-app submissions stored for a seat (owner-only) |
<!-- END GENERATED: subcommands -->

### Slash commands — code REPL (`xlii code`) — what `/help` lists there

<!-- BEGIN GENERATED: slash-code -->
```
SESSION
  /account [status|keys|usage|billing|budget [off]] [--days N]
                         xAI account hub: status · keys · usage · billing · budget (read-only).
  /btw <note>  (bare: show active turn + pending steering)
                         Steer the running agent turn — a note folded in at the next tool boundary
  /chat [--id NAME] [--read-proj]
                         Switch to a chat persona in place (its own detached thread; --read-proj opts into read-only project awareness)
  /checkpoint [label]    Snapshot the working tree now (manual checkpoint).
  /clear  |  /cls  |  /clear-screen
                         Clear the transcript (pixels only — talk stays; /reset forgets)
  /code                  Switch back to the code surface in place
  /compact [--recent N] [--dry-run]  |  /compact auto on|off
                         Summarize older turns and continue with a shorter context window
  /config                Open the config panel — models & temps, budget, iterations, no-sync, hotkey, theme, identity & privacy (TUI)
  /cwd [path]            Return the live shell to the project root (or /cwd <path> to go elsewhere)
  /describe <name>  (alias /man; try /describe modes)
                         Describe a slash command, agent tool, or plugin from the live registries
  /diff [N]              Diff working tree against a prior checkpoint.
  /edit [--id <name> | --file <path> | --doc <name> | --plugin <id>] [--new]
                         Open a known artifact in $EDITOR: persona, project file, doc, or plugin
  /editthis <file>  |  /editthis --draft "<desc>" [<file>]
                         Read · live-edit · discuss a file inside xlii (TUI surface; $EDITOR fallback)
  /help [compose|power|all] [--search <keyword>] [--topics]
                         Show slash commands (daily by default; compose · power · all); --search finds commands + topics, --topics lists the manual index
  /history               Open the input history panel — browse, prefill, or clear typed lines (TUI + face)
  /howto [topic | wiki [question] | fix [symptom] | latest [topic] | project [new|edit|rm <name>] | off]
                         Enter howto mode — ask xlii how to use itself (bare input, /howto off to leave)
  /imagine "prompt" | --redo | --editprompt "…" | --ref <path|name> | --from-locker | --save <path> | --last
                         Generate an image via xAI Imagine (local artifact under .xlii/artifacts/)
  /lock                  Lock this Face. Overlay to unlock. Not /kill.
  /mail list|search <q>|read <id>|send --to … --subject … --body …
                         Inbox triage — list, search, read, send (send confirms with 'send')
  /mute me | /mute <jid> Drop me@ (or a JID) from the daemon allowlist.
  /name <spelling>       Name the mobile journal. Unnamed = mojo. Not a switch
  /onboard [hide]        The first-run interview: xlii looks at this machine and asks about what it finds.
  /os [--refresh]        Show detected OS/distro profile (injected as [SYSTEM] in prompts).
  /remote-control [open [--glass] [--for <device>]|lock|unlock|drop|status]
                         Open this Face window to me@ — Mojo on the phone, lab worker for files.
  /render <source> [--out NAME] [--engine ENGINE] [--open]
                         Render markdown/text to PDF (.xlii/artifacts/)
  /replay                Re-print the last captured output verbatim (token-free; survives /clear).
  /reset                 Forget this chat (working talk only — journal, wiki, typed lines stay)
  /rewind [N]            Restore the working tree to before recent write-turn(s).
  /send <program> <target>   (target: focus · last · reply · shell · path · address; --wait to round-trip)
                         Open a file or the last output in an external program.
  /session [on | off | list | resume [id]]
                         Opt-in episode continuity — snapshot the live run; resume it after a restart
  /sh <task> | /sh --explain | /sh --transform [instruction]
                         Natural language → shell command; or --explain / --transform on last output
  /status [--probe [name]]
                         Stack status: vendor · session/project state · downstream fleet (remotes + fabric roles; --probe rechecks reachability)
  /sync                  Force a full sync of the project to the collection now
  /terminal              Leave the full-screen TUI and return to the inline REPL (inverse of /tui)
  /theme                 Open the theme picker panel — click a theme to apply it (TUI)
  /tui                   Open the full-screen Textual UI in this session (no nested process)
  /unlock [code]         Unlock this Face (desk; phone cannot hostage).
  /unmute <jid>          Put a JID back on the daemon allowlist.
  /workbench [type] [--bind-persona] | /workbench new <type> <name> [path] [--bind-persona]
                         Pack home|chat|code — face slot dropdown + Panel Workbench follow the pack. Not a mode. Chat holds research doors; home leads with switch; optional --bind-persona restores old persona apply

MODE
  /agy [--plan|--ask] [--model <m>] [--context] <task> | new <name> | @<name> [--bg] <task> | ls | close <name> | on [<name>] | off | plugin
                         Drive Google Antigravity (agy) over ACP: one-shot, @name sessions, 'on/off' mode (alias for /delegate agy)
  /approve <category…>  |  /approve --none
                         Pre-authorize bash intent categories (between /safe and /yolo)
  /cancel                Exit plan mode without executing
  /debug [next|back|status|consult|config|exit]
                         Debug mode: staged bug hunt (hypothesize→instrument→reproduce→analyze→fix→verify)
  /discovery [on|off|status]
                         Discovery mode: read-only discussion/research — the agent reads & explains but won't change code
  /execute [rail]        Approve the plan and execute it (add 'rail' to run it stage-by-stage)
  /hook-control [on|off|auto|status]
                         Opt into B1 policy hooks (on-turn-stop may drive capped follow-up turns)
  /iterations <1..100>   Set max tool iterations per turn for this session (no arg = show)
  /model [id] [--worker | --chat | --help-model | --profile <name>] [--list [--provider <row> | --all] [--check] [--all-models] [--fresh]] [--prices] [--session]
                         Show/switch orchestrator/worker/chat/help model live (bare shows; <id> sets; --list fetches the live catalog)
  /off                   Leave every overlay/mode at once (plan·rail·debug·howto·harness·seat room) — back to code/chat/scratch
  /ops [on|off|status]   Ops mode: OS diagnostics & workflow — platform-correct shell probes, read-only first
  /plan [--from-mojo] [--with <provider>] | [save|continue|list|show|check|amend|panel] [args]
                         Plan mode — the plan lives in .xlii/plans/current.md; /plan --from-mojo adds recent talk as context (opt-in); /plan save <name> promotes it to a named plan, bare /plan continue resumes it; check items done with receipts (/plan check <id> --receipt <ref>); propose changes (/plan amend [--re <id>] <text>)
  /rail [next|back|status|off]
                         Coding Rail: stage-gated coding (req→arch→edge→pseudo→impl→review)
  /role [name|off|default <name>]
                         List/activate role descriptors (equip in code, become in chat)
  /safe                  Re-enable bash confirmation gate and clear auto-approve
  /scratch [off|status]  Scratch mode: ephemeral, unbound, never-sync session (free-traversal daily driver)
  /swarm [n] [--save]    Show or set the live ceiling on concurrent worker agents
  /temp <0.0..2.0> [--chat]
                         One-shot temperature override for next turn only
  /tier [fast|expert|heavy|auto|off]
                         Set/show the chat reasoning-depth tier (fast|expert|heavy|auto)
  /yolo  |  /yolo --freeball [<task>]
                         Drop the bash confirmation gate; --freeball adds the trusted-run tier

KNOWLEDGE
  /attach doc <name> | ref <mark>
                         Attach knowledge to the session — a doc (inlined every turn) or a ref (a marked turn as a live pointer)
  /attachments           Show currently attached refs, docs, and locker files
  /bookmarks [--all]     List bookmarks here, or --all to browse the cross-persona library
  /browse [--tree [path] | --changed | --staged | --diff [path] | <path> --attach|--reference|--edit | --popup | --refresh-profile]
                         Git-aware project overview: skeleton, tree, changed files, attach/reference/edit in-repo paths
  /browser [work <url> | read | close]
                         The browser's work posture — /browser work <url> lets the agent act on listed sites
  /claude [new <n>|@<n> [--bg] <task>|ls|on|off|close <n>] | [--plan|--ask] [--context] <task>
                         Drive Claude Code (ACP) — one-shot or a persistent session/mode
  /clear-attachments     Remove all refs, docs, and locker files from this session (durable)
  /consult [--via <harness>] [--model <name>] [--last N|--turns|--full] [--capture] <question> | --set-to <gigworker>  (harnesses: built-ins + community from .xlii/harness.local.py)
                         Ask a second model for an independent opinion (API or --via harness)
  /context [list | save | show | delete | sync]
                         Manage DeepContexts for Grok Build bridging (durable cross-tool memory)
  /cursor [new <name>|@<name> [--bg] <task>|ls|on|off|close <name>] | [--plan|--ask] [--model <name>] [--context] <task>
                         Drive Cursor's Composer agent (ACP) — one-shot or a persistent session/mode
  /delegate <harness> [new <name>|@<name> <task>|ls|on|off|close <name>] | [--plan|--ask] [--model <m>] [--context] <task>
                         Drive or orchestrate an external agent harness (one-shot or persistent sessions)
  /detach [doc|ref] <name>
                         Detach any attachment by name — a doc, a ref (marked turn), or a recalled point
  /file-tab [on|off] [explorer|locker|vfs|transcript] [--image] [--set left|right]
                         Dock the file explorer; select an item to attach it (TUI) — prefer /panel
  /file-view <path>      Open the file-tab panel to a file's contents (TUI)
  /get <intent>          Invoke a subscribed plugin by natural-language intent
  /gigwork <provider> [--kit explore|bash|general] <task> | ls | presets | add <preset>|--custom … | rm <name> | allow <name> | deny <name> | jam <name> <question> | panel
                         Hire a configured non-xAI provider for one read-only worker pass
  /grok-build [new <n>|@<n> [--bg] <task>|ls|on|off|close <n>] | [--plan|--ask] [--context] <task>
                         Drive Grok Build (ACP) — one-shot or a persistent session/mode
  /home [brain | <provider> [--model m] [--workers pool|home] [--ttl 5m|1h] [--dry-run] [--yes]]
                         The home hub panel; /home brain shows and /home <provider> switches the home brain
  /jam <name> <question> | ls | add <name> <backend[:kit][@model]>… [--merge …] [--cap N] | rm <name>
                         Jam: named multi-brain preset (home + gigs) and merge the answers
  /journal [--code-on | --code-off | --code-auto | --wiki-on | --wiki-off]
                         Project Shadow journal: show status, toggle the code journal, or the self-building wiki
  /loadout [show | save|load|list|delete|export|import|global-list|global-delete] …
                         Saved loadout bundles (docs, locker, model) — save, load, export
  /locker [add <path> [--once] | on <name> | off <name> | remove <name> | list]
                         Stage local files (images/text) to share with the model on your next turn
  /mark <name> [--window N]
                         Tag the last turn as a named reference point (--window N for a span)
  /media [n] | attach <n|name>
                         The media inbox — files the phone sent mojo; attach one to the Tray
  /mojo <question>       Ask mojo in one shot — its memory fused with this project's journal + wiki
  /panel [home|skills|docs|bookmarks|images|wiki|tasks|jobs|roster|seatmake|gigwork|plan|files] [off] [--set left|right]
                         Open a side panel — home/projects/skills/docs/… (TUI or face)
  /play <instrument> <action> [k=v …] ; <action> [k=v …] …
                         Play an instrument — one step or a plan of steps in order (stops at the first failure)
  /plugin [all | new <id> | show <id> | subscribe <id> | unsubscribe <id> | remove <id> | call <plugin>.<action> k=v … | pool [on|off <card>] | panel]
                         Plugins: subscribe, call an action directly, or open the catalog panel
  /preview [file|folder] Look at a picture (the folder's pictures with it) without moving a panel
  /providers [run <name> [k=v…] | new <name> <url> | show <name>]
                         Data providers — list manifests (key/quota state), run one into .xlii/provider-results/, scaffold a BYO manifest
  /recall <mark> | <persona>:<mark> | /detach <mark>
                         Inline a bookmarked turn (a /mark) into the conversation — a cut-and-paste, never a persona's whole memory
  /remote [list | connect <name> | ls <name>/<path> | publish <local> <scheme>://<name>/<docroot> | add <name> [flags] | rm <name> | close [<name>] | gdrive connect|status|disconnect]
                         Remote hosts (FTP/FTPS/SFTP + growing): one manager for every connection; browse via ftp:// sftp:// dav:// smb:// addresses
  /skill [<name> | show <name> | off <name>]
                         List skills (brief), show one in full, or attach it to the session
  /upload [<path> … [--once]]
                         Drag-drop popup to stage files in the locker (or /upload <path> …; headless → /locker add)
  /wiki [list] | show|new|edit|rm <name> | distill <name> <addr>… [-- intent] | verify <name> [--promote]
                         Author the project's semantic-memory wiki: list/show/new/edit/rm, plus AI distill + verify

ADMIN
  /admin [status|unlock|lock|set-key|clear-key] [secret]
                         Capability gate: elevate/lock the session and manage the admin key
  /brain [multi|one|paranoid]
                         The brain posture: multi-brain, one-brain or paranoid — say it, or flip it.
  /budget [<usd>]  |  /budget --clear
                         Set or show the soft session spend cap (XLII_BUDGET env)
  /commands [reload | errors]
                         Manage project commands (/commands, /commands reload, /commands errors)
  /cost [--session] [--pricing]
                         Show turn/session cost (use --pricing for the rate table)
  /dark [node]           Flip the house meter to DARK (refuse all model HTTP); order the roster nodes dark too.
  /grants [all] · /grants revoke <id>
                         The owner's spend and harness grants for background seats — list them, revoke one
  /guidance · /guidance add "<line>" [--project | --seat <name>] · /guidance edit [--project | --seat <name>] · /guidance accept
                         Tool guidance: the owner's notes on driving the tools here — show, add a line, edit, accept a project's file
  /inspect               Dump live REPLState, agent internals, attachments and registry stats
  /interactive [add <prog> | remove <prog> | list]
                         List/add/remove full-screen programs that run in a real terminal (or use !!)
  /live                  Restore the house meter to LIVE (this machine only).
  /project [filter] | /project find <name> | /project switch <name> | /project home | /project startup <task> [--auto] | /project startup --show|--clear|--off | /project rm [name|.] [--dry-run] [--yes] [--keep-local|--local-only]
                         List, find, switch, leave, bind a startup task, or remove registered projects
  /reload                Reload all project commands (alias for /commands reload)
  /sweep [empty|test|ghosts|keys] [yes]
                         Throne housekeep: collections, empty/test leftovers, ghosts, dead keys
  /tools [show <name> | reload]
                         Inspect and reload project agent tools
  /tools-reload          Reload project-defined agent tools (alias)

GENERAL
  /alias <task> | list | rm <name>
                         Promote a saved task into a slash command (live: forwards args to its params).
  /bind <task> [menu=project|tools|xlii] [fkey=f11] [label=…] | list | rm <task|f11>
                         Pin a saved task to a menu row and/or an F-key (symlink to /tasks run).
  /buglog <text> · gripe <text> · note <text> · close <id> [why] · keep <id> · fix <id> · goal <id> · link <id> <url> · graduate <id> [--docs | --guidance [--project | --seat <name>]] · export <id> · file <id> [--with <path>…] · bare /buglog lists
                         The buglog: file a bug, gripe or note in one line; list, keep, close, export.
  /cron [list [--state S] | show <id> | stop <id> | add <task> (--at ISO | --every N | --daily HH:MM) [--max-firings N] [--until ISO] [--daily-cap N] [--spend-cap USD] [key=value ...]]
                         Owner timers: add, list, show, and stop scheduled durable stock tasks.
  /image edit "…" [--ref <path>] | auto|graphics|blocks|path
                         Edit an existing image (Focus or --ref). View is Canvas.
  /jobs [show <id> | cancel <id> | clear | approve <d-id> [--request <r-id>] | deny <d-id> [--request <r-id>] [reason]]
                         List, inspect, or cancel session-owned background jobs (/tasks --background, fleets); approve or deny a durable job waiting on you.
  /loop <goal> [--from-plan] [--judge tests,xai-verify] [--max N] [--test CMD] [--budget USD] [--commit never|each|final] [--read-budget N] [--gap PROFILE] [--allow-dirty]
                         Autonomous build→test→fix loop (walk away to green)
  /page publish|ls|unpublish|deal|inbox|key|pay …
                         Onion pages: publish, client links, answers, keys, payment (the onion panel prefills it).
  /peer [--since <ref>]  Blind peer review of a committed range (no author intent)
  /promote <pack-name>   Activate a lint pack draft after re-running its proof.
  /redact                What a redacted brain never sees: the swap list and the marked brains (paranoid mode).
  /redacted              The exact payload the last redacted turn sent (paranoid mode).
  /roster                List house seats (empty roster = no-op).
  /router                The coding router: who it is on for, its mode, each lane and its settings (the face opens its pane).
  /save <file> [place|folder]
                         Save a copy of a file in one of your places (Downloads by default) or a folder you name.
  /seat add|show|edit|rm|run|rerun|overlay|look|restock|cap|jid|bench|lend <name> [flags]
                         Add, show, edit, or remove a house seat; set its look (icon, talk, lab images).
  /tasks run '<cmd> |> ?prompt |> /slash' [--dry-run] [--yes] [--keep-going] [--background] [--durable]
                         Run a pipe of steps (shell · ?agent · /slash), carry flows step→step.
  /verify                Cold-context verifier on uncommitted work vs the last turn's task
  /watch list|add|rm|tick|show|trigger|trips|thesis|calibration …
                         The watch engine: radar, triggers, trips, theses — the same verbs as `xlii watch`.
  /xlii-debug [on|off] — bare flips it; it lasts this sitting only
                         Debug mode for this sitting: every line acted on fresh, failures filed and named.

PROJECT
  /git [status|tree] | stage|unstage|discard <path>… | stage-all|unstage-all | commit <msg>|commit journal|commit summary | generate | push|pull|sync | branch [name] | stash <msg>|-m <msg> [-u]|stash journal|stash list|stash pop|apply|drop [n] | sweep
                         Deprecated — use /gitpain. Gitpanel source control: status, stage/unstage/discard, commit (journal-aware drafts), push/pull/sync, branch, stash-with-message, sweep — the git:// doorway's write side. For full git porcelain, type git in the shell.
  /gitpain [status|tree] | stage|unstage|discard <path>… | stage-all|unstage-all | commit <msg>|commit journal|commit summary | generate | push|pull|sync | branch [name] | stash <msg>|-m <msg> [-u]|stash journal|stash list|stash pop|apply|drop [n] | sweep
                         Gitpanel source control: status, stage/unstage/discard, commit (journal-aware drafts), push/pull/sync, branch, stash-with-message, sweep — the git:// doorway's write side. For full git porcelain, type git in the shell.
  /map [path] | attach [path] | off
                         Repo map: file tree + Python signatures — render it, or attach it as session context
  /nfo [--print] [--show] [--clear] [--full|--brief] [--focus "topic"] [--global|--root]
                         Generate an AI project-status .nfo that becomes the startup splash

SHELL
  <command>              Run as a live shell command in the tracked cwd (cd moves it)
  !<command>             Force a shell command at the project root (ungated)
  ?<text>                Send to the AI / agent
```
<!-- END GENERATED: slash-code -->

### Slash commands — chat REPL (`xlii chat`) — what `/help` lists there

<!-- BEGIN GENERATED: slash-chat -->
```
SESSION
  /account [status|keys|usage|billing|budget [off]] [--days N]
                         xAI account hub: status · keys · usage · billing · budget (read-only).
  /btw <note>  (bare: show active turn + pending steering)
                         Steer the running agent turn — a note folded in at the next tool boundary
  /chat [--id NAME] [--read-proj]
                         Switch to a chat persona in place (its own detached thread; --read-proj opts into read-only project awareness)
  /clear  |  /cls  |  /clear-screen
                         Clear the transcript (pixels only — talk stays; /reset forgets)
  /code                  Switch back to the code surface in place
  /compact [--recent N] [--dry-run]  |  /compact auto on|off
                         Summarize older turns and continue with a shorter context window
  /config                Open the config panel — models & temps, budget, iterations, no-sync, hotkey, theme, identity & privacy (TUI)
  /describe <name>  (alias /man; try /describe modes)
                         Describe a slash command, agent tool, or plugin from the live registries
  /edit [--id <name> | --file <path> | --doc <name> | --plugin <id>] [--new]
                         Open a known artifact in $EDITOR: persona, project file, doc, or plugin
  /editthis <file>  |  /editthis --draft "<desc>" [<file>]
                         Read · live-edit · discuss a file inside xlii (TUI surface; $EDITOR fallback)
  /forget                Wipe current persona's conversation history (with confirm)
  /help [compose|power|all] [--search <keyword>] [--topics]
                         Show slash commands (daily by default; compose · power · all); --search finds commands + topics, --topics lists the manual index
  /history               Open the input history panel — browse, prefill, or clear typed lines (TUI + face)
  /howto [topic | wiki [question] | fix [symptom] | latest [topic] | project [new|edit|rm <name>] | off]
                         Enter howto mode — ask xlii how to use itself (bare input, /howto off to leave)
  /imagine "prompt" | --redo | --editprompt "…" | --ref <path|name> | --from-locker | --save <path> | --last
                         Generate an image via xAI Imagine (local artifact under .xlii/artifacts/)
  /lock                  Lock this Face. Overlay to unlock. Not /kill.
  /mail list|search <q>|read <id>|send --to … --subject … --body …
                         Inbox triage — list, search, read, send (send confirms with 'send')
  /name <spelling>       Name the mobile journal. Unnamed = mojo. Not a switch
  /onboard [hide]        The first-run interview: xlii looks at this machine and asks about what it finds.
  /os [--refresh]        Show detected OS/distro profile (injected as [SYSTEM] in prompts).
  /persona [name]        List personas (bare) or switch to one mid-session
  /render <source> [--out NAME] [--engine ENGINE] [--open]
                         Render markdown/text to PDF (.xlii/artifacts/)
  /replay                Re-print the last captured output verbatim (token-free; survives /clear).
  /reset                 Forget this chat (working talk only — journal, wiki, typed lines stay)
  /send <program> <target>   (target: focus · last · reply · shell · path · address; --wait to round-trip)
                         Open a file or the last output in an external program.
  /status                Show current persona state and attached memory/docs
  /sync                  Force a full sync of the project to the collection now
  /theme                 Open the theme picker panel — click a theme to apply it (TUI)
  /unlock [code]         Unlock this Face (desk; phone cannot hostage).
  /workbench [type] [--bind-persona] | /workbench new <type> <name> [path] [--bind-persona]
                         Pack home|chat|code — face slot dropdown + Panel Workbench follow the pack. Not a mode. Chat holds research doors; home leads with switch; optional --bind-persona restores old persona apply

MODE
  /agy [--plan|--ask] [--model <m>] [--context] <task> | new <name> | @<name> [--bg] <task> | ls | close <name> | on [<name>] | off | plugin
                         Drive Google Antigravity (agy) over ACP: one-shot, @name sessions, 'on/off' mode (alias for /delegate agy)
  /approve <category…>  |  /approve --none
                         Pre-authorize bash intent categories (between /safe and /yolo)
  /cancel                Exit plan mode without executing
  /execute [rail]        Approve the plan and execute it (add 'rail' to run it stage-by-stage)
  /iterations <1..100>   Set max tool iterations per turn for this session (no arg = show)
  /model [id] [--worker | --chat | --help-model | --profile <name>] [--list [--provider <row> | --all] [--check] [--all-models] [--fresh]] [--prices] [--session]
                         Show/switch orchestrator/worker/chat/help model live (bare shows; <id> sets; --list fetches the live catalog)
  /off                   Leave every overlay/mode at once (plan·rail·debug·howto·harness·seat room) — back to code/chat/scratch
  /plan [--from-mojo] [--with <provider>] | [save|continue|list|show|check|amend|panel] [args]
                         Plan mode — the plan lives in .xlii/plans/current.md; /plan --from-mojo adds recent talk as context (opt-in); /plan save <name> promotes it to a named plan, bare /plan continue resumes it; check items done with receipts (/plan check <id> --receipt <ref>); propose changes (/plan amend [--re <id>] <text>)
  /role [name|off|default <name>]
                         List/activate role descriptors (equip in code, become in chat)
  /safe                  Re-enable bash confirmation gate and clear auto-approve
  /tier [fast|expert|heavy|auto|off]
                         Set/show the chat reasoning-depth tier (fast|expert|heavy|auto)
  /yolo  |  /yolo --freeball [<task>]
                         Drop the bash confirmation gate; --freeball adds the trusted-run tier

KNOWLEDGE
  /attach doc <name> | ref <mark>
                         Attach knowledge to the session — a doc (inlined every turn) or a ref (a marked turn as a live pointer)
  /attachments           Show currently attached refs, docs, and locker files
  /bookmarks [--all]     List bookmarks here, or --all to browse the cross-persona library
  /browser [work <url> | read | close]
                         The browser's work posture — /browser work <url> lets the agent act on listed sites
  /claude [new <n>|@<n> [--bg] <task>|ls|on|off|close <n>] | [--plan|--ask] [--context] <task>
                         Drive Claude Code (ACP) — one-shot or a persistent session/mode
  /clear-attachments     Remove all refs, docs, and locker files from this session (durable)
  /consult [--via <harness>] [--model <name>] [--last N|--turns|--full] [--capture] <question> | --set-to <gigworker>  (harnesses: built-ins + community from .xlii/harness.local.py)
                         Ask a second model for an independent opinion (API or --via harness)
  /context [list | save | show | delete | sync]
                         Manage DeepContexts for Grok Build bridging (durable cross-tool memory)
  /cursor [new <name>|@<name> [--bg] <task>|ls|on|off|close <name>] | [--plan|--ask] [--model <name>] [--context] <task>
                         Drive Cursor's Composer agent (ACP) — one-shot or a persistent session/mode
  /delegate <harness> [new <name>|@<name> <task>|ls|on|off|close <name>] | [--plan|--ask] [--model <m>] [--context] <task>
                         Drive or orchestrate an external agent harness (one-shot or persistent sessions)
  /detach [doc|ref] <name>
                         Detach any attachment by name — a doc, a ref (marked turn), or a recalled point
  /file-tab [on|off] [explorer|locker|vfs|transcript] [--image] [--set left|right]
                         Dock the file explorer; select an item to attach it (TUI) — prefer /panel
  /file-view <path>      Open the file-tab panel to a file's contents (TUI)
  /get <intent>          Invoke a subscribed plugin by natural-language intent
  /gigwork <provider> [--kit explore|bash|general] <task> | ls | presets | add <preset>|--custom … | rm <name> | allow <name> | deny <name> | jam <name> <question> | panel
                         Hire a configured non-xAI provider for one read-only worker pass
  /grok-build [new <n>|@<n> [--bg] <task>|ls|on|off|close <n>] | [--plan|--ask] [--context] <task>
                         Drive Grok Build (ACP) — one-shot or a persistent session/mode
  /home [brain | <provider> [--model m] [--workers pool|home] [--ttl 5m|1h] [--dry-run] [--yes]]
                         The home hub panel; /home brain shows and /home <provider> switches the home brain
  /jam <name> <question> | ls | add <name> <backend[:kit][@model]>… [--merge …] [--cap N] | rm <name>
                         Jam: named multi-brain preset (home + gigs) and merge the answers
  /loadout [show | save|load|list|delete|export|import|global-list|global-delete] …
                         Saved loadout bundles (docs, locker, model) — save, load, export
  /locker [add <path> [--once] | on <name> | off <name> | remove <name> | list]
                         Stage local files (images/text) to share with the model on your next turn
  /mark <name> [--window N]
                         Tag the last turn as a named reference point (--window N for a span)
  /media [n] | attach <n|name>
                         The media inbox — files the phone sent mojo; attach one to the Tray
  /mojo <question>       Ask mojo in one shot — its memory fused with this project's journal + wiki
  /panel [home|skills|docs|bookmarks|images|wiki|tasks|jobs|roster|seatmake|gigwork|plan|files] [off] [--set left|right]
                         Open a side panel — home/projects/skills/docs/… (TUI or face)
  /play <instrument> <action> [k=v …] ; <action> [k=v …] …
                         Play an instrument — one step or a plan of steps in order (stops at the first failure)
  /plugin [all | new <id> | show <id> | subscribe <id> | unsubscribe <id> | remove <id> | call <plugin>.<action> k=v … | pool [on|off <card>] | panel]
                         Plugins: subscribe, call an action directly, or open the catalog panel
  /preview [file|folder] Look at a picture (the folder's pictures with it) without moving a panel
  /recall <mark> | <persona>:<mark> | /detach <mark>
                         Inline a bookmarked turn (a /mark) into the conversation — a cut-and-paste, never a persona's whole memory
  /remote [list | connect <name> | ls <name>/<path> | publish <local> <scheme>://<name>/<docroot> | add <name> [flags] | rm <name> | close [<name>] | gdrive connect|status|disconnect]
                         Remote hosts (FTP/FTPS/SFTP + growing): one manager for every connection; browse via ftp:// sftp:// dav:// smb:// addresses
  /skill [<name> | show <name> | off <name>]
                         List skills (brief), show one in full, or attach it to the session
  /upload [<path> … [--once]]
                         Drag-drop popup to stage files in the locker (or /upload <path> …; headless → /locker add)

ADMIN
  /admin [status|unlock|lock|set-key|clear-key] [secret]
                         Capability gate: elevate/lock the session and manage the admin key
  /brain [multi|one|paranoid]
                         The brain posture: multi-brain, one-brain or paranoid — say it, or flip it.
  /budget [<usd>]  |  /budget --clear
                         Set or show the soft session spend cap (XLII_BUDGET env)
  /commands [reload | errors]
                         Manage project commands (/commands, /commands reload, /commands errors)
  /cost [--session] [--pricing]
                         Show turn/session cost (use --pricing for the rate table)
  /dark [node]           Flip the house meter to DARK (refuse all model HTTP); order the roster nodes dark too.
  /grants [all] · /grants revoke <id>
                         The owner's spend and harness grants for background seats — list them, revoke one
  /guidance · /guidance add "<line>" [--project | --seat <name>] · /guidance edit [--project | --seat <name>] · /guidance accept
                         Tool guidance: the owner's notes on driving the tools here — show, add a line, edit, accept a project's file
  /inspect               Dump live REPLState, agent internals, attachments and registry stats
  /interactive [add <prog> | remove <prog> | list]
                         List/add/remove full-screen programs that run in a real terminal (or use !!)
  /live                  Restore the house meter to LIVE (this machine only).
  /reload                Reload all project commands (alias for /commands reload)
  /sweep [empty|test|ghosts|keys] [yes]
                         Throne housekeep: collections, empty/test leftovers, ghosts, dead keys
  /tools [show <name> | reload]
                         Inspect and reload project agent tools
  /tools-reload          Reload project-defined agent tools (alias)

GENERAL
  /alias <task> | list | rm <name>
                         Promote a saved task into a slash command (live: forwards args to its params).
  /bind <task> [menu=project|tools|xlii] [fkey=f11] [label=…] | list | rm <task|f11>
                         Pin a saved task to a menu row and/or an F-key (symlink to /tasks run).
  /buglog <text> · gripe <text> · note <text> · close <id> [why] · keep <id> · fix <id> · goal <id> · link <id> <url> · graduate <id> [--docs | --guidance [--project | --seat <name>]] · export <id> · file <id> [--with <path>…] · bare /buglog lists
                         The buglog: file a bug, gripe or note in one line; list, keep, close, export.
  /cron [list [--state S] | show <id> | stop <id> | add <task> (--at ISO | --every N | --daily HH:MM) [--max-firings N] [--until ISO] [--daily-cap N] [--spend-cap USD] [key=value ...]]
                         Owner timers: add, list, show, and stop scheduled durable stock tasks.
  /image edit "…" [--ref <path>] | auto|graphics|blocks|path
                         Edit an existing image (Focus or --ref). View is Canvas.
  /jobs [show <id> | cancel <id> | clear | approve <d-id> [--request <r-id>] | deny <d-id> [--request <r-id>] [reason]]
                         List, inspect, or cancel session-owned background jobs (/tasks --background, fleets); approve or deny a durable job waiting on you.
  /page publish|ls|unpublish|deal|inbox|key|pay …
                         Onion pages: publish, client links, answers, keys, payment (the onion panel prefills it).
  /promote <pack-name>   Activate a lint pack draft after re-running its proof.
  /redact                What a redacted brain never sees: the swap list and the marked brains (paranoid mode).
  /redacted              The exact payload the last redacted turn sent (paranoid mode).
  /roster                List house seats (empty roster = no-op).
  /router                The coding router: who it is on for, its mode, each lane and its settings (the face opens its pane).
  /save <file> [place|folder]
                         Save a copy of a file in one of your places (Downloads by default) or a folder you name.
  /seat add|show|edit|rm|run|rerun|overlay|look|restock|cap|jid|bench|lend <name> [flags]
                         Add, show, edit, or remove a house seat; set its look (icon, talk, lab images).
  /tasks run '<cmd> |> ?prompt |> /slash' [--dry-run] [--yes] [--keep-going] [--background] [--durable]
                         Run a pipe of steps (shell · ?agent · /slash), carry flows step→step.
  /watch list|add|rm|tick|show|trigger|trips|thesis|calibration …
                         The watch engine: radar, triggers, trips, theses — the same verbs as `xlii watch`.
  /xlii-debug [on|off] — bare flips it; it lasts this sitting only
                         Debug mode for this sitting: every line acted on fresh, failures filed and named.

PROJECT
  /git [status|tree] | stage|unstage|discard <path>… | stage-all|unstage-all | commit <msg>|commit journal|commit summary | generate | push|pull|sync | branch [name] | stash <msg>|-m <msg> [-u]|stash journal|stash list|stash pop|apply|drop [n] | sweep
                         Deprecated — use /gitpain. Gitpanel source control: status, stage/unstage/discard, commit (journal-aware drafts), push/pull/sync, branch, stash-with-message, sweep — the git:// doorway's write side. For full git porcelain, type git in the shell.
  /gitpain [status|tree] | stage|unstage|discard <path>… | stage-all|unstage-all | commit <msg>|commit journal|commit summary | generate | push|pull|sync | branch [name] | stash <msg>|-m <msg> [-u]|stash journal|stash list|stash pop|apply|drop [n] | sweep
                         Gitpanel source control: status, stage/unstage/discard, commit (journal-aware drafts), push/pull/sync, branch, stash-with-message, sweep — the git:// doorway's write side. For full git porcelain, type git in the shell.
  /map [path] | attach [path] | off
                         Repo map: file tree + Python signatures — render it, or attach it as session context
  /nfo [--print] [--show] [--clear] [--full|--brief] [--focus "topic"] [--global|--root]
                         Generate an AI project-status .nfo that becomes the startup splash

SHELL
  !<command>             Run a local shell command (no model turn)
  ?<text>                Send to the AI / agent (alias for bare input)
```
<!-- END GENERATED: slash-chat -->

---

## Configuration & storage (at a glance)

| Path | Holds |
|------|-------|
| `~/.config/xlii/config.json` | keys, models, temperatures, pricing (chmod 600) |
| `~/.config/xlii/personas/<name>.md` | a persona's system prompt |
| `~/.config/xlii/docs/<name>.md` | reference docs (`/attach doc`) |
| `~/.config/xlii/plugins/<id>.md` | plugin descriptors (`/plugin`, `/get`) |
| `~/.config/xlii/projects.json` | the project registry |
| `<project>/.xlii/` | per-project state (collection id, manifest, session) |
| `~/.xlii/chat/<persona>/.xlii/` | per-persona chat state |

The full config schema, every `XLII_*` environment variable, and the on-disk layout are in **[docs/REFERENCE.md](REFERENCE.md)**.

---

## Open home — compose brain, memory, and extras

xlii separates three axes you compose independently:

| Axis | Config | xAI default | Foreign option |
|------|--------|-------------|----------------|
| **Brain** (orchestrator larynx) | `home.provider` | absent / `"xai"` | gigwork name (`kimi`, `ollama`, …) |
| **Memory** (`search_project` / sync) | `project.storage` | `collections` | `local` · `pinecone` |
| **Extras** (Live Search, Imagine, mint, billing) | capability tags | on xAI home | omitted + honest status on foreign home |

**Local files stay truth.** Remote memory — Collections or Pinecone — is a mirror + RAG layer, not a cache of the vendor tree.

- **`xlii setup --provider <preset>`** — parallel first-run without `XAI_MANAGEMENT_API_KEY`; refuses `xai`. Rollback = delete the `home` block.
- **`home[kimi]`** in status = orchestrator larynx. **`gigwork[kimi]`** = a hired worker pass. Same endpoint registry (`gigwork.providers`), different roles.
- **Teardown:** `xlii memory gc` for Pinecone namespaces; `xlii gc` / `xlii sweep` / `xlii destroy-all` for xAI Collections only.

Full matrix, dual-plane workers, and doctor lines: **`/howto home`**. Pinecone on-ramp: **`/howto storage-backends`**.

---

## Gigwork — hire a non-xAI brain for a worker pass

**`/gigwork`** (alias `/gig`) hires a named OpenAI-compatible endpoint — Kimi,
DeepSeek, OpenRouter, a local Ollama — as the *brain* for one bounded,
read-only worker pass on xlii's own tools (distinct from **`home.provider`**, which
configures the orchestrator larynx — see [Open home](#open-home--compose-brain-memory-and-extras)):

```text
/gigwork presets                               # the built-in endpoint catalog
/gigwork add kimi                              # write the provider block; then export KIMI_API_KEY
/gigwork ls                                    # configured providers + key status
/gigwork kimi review this race for missed awaits
/gigwork kimi --kit bash run the failing test and read the traceback
```

Presets cover the usual suspects — `kimi`, `deepseek`, `anthropic` (Claude via
its OpenAI-compat layer, same `ANTHROPIC_API_KEY` `/consult` uses), `gemini`
(Google's native API, kind `gemini_native` — below),
`huggingface` (the Inference Providers router: one `HF_TOKEN`, any hosted
slug), `openrouter`, `groq`, `together`, `mistral`, `fireworks`, `openai`, and
a local `ollama` (no key needed). `add --as`/`--model` rename or repoint;
`add --custom <name> <base_url> <env> <model>` covers anything OpenAI-shaped;
`rm <name>` removes (and scrubs the allowlist). Presets only write endpoint +
env-var *name* + a default model into your config — never a secret.

The tools, role gating, and read-only contract stay xlii's; only the chat brain
changes. `search_project` is a local tool; gigs keep it. A gig never sees the
xAI server plane — `web_search`, `x_search`, and `code_execute` are stripped
from its tool schemas by capability, and gigs cannot write files or dispatch
further workers. `provider_docs` stays
(outbound HTTP to the providers' docs servers, not the Responses plane). Providers land
under `gigwork.providers` in `config.json` with the API key referenced from the
**environment** (`api_key_env`) — an inline key in the file is refused:

```json
{
  "gigwork": {
    "providers": {
      "kimi": {"kind": "openai_compat",
               "base_url": "https://api.moonshot.cn/v1",
               "api_key_env": "KIMI_API_KEY",
               "model": "moonshot-v1-128k"}
    },
    "defaults": {"allow": ["kimi"]}
  }
}
```

`defaults.allow` is the **orchestrator's** hiring permit: the main agent may
pass `gig="kimi"` on `dispatch_subagent` only for names listed there (the reply
comes back under a `gigwork[kimi]` badge; an empty list means only you, via the
slash command, can hire). Toggle it without editing config — `/gigwork allow
kimi` / `/gigwork deny kimi`. `xlii doctor` shows each provider and whether its
key env is set. Foreign spend is never billed as xAI — token counts are
reported, and costs stay blank until you add rates: a `pricing` block on the
provider (`{"input_per_million": 0.6, "output_per_million": 2.5}`, optional
`cached_input_per_million`; `/gigwork add <name> --price 0.6/2.5` writes it)
or a `pricing[<model>]` row. Provider rates win; `/gigwork ls` shows the rate
or `unpriced`. On `anthropic_native`, prompt-cache *writes* bill above input.
Optional `cache_write_input_per_million` sets the 5-minute write rate and
`cache_write_1h_input_per_million` the 1-hour one. A 5-minute rate given
alone prices 1-hour writes at × 1.6. With neither, writes bill at input
× 1.25 (5-minute) and × 2 (1-hour).

Two optional per-provider knobs ride the same block. `temperature` pins a
sampling value for endpoints with their own rules (otherwise the endpoint's
default applies — the caller's is never forwarded). `cache` (`true` | `false` |
`"auto"`, default auto) controls **prompt-cache marks**: Anthropic-style
endpoints cache nothing unless the request carries `cache_control` breakpoints,
so when the knob is effective xlii marks the system prompt and the task message
— a multi-iteration worker pass then re-reads its harness prefix instead of
re-buying it. `auto` sends marks for `api.anthropic.com` only; DeepSeek,
OpenAI, and Gemini cache server-side and need nothing; set `true` to opt in an
aggregator that honors the marks (OpenRouter fronting Claude).

For Claude worker passes where prompt-cache accounting matters, set
`"kind": "anthropic_native"` on the provider block (same `ANTHROPIC_API_KEY` and
`https://api.anthropic.com/v1` base URL). That path speaks Anthropic's native
`/v1/messages` API — `cache_control` on system, tools, and the last user
message — and surfaces `cache_read_input_tokens` in worker stats. Judges and
`/consult` stay on the OpenAI-compat layer; `anthropic_native` serves workers,
`/plan --with` and `home.provider`, and streams through the official
`anthropic` SDK.

A key made at the organization level, outside any workspace, is refused on
every request unless the request names the workspace to bill. Store the
workspace's ID (`wrkspc_…`, from the Console's workspace settings) with
`xlii auth set gig ANTHROPIC_WORKSPACE_ID`, or export the variable. xlii
then sends it as the `anthropic-workspace-id` header on every Anthropic
request: turns, `/consult`, the model list. A key made inside a workspace
needs none. `xlii doctor --online` makes one free model-list call per
Anthropic key and names a revoked key or a missing workspace.

On a turn, the system prompt goes to Anthropic as two blocks. First the
**rail**: the base prompt and the house lines, which do not change within a
sitting. It is cached together with the tool list. Then the **tail**: budget
note, project rules, attached docs, mode directive and writable domain. The
tail is not cached, so a `/doc` attach or a new directive still reads the
rail from cache. xAI and other providers receive the same single string as
before.

On Opus 5, Opus 5.5, Opus 4.8, Fable 5 and 5.1, and Mythos 5 and 5.1, the
tail leaves the system blocks. It goes out as a mid-conversation
`role: "system"` message right after the message that opened the turn, so a
changed tail no longer re-bills the conversation before it: the next turn
reads the rail, the tools and the whole history from cache. The tail is
sent in named sections, and each update carries only the sections that
changed: an attached doc rides once per conversation, and a mode switch sends
a few lines. An update stays where it was sent. Away from `api.anthropic.com`
(a proxy, Bedrock, Foundry) the channel is off unless the row says
`mid_system: true`; `mid_system: false` turns it off anywhere.

`cache_ttl` (`"5m"` default | `"1h"`) on the provider row sets the rail's
TTL. `home.cache_ttl` overrides it for the sitting's own brain only: the
session larynx and its tier rows. Home workers, journal summaries, seat runs
and jobs keep the row's TTL. Pick `"1h"` when your replies come 5–60 minutes
apart: the write costs 2× input instead of 1.25×. A bad value refuses, whatever
the home brain.

Inside a tool loop, the newest tool result also carries a 5-minute mark, so
each step reads the previous step's whole prefix from cache. An image larger
than the per-image cap is refused by name before sending. The cap is 10 MB
base64-encoded on `api.anthropic.com`, and 5 MB for any other base URL
(Bedrock, Google Cloud, a proxy).

A rail shorter than the model's minimum cacheable prefix (512 tokens on
Opus 5 and Fable 5.x, up to 4096 on older models) is silently not cached. The
ledger's `cached` column shows whether it was.

Thinking and effort are row knobs: `thinking` (`"adaptive"` | `"off"`),
`effort` (`"low"` … `"max"`), `thinking_display` (`"summarized"` |
`"omitted"`) and `max_tokens`. Adaptive thinking is sent wherever the model
has it — Opus 4.8 does not think unless asked — and effort only when set. A
`brain_tiers` row on an Anthropic brain may carry the same keys (`effort:
xhigh` on a coding tier); the ledger names the tier and the effort. A
combination the model refuses (thinking off on Opus 5.5, a `temperature` on
Opus 4.8, `xhigh` on Opus 4.6) is refused by name when the config is read,
never sent. On a model with the mid-conversation channel every earlier tool
round goes back with its thinking exactly as it came, so the whole history
stays cached; an edited history sends the rounds after the edit without it.
A reply cut off by its token cap says so to you on every provider, outside
the conversation the model reads back.

Gemini is a native brain too: `/gigwork add gemini` (or `xlii setup --provider
gemini` for a Gemini home) writes `"kind": "gemini_native"` with base URL
`https://generativelanguage.googleapis.com/v1beta`, and the key is
`GEMINI_API_KEY` (`xlii auth set gig GEMINI_API_KEY`, the same slot the
gemini-sandbox card reads). That path speaks Google's own `generateContent`
API: the same four knobs (`thinking`, `effort`, `thinking_display`,
`max_tokens`) are row and tier keys, checked against the model — `effort` is a
thinking budget on the 2.5 models (low 1,024, medium 8,192, high the model's
largest) and a thinking level on Gemini 3; `thinking: "off"` works on 2.5 Flash
and Flash-Lite and is refused on 2.5 Pro and Gemini 3. Thought signatures go
back with every tool round, and thought text is shown only with
`thinking_display: "summarized"`. Cached and thinking tokens land in the
ledger (`cached`, `thoughts`), billed at Google's list price for a known model
unless the row carries its own `pricing`. A gemini row you added earlier on the
compat endpoint (`"kind": "openai_compat"`, `…/v1beta/openai/`) keeps running
as it did, and `/gigwork add gemini` over it keeps it as it is (its kind, URL,
temperature — only `--model` and the like change it): re-adding never changes
a row's kind. To move it to the native kind, `/gigwork rm gemini`, then
`/gigwork add gemini`; `xlii doctor` names the two commands. A native row on
the compat URL is refused with the same fix. Model ids map to their family's
row whatever the suffix (`gemini-2.5-flash-preview-09-2025`,
`gemini-2.5-pro-latest`, `gemini-4-argon-high`); the families are 2.5 and 3
Pro / Flash / Flash-Lite, `gemini-3.8-flash` and `gemini-4-argon` (`effort` is
a thinking level `low` / `medium` / `high` on both; thinking cannot be turned
off). An id with no known family (`gemini-flash-latest`) is refused `effort`
and `thinking: "off"` rather than guessed — name the model. A prompt over
200k tokens on 2.5 Pro or 3 Pro bills the long-context tier, and
`context_cache` on the row turns on Google's explicit context caching
(`/howto gigwork`). A face talk seat on a Gemini brain keeps one append-only
thread for the sitting, as on Claude: the rail alone as the system
instruction, each turn's changed context after your message, the thread's
thought signatures carried across turns. For memory,
`"memory": {"embedding": {"preset": "gemini"}}` fills in Google's embedding
endpoint and `gemini-embedding-001` (3,072 dimensions; any key you also set
wins, and a narrower `dimension` — 768 or 1,536 — is asked of the endpoint
with `dimensions=`; vectors of another width are refused, never stored).
Google's `gemini` CLI joins the harnesses when it is on PATH
(`/delegate gemini …`, `/consult --via gemini`). An agent-mode delegate runs
it with `--approval-mode yolo`, as claude's and codex's agent runs skip their
prompts; the CLI's yolo mode may start its container sandbox, which wants
docker or podman, and a run that fails for want of one says so. Running yolo
without the sandbox is a CLI setting that is your choice — xlii never turns
the sandbox off.

**Jams** (`/jam`, nested `/gigwork jam`) are named multi-brain presets over the
same seam — *who* + *cap* + *merge policy* + *budget*, not a graph editor.
`write: false` is locked. Caps are mandatory.

```text
/jam ls                                     # stock + configured presets
/jam second-opinion is this migration safe to run twice?
/gigwork jam second-opinion is this migration safe to run twice?
/jam add trio home kimi:bash anthropic@claude-haiku-4-5 --cap 3
/jam rm trio
```

Stock crews: `second-opinion` (your home brain explore + your default gig, then a
synthesis that lists agreements, conflicts, and a verdict), `debate` (same, gig
speaks first), `scout` (two gig passes, plain digest, no synthesis call). The
stock `"gig"` slot binds to the first allowlisted — else the sole — configured
provider (skipping the home's own row while another exists), so jams work
the moment one `/gigwork add` exists. A member backend of `home` is the home
brain, whatever it is — Claude on a Claude home — and the synthesis runs there
too; `xai` means xAI and only xAI. `/jam add`
composes your own from `backend[:kit][@model]` tokens — kit picks the tool
palette (`explore`|`bash`|`general`), `@model` overrides that member's model;
the same shape lives under `gigwork.jams` for hand-editing, and adding under a
stock name shadows the stock preset (`rm` un-shadows it). Members are read-only
workers. Every member and the merge are checked before the first pass: one
that cannot be reached (no key, no xAI client) stops the jam with its name, so
a jam never quietly runs with fewer brains than it names. A member that fails
mid-run is reported and the rest proceed; a failed synthesis falls back to the
raw digest under a note — paid passes are never thrown away.

The orchestrator may pass `jam="second-opinion"` on `dispatch_subagent`
only when every foreign member is on `gigwork.defaults.allow`. A heavy
investigate hop accepts `jam=` / `gig=` on `request_deep_search`, and
falls through to `gigwork.defaults.investigate_jam` or `investigate_gig`
when the call site is unset (not both). Do not pass `gig=` and `jam=`
together. See `/howto gigwork`.

The **Gigwork panel** puts all of it on one screen: `/gigwork panel`, `/panel
gigwork`, Alt-H, or Panels → Gigwork in the TUI. Providers (model, key state,
agent-allow, cache marks) and jams (members, merge, cap, origin) as one
list; every action **seeds the matching command into the input line** —
Hire, Allow/Deny, New provider, Ask, Remove, and Edit-as-command, which
prefills the selected jam's full `/jam add` round-trip for on-the-fly
recomposition. The panel executes nothing; you review, edit, Enter.

Gigworkers can be **perma-hired for jobs**, not just per-task: `/consult
--set-to <provider>` assigns one as the default consult judge, and any
`judges` profile can carry `"gig": "<provider>"` instead of re-declaring an
endpoint — loop judges included. The assignment is a binding by name: edit
the provider once under `gigwork.providers` (rotate a key env, change the
model) and every job that binds it follows. One registry says *who* exists;
jobs say *which one* they use.

One room of the MAIN loop is hireable too: `/plan --with <provider>` puts a
gig brain in the planner's chair for that plan session — read-only palette,
writes path-gated to `plans/`, xAI server tools stripped, and `/execute`
always back on the home plane. The plan file it leaves is indistinguishable
from a home-planned one.

---

## Public serve posture (`xlii serve --public`)

> **Operator runbook (Face staging):** [deploy/public-face-staging-runbook.md](deploy/public-face-staging-runbook.md)
> — Caddy + loopback `serve --public` on `lacosa.xlii-code.com` (additive vhost;
> hostname cutover is config/DNS only).

> **Sibling of the fabric's trusted-tailnet posture** ([HOWTO §13](HOWTO.md#13-the-multi-machine-fabric-xmppomemo--prerequisites--status)):
> that section keeps Prosody and the daemon off the public internet. This
> section is how you *do* face the internet with `xlii serve` — TLS and a
> pairing-code gate in front, never a bare bind.

### Threat model (read this first)

**What the design guarantees:** no credential is ever typed on the borrowed
machine; the code is single-use and dead in minutes; the session is
revocable from the phone and mortal by timeout; nothing persists in the tab.

**What it cannot fix:** "a computer you trust" is load-bearing. Everything
typed or displayed in-session is exposed to that machine (extensions,
keyloggers, shoulder surfing). A paired session **is a shell** on the node
as the daemon user — the gate is at entry, not inside; we do not pretend
otherwise. The design's job is to make the exposure *end with the session*:
smaller blast radius, not zero. `webcode preview` is the offered downgrade
when trust is partial.

**Public endpoint surface:** entry form + POST only, throttled, locked out,
audited; TLS at Caddy; grant cookie httpOnly/Secure/SameSite=Strict; serve
never listens publicly itself.

### How it works (one paragraph)

`--public` does **not** loosen the bind. Serve still listens on `127.0.0.1`
only; a wildcard / `0.0.0.0` bind in public mode is a **startup error**.
Caddy owns the public interface and TLS and reverse-proxies to the loopback
port. The entry page at your `base_url` is a code form; a short pairing code
(from `xlii serve mint` on-box, or the daemon's `webcode` verb from the
phone) exchanges for a session grant cookie. No terminal stream, no
WebSocket, no page beyond the form without a live grant.

### Caddy recipe (auto-TLS + reverse proxy)

Pick an **operator-owned** domain for the entry page — never the fabric
domain (`xlii-remote.com` stays content-free forever). Point DNS at the
node, install Caddy, and put something like this in the Caddyfile (port
matches `xlii serve --port`, default `8042`):

```caddyfile
# Replace with your operator-owned domain — not the fabric domain.
code.example.com {
	reverse_proxy 127.0.0.1:8042
}
```

Caddy obtains and renews the certificate. Its `reverse_proxy` also sends
`X-Forwarded-For` by default — **don't strip it**: the gate trusts that header
from its loopback proxy to attribute pairing attempts, lockouts, and audit
lines to the real client address instead of one shared `127.0.0.1` bucket. On the node:

```bash
# loopback only — required in --public; 0.0.0.0 refuses to start
xlii serve --public --host 127.0.0.1 --port 8042
```

Mint a code on-box (`xlii serve mint`) or from a pinned phone (`webcode`),
open `https://code.example.com`, enter the code, work, then revoke
(`xlii serve revoke` / `webcode kill`) or let idle/session TTL end it.
Revokes are queued and land at the serve process's next sweep (within
~15 s). Phone mints are additionally throttled: 3 per 5 minutes per sender,
on top of the daemon's global rate limit.

### Public-mode banner

On start, public mode prints a loud banner that states:

- the configured `base_url` (the code-gated entry page),
- that the entry page is pairing-code gated (no stream without a grant),
- where the serve audit log lives under the state dir,
- that the process itself is bound to loopback only (Caddy is the public face).

Plain `xlii serve` (no `--public`) keeps the W1 banner: **NO AUTH**,
localhost/tailnet only — the port is still a shell on the host.

### `[serve.public]` config

Required when using `--public`. Nothing is hardwired to a product site —
bring your own domain.

The block lives in `~/.config/xlii/config.json` (JSON — the one global
config file), nested under `serve.public`:

```json
{
  "serve": {
    "public": {
      "base_url": "https://code.example.com",
      "code_ttl_s": 300,
      "session_ttl_s": 28800,
      "idle_timeout_s": 1800,
      "away_timeout_s": 60,
      "face_linger_s": 1800,
      "face_attach_existing": false,
      "max_sessions": 3,
      "closed_door": false,
      "redirect_off_url": ""
    }
  }
}
```

`base_url` (the operator's own domain) is **required** and has no default;
the rest fall back to the values shown — pairing codes live 5 minutes,
grants are hard-capped at 8 h, idle grants are reaped after 30 minutes,
and at most 3 sessions run at once. A grant also ends when the owner signs
out: `/exit` on the web face ends every grant on that face at once, and a
grant with no page open for `away_timeout_s` (60 seconds: the browser was
closed) ends too. A reload or a short dropped connection is inside the
minute; set `away_timeout_s` to `0` to turn that rule off. Either way the
browser needs a new code to get back in. `face_linger_s` (default: same as
`idle_timeout_s`) controls how long a face backend lingers at zero browser
views before reap; set `0` for immediate reap (legacy behaviour).
`face_attach_existing` (default `false`) lets a new public grant attach to
a live desk face instead of failing with 502 when the face lock is held. `--public` without `base_url` is a config error with a friendly
hint; `--base-url` on the command line overrides the file for one run.

Minted codes print as a magic link — `base_url/?code=<code>` — which opens
the entry form with the code prefilled. The `?code=` probe is read-only:
GET never consumes a pairing code; only `POST /pair` does.

`closed_door` (default `false`) hides the entry page: a `GET /` carrying
neither a live grant cookie nor a live `?code=` is 302-redirected to
`redirect_off_url` (required when `closed_door` is on) instead of being
shown the code form. This is surface reduction, not the lock — the grant
cookie remains the gate on every stream route.

---

## Design philosophy (the load-bearing thesis)

**The model and primitives are commodities; the user's curation is the most valuable resource.**

- Personas are **user-curated memories**.
- Docs are **user-curated rules**.
- Plugins are **user-curated capabilities**.
- Refs cross-pollinate them.
- xAI provides Grok + Collections + server tools; **the user composes the system from there.**

This is the inverse of Claude Code / Codex / Cursor, which assume "vendor provides capability, user provides project files." xlii assumes "vendor provides primitives, user composes the system."

**Closest spiritual ancestor: Emacs** — not a finished product, a substrate that rewards investment. The platform provides composable primitives; the user composes.

**Honest tradeoffs.** Power users (dotfiles, NixOS, self-hosted services) get it immediately and the investment compounds. Casual users bounce — "why isn't there a button for X?" → "because it's yours, not ours." Niche-but-deeply-loved is a valid position (Emacs, NixOS, Org-mode); it isn't mass-market and shouldn't try to be.

**What it isn't:** not a Cursor replacement (no editor wrapper — bring your own), not built on MCP for capabilities (plugins are markdown, not subprocess servers — though xlii *does* speak MCP outward via `xlii mcp deep-contexts`), not vendor-curated (no app store — you write the plugins/personas/docs).

---

## License

MIT — see [`LICENSE`](../LICENSE).

---

## For agents reading this cold

If you're a fresh agent session picking up this project:

1. **Read [`ROADMAP.md`](../ROADMAP.md)** — the phased plan (0–6) with exit gates; the source of truth for done vs. deferred.
2. **If you use a local agent memory store** (for example Claude Code project memory under `~/.claude/projects/<encoded-project-path>/memory/`), read those notes when present — they may carry thesis and ongoing-work state. Do not assume a particular home or user path.
3. **Don't propose features that violate the thesis.** Vendor-curated tool palettes, kitchen-sink sprawl, finished products instead of composable primitives — anti-patterns here.
4. **Reasoning models are weaker at instruction-following.** When debugging "the doc/persona isn't sticking," check the model first.
5. **Workers are read-only investigators.** Never give them write access — that's a load-bearing safety property.
6. **Ship small slices that work end-to-end.** The user works incrementally and trusts the substrate to compose; defer L2/L3 elaborations until L1 friction is real.
