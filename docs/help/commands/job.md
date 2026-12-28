# job (CLI)

Named **advisory** farm jobs. The throne posts an ad; a node that *offers*
that name claims it, runs a read-only `explore` worker, and writes text
back. Not a guest shell. Not a clone. Not sitting.

```
xlii job post --job explore --task "…" [--context FILE|-] [--accept …]
xlii job post --job explore --task "…" --project my-project
xlii job post --kind market --job explore --task "…"
xlii job ls
xlii job show <id>
xlii job result <id>
xlii job watch [--once] [--poll 2]
xlii job cancel <id>
xlii job bench <node> [--until …]
xlii job evict <node>
xlii job accept <id> --fp <fingerprint>
xlii job invite <fp> [--venue host]
xlii job close-deal <room>
xlii job run-due [--id d-<id>]
xlii job runner [--every 60] [--grace 20]
xlii job runner install [--user] [--force]
xlii job runner uninstall
xlii job runner status
xlii job approve d-<id> [--request r-<id>] [--no-run]
xlii job deny d-<id> [--request r-<id>] [--no-run] [reason …]
```

Node permit lives in `config.json`:

```json
"jobs": {
  "offers": ["explore"],
  "gig": "kimi",
  "node": "kimi-laptop",
  "muc": "jobs@conference.home.example",
  "allowance": { "usd_left": 5.0, "per_iter_est": 0.05 },
  "specialty": "Python code review, terse",
  "skills": ["review"],
  "startup_ad": { "job": "explore", "task": "nightly wiki-drift sweep" },
  "projects": { "my-project": "/home/you/my-project" }
}
```

Empty `offers` = this box never picks up. `bash` / `lab` / harness names
are never offerable. Overlay (Tailscale) is optional.

`jobs.muc` is the room. Not OMEMO — members-only on the hub. The node
daemon joins it on connect (same JID as `xlii daemon`). File board
`~/.xlii/jobs/` is the local mirror.

Workplace `brief` (default) is the ad itself. `local-project` needs a
checkout the human already put on the node. House ads may carry
`--context`; market ads may not.

## Durable task runs (J0)

`/tasks --durable <name>` posts a task run as a durable record at
`~/.config/xlii/jobs/runs/d-<id>.json` (not a board ticket: it never leaves
this box). `xlii job ls` lists these under `durable` before the board rows;
`xlii job show d-<id>` prints the record (state, step, attempts, requeues,
lease, history, log path); `xlii job cancel d-<id>` cancels a queued run at
once and stops a running one at its next checkpoint.

`xlii job run-due [--id d-<id>]` is the runner. It removes finished records
older than 30 days, requeues every `running` record whose lease has expired
**at the step it was in**, then claims queued records one at a time and runs
their steps headless. A runner renews its lease (5 minutes) from a heartbeat
and at every step; one that was superseded stops before writing. The step
that was in flight when a runner died runs again (at-least-once) unless it is
`once = true` (`/describe tasks`). A gate that would prompt waits on you
(below). `/tasks --durable` starts a runner for you; its output goes to
`~/.config/xlii/jobs/runs/d-<id>.log`.

A step with `retry` that asks to be tried later (`/describe tasks`) moves its
job to **waiting**. Its row in `xlii job ls`, `jobs://` and `xlii job show`
reads `waiting until <time> because <class> (retry n)`; the history notes
each retry and its last error line. `run-due` queues a waiting job again once
its time has passed and runs the waiting step, not the ones before it.
`xlii job cancel` cancels a waiting job at once.

Each step runs in its own process group, recorded in the lease. Before a
runner requeues a job whose runner died on this machine, it stops that group,
so the step's group never runs twice at once. A process a step starts in a
new session (`setsid`, a double fork, a daemonizing tool) leaves the group:
`xlii job runner` adopts such orphans (it is a child subreaper) and stops them
when it stops, and under its systemd unit systemd stops what is left of the
unit's control group before it restarts a runner that died (systemd.kill(5);
not exercised by the tests). A face or daemon runner,
or a foreground `xlii job runner` killed with `kill -9`, leaves them running,
and the next attempt of that step can then overlap them. A live runner on this machine keeps its
lease past the wall-clock expiry (a suspended laptop is not a dead runner).

