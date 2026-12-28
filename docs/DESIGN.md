# xlii — System Design

This document is the *why*: the problem, the principles, and how a line of
input flows through the system — for each stage, why it exists, what it
does, and where it lives. It describes current `main`. Control-flow and
ownership detail is kept in [ARCHITECTURE.md](ARCHITECTURE.md); operator
walkthroughs are in [GOLDEN-PATH.md](GOLDEN-PATH.md) and
[HOWTO.md](HOWTO.md); the command and configuration reference is
[REFERENCE.md](REFERENCE.md). Where this document says "refused," the
refusal is deliberate.

---

## 1. Thesis

**xlii exists to keep AI from taking over by default.** The shell is the
ground state, and the owner commands. The AI is
summoned: it answers when asked and stays quiet otherwise, with no
unsolicited offering. How much it is involved is dialed by the owner through
the posture flip (`[$]`/`[M]`, [proposals/done/flipmode.md](../proposals/done/flipmode.md))
and is always an instant away in either direction. The hard gates sit
underneath every level, so dialing AI up never costs safety. Modern tools,
CLI-first: command, not converse.

xlii is a terminal-native personal AI substrate. It puts a language-model
agent at the shell level of a machine someone actually lives on. Three
properties make that acceptable:

1. **Privacy as a hard constraint.** What is on the machine stays there
   unless the user chooses otherwise, per project, with a dial that goes to
   zero. The dial governs remote memory (mirrors, hosted retrieval); what a
   turn sends to the chosen inference provider is a separate axis.
2. **Ownership.** Memory, preferences, reference material, and integrations
   are plain files the user can read, edit, version, and move.
3. **Safety that does not depend on the model.** A model can be wrong or
   manipulated. What decides whether something runs lives in code, outside
   the model.

**The vendor provides primitives; the user composes the system.** Inference,
hosted retrieval, and search are replaceable components behind stable
seams. The durable asset is the user's curation. xlii ships the ground; each
install becomes its owner's agents, packs, and plugins.

**Not:** an IDE, a hosted chatbot, a framework, a cloud agent host, or a
multi-tenant service. Hosted compute that runs users' agents on their behalf
is refused — a hosted tier may relay; it may not think.

---

## 2. Principles

Every later section applies one or more of these. P10 is the thesis stated
as a rule.

**P1 — The model is not a security boundary.** What the model says about its
own intent is advisory. Whether a command runs, a path is written, or a
worker escalates is decided by code that classifies the request
independently.

**P2 — Local truth, derived remote.** The file on disk is authoritative.
Hosted retrieval, indexes, and mirrors are derived and disposable. Remote
custody is a per-project dial that includes zero.

**P3 — One owner per concern; derive, do not store.** Every piece of state has
one owner. Anything computable — write scope from the mode, trust flags from
the tier, a seat's palette from its hire — is computed when needed, so there
is no second copy to drift.

**P4 — Fail closed.** No human to ask means refuse. Unknown or unparseable
shell input is classified toward project mutation: workers and house runs
refuse it; a guarded owner session runs it inside the project.

**P5 — Clients import the kernel; the kernel never imports a client.** Every
interface is a projection over one session core. A CI import contract
enforces this for the terminal faces (`xlii.tui`, `xlii.panes`,
`xlii.tui_textual`); the kernel's edges into `xlii.serve_face` and
`xlii.repl` are known debt outside the contract.

**P6 — Everything the user curates is a plain file.** Personas, seats,
packs, plugins, roles, skills, wiki pages, journals, and plans are Markdown
or JSON. There is no opaque store.

**P7 — Every inbound channel is a remote-code-execution surface.** A phone, a
webhook, a browser tab, or a paired device can cause commands to run. Each is
gated by identity, trust, and an explicit open window; an encrypted transport
is not a reason to trust. One documented exception: plain `xlii serve` is a
shell for whoever can reach its port — loopback by default, with browser
pages refused by Origin.

