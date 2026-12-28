# House team — seats, DARK, Mojo as assigner

Named **seats** on a computer you own. **Mojo** (scratch / `[M]`) stays chief of
staff — not a second face, not a CoS character, not `chat/cos`. The two-pane
Face and substrate are unchanged. This is Goal 1: persistent seats behind the
Face, a job board handoff, and a **LIVE / DARK** meter that refuses model HTTP
when dark.

`/howto house-team` attaches this page.

## LIVE / DARK (the house meter)

**DARK** is the billing switch: `~/.config/xlii/power` (or `xlii dark` /
`xlii live` at the desk). While dark, every model-HTTP path is refused —
completions, Responses, Imagine, STT, Collections, journal summarizer, the
works. Missing file = **LIVE** (today's behavior).

**Dark vs Stop** — six different verbs; do not collapse them:

| Control | What it does |
| --- | --- |
| **Stop** | Cancel *this turn* (`request_cancel`). Does not write `power`. |
| **Dark** | Flip the house meter (`set_meter("dark")`). Works while idle. Face/TUI label is **Dark**, never Halt. |
| Occupancy | Who holds the mouth (sitting / glass). |
| `/kill` | Process death. |
| Job cancel | Cooperative board cancel. |
| Panic | Fire axe. |

At the desk `/dark` and `/live` are the owner's (`human_only`). From the phone,
text the daemon `/dark` (at once) or `/live` (after `/admin <code>`). Daemon
ask under dark replies `[house DARK]` with zero model HTTP.

The house is the throne plus its roster nodes: `/dark` on the throne also
orders every roster node dark through its own daemon and lists each one
confirmed or not; `/dark <node>` orders one. `/live` is never passed on: a
node is woken at its own address. `/dark <node> --cut` from the phone, or
`xlii dark <node> --cut` in a terminal, then revokes that node's recorded keys
and drops its house accounts (HOWTO: "The house is the throne plus its
nodes").

`house[DARK]` shows in status whenever dark. `house[LIVE]` appears **only when a
roster exists** and the meter is live.

## Roster and seats

`/seat add`, `/roster`, `xlii roster` — opt-in `roster.json`. **Empty or
missing roster = today's product**: no `assign_seat` door on Mojo, no seat
badges, no `house[LIVE]`, no stock seats.

Each seat is a named row (persona, hire read/write, cap, optional schedule).
Tasks and schedules reuse existing primitives (`/task`, farm startup ads) — there
is no New Bot wizard. A stock seat is installed as shipped and never overwritten
after that. `/seat restock <name>` (or `xlii seat restock <name>`) shows what
differs from stock field by field (role, cards, brain, lane, voice) and changes
nothing until you confirm or pass `--apply`. By default it keeps your brain,
phone lane (never turning a lane off), voice, and extra cards, adds any missing
stock cards, updates an unedited older stock role automatically, and asks
`keep` / `stock` / `both` (adding stock's new paragraphs beside yours) if you
edited the role. A seat installed before 2026-12-15 has no record of the
stock role it came with, so restock cannot tell its older stock role from an
edit of yours and asks the same way: pick `stock` if you never changed it.
`both` adds every stock paragraph your role does not hold word for word, so
one you reworded comes back in stock's words beside yours. A restock turns no
switch on: one the seat has off (`live`, `images`, `plugins` for its cards, and
the rest) stays off, with `--replace` too. The preview names the switches stock
has on and this seat has off (`switches: plugins off here, on in stock`), and
`/seat edit <name> --plugins on` is how you turn one on. Pass
`--replace` (or `xlii seat add <name> --stock --refresh`) for a full-replace
reset back to stock. While an installed stock seat is behind stock, one line
at start-up names it and this command; it changes nothing. Restock (and `xlii seat add <name>
--stock`) also installs the stock cards on the seat's loadout that have no copy
in your plugin dir, and says which (`installed 1 card: sqlite3`); a card you
already have is never written over. Every missing stock card at once:
`xlii plugin --install-stock`.

**What the house can do.** Mojo routes, so a capability question is answered from
the house, not from Mojo's own cards: on Mojo's turn `plugin_search` also searches
every seat's cards (named with the seat that holds them) and the stock and desk
tasks (with their run line), and Mojo's brief names each seat's cards.

**A seat's look.** `/seat look <name> icon|talk|lab <image file>` (or `xlii seat
look …`) sets a seat's image from a file you already have — the same writer as
the drop page (Options → Tape background…, *for* a seat), so the same rules: a
copy under `~/.xlii/agents/<seat>/look/`, png / jpeg / webp / gif by header, 8 MB,
the icon's sizes derived by code. A talk image is enough for an icon: a seat with a
talk image and no icon of its own wears the square cut from it (the strip, the roster
and the reply chip) until you drop an icon of its own; the derived icon follows the
talk image and goes with it. `/seat look <name>` shows what it has (`icon: cut from
talk.png` when it is derived); `--clear icon|talk|lab` forgets one. **The
throne's own photo** (the picture your phone shows for Mojo's chat, the address
the daemon speaks as) rides the same road: `/seat look throne icon <image file>`
(`mojo` names it too, when no seat holds that name) keeps it under
`~/.xlii/agents/throne/look/`, and the daemon publishes it, cut to a PNG of at
most 256 px, from its next start; with none set it wears the stock 42 mark. Iris makes them on request: she generates or edits the
picture and proposes it with `propose_look` — the exact `/seat look` line lands on
the tape and your approve sets it; she never sets one herself — and she checks
the picture against the writer's rules first, so a line you approve is one the
folder takes. A relative file name in `/seat look` is read where you stand (the
desk's cwd after a `cd`, else the project root). A seat with a talk image joins
the launch splash rotation (`look:<seat>` beside the files in `<config>/splash/`)
— in a browser tab, on glass, and on the desktop, whose boot page draws from the
same two sets (the roster as the kernel takes it, the talk file as the seat's look
route picks it) and hands the face its pick. An emptied splash folder still means
no image.

## Panels

`roster://` shows the house (one row per seat). **+ hire** opens the hire form
in the same slot; a successful hire returns you to the roster with the new seat
visible. The form seeds `/seat add` (role required). Panels never write
`roster.json` themselves.

## Running work

- **In-house** (`kind: house`): `SeatRunner` calls `run_persona_oneshot` with
  `local_only=True` / `auto_pull=False` on the mapped workplace. Tape is
  `~/.xlii/chat/<seat>/` (20-turn log, same as chat).
- **Borrowed / market** (`borrowed` or `kind: market`): `WorkerAgent` on the
  lender's brief workplace only; tape is `chat/<seat>__lend/`. Never touches the
  private island. Lend is **hire-a-service**, not key sharing.
- **Mojo `assign_seat`** (only when roster non-empty): posts to the file board
  and dispatches `run_seat_ticket` — never inline-runs the seat pass. `[$]`
  never gains `assign_seat`.

`/seat run` posts a house ticket (`job=explore`) and drains through SeatRunner.

## Farm MUC and grokbot@

The farm **jobs room** (when `jobs.muc` is set) is members-only trust — **not
OMEMO**. House 1:1 (Face, rider) stays OMEMO. Do not treat the work room as
e2e.

**grokbot@** was a test liaison and is **retired** on the throne side. It is
not a seat and not required for house-team.

## Seat addresses and lending

A seat can have its own address (`/seat jid <name>`): the daemon speaks as it,
its presence says free, busy or benched (`/seat bench`), and its receipts name
the brain that served each job. See `/describe jid`.

The address alone does not let the seat answer your phone: its **lane** does.
`/seat lane on <name>` opens it, asking for a human at the desk and the typed
phrase `lane <name>`; `--cap N` sets the lane's daily spend cap in dollars.
With the lane closed, a DM to the seat gets one line back naming that command
and nothing runs. `/seat lane off <name>` closes it. `xlii seat qr <name>`
(or Remote & phone → Seat contacts in the face) shows the contact QR to scan.
A lane and lending change only through their own commands, never through
`/seat edit`. (proposals/seat-lanes.md)

`/seat lend on <name>` offers a read seat to your other machines' job room:
it asks for a human at the desk and the typed phrase `lend <name>`, and
only a read-hire worker seat can be lent. The machine's offer in the room
then lists it (its name, job and hire, nothing else), and lists nothing while
the machine is benched or the house is DARK. `/seat lend off <name>` takes it
back. Asking for a seat another of your machines lends (Mojo, `/seat run`)
posts a lend ask to the job room instead of running anything here; the
machine that lends the seat claims it while it is live and the result comes
back on the board. Only the room's owner (your throne) can post one. A lent
seat with its own address joins the job room as itself: your throne makes the
address a room member, and the seat claims and answers under its own name,
accepted only because your machine's offer lists it.

## The coding router (a conductor seat)

A conductor seat (sarah) hands work to agent CLIs with `delegate_harness`. The
coding router lets that work run across every coding subscription and API key you
hold: each step goes to a lane you are signed in to, and when one runs out the
step moves to the next. Off by default; while it is off, the conductor works
exactly as before.

**A harness's own tools are not mediated by xlii.** In agent mode a harness runs
its tools auto-approved: no shell gate, write gate or seat guard sees what it
does. So `delegate_harness` agent mode (an edit or tests step, router on or off)
is refused for a seat hired `read`, in a mode or turn whose writes are limited,
on a house ticket (a seat run), and on any run with no owner present. Ask and
plan still run, and under those limits they refuse any write the harness asks for.

`/seat edit sarah --router on` switches it on (only a conductor seat takes it). The
first switch-on lists the agent CLIs found on this machine as its lanes, the ones
your onboarding subscriptions named first; an API lane is never added for you.
`--router off` switches it off and keeps the settings. `/seat show sarah` shows the
mode, the cap, and each lane: signed in, ready (found; its login cannot be told),
cooling until hh:mm, signed out, or missing.

The settings live in config.json's `coding_router` section and are set with the same
command:

| Flag | What it sets |
| --- | --- |
| `--router-mode availability\|auto\|fine-tune` | **availability**: the first usable lane in your order. **auto**: the lane with the best record on that kind of step, then your order. **fine-tune**: your prefer rows first, auto for kinds with no row. |
| `--router-lanes pool,cursor,claude,codex,api:anthropic` | The lanes, in order: agent CLIs (`cursor`, `claude`, `codex`, `gemini`, `grok`, `agy`, `meta-muse`, `kimi`), `api:<gig provider>`, or `pool` (xlii's own worker on your xAI keys). |
| `--router-prefer "tests=codex;plan=api:anthropic"` | Prefer rows, kind → lanes (`tests=` removes a row). Kinds: plan, edit, tests, review, or one you name. |
| `--router-cap 3.00` / `off` | Dollars a day on the API lanes' keys and the pool (the lanes, and the conductor's own turns on a row with the same key); past it no API lane and no pool worker runs. |
| `--router-ask on\|off` | Ask before each API lane runs (past the cap too). `/yolo` skips the ask only while under the cap. A background ticket is not asked: the API lane is skipped and the receipt says why. |
| `--router-clear codex` / `all` | Take a lane off the cool-down table now. |

**Steps.** With the router on, the conductor names a kind for each step and the
router picks the lane; a lane is kept for its whole step. A plan step runs read-only
and a review reads; an edit or test step edits the tree. An API lane (`api:<gig>`)
is one plain call to that gig's brain with the task and the tree's diff: it answers
plan and review steps in text and never takes a step that edits.

**The pool lane.** `pool` runs one of xlii's own workers on an xAI key from your
`keys[]`, on the config's worker model, in the step's work tree. On an edit or test
step it is a writer: it writes files inside the work tree and its shell goes through
the same gates as any seat's. Because xlii checks every tool call it makes, it needs
no harness grant: on a background ticket an agent CLI lane edits only under your
grant, and the pool edits without one. It stops where the turn may not write (a
read hire, read-only mode, a path-limited turn). Its spend is priced on the brain
ledger and counts toward `--router-cap`.

**Running out.** A lane that answers quota, rate-limited, signed out or could not start cools until
the wait it named (or an hour for quota or signed out, ten minutes when it could not start, two minutes for a throttle)
and is skipped until then; the pane's try-it-now clears it.
The step goes to the next lane with a brief: the ask, the files changed so far, what
is left. Nothing is forecast: subscriptions do not say how much is left.

**Receipts.** Every step's result carries its route and why:
`edit → cursor (preferred) → codex (cursor ran out 14:20)`. A house job's receipt
carries the run's whole route, one step after another. An API lane's spend goes on
the brain ledger (surface `router`), which the daily cap reads.

**Two doors, one file.** Tell sarah how to route ("use Codex for tests from now
on") and she **proposes** the change: the exact `/seat edit sarah --router-…` line
lands on the tape with approve and edit, and a line under it, read by xlii from the
line and your settings, says what changes (`routing: mode: availability →
fine-tune; tests steps: no row → codex`). Nothing changes until you approve it. A
prefer row is read in fine-tune mode, so a row asked for under another mode brings
`--router-mode fine-tune` with it. Or set it yourself on the router pane: `/router`
on the face (or `/panel router`) — the switch, the mode, the lanes in order with
up, down and remove, a lane for each kind of step, and the limits, each saved at
once through the same writer as `/seat edit`. In a terminal `/router` prints the
same card.

**The lanes strip.** While the router is on, the face's status bar carries one quiet
strip: each lane's name with a small mark (filled: signed in · hollow: found ·
a time: cooling until then · struck through: signed out or missing), the lane a
step runs on now lit. Hover a lane for its words; click the strip for the pane. It
is hidden while the router is off.

## Mechanic seat

`xlii seat add mechanic --stock` installs the read-only **mechanic** seat
(ships with `live=False` like every stock seat). It keeps your vehicles,
service log, per-vehicle watch notes, and tapped OBD-II snapshots on its own
desk (`~/.xlii/agents/mechanic/desk/`), and serves two widgets in its Mojo
chat:

- **`dash`** — receives OBD-II snapshots and log batches only when you tap
  Send on the phone, logged by code with zero model turns.
- **`garage`** — read-only view of vehicles, snapshots, service history,
  watch rules, plain-word OBD-II trouble code lookups (`P0xxx`, bank and
  sensor position), and a quick status summary.

Mechanic is **strictly read-only** (it never clears codes or sends commands
to a car), **log-first** (watch rules surface in chat and summaries, never as
driving alerts), and keeps raw VINs, speeds, trips, and GPS coordinates out
of its desk, digests, and prompts. Plain messages in its chat talk live about
the snapshots and service log.

## Not yet

Deal rooms with other people's machines, `market.open` and Bot Studio wait
for later briefs.

## See also

- `/howto gigwork` — foreign brains on the gig axis (seats may bind a gig).
- `/howto sessions-projects` — desks, projects, `/status`.
- `proposals/house-team.md` — full design (proposal).