## The runner and the reboot (J2)

Durable jobs are run by **passes**: one pass prunes, requeues expired leases,
wakes waiting jobs whose time has come, then runs queued jobs one at a time.
Three runners make one a minute — an open face (its idle pass), the XMPP
daemon (its tick) and `xlii job runner` — each on its own thread, never on an
event loop. A pass holds a lock on `~/.config/xlii/jobs/runs/.pass.lock`; a
runner that finds it held skips its turn instead of waiting, so exactly one
pass runs at a time on a config dir. `xlii job run-due` takes the same lock;
`run-due --id` (what `/tasks --durable` starts for the job it just posted)
does not — the lease fences that one job. The face, the daemon and the
runner skip their pass while the house is DARK; `run-due` by hand does not.

`xlii job runner` is a headless foreground loop: a pass at start, then one
every `--every` seconds (60). It runs durable jobs and nothing else — no watch
tick (that would fetch and spend around the clock) and no XMPP. It logs one
line per pass that did something to stderr; every runner also writes each
job's progress to that job's own log, `~/.config/xlii/jobs/runs/d-<id>.log`.
On SIGTERM or SIGINT it claims nothing more and starts no new step or split
branch; the step that is running gets `--grace` seconds (20) to finish —
then its result is kept and the job is queued again at the next step — and
after that its process groups are stopped (SIGTERM, then SIGKILL) and the
job is queued again **at that step**, with no lease, so the next runner
takes it at once. A step whose own process handles that SIGTERM and exits 0
keeps its result (`exec` the script, or a wrapper shell dies of the signal
first). Any other step that fails while the runner is stopping is not
recorded; it runs again. `once = true` keeps its J0 rule: a once step stopped
mid-run fails by name on the next runner instead of running twice. If the
house goes DARK during a pass, the job running finishes and no other is
claimed. Closing the face, or SIGTERM to the XMPP daemon, stops their pass
the same way and waits for it (the grace plus 10 s) before the process goes.

`xlii job runner install --user` makes the runner survive a reboot. Nothing
installs itself.

- **Linux** — checks that a systemd user manager answers
  (`systemctl --user show-environment`; nothing is written when it does not),
  then writes `~/.config/systemd/user/xlii-runner.service` (under
  `$XDG_CONFIG_HOME`): `ExecStart=<this python> -m xlii job runner`, the
  config dir (`XLII_CONFIG_DIR`, made absolute) and your current `PATH`
  pinned with `Environment=` lines (a value with a line break is refused), `Restart=always`, `RestartSec=10`, `KillMode=mixed`
  (only the runner gets SIGTERM; it stops its own steps), `WantedBy=default.target`.
  Then `systemctl --user daemon-reload` and `enable --now` (and `try-restart`
  when `--force` rewrote a running unit); if one fails, the unit is put back
  as it was, or removed. A user unit runs
  while you are logged in; to run with no login session (after a reboot,
  before you log in) run `loginctl enable-linger $USER` once — install prints
  this and never runs it.
- **macOS** — writes `~/Library/LaunchAgents/work.xlii.runner.plist`
  (`RunAtLoad`, `KeepAlive`, its log at `~/.config/xlii/jobs/runs/runner.log`)
  and runs `launchctl bootstrap gui/<uid>`.
- Anything else is refused by name; run `xlii job runner` under your own
  supervisor.

Install refuses to overwrite a unit that differs from what it would write
(an edit of yours, or a PATH that changed) and prints the diff; `--force`
rewrites it. `uninstall` runs `disable --now` (or `launchctl bootout`),
waiting up to the grace plus 40 s for the runner to stop, removes the file
and reloads. `status` says whether the unit is installed and whether it
still matches (or only its PATH moved — `install --force` re-pins it),
whether it is active, whether linger is on, and the last pass any runner
made (`~/.config/xlii/jobs/runs/.runner.json`). The launchd agent's
`runner.log` is cut to its last 1 MB each time the runner starts.

The runner's unit is `xlii-runner.service`, not the daemon's
(`xlii-daemon.service` / `xlii.service`): `/kill` masks the daemon's unit
and never touches the runner, and the runner does not need the daemon.

