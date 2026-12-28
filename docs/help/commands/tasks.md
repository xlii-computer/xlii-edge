# /tasks

Pipe an ordered list of steps and thread their output through one another. Each
step is a **shell command**, an **agent prompt**, or a **slash command**, and
each step's text output — the *carry* — flows into the next. If `/loop` is *one
goal churned to green*, `/tasks` is *many steps piped to a result*: "do A, feed
its output to B, then hand both to C." The order is deterministic and
user-authored — the agent is a participant in the pipe, not the orchestrator of
it.

Available in the **code** and **chat** REPLs.

## What and why

The shell already pipes programs (`cmd1 | cmd2`); `/tasks` pipes **programs,
prompts, and slash commands** through one another with the agent in the loop.
Steps are separated by the **fat pipe** `|>` (distinct from shell `|`, so a step
may itself contain a normal shell pipe). A step's type is inferred from its
leading prefix:

| Prefix | Kind | Body is | Carry injection |
| --- | --- | --- | --- |
| `?` | agent | a prompt for the live session | appended under a `--- piped input ---` fence (or via `{{prev}}`) |
| `/` | slash | a full `/<command> …` line | substituted raw at `{{prev}}` |
| _(none)_ | shell | a command line | piped to **stdin**, and substituted **shell-quoted** at `{{prev}}` |

Reference the prior carry explicitly with `{{prev}}` (shell-quoted in shell
steps, raw elsewhere) or `{{prev:raw}}` (always verbatim, word-splitting). Agent
and shell steps that omit the token still receive the carry automatically. The
full carry is always persisted and returned; only the copy injected into the
*next* step is trimmed to a budget (default 20k chars).

## Usage

```
/tasks run '<cmd> |> ?prompt |> /slash' [--dry-run] [--yes] [--keep-going] [--from FILE]
/tasks run <saved-name> [flags]   # a bare word loads .xlii/tasks/<name>.toml
/tasks '<cmd> |> ?prompt'          # bare form — the `run` verb is optional
/tasks --durable <name> [args] [--yes]   # post as a durable job (see below)
```

Subcommands for saved pipelines and run state:

```
/tasks list            # saved pipelines in .xlii/tasks/
/tasks show <name>     # render a saved pipeline's plan + last-run state
/tasks new <name> [--from "<description>"]   # scaffold (or agent-draft) a .toml
/tasks new <name> --shape linear|params|verdict|rc|split
/tasks new <name> --clone <stock>            # copy git-triage / tests-guard / …
/tasks edit <name>     # open the .toml in $EDITOR
/tasks resume          # continue the last interrupted pipeline
/tasks status          # where the latest run stands
/tasks cancel          # mark the active run cancelled
```

Flags on `run`:

- `--dry-run` — validate and print the plan; execute nothing.
- `--yes` — skip the per-step confirmation for shell/slash steps.
- `--keep-going` — carry on past a failing step (tagging its stderr onto the carry).
- `--from FILE` — seed the initial carry from a file's contents.
- `--durable` — post the run as a durable job instead of running it here (below).

## Examples

Summarize what changed, with the agent reading the diff off the pipe:

```
/tasks run 'git diff --stat |> ?summarize these changes in one line'
```

Preview a three-stage pipe without running it, then hand the result to a slash command:

```
/tasks run 'pytest -q |> ?triage the failures |> /doc add notes {{prev}}' --dry-run
```

Save a pipeline and run it by name (resume picks up where a failure stopped):

```
/tasks new nightly
/tasks edit nightly
/tasks run nightly --keep-going
```

Audit with a bundled skill and a saved recipe (each attaches its skill as its
first step):

```
/tasks run evidence-investigate question='Which retry paths can duplicate a send?'
/tasks run ci-workflow-audit question='Can changed-path scope skip required tests?'
/tasks run ci-focused-test-audit target=tests/test_retry.py question='Does this test prove duplicate sends are refused?'
```

