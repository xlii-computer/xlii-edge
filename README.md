# xlii

```
          .__  .__.__                                              .----------.
   ___  __|  | |__|__|    xlii · an SI harness/substrate           | mojo.    |
   \  \/  /  | |  |  |                                             |    /\    |
    >    <|  |_|  |  |     Your files, your agents, your rules.    |   (__)   |
   /__/\_ \____/__|__|     Any brain you plug in.                  |    /\    |
         \/                                                        |     'II⅂X|
                                                                   `----------'  
   talk  /chat · /mojo · /seat       mojo and the house of agents
   make  /code · /plan · /rail       agentic edits, gated
   run   /tasks · /loop · /jobs      set it going, walk away
   check lint · packs · /promote     your domain's rules, not just code's
   reach face · phone · nodes        one substrate, many bodies

   /help  ·  /howto  ·  /chat howie   →  start here
               
```

**xlii is a substrate: the ground layer between a command line, an SI, and
everyday use.** It ships the ground: a shell-first REPL, a desktop face, a
phone, memory that lives in plain files on your disk. What you build on it
is yours: the agents you hire, the plugins you subscribe to, the packs that
check your work, the brains you plug in. The substrate also writes its own
configuration. Agents draft new agents, new lint packs, new plugins; you
review and approve.

Local files are the source of truth. Cloud services are optional.

---

## What it does

### Talk — Mojo and the house of agents

- **Mojo** is your Chief of Staff, the **MO**bile **JO**urnal'er: the one
  voice you talk to, with memory that follows you from folder to folder and
  device to device (`/mojo`, `[M]` on the face, your phone).
- **The house.** Hire agents onto a roster: each is a persona, a brain, a
  palette of tools, and a role (`/roster`, `/seat`, `+ agent` in the Agents
  pane). Chat with one directly (`/chat sarah`), or let Mojo assign work.
  A stock cast ships ready to install: a planner, a debugger, a number
  cruncher, an image director, a lint-pack author.
- **Three system agents come with every install:**
  - **stork** builds new agents. Describe a repeated job and it drafts the
    seat (least privilege, a reason for every grant), then loads the
    `/seat add` line for you to confirm.
  - **doctor** keeps xlii itself healthy: keys, auth, config, providers,
    the daemon. It names the exact fix; you run it.
  - **howie** knows xlii down to its own source. Ask how to use it, change
    it, or make it yours.
- **The reflex.** Plain xlii questions ("how do I…", "my xlii key isn't
  working", "make me an agent") go straight to the right system agent.
  Everything else, Mojo reasons about. On a project desk the bar is high,
  so your project's errors stay your conversation.
- **Workers and swarms.** Any agent can fan work out to parallel workers
  (`dispatch_subagent`), capped read-only in code: the classifier refuses
  anything it cannot prove read-only. Loops can run several writers at once
  in separate git worktrees and merge what passes.

### Build — code, plan, and the rail

- **The lab** (`xlii code`, `[$]` on the face): a shell-first REPL where
  bare input is your shell, `?` asks the agent, and `/` is a command.
- **Plan mode** (`/plan`, then `/execute`): investigate first; the plan is
  a file you can read, amend, and check off.
- **The rail** (`/rail`): a six-stage gated build (requirements →
  architecture → edge cases → pseudocode → implementation → self-review),
  with writes locked until the stages that earn them.
- **Discovery, ops, verify, peer, consult:** read-only research, OS
  diagnostics, cold-context verification, blind review, a second opinion
  from another vendor's model.

### Run — tasks, loops, jobs

- **Tasks** (`/tasks`): named, reusable workflows with declared parameters
  and chaining (a task's output feeds the next). Bind one to a key or a
  menu, or turn it into a one-word command (`/alias --from-task`).
- **Loops** (`xlii loop`, `/loop`): build → test → fix until a judge says
  green. Judges can be your test suite, CI, or a model; runaway and
  collusion guards included.
- **Jobs** (`/jobs`): everything running in the background, with a live
  line for each (`⠹ howie · 1:44 · read_file (9)`), so you can tell working
  from hung.

### Check — lint for whatever you use xlii for

Not a Python linter. A **pack** is a plain file of rules for any domain:
the words it knows, the state that persists until changed, what must be true
before a step is legal. The engine knows no domain; the pack does.

- Starter packs ship for a database migration (destructive statements inside a
  transaction), a deploy script, and a shop traveler. Each comes with a
  clean sample and a flawed one to try.
- **mason** writes packs with you from a manual, an SOP, or rules you state
  in chat. Drafts stay inactive until you `/promote` them, and promote
  re-runs the proof first.
- Fixed rules run first; a calibrated evaluator (Jev) only judges what the
  rules couldn't name. With no key, the fixed rules still run.
- The **Lint packs** pane shows every pack: stock, active on this desk,
  drafts waiting for you.

### Reach — desktop, browser, phone, nodes

- **The face:** a desktop app (`xlii scratch --tauri`) with a talk stream,
  panes (files, git, agents, jobs, packs, plans, wiki…), and a lab. There's
  also a full-screen terminal UI (`--tui`) and a browser tab (`xlii serve`).
- **Your phone over XMPP:** run the daemon (`xlii daemon`) and talk to xlii
  from any XMPP app, OMEMO-encrypted to devices you trust. Send photos
  and PDFs; voice notes are transcribed; files come back to you.
- **Remote pairing:** `xlii serve --public` puts the lab behind a phone-minted
  pairing code and TLS.
- **Nodes:** run xlii on more machines and stamp them into one fabric
  (`xlii node setup`). Post named jobs for a node to pick up
  (`xlii job post`), and your memory travels (`xlii fabric pull`).
- **Remotes:** FTP/FTPS/SFTP, SMB, and WebDAV as addressable folders
  (`xlii remote`, `xlii ftp`).

### Keep — everything that makes it yours is a file

Personas, roles, skills, docs, plugins, lint packs, tasks, the project
wiki, and the journal are markdown and YAML you can read, edit, version, and
move between machines (`xlii export` / `xlii import`, never with secrets).

- **Plugins** describe an HTTP API in markdown: no servers to run. Subscribe
  (`/plugin`), then call by intent (`/get`) or let agents use them.
- **The journal** records how each project has actually been worked, and
  is what lets Mojo pick up where you left off. It's optional.
- **Knowledge search** over a project runs on xAI Collections, Pinecone, or
  fully local. Your choice per install.

---

## Any brain you plug in — and what it costs

xlii runs on whichever model provider you connect: xAI (the default home),
Anthropic, OpenAI-compatible APIs, Kimi, Ollama, and more.

- **Gigwork** (`/gig`): hire another provider's model for a single pass.
  **Jams** (`/jam`): named presets that run several brains on one task.
- **Harnesses:** drive another vendor's coding agent from inside xlii
  (`/claude`, `/cursor`, `/grok-build`), or give a seat charge of them.

**The honest cost picture:**

- **Cheapest:** run through a subscription you already pay for, using a
  harness. Your usage bills against the flat subscription; xlii steers and
  keeps your files and memory.
- **Full power:** API keys. xlii's own tool loop, the house of agents, the
  reflex, workers, jams, and swarms all need a brain xlii drives directly,
  billed per token.

You can start with either and switch later (`xlii onboard` re-runs to change your setup).

---

## Install

```bash
pip install xlii
# Optional feature sets:
pip install 'xlii[tui]'     # full-screen terminal UI (xlii code --tui)
pip install 'xlii[web]'     # the TUI in a browser tab (xlii serve)
pip install 'xlii[mcp]'     # MCP bridge (xlii mcp deep-contexts)
pip install 'xlii[files]'   # PDF + drag-and-drop for /upload
pip install 'xlii[remote]'  # SFTP remotes
pip install 'xlii[daemon]'  # XMPP: the phone and multi-machine fabric
```

Requires Python 3.11 or newer.

## First run

```bash
xlii onboard     # the guided setup: pick a brain, memory, and extras
xlii doctor      # fix anything it flags before continuing
```

For the xAI home, store your management key first — encrypted in the vault,
asked with the input hidden: `xlii auth mgmt set` (an exported
`XAI_MANAGEMENT_API_KEY` still works). Other brains need no xAI key;
pick one in the wizard (`xlii onboard --intent foreign --provider kimi`).

Then:

```bash
xlii scratch --tauri      # the desktop face, at Home (no project needed)
xlii scratch --tui        # or the terminal UI
xlii init --local         # make this folder a project
xlii code                 # the lab in that folder
```

Inside a session:

| Input | Meaning |
|---|---|
| (none) | shell command, in the lab |
| `?text` | ask the agent |
| `!cmd` | one-off shell escape |
| `/<cmd>` | a slash command |

**Home** is the desk: roam the machine, nothing synced. **A folder** you
make into a project is a room with its own memory. **Mojo** walks with you
between them.

## Where to go next

- `/howto`: task guides, answered from xlii's own docs, with or without a
  model.
- `/chat howie`: the deep dive, down to the source.
- `/help`, `/describe <name>`, `/apropos <word>`: discovery from the live
  build.
- [docs/GUIDE.md](docs/GUIDE.md): the full guide and generated command
  reference. [docs/GOLDEN-PATH.md](docs/GOLDEN-PATH.md): your first hour.
  [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): what's true now.

## About this repo

This checkout is the **official lab** for the public **xlii** release:

- Public source: [github.com/xlii-computer/xlii](https://github.com/xlii-computer/xlii)
- PyPI package: [pypi.org/project/xlii](https://pypi.org/project/xlii/)

Development happens here first; the public tree is the transfer surface. To
contribute upstream, email **join@xlii.computer**.

## Status

Alpha (2026). End-to-end functional against real accounts, with an extensive
test suite in `tests/`. The architecture is largely stable; surfaces are still
being collapsed and refined. `xlii --version`, `xlii doctor`, and `/help` are
your friends.

## License

See LICENSE.