**Keys under the unit.** The unit sees no login shell: nothing exported in
your shell profile reaches it, only the unit's `Environment=` lines and the
user manager's own environment. Durable jobs run shell and split steps for
now, so a key is rarely needed. Keys written into `config.json` are read as
usual. A vault-backed key (and every plugin secret) needs the vault's master
key, found env → OS keyring → key file: `XLII_VAULT_KEY` is not in the unit;
the OS keyring (Secret Service) is usually locked or absent with no login
session, and its lookup gives up after 2 s; the key file
`~/.config/xlii/.vault-key` works whenever it exists. A vault whose master
key lives only in the keyring cannot be opened by a runner with no login.
`xlii job runner install` says which case you are in.

Durable jobs assume **one machine per config dir**. The lease names a host,
a boot and a pid; two machines with the same hostname sharing one config dir,
or a container with its own pid namespace, can read each other's leases as
their own. Do not share `~/.config/xlii/jobs/runs/` between machines.

## Waiting on you (J3)

A durable job never prompts and never denies on its own. When a step reaches
the shell gate — a command classified network or system, or one the gate
cannot classify — nothing of the step runs: the job goes **waiting** with reason `owner` and records what it
asks — the step, the command exactly as it runs, the gate's reason and a
request id (`r-…`). A secret may be hidden only inside a plain word with no
shell metacharacter (`--token [redacted]`, `--api-key=[redacted]`); a word like
`--api-key=x;touch${IFS}PWNED` is shown whole, and a command that cannot be
shown faithfully fails by name instead of asking. Control characters (a
carriage return, an escape sequence, bidi and zero-width marks) are shown as
`␍ ␛ ⟪U+202E⟫` everywhere the ask appears. It shows as a
**waiting on you** row: first in `jobs://` and `/jobs`, under its line in
`xlii job ls`, a "## waiting on you" section in `xlii job show`, and a tape row
in an open face with **approve** and **deny** buttons that send the same
`/jobs` line you could type.

- `xlii job approve d-<id>` (or `/jobs approve d-<id>`) records your yes, bound
  to that step and the sha256 of that exact command, queues the job at the same
  step and starts a runner for it (`--no-run` leaves it for the next pass). The
  step runs from its start: the gate is met again and passes on the recorded
  yes. A different command at that step asks again. `--request r-<id>` refuses
  if the open request is not that one.
- `xlii job deny d-<id> [reason]` (or `/jobs deny …`) fails the job by name:
  `the owner denied: <command> — <reason>`.
- In a split, each branch is gated on its own: the branch that needs you waits
  alone while the others run and are recorded as finished; approving it runs
  that branch, never the finished ones again.
- Only you answer. An agent's bash (Mojo's or a seat's) that runs
  `xlii job approve|deny` in any spelling, or names
  `~/.config/xlii/jobs/runs/`, is refused before it runs. An approve or deny is
  refused inside a durable step (`XLII_JOB_ID`), from an agent's bash or an
  agent harness — codex, claude, grok, cursor, any ACP agent (`XLII_AGENT`) —
  from a seat's instrument (`XLII_SEAT`), a task step or a background job
  thread. An approval counts only with its record: the ask it answers and your
  answer, both in the job's history; a hand-written approval is ignored.
- What this is: a consent step for honest work, not a sandbox. Everything runs
  as your Unix user; a seat with a write hire, or a durable step you wrote, can
  already run anything and could do the gated thing without asking. The
  boundary is the hire: a read-hire seat has no shell.
- In the face, a row settles only when the answer comes back (a refusal is
  shown and the buttons stay). A remote glass or phone sitting sees the row
  without buttons and cannot answer; a preview grant does not see it.
- When a step's own process ends, whatever it started in its process group
  ends with it (SIGTERM, then SIGKILL; under `xlii job runner` also what left
  the group). A durable step cannot leave a server or a watcher running.
- `xlii job approve` prints the request, step and command it approved. Without
  `--request` it refuses when a split holds more than one branch for you.
- A job waits until you answer. `"jobs": {"owner_wait": "48h"}` in
  `config.json` gives jobs posted after it a cap: past it the job fails by
  name ("waited 48h on the owner; not approved: …"). The time a job waits on
  you never counts against a step's retry `for`.