`evidence-investigate` is a read-only, parameterized investigation with a final
question ledger; add `scope=FOLDER` to bound it (default `.`). `ci-workflow-audit`
traces CI and test configuration without executing tests. `ci-focused-test-audit`
executes only its required pytest `target`, then uses a Task+ shell-exit gate to
skip the green note on failure and audit what the result actually proves. None
edits files or performs mutation testing; clone one with `/tasks new NAME
--clone <stock>` to adapt it.

## Durable runs — `--durable` and `once`

`/tasks --durable <name> [args]` (or `/tasks run --durable …`) posts the run as a
**durable job**: a record at `~/.config/xlii/jobs/runs/d-<id>.json` with the
task, its cursor, a state and a lease, and a detached runner that works it. The
job outlives the session. If the runner dies mid-step (`kill -9`, a crash), its
lease expires and the next `xlii job run-due` requeues the job **at the step it
was in** — finished steps do not run again. Watch it with `xlii job show d-<id>`,
`xlii job ls`, or `jobs://`; stop it with `xlii job cancel d-<id>`.

- Needs a project. A durable task runs shell, split, seat, owner, wait and
  each steps, and one-action `/play` lines (below); agent steps and other
  slash steps need a session and are refused.
- Steps run headless. Without `--yes` the plan is shown and you confirm once,
  up front. A step the shell gate still stops (network, system) waits on you:
  nothing of it runs until `xlii job approve d-<id>` (or the face's approve
  button, or `/jobs approve`); `xlii job deny` fails the job by name
  (`/describe job`).
- Nothing a durable step starts outlives it: when the step's own process
  exits, its process group is stopped (`cmd &` and `nohup` children included).
- The step that was in flight runs again after a requeue (at-least-once). Make
  it idempotent, or mark it `once = true`:

```toml
[[step]]
id = "send"
run = "scripts/post-release.sh"
once = true
```

A `once` step records its output when it finishes; a resumed run reuses that
output and skips the step. A `once` step that started and recorded nothing fails
by name rather than running twice. `once` is not valid on a split step or on a
step that routes by verdict. `/tasks show` marks it `(once)`.

### Try later — `retry`, exit 75, `xlii: retry`

A step that hits a wall it can wait out (a provider quota, a throttle, a flaky
network) says so, and a durable job waits instead of failing:

```toml
[[step]]
id = "audit"
run = "python scripts/audit.py --area {{item}}"
retry = { on = ["quota", "throttled", "transient"], every = "20m", for = "24h" }
```

A shell step asks to be tried later in one of two ways:

- exit `75` (`EX_TEMPFAIL`) — class `transient`;
- a last output line `xlii: retry <seconds> <class>` — class `quota`,
  `throttled`, `transient` or `auth`, and wait at least `<seconds>` (`0` or `-`
  for no minimum; at most a week). The last line of stdout is read first, then
  the last line of stderr. The line wins over the exit code.

Anything else is a hard failure and never waits. When the class is in `on`, the
job goes **waiting** until `every` or the step's own `<seconds>`, whichever is
later, then runs **that step again** — earlier steps do not. The waits are
capped by `for`, counted from the step's first failure: no wait ends past it,
and once it is reached the step fails by name: `waited 24h on quota; last
error: …`. In a `split`, each branch is recorded as it finishes; those keep
their output and only the failed branches run again (set `retry` on the branch
steps, not on the split). A `once` step that asks to be tried later has not
spent its once: **it runs again**, so make it idempotent up to the point where
it signals.

All three keys are required. `/tasks show` marks the step
`(retry quota,throttled every 20m for 24h)`. Outside `--durable` the step fails
as before and the error says `retry needs --durable`. A waiting job is picked
up by the next runner pass after its time: an open face, the XMPP daemon, or
`xlii job runner` (which `xlii job runner install` keeps running across
reboots) each make one a minute; `xlii job run-due` makes one by hand
(`/describe job`).

### Teamwork trees — seat, owner and wait steps, bounded loops

Four pieces let one durable task be a small team: a seat does the work, you
say yes or no, the job parks while something outside finishes, and a `no` can
send the work back a counted number of times. _Stock: `teamwork-demo` (all
four), `fetch-for`, `fetch-for-soulseek` and `fetch-for-youtube` (a seat step
at the end), `yt-study` (seat steps, your yes to an optional check, then your
yes), `morning-brief` (two looks, then two seats), `audio-brief` (a seat
step, your yes, then a paid line)._