**P8 — Pure core, thin glue.** Policy cores — classification, mode
contracts, write refusal — are pure functions tested offline, where the
policy allows it; spend grants and pairing carry clocks and journals. I/O
adapters are thin.

**P9 — Ratchets over hope.** Where a property matters, a mechanical check
enforces it and may only tighten: docs checked against the live command
registry, contract baselines that reject stale entries, a version that
cannot be stamped on a red suite. Growth of the import exceptions or the
baselines is review-gated, not machine-checked.

**P10 — The AI is a servant, not the machine's gatekeeper.** The owner can
reach the shell directly at any moment and can dial AI involvement up or
down instantly: none, a single `?` question, Mojo, or seats. The AI never
stands between the owner and the machine. It is never trusted either: every
AI action still passes the trust tier, the shell gate, path containment, and
the seat's hire (P1).

---

## 3. The flow

```
input line ─► posture ─► mode ─► who answers ─► agent loop + gates ─► tools / workers
                                 (Mojo · front door · seat)                  │
                                                                             ▼
                          surfaces ◄── events ◄── state · tape · journal · sync
```

One `Conversation` owns the turn lifecycle. The REPL, the TUI, the browser
and desktop face, the phone, and the autonomous loop all drive it and render
its events. No surface has a private copy of the turn logic.

### 3.1 The input line

**Why.** One place to type keeps the shell, the agent, and the product's own
commands a keystroke apart, and keeps the command line available to anyone
who knows it.
**What.** A single input line, no modal popups. Panels and menus *prefill*
that line rather than acting on the user's behalf (review before run).
**Where.** `xlii/repl.py` (inline), `xlii/tui/` (full-screen),
`xlii/face_assets/js/input.js` (face).

### 3.2 Posture

**Why.** A bare line has to mean one thing, and the owner chooses which —
this is where P10's dial lives.
**What.** Two postures, one click or keystroke apart. **Lab `[$]`** — a bare line is a shell command with a
real TTY; `?text` addresses the agent; `/cmd` is a slash command. **Mojo
`[M]`** — a bare line is addressed to the primary persona; shell and slash
remain available. From either posture, `!cmd` runs a one-off shell command
and `!!` gives a raw inherited-TTY escape, so the shell is never more than
a keystroke away. The dial runs: shell only → `?` one-off questions → Mojo
→ Mojo assigning seats. Posture changes what a bare line means, not which
session the user is in, and never loosens a gate.
**Where.** `xlii/repl.py` (`_is_shell_primary`, `!`/`!!` escape),
`xlii/tui/app_input_mixin.py` (the `[$]`/`[M]` flip button),
`xlii/tui/app_turn_mixin.py`.

### 3.3 Session kind and mode