- Session background jobs (`/tasks --background`) keep failing a gate closed;
  only durable jobs wait.

The record also carries **progress** (`done/total`, where a split counts each
of its branches, so a fan-out moves as branches finish), `last` (the last
output line), and **spend**: a step that runs `xlii ask` (or anything that
writes the brain ledger) inherits `XLII_JOB_ID`, its ledger lines carry
`job`, and `xlii job show` / `jobs://` sum them ("none recorded" until a step
spends through a brain).

**House tickets.** A claim on the file board records its claimant (host, pid
and its start time, boot) the way a durable job's lease does. Each runner pass
returns stale **house** tickets in `claimed/` to `open/` on the configured
board (`jobs.board`): a claimant gone from this machine, or a claim from before
this boot, at the next pass (a minute — inside one 5-minute lease); a claim
from another host, or one written before claims carried a claimant, after its
`claim_ttl_s`. A claimant that is alive keeps its claim however long it runs.
`xlii job watch` applies the same rule to every ticket before each pick.

## Teamwork trees — seat, owner and wait steps (J5)

A durable task can hand work to a seat, ask you yes or no, and park while
something outside finishes (`/describe tasks` has the TOML).

- **An owner step** asks you a question about a text it shows verbatim (line
  breaks kept, control characters made visible). It waits like a gate — the
  same "waiting on you" row, `jobs://`, `/jobs`, `xlii job show` ("step check
  asks you:" with the shown text) and a face row with **yes** and **no**.
  `/jobs` and `xlii job ls` print the text under the question (20 lines or
  2000 characters, then "N more lines — jobs://d-…", where the whole text is). `xlii
  job approve` (or `/jobs approve`) is yes. `xlii job deny` (or `/jobs deny`)
  is no — **an answer, not a failure**: the job is queued at that step and a
  runner started (`--no-run` leaves it for the next pass), and the step takes
  its `no` edge; with no `no` edge the job ends by name ("the owner said no:
  <question>"). Your answer is bound to the question, the shown text and the
  loop pass: a new draft asks again. Only you answer, as for any ask.
- **A seat step** runs as a house ticket on that seat in its own process
  (`xlii seat run <seat> --json --stdin`), its process group recorded and
  stopped like any step's. Its spend is the job's (`- spend:`). A seat whose
  brain has no key here (the runner's unit cannot open the vault — see `xlii
  job runner status`) waits on `auth`.
- **A wait step** looks at an observe-class instrument action between runner
  passes: the job is `waiting` because `poll` ("waiting until … because poll:
  /play … (look 3; last answer '…')"), holds no thread and no lock, and
  survives a reboot under `xlii job runner`. Past its `for` it fails by name:
  "waited 6h for /play …: last answer '…'".
- **A seat's words are marked untrusted** on the record: a later command that
  reads them asks you every time (the ask says "reads seat scribe's words
  (untrusted)"), and one that pastes them `:raw` fails by name.
- **A loop** (`[[edge]] … max = N`) is counted on the record (`- loops:` in
  `xlii job show`, per entry of an enclosing loop); the next time past `N`
  fails the job by name ("looped
  check→draft 2 times; the last branch was 'no'"). A gated command inside a
  loop asks you again on every pass, even when it is the same command.
- `xlii job show` lists the step outputs a later step reads
  (`{{steps.<id>.output}}`) under "## step outputs".

## Authority (C1)

Ops that steer the board — post (`ad`), `cancel`, `bench` — are honored
only from a MUC occupant whose affiliation is **owner** (the throne).
JSON `by` / `from` / `posted_by` are informational. A compromised node
cannot hire the fleet or cancel its neighbors. An occupant is only ever
a resource *of the room* — `someone@else/throne` is not the throne. On
join, history from a departed owner is vouched by the real JID the
service put on the stanza (XEP-0033 `ofrom`, or the `muc#user` item a
MAM-backed non-anonymous room appends) matched against the room's
owner affiliation list — not by the nick, which is reusable. If the list
cannot be fetched (`forbidden` unless the room is members-only and
non-anonymous), departed senders fail closed.

## Cancel rungs (C2)

| Rung | Verb | What it is |
|------|------|------------|
| 1 | `xlii job cancel <id>` | Withdraw the ticket. A running node aborts within one iteration. **Cooperative.** |
| 2 | `xlii job bench <node>` | Flip that node pickup → observe. Daemon stays up. **Cooperative.** |
| 3 | `xlii job evict <node>` | XEP-0045 membership revoke + kick. **Enforced** (Prosody). Not a room JSON op. |
| 4 | `kill` | The process. Unchanged. |

A hostile node can ignore cancel and bench. That is why evict exists and
is the only rung documented as enforced. Evict needs MUC owner
affiliation; it fails clearly if `jobs.muc` is empty or the extra
`xlii[daemon]` is missing.

## Beacon (C3)

A node posts `{op: offer, node, offers, gig, busy, allowance, specialty?,
skills?}` on join and whenever offers / busy / allowance change.
`allowance` mirrors the ad's `budget` vocabulary: `usd_left`,
`per_iter_est`. Match is a comparison (`ad.max_usd ≤ node.usd_left`),
not an auction. `specialty` is one free-text line; `skills` is a list of
skill *names* the bench carries — a description, not tool access.

## Pools (C4)

Pools are rooms. Nothing else hides anything. A ticket in a room this
node is not in is **absent**, not labelled hidden. The throne sits in
the rooms it creates.

## Pane (C5)

`jobs://` is the session's background-job chip (the `[jobs N]` strip),
plus durable task runs (`jobs://d-<id>`), which list with or without a
session: newest first, in every state (queued · running · waiting on you ·
waiting · done · failed · cancelled). A failed job shows its error line; one
waiting on you is the "waiting on you" row at the top, and the jobs pane
offers **Approve** / **Deny** on it (**Yes** / **No** for an owner step's
question), seeding the same `/jobs approve|deny` line. An open face jobs
pane follows the records within a few seconds.
The classifieds board is **`farm://`**: ads on the front (pool · state ·
poster · budget · claimant · age), node beacons on the flip (pool ·
offers · gig · allowance · busy/benched). The page is read-only;
throne-only buttons seed `xlii job cancel|bench|evict|post` for
review-before-run. Non-owner panes have no control buttons.

## Posters (C6, C7)

`dispatch_subagent(where=pool)` publishes an ad instead of hiring a
local worker. The `post_job` door is the same from talk. A remote post
**always confirms**; the prompt names the pool and the budget.
`auto_deny` writes no ad.

Scheduled poster: `jobs.startup_ad` fires at most once per calendar day
when the daemon joins the room (stamp `~/.xlii/jobs/startup-ad.day`).
Workers stay residents; the cron sits on the poster. `xlii pr watch`
stays an inbox producer.

## Market (M1–M9, stub)

`--kind market` is a different ticket class, never a guest in the house
pool. Agreement and payment happen **before** the door. xlii never
custodies value.

- Refused at post and at claim: `context`, `stage`, `lab`, write-shaped
  names, `local-project` workplace.
- Foreign results land in `~/.xlii/jobs/quarantine/` and are never
  auto-fused into Mojo's ambient. A market result is local only when
  this node ran the ticket itself; anything read from the room — even
  under our own nick, nicks are reusable — is foreign. Occupant nick
  must match `result.node` (same for `offer` and `claim`); unsigned
  JSON is not identity. Unknown results (no trusted ad) are dropped,
  never written to `done/`; a ticket already in `done/` is never
  rewritten. `xlii job accept <id> --fp <fp>` bumps accepted-count for
  that fingerprint and closes the deal room recorded for that answer.
- `xlii job invite <fp>` opens a two-party deal room (XEP-0045) after
  terms exist off-venue. A deal stays open until its answer is accepted,
  `xlii job close-deal <room>` closes it by hand, or its time limit
  (7 days by default) expires — after any of them the daemon's deal door
  shuts to that house for that room.
- `xlii job watch` seals nothing (and says so) while a daemon holds the
  encryption store lock (`<state_file>.lock`), preventing two programs
  from overwriting the same OMEMO ratchet state.
- `market://` is a read-only offers wall of beacons + rep. Never
  tickets, never a negotiation surface.

Reputation is accepted / disputed / abandoned per OMEMO fingerprint.
Fingerprints are cheap; the wall is a phone book, not a trust oracle.