A `/play` look whose answer is strangers' words (`untrusted_output`: mail, a
calendar, a transcript) is marked as theirs in `/tasks run` and in a durable
job alike: a seat or an agent step that reads it — by
`{{steps.<id>.output}}` or `{{prev}}`, or piped to an agent — gets it inside
the untrusted fence, and a shell or slash step that reads it asks every time,
as one that reads a seat's reply does.

**A seat step** — `seat` beside `ask`. The ask runs as a house ticket on that
seat: its brain, hire, charter, loadout and desk, in its own process (`xlii
seat run <seat> --json --stdin`). The seat receives exactly the ask with its
`{{…}}` filled — no piped input is added (`/tasks show` prints it as written).
Its final reply is the step's output, kept as it is and **marked untrusted**:
a later shell, slash or split step that reads it (`{{steps.<id>.output}}`, or
`{{prev}}` right after) asks you every time — even under `--yes`, even after
you answered an earlier gate — and `{{…:raw}}` of it in a command is refused
by name, never asked; a later seat's ask or a look's line gets it inside the
untrusted fence. Give a seat step `[[edge]]`s and it routes like an agent: its
reply ends with `TASK+ {"branch": "<label>"}` naming an edge, or the run fails
closed. `continue_on_error = true` gives it one try (a failure does not stop
the job, and it does not wait on `auth`); `keep_output = false` keeps its reply
out of the job — the carry and the job's last line stay what fed it. A seat
that is not on the roster, or a traffic
seat (porter's door is your `/play` line), is refused before anything runs;
`seat = "{{param}}"` is checked when the task is posted. Without a `retry` of
its own a seat step waits on `auth` (every 10m, for 24h) when its brain has
no key on this machine.

```toml
[[step]]
id = "draft"
seat = "scribe"
ask = "Write a one-line note about {{topic}}. Answer with the line only."
```

**An owner step** — `owner = { ask, show }`. The job waits on you with the
question and the shown text verbatim (`xlii job show`, `/jobs`, the face's
yes / no row). `/jobs approve` is yes, `/jobs deny` is no; the step's output
is `yes` or `no` and its `[[edge]]`s branch on it. A branch with no edge goes
on to the next step — except `no`, which ends the job by name ("the owner said
no: <ask>"). `{{steps.<id>.output}}` reads any earlier step's output.

```toml
[[step]]
id = "check"
owner = { ask = "Is this note right?", show = "{{steps.draft.output}}" }
```

**A wait step** — `wait = { poll, until, every, for }`. `poll` is one
`/play <card> <action> [k=v …]` line naming an **observe** action (an act,
capture or plan action is refused when the task loads; only values may be
`{{…}}`, and a value stays one value). The look runs as the house, never
starts a player, and its answer's first word, lowercased, is matched against
`until`; a look that fails answers `xlii-unavailable: <why>` (a reserved
word `until` may name). An action whose answer is strangers' words (mpv's
now-playing, a tag) and GIMP's Script-Fu session cannot be polled. Until a word
matches, the job waits `every` (no thread held) and looks again, for at most
`for`, then fails by name ("waited 6h for /play …: last answer '…'"). The
word is the branch.

```toml
[[step]]
id = "render"
wait = { poll = "/play slopcannon last folder={{folder}}", until = ["finished", "stopped", "failed"], every = "2m", for = "6h" }
```

**A bounded loop** — an `[[edge]]` back to this step or an earlier one needs
`max` (1 to 20); without it the task does not load. `max` counts per entry: a
loop inside another gets its whole `max` again on each pass of the outer one.
The steps it spans run
again on every pass (so none may be `once`), and the next time past `max`
fails the job by name ("looped check→draft 2 times; the last branch was
'no'"). A gated command inside a loop — a spend, an upload — asks you again on
every pass, even when it is the same command.

```toml
[[edge]]
from = "check"
when = { branch = "no" }
to = "draft"
max = 2
```

An owner, wait or seat step's edge that is not a loop is an arm, as for an
agent verdict: the arm runs and the run stops. A shell step has no edges (it
branches with `on_success` / `on_failure`), and `{{steps.<id>.output}}` must
name a step of the task (a step with no output on this pass reads as empty). Owner and wait steps run only in a
durable job (`/tasks --durable`); a seat step also runs in the foreground.

### For each item — the each block

`each = { over, as }` runs a body of steps once per item of a JSON list,
**one item at a time, in order** (a `split` runs branches side by side; an
each block never does, so one item can hand its result to the next). The
body is `[[step.steps]]` under the block, with its own `[[step.edges]]`.
_The shape the film task needs: render, wait, your yes or a reroll, the last
frame._

```toml
[[step]]
id = "scenes"
each = { over = "{{steps.plan.output}}", as = "scene", collect = "frame" }

  [[step.steps]]
  id = "render"
  slash = "/play <card> <start> prompt={{scene.prompt}} refs={{each.prev.frame.output}}"

  [[step.steps]]
  id = "wait"
  wait = { poll = "/play <card> <status> id={{steps.render.output}}", until = ["done", "failed"], every = "1m", for = "2h" }

  [[step.steps]]
  id = "take"
  owner = { ask = "Scene {{scene.index}} of {{scene.count}}: keep this take?", show = "{{steps.wait.output}}" }

  [[step.steps]]
  id = "frame"
  run = "<pull the last frame of the take; print its path>"

  [[step.edges]]
  from = "take"
  when = { branch = "no" }
  to = "render"
  max = 3
```

(`<card>`, `<start>`, `<status>` and the `run` line are placeholders, not a
real card.)

- **`over`** — where the list comes from, fixed when the block starts (a
  resumed job runs the same items: a list from a file is kept on the job; one
  read from the job — a step's output, the carry, a param — is read again and
  must be the same, or the job fails by name). Either source is at most 1 MB
  and nests at most 64 levels deep:
  - one `{{name}}` holding JSON: `{{steps.<id>.output}}`, `{{prev}}`, a
    `{{param}}`, or a field of an enclosing item (`{{scene.shots}}`);
  - or a path relative to the task's folder (where its shell steps run) to a
    JSON file: `over = "film/{{name}}/scenes.json"`. Only a `{{param}}` may
    fill it; an absolute path or `..` is refused, and so is a path whose
    folder leaves the task's folder once filled. The file is opened once and
    never through a symlink.
  - The JSON is a list, or an object whose list `field` names:
    `each = { over = "film/scenes.json", field = "scenes", as = "scene" }`.
  - **`sha`** pins the list: `sha = "{{steps.<id>.output}}"` names a step
    that checked the list and answered its sha256; a list that changed since
    fails the block by name ("… changed since it was checked") before any
    item runs. A seat can write files the task reads — pin what matters.
- **`as`** — the item's name in the body: `{{scene}}` (the item; an object or
  a number as JSON), `{{scene.<field>}}` (a key of an object item),
  `{{scene.index}}` (1-based) and `{{scene.count}}`. A field the body names
  that an item lacks fails that item by name; nothing is filled in empty.
- **`{{each.prev.<id>.output}}`** — the last finished item's output of body
  step `<id>`, its closing newline dropped; empty for the first item. That is
  the chain: each scene starts from the last frame of the one before. An item
  that failed (a step, or a missing field) leaves it as it was: the next item
  reads the last good one.
- **The body** may hold shell, seat, owner, wait and slash steps and loops
  with `max`; not `split` or `once`. Its named step ids are unique across
  the task (an unnamed step's id is its number, and the body's own wins
  inside the body). `{{steps.<id>.output}}` in the body reads the item's own
  body step, or a step outside the block. A loop's `max` counts **per item**: every scene gets its own three
  rerolls.
- **Values are data.** An item value fills one token (shell-quoted in a shell
  step, and in a `/play` line too) and never computes. Items keep the taint
  of where the list came from:
  a list a seat wrote, or any list read from a file (whoever wrote it), is a
  stranger's words — a shell or slash step that reads one asks you every time,
  and `{{scene.prompt:raw}}` in a command is refused (as for a seat's reply).
  A wait step's look takes an item's value as it is (one quoted token of a
  pinned observe action — an id, a folder), and its answer is then marked as
  the item's words.
- **Your answers are per item.** An ask inside the body names its item —
  `step scenes.2.render` — and the pass of its loop, so a paid render asks
  you for every scene and every reroll, even when the line is the same.
- **Durable.** The job's cursor is the block, the item and the body step
  (`xlii job show`: `at step scenes.2.take` and `each scenes: item 2 of 12
  (1 done) · body step 3 of 4`; `xlii job ls`: `scenes item 2 of 12`). A
  runner killed mid-item resumes at that item's body step; a finished item
  never runs again.
- **Bounds.** At most 200 items: more fails the job by name before any item
  runs. Each blocks nest at most two deep (a block inside a block's body).
- **A failed item** fails the job by name: `scene 4 of 12: <why>`. With
  `continue_on_error = true` on the block, the failure is recorded and the
  next item runs; the job ends `done` "completed with errors".
- **Output** — a JSON list, one entry per item in order: each item's last
  output, or with `collect = "<body step id>"` that step's output (`null` for
  an item that failed). `{{steps.scenes.output}}` hands it to the next step.

**A `/play` line in any task** takes each `{{…}}` value as one token
(quoted as `/play` reads it): a prompt with spaces stays one value, and a
value never adds a `;` step. A filled line that no longer names the card and
steps it was written with, or that puts a previewed paid step beside another
step, is refused by name, never asked.

`/tasks show` prints the block, its list and its body indented (`2.1`,
`2.2`, …). `/tasks run` refuses a block whose body has owner or wait steps
(post it with `--durable`); a shell or seat body also runs in the foreground.

### A `/play` step in a durable job

The one slash line a durable job runs is a `/play` of one instrument action:

```toml
[[step]]
id = "cuts"
slash = "/play cutlist cuts audio={{track}} output=.xlii/agents/house/film/{{name}}/cuts.json"
```

- **One action, written out.** No `;` (one line, one approval); the card, the
  action and the param names are written out — only values are `{{…}}`, each
  one token. The card must be an `argv` card on this box: a job never starts
  or drives your player (a wait step looks at one) and never opens a program
  for you. A `/play` line in any task file must name a card and actions this
  desk has, or the task does not load. The card may be a param only when that
  param declares an `enum` of cards — the film's `/play {{engine}} start …`
  with `[params.engine] enum = ["grok-video", "gemini-video"]`: each card is
  checked at load as if written out (and they must agree on whether the line
  is your paid line; each enum value must be a card id), and the value you
  post is written into the line when the job is posted, so a job holds only
  written-out cards. A run that was not posted (`/tasks run`) is held to the
  enum when the line is filled. When a job is posted, a `/play` line every
  value of which the task's params fill is checked by its card then (the
  film's `model=` against its `engine=`), not at its step.
- **Free actions play as the house.** An observe or act action that is not a
  plan action runs headless with `XLII_SEAT=house`: the door's seals and the
  card's own rules apply (the cut list stays in the house's own area,
  `.xlii/agents/house/`), and its program is a step like a shell step — its
  own process group, stopped with the runner.
- **A paid action is your line.** A plan action (a render that spends) waits
  on you with the exact filled line and the card's own preview — the price,
  `≈ $0.64 for 8 s` — in `xlii job show`, `/jobs`, `jobs://` and the face's
  row. The line is shown whole: nothing in it is redacted (a value holding one
  of the display's escape marks, `␊` or `⟪`, is refused by name). `/jobs
  approve` plays it once, as your own `/play` would; every each item and every
  reroll asks again. One yes is one send: if the runner stops after the step
  started and before it recorded a result, the job asks you again — "may
  already have been sent", with what the card can see (grok-video lists the
  request records and the intents it wrote before sending) — and never sends
  it twice on its own. `/jobs deny` is an answer: the step takes
  its `no` edge (the only edge a paid line may have), or the job ends "the
  owner said no: <line>". The job counts them: `paid lines (the owner's): 4
  asked · 4 approved (≈ $3.12)`.
- **A stranger's value asks.** A seat's reply or a file's items in the line
  make the step ask you every time — except in a param the card declares
  `data: true` *and* its shipped script declares in its `DATA_PARAMS` (it
  parses the value as data, e.g. the film card reading scribe's scenes; never
  on a paid action). A card can hand a param to its program on stdin
  (`stdin: <param>`) instead of argv.
- **What it keeps.** The step's output is the action's answer — marked as a
  stranger's words when the line took any — or, for a card whose script names
  one value (grok-video: `start` keeps the request id, `last-frame` the
  picture's path), that value.

A loop's `max` may name a param: `max = "{{max_rerolls}}"` (its default, 1 to
20, unless the task is posted with another). _Stock: `film`
(the HOWTO's "Make a film cut to your track")._

## Startup task

Bind a saved pipeline to fire when **this project** opens on **this machine**. The
binding lives in `~/.config/xlii/startup.json` (never in the repo). Default is
prefill — `/tasks run <name>` is typed for you, never run for you.

```
/project startup nightly          # bind (interactive confirm)
/project startup --show           # current binding + hash/missing
/project startup --clear          # unbind
/project startup --off            # mute for this session
/project startup nightly --auto   # auto-run; needs /admin unlock
```

`xlii code --no-startup` skips the ritual this launch. Switch-time re-evaluates
the same guards; `/chat` / `/howto` detour-return does not re-fire. Bind, clear,
mute, fire, and recorded skips write a journal note when Project Shadow is
recording (fail-soft if the journal is off). The bound task shows a `startup`
badge in the Tasks pane, `tasks://`, and `/tasks list`.

## Task+ — parameters, branching, parallelism

A **saved** pipeline (a `.toml`, not an inline `|>` string) can do more than run
straight through. Add these only when the task needs them; a linear pipe needs
none of it. Give any step you route to or from an `id`. Every feature below ships
as a runnable stock task — read the source with `/tasks show <name>`.

**Parameters** — declare inputs with `[params.<name>]` and reference them as
`{{<name>}}` anywhere in the pipeline. Fields: `required = true`, `default`,
`enum = [...]`, `help`, and `kind = "file"` (a file on this box: `~` expanded, a
relative path read from the desk; the task runs on that full path) or
`kind = "folder"` (the same, for a folder: the film's `canon=`) or
`kind = "number"` (a number above zero) or `kind = "new-name"` with
`under = ["<folder>", …]` (a name — letters, digits, `.` `_` `-` — that no
`<folder>/<name>` on the desk has yet: a card never writes over a file, so a
used name would fail at step 1). They bind from the run line
positionally or by name (`/tasks run diff-review main` or `base=main` /
`--base=main`); shell steps quote them safely. `prev` is reserved. A top-level
`one_of = [["track", "length"]]` says exactly one param of the group is given.
The values are checked before anything is asked or posted: a placeholder
(`track=<song.mp3>`, `name=…`), a file that is not there, a group not given
once, a name already taken (`refused: name=car-race is taken — a film by that
name exists (.xlii/agents/house/film/car-race/); pick another name`) are refused
by name, with the param's `help`; nothing is written or removed. _Stock: `film`
(`name` a new name under the house's and Iris's film folders, `track` a file,
`length` a number, one of the two)._

```toml
[params.base]
default = "HEAD~1"
help = "git ref to diff against"

[[step]]
run = "git diff {{base}}"
```

_Stock: `diff-review` (default), `grep-explain` (required), `bump-note` (enum)._
_System: `new-folder` (required name, kind enum) — Project → New project folder runs it._

**Class** — optional top-level `class = "system"` on a saved pipeline. System
tasks are product/ops recipes (create a folder and claim it, later remotes…).
`/tasks list` and the Tasks pane badge them `system`. Clone one with
`/tasks new mine --clone new-folder` and edit. A class does not change gates or
how the pipe runs.

Pin a task to chrome with `/bind` — a menu row and/or an F-key that only
starts `/tasks run`. Same idea as `/alias`, different mouth.

**Branch by exit code** (`on_success` / `on_failure`) — on a shell step, jump to
another step by id based on its exit status. This is a **one-sided forward
skip**: after the jump the runner keeps going in file order, so it cleanly says
"on failure *also* run X," but it is **not** a mutually-exclusive either/or — for
that, use a verdict.

```toml
[[step]]
id = "tests"
run = "python -m pytest -q"
on_failure = "triage"
```

_Stock: `tests-guard`._

**Branch by agent verdict** (`[[edge]]` + a `TASK+` trailer) — the clean
either/or. An `ask` step ends its reply with a FINAL line that is exactly
`TASK+ {"branch": "<label>"}`; `[[edge]]` tables route on it, and after a routed
arm runs the pipeline **stops**. Cover every label you ask for with an edge — an
unmatched or missing verdict **fails the run closed** (it will not silently fall
through, even under `--keep-going`).

```toml
[[step]]
id = "classify"
ask = """…decide, then a FINAL line exactly one of:
TASK+ {"branch": "clean"}
TASK+ {"branch": "dirty"}"""

[[edge]]
from = "classify"
when = { branch = "clean" }
to = "clean"

[[edge]]
from = "classify"
when = { branch = "dirty" }
to = "dirty"
```

_Stock: `git-triage`._

**Parallel fan-out** (`split` / `join`) — a step with a `split` list runs those
branch ids **concurrently** (thread pool capped by `/swarm`), then continues at
`join`. `policy` decides success: `all` (default) · `any` · `first_ok`. Branch
ids must be their own **shell** steps and reachable only through the split. The
join step sees every branch's output as `{{prev}}` (with `### arm <id> (<status>)`
headers) and each individually as `{{arm.<id>}}`.

```toml
[[step]]
id = "fan"
split = ["lint", "types"]
join = "report"
policy = "all"

[[step]]
id = "lint"
run = "ruff check ."

[[step]]
id = "types"
run = "mypy ."

[[step]]
id = "report"
ask = "Summarize the lint and type results above."
```

Preview any branching pipeline's routes without running it — `/tasks show <name>`
and `--dry-run` print a `paths (N):` map (`a ─ok→ b`, `─branch=x→`,
`split{a‖b‖c}`, `↻` loop, `⊘` stop). Draft one from a description with
`/tasks new <name> --from "…"`, pick a filled Task+ skeleton with
`--shape verdict` (params / rc / split), or copy a stock task with
`--clone git-triage`. On the face, **Tasks → New** (or Panel Workbench → Task maker)
opens a closed HTML form in the other slot and seeds `/tasks new` — it does
not write until you send. Or promote a saved task to its own command with `/alias <name>`.

## Tasks pane — compose without writing

Open **Tasks** from the Panel menu (or `Alt-T`). **New** opens the Task maker
(`taskmake://`) in the other slot (listing | form): pick a shape (linear /
params / verdict / rc / split) or clone a stock task, then seed `/tasks new`.
The form writes nothing. F10 Task Builder is still the linear step composer
on the TUI.

## Startup task — capture default and auto

Per-project startup bindings live on this machine only (`~/.config/xlii/startup.json`).
When a binding exists, opening a code session **prefills** `/tasks run <name>` for review.
A binding marked auto runs only when the live session trust tier is at least the tier
recorded in the binding, and always prints the exact `/tasks run …` line before running.
Create, show, and clear the binding with `/project startup` (`--show` / `--clear` /
`--off`; `--auto` needs `/admin unlock`). `xlii code --no-startup` mutes one launch.

## Gotchas

- A carry that has passed through an **agent** step is treated as untrusted: the
  next shell/slash step prompts before running even under `--yes` (unless the
  project opts out via `confirm_shell`).
- In the **chat** REPL, shell steps confirm per-step by default; `/tasks` warns
  you and `--yes` skips the prompt.
- Saved pipelines, `resume`, `status`, and `cancel` need a project (an `.xlii/`
  dir); inline pipes run anywhere a session is live.
- Each saved `[[step]]` needs **exactly one** of `run` / `ask` / `slash` — except
  a `split` step, which carries no body of its own (it fans out to its branches).

Related: `/describe loop` (churn-to-green, the autonomy sibling), `/describe rail`
(gated single-task stages), `/describe cursor` (the "vendor ships primitives,
user composes the system" thesis this command expresses).