**Why.** Scope and capability are separate questions: *where* the agent
stands, and *what it may do there*.
**What.** Three session kinds: **home** (`xlii scratch` — the machine, never
synced), **project** (`xlii code` — one folder and its `.xlii/`), **chat**
(`xlii chat` — a persona's own memory, project-blind). A **mode** restricts
the tool palette in code: execute (default), plan (write only the plan
directory), discovery (read only), ops (read + shell), rail (six gated
coding stages), debug (phase-specific), chat (no filesystem or shell). The
prompt says what a mode is for; the palette makes it real. Unknown modes and
tiers are hard errors. Status reads along three axes: mode · trust ·
surface.
**Where.** `xlii/mode_contract.py`, `xlii/status.py`.

### 3.4 Who answers: Mojo, the front door, seats

**Why.** One voice keeps the relationship; specialists do the work.
Capability belongs to the job, not to whoever happens to be speaking.
**What.**

- **Mojo** is the primary persona: one per user, memory under global state,
  present in every session. It keeps the desk and the tape and is the only
  thing that routes. With a roster, it assigns work — a ticket posts to the
  job board and returns at once; results are pulled when asked, never
  pushed.
- **The front door** (reflex) classifies a plain question about xlii itself
  and hands it straight to a system seat; the seat answers or hands it back
  to Mojo with a note.
- **Seats** are named, persistent hires: a persona bound to a role, a
  **hire** (`read` or `write`), a brain, and optional add-ons (conductor,
  plugins, images, packauthor, seatbuilder, doctor). A conductor drives
  outside agent harnesses whose own tools xlii does not mediate, so their
  agent mode needs a write hire, a free-write turn and an owner present. **Core seats** ship with
  xlii — `stork` (drafts new seats), `doctor` (xlii's own health: keys, config,
  providers, roster), `howie` (how to use xlii, change it, make it yours). Other **stock seats** are
  installable. The roster is opt-in; an empty roster means none of the seat
  machinery exists.
- **Rooms and tickets.** A seat is used two ways: sitting in its **room**
  (interactive, on the desk) or sending it a **ticket** (one-shot, on a
  workplace). In both, the seat's hire travels with it and the palette is
  built from zero for that hire — additive, never a stripped-down copy of
  the full palette. A packauthor seat carries its draft-writer tools and the
  `.xlii/packs/drafts/` write gate together, or neither.

**Where.** `xlii/roster.py`, `xlii/stock_seats.py` (`CORE_SEATS`),
`xlii/seat_room.py`, `xlii/seat_run.py`, `xlii/handoff.py`, `xlii/reflex.py`,
`xlii/repl_cmds/mojo.py`.

### 3.5 The agent loop and its gates

**Why.** The model proposes; code disposes (P1, P4).
**What.** The orchestrator holds the palette its mode and seat allow. A batch
of tool calls runs in order, segmented: parallel-safe calls run together;
each mutator is a barrier. Write scope is derived from the mode at the start
of every turn and never stored; deny beats allow.

- **Trust ladder.** One field, three values — safe (guarded), yolo
  (trusted: waives network confirmation), freeball (expedited: waives
  remaining per-action friction; never persisted). On agent bash no tier
  waives system-level or irreversible confirmation, the delete guard, admin
  gates, or budget (budget is a warning, not a stop). `/tasks` under `--yes`
  or freeball gates network and system steps only. A one-shot freeball is
  restored when `run_turn` ends; a turn answered by the front-door reflex
  does not reach that restore yet.
- **Shell gate.** A declared intent can raise the gate, never lower it; the
  text is classified independently (wrappers peeled, shell keywords and
  script bodies and substitutions classified recursively, fd-prefixed
  redirects read as writes) and the stronger of declared and classified
  wins. `modifies-system` and `irreversible` always prompt a human; an
  unanswerable prompt is "no." The classifier is a heuristic over shell
  text, not a sandbox.
- **Path containment.** Every local file tool — direct reads and writes,
  and the recursive walkers behind grep, glob, the repo map, the index and
  sync — resolves against the project root after symlinks; anything outside
  is refused or skipped. Remote, media and PDF inputs take external paths
  by design.
- **Human-only operations.** Destruction requires a real foreground console,
  a fresh secret and a typed phrase; no request flag is proof of a human.
  Other admin verbs (`/dark`, `/live`, high-risk subscriptions) need an
  unlocked admin session (15-minute idle lock).
- **House meter.** LIVE or DARK. DARK refuses model traffic before it is
  sent or started: the API backends, the evaluator, every harness CLI and ACP
  agent (the agy SDK's CLI fallback included), a card's HTTP request to a
  model API (`power.MODEL_HOSTS`, by the resolved host), and the instrument
  scripts that call a model API (`MODEL_TRAFFIC`). Other plugin HTTP and local
  instruments run as before.

**Where.** `xlii/agent.py`, `xlii/tool_gating.py`, `xlii/shellgate.py`,
`xlii/session_state.py` (tiers), `xlii/power.py` (meter).

### 3.6 Tools and workers

**Why.** Parallel investigation is cheap; parallel writing is dangerous.
**What.** **Workers** are dispatched to investigate and return one summary.
Read workers have no write tools, no dispatch and no client pool; their
shell runs only commands the classifier grades read-only. Test runners
execute project code, so a hostile `conftest.py` is outside that ceiling. A
**lab** worker may write, only when the dispatcher holds write hire and a
desk; a seat room caps its workers at the seat's hire. A harness delegated
in agent mode (Claude Code, Codex, Gemini, agy, ACP) needs write hire, a
free-write mode and an owner present; once running, its own shell and tools
are governed by its vendor's permission model, not by xlii's gates. Writer-workers in the autonomous loop's swarm work in
their own git worktrees outside the project. **External-provider workers**
run other vendors' models on xlii's tool loop, palette filtered by
capability flags. A worker that runs out of budget returns "inconclusive,"
never a verdict.
**Where.** `xlii/agent_dispatch.py`, `xlii/worker_agent.py`,
`xlii/tool_schemas.py`, `xlii/tools.py`.

### 3.7 Judgment: evaluator, lint, verification

**Why.** The model that wrote something is never its only judge, and a
calibrated yes/no is cheaper than a frontier model's opinion.
**What.**

- **Evaluator seam.** Typed questions plus state in, calibrated numbers out.
  A kernel primitive (the `evaluate` tool); the first backend is the jev
  plugin, not the contract. Fail-safe: an evaluator error never overrides a
  closed finding.
- **Lint and packs.** A domain-blind funnel of fact-checks over an artifact,
  driven by a **pack** — plugin-shaped Markdown that declares vocabulary,
  state, requirements, and limits. Closed checks run first; a rubric runs
  through the evaluator only on what survives. Packs are authored as drafts
  in `.xlii/packs/drafts/` and activated only by `/promote`.
- **Verification.** The autonomous loop runs build → test → judge → fix
  until green or out of budget; judges can lock test files, and a collusion
  detector alarms when assertions fall while judges pass. `/verify`,
  `/peer`, and `/consult` give cold-context, blind, and cross-vendor review.
  Turn receipts record evidence against claims; they warn, never block.

**Where.** `xlii/evaluator.py`, `xlii/lint.py`, `xlii/lint_packs/`,
`xlii/loop.py`, `xlii/turn_receipt.py`.

### 3.8 State, tape, and memory

**Why.** Everything durable has one owner and survives a crash (P3).
**What.** `SessionState` owns per-session flags; the `Agent` owns history
and the mode controller; `REPLState` owns surface persistence and delegates
session flags to the same `SessionState`. Project state lives in `.xlii/`;
global state in `~/.config/xlii/`. Durable writes are atomic — temp sibling,
`fsync`, `os.replace`, `0600` where sensitive. Ephemeral security state
(pairing windows, input ownership) lives in the runtime directory, expires
by clock, and is never written to config.

The **tape** is per project: the turns you see are the hole you are in.
The **journal** is a passive diary of lab activity; exit writes raw entries
and defers summarization, so leaving is instant. Personas' memories are
isolated by construction; cross-persona transfer happens only through
marked turns.

| Layer | Address | Content |
|---|---|---|
| Episodic | `conv://` | Turns and conversations |
| Working | `locker://` · `plan://` | Staged attachments (the tray) · plans |
| Semantic | `wiki://` | Curated pages with provenance, born unverified |

`xlii://` is the kernel's own read-only introspection root. Every scheme
shares one addressing layer and the same verbs.

**Where.** `xlii/session_state.py`, `xlii/repl_state.py`, `xlii/atomicio.py`,
`xlii/journal.py`, `xlii/project_paths.py` (`hole_tape_dir`),
`xlii/addressing/`.

### 3.9 Sync and providers

**Why.** Remote is derived (P2), and no vendor is load-bearing by accident.
**What.** A project may mirror into hosted retrieval at end of turn; a local
full-text index is always the floor. The provider seam has three axes:
**brain** (any OpenAI-compatible chat endpoint), **memory** (a
`StorageBackend` — xAI Collections, Pinecone, or local), and **extras**
(image generation, deep search, hosted docs — xAI by decision). Backends
declare capability flags and the tool palette is filtered at schema time;
a missing capability is a missing tool, not a discouraged one.
**Where.** `xlii/sync.py`, `xlii/storage.py`, `xlii/storage_backend.py`,
`xlii/chat_backend.py`.

### 3.10 Secrets

**Why.** A credential in chat or on a tape is a credential leaked.
**What.** The vendor management key is accepted from the environment only
and stripped before config is saved. Chat keys are scoped and rotatable.
Plugin and provider credentials live in one encrypted vault; **key slots**
enumerate every socket a credential can plug into, and a key enters only
through a closed form — never chat, tape, or agent.
**Where.** `xlii/vault.py`, `xlii/key_slots.py`, `xlii/config.py`.

### 3.11 Surfaces

**Why.** Every client is a view over the same kernel (P5), and every inbound
channel is gated as an execution surface (P7).

| Surface | Reach | Authentication | Where |
|---|---|---|---|
| REPL | Local terminal | OS user | `xlii/repl.py` |
| TUI | Local terminal | OS user | `xlii/tui/` |
| Face (browser / desktop) | Loopback, tailnet | OS user + exclusive input | `xlii/serve_face/`, `xlii/face_assets/`, `desktop/` |
| Public serve | Internet via proxy | Pairing code → grant cookie | `xlii/serve_public.py` |
| Web serve | Loopback or tailnet | **None, by design** — the port is a shell | `xlii/cmds/serve_web.py` |
| WebSocket protocol | Loopback or tailnet | Token on connect | `xlii/ws_server.py` |
| Message daemon | XMPP | Allowlisted identity + trusted OMEMO device | `xlii/daemon.py` |
| Webhook inbox | Configurable | Bearer token; only enqueues goals | `xlii/inbox.py` |
| MCP server | Local process | Process trust | `xlii/mcp/` |

Panes are pure projections of an address and a selection; the kernel emits
plain status segments and the client owns all markup. The reply chip names
its speaker — every talk turn lands on one tape.

---

## 4. Composition

Everything the user composes is a plain file (P6).

| Artifact | Form | Purpose |
|---|---|---|
| Persona | `personas/<name>.md` | Voice, memory scope, optional loadout |
| Seat | roster entry | A persona + role + hire + brain, assignable |
| Pack | `*.pack.md` | A lint definition; drafts until `/promote` |
| Plugin | Markdown HTTP descriptor | A callable API; subscription required |
| Role | `roles/<name>.md` | A task specialization |
| Skill | `skills/<name>/` | A reusable method |
| Wiki page | `.xlii/wiki/*.md` | Semantic memory with sources |
| Plan | `.xlii/plans/current.md` | Living plan with checkboxes |
| Project command / tool | `.xlii/commands.py`, `.xlii/tools.py` | User-defined slash commands and agent tools |

**Plugins are descriptors, not servers.** The runtime performs the HTTP
call; no process per capability. xlii speaks MCP *outward* and does not
adopt an MCP marketplace inward. **Harnesses** run the same task through
external agents under their own permission models; xlii delegates and
compares rather than re-hosting them.

The substrate is readable and modifiable. Anyone may examine the code or ask
`howie` to explain any part of it; `doctor` diagnoses it.

---

## 5. Remote operation

Instances form a **star, not a mesh**. One **controller** holds the
management key and alone can provision. **Nodes** hold capped inference
keys; a compromised node can waste its own budget but cannot command a peer
or spend the account. A node's identity is a pinned OMEMO fingerprint,
trusted only after proving a fresh, single-use pairing code (bound TOFU).
Remote control needs an open, time-bounded window on the workstation; one
identity types at a time. Destructive remote verbs (`/kill`, `/webcode`, a
phone-opened `/remote-control`, `/approve` of a destructive ask) need TOTP
elevation and are refused while TOTP is not armed; each code works once.
Custom verb scripts and control verbs are owner-only; with no owner list, the
owner is the first allowlisted JID. Provisioning is controller-local,
permanently. Memory flows to the
controller: nodes journal locally first and never block on the control
plane to remember.

**Where.** `xlii/fabric.py`, `xlii/pairing_gate.py`, `xlii/daemon.py`.

---

## 6. Engineering method

The codebase is developed largely by AI agents under one maintainer.

- **Contracts.** Kernel → client imports are forbidden, with a frozen,
  shrink-only exception list. New uses of `Path.home`, TTY detection, and
  keyring access fail CI.
- **Generated docs.** Command tables are generated from the live registry;
  CI fails on drift.
- **Hermetic tests.** `HOME` and config are redirected before import; agent
  turns run from scripted iterations; no API key or network.
- **Versioning as receipt.** `MAJOR.YYDDD.TESTS` — date plus green-test
  count. The stamp script refuses a red suite, so the version is the current
  size of the suite.
- **Security CI.** Secret scanning, dependency scanning, and static analysis
  on every push.
- **Proposals.** A design change starts as a proposal in `proposals/` with
  verified facts, non-negotiable principles, phases with mechanical exit
  gates, and an out-of-scope list; shipped proposals are archived.

---

## 7. Known limitations

- **Shell classifier coverage.** Unknown binaries default to
  modifies-project and nested `$()` is scanned recursively
  (`proposals/done/shellgate-fail-closed.md`). It remains a heuristic over
  shell text; `proposals/security-audit-2026-11.md` lists what the 2026-11
  audit found and closed.
- **Same-user children.** Child processes get a scrubbed environment (no
  vault key, management key, daemon key, TOTP secret or XMPP passwords), but
  they run as the owner's user and can read what that user can read,
  including the vault key file. Only an OS sandbox or a separate user closes
  that.
- **No content sanitization.** Prompt-injection defense is consequence
  gating, not input filtering.
- **Guarded tier** prompts for network and system commands, not
  project-mutating ones — classifier misses matter more as a result.
- **Web serve is unauthenticated on trusted networks.** Documented; still the
  easiest catastrophic misconfiguration.
- **Vendor coupling.** The extras axis is xAI-only by decision.
- **Complexity and bus factor.** The mode × trust × surface × seat space is
  wide and the maintainer count is one; proposals, contracts, and tests are
  the mitigation.
- **Typing.** No static type checker in CI.

**Open directions** (proposed, not built): the panel hub (PR #604; its H0
mechanic — a panel reopens where it was most recently left, per hole — landed
2026-09-26 as `xlii/panel_views.py`).
Alt-version divergence labels shipped 2026-09-25 (`xlii/alt_version.py`,
`proposals/done/alt-version.md`): an install whose `.py` tree differs from
its wheel `RECORD` says so in About, doctor, journals, and receipts — a
label, never a lock.

---

## 8. Glossary

| Term | Meaning |
|---|---|
| Substrate | The durable layer — files, memory, agents, addressing — every client sits on |
| Kernel | The session core: turn lifecycle, state ownership, tool dispatch |
| Posture | What a bare input line means: shell (`[$]`) or Mojo (`[M]`) |
| Mode | An exclusive, code-enforced restriction of the tool palette |
| Trust tier | safe / yolo / freeball — which confirmations are waived |
| Mojo | The primary persona: desk keeper, tape keeper, the only router |
| Seat | A named hire: persona + role + hire + brain |
| Hire | A seat's capability: `read` or `write`; travels with the seat |
| Room / ticket | Using a seat interactively on the desk / one-shot on a workplace |
| Core seat | A seat that ships with xlii: stork, doctor, howie |
| Front door | The reflex that hands plain xlii questions to a system seat |
| Pack | A plugin-shaped lint definition |
| Evaluator | The calibrated typed-judgment seam |
| Key slot | An enumerated socket where a credential plugs in |
| DARK / LIVE | The house meter: model traffic refused / allowed |
| Tape | The per-project record of turns |
| Controller / node | The instance with the management key / one with a capped key |
| Bound TOFU | Trust on first use, granted only against a fresh single-use secret |
| Ratchet | A mechanical check that may only tighten |
