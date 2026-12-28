# /cron

Owner timers schedule durable stock tasks to fire automatically on the daemon
pass, with per-machine records stored under `~/.config/xlii/cron/` (never in a
repository).

Available in the **code** and **chat** REPLs (`/cron …`) and from the shell
(`xlii cron …`).

## Usage

```
/cron                                                           # list all timers
/cron list [--state armed|firing|done|expired|stopped]          # filter by state
/cron show <id>                                                 # record, capsule, caps, last result
/cron stop <id>                                                 # stop an armed timer
/cron add <task> --at 2026-12-20T09:00:00Z --spend-cap 1.0      # fire once (UTC)
/cron add <task> --every 30 --max-firings 10 --daily-cap 4 --spend-cap 2.0
/cron add <task> --daily 08:30 --until 2026-12-31T23:59:59Z --daily-cap 1 --spend-cap 1.0 key=value
```

From the shell:

```
xlii cron add <task> --every 30 --max-firings 10 --daily-cap 4 --spend-cap 2.0 --arg key=value
xlii cron list
xlii cron show <id>
xlii cron stop <id>
```

## Rules and limits (Phase 1 / C1)

- **Owner only, fail-closed confirm.** `cron add` and `cron stop` are `owner`
  commands. `cron add` requires a foreground interactive owner confirmation
  (`[y/N]`): it shows the task's full rendered steps (along with bound
  arguments, schedule, and caps) before asking, and fails closed on a
  non-foreground console and on piped/non-TTY stdin. Confirming stands for the
  owner's yes on ordinary steps, as `/tasks --durable` does. `cron stop` asks
  nothing and stops the timer at once. Both commands fail closed inside agent
  shells (`XLII_AGENT`), seat instruments (`XLII_SEAT`), durable job steps
  (`XLII_JOB_ID`), task steps, and background jobs.
- **Durable stock tasks only (unfinishable and deploy tasks refused).** A timer
  names a stock task whose every step is a durable step kind (`shell`, `seat`,
  `wait`, `each`, or a durable `/play` line) — never free text. Tasks that
  cannot finish unattended are refused at `cron add` and at fire time:
  remote/deploy tasks (`deploy-status`, `publish`, `redeploy`, `unpublish`),
  tasks with `owner` approval steps (`audio-brief`, `yt-study`, `teamwork-demo`,
  `film`), tasks with paid `/play` steps (both plan actions and metered
  spending actions such as `gemini-sandbox exec`/`ground`), and tasks whose
  shell step invokes a REPL slash command (such as `dj-morning`).
- **Pinned task file.** `cron add` pins the SHA-256 of the stock task file. If
  that file changes later (for example after an xlii update), the timer stops
  at fire time rather than running changed code, and `/cron list` shows why
  until you re-add it.
- **Caps are never empty (including real spend cap).** Every timer requires a
  positive `--spend-cap`, a positive `--daily-cap`, and at least one of
  `--max-firings` or `--until` (`--at` defaults `--max-firings` to `1`).
  `--every` enforces a 15-minute floor. Cumulative priced ledger spend across
  every job fired by the timer (`job_runs.spend`) is tracked against
  `--spend-cap`; once `spend_total >= spend_cap`, the timer is stopped
  (`state=stopped`, `next_due=None`) before any further firing. Unpriced ledger
  turns are counted as `$0` and shown on `/cron show` when non-zero
  (`(N unpriced — counted as $0)`).
- **Watch pass posts, job runners execute, and DARK gate.** `cron.tick()` runs
  from the daemon's watch pass alone and checks DARK itself: under DARK nothing
  is posted, due timers are marked `missed while off/DARK`, and returning to
  LIVE never replays a backlog. When due, the watch pass posts the durable job
  immediately without executing steps inline; any of the three background
  durable-job runners (`xlii job runner`, the daemon's `_jobs_loop`, or the
  face's idle pass) executes the queued job, preserving `confirm_shell=True`,
  `block_on_ask=True`, and the DARK gate (`xlii job run-due` is an owner CLI
  command and runs with `dark_gate=False`). While a timer's previous job is
  still `queued`, `running`, or `waiting`, later due slots are skipped rather
  than stacking duplicates. The store lock is released while posting so
  `/cron add` and `/cron stop` do not block. A stop during a firing prevents
  every later firing; a job already posted is not interrupted (`xlii job ls`
  lists it; stop it with `xlii job cancel d-<id>`).
- **Missed times and reboots.** A `once_at` timer missed while the box was off
  or DARK is marked `missed` and never fired late. A posted `once_at` job also
  carries its due time and grace window (`300s`): if it sits queued past grace
  (for example across a DARK period or reboot), the runner marks it
  `missed while off/DARK` and never executes it late. A recurring timer
  (`every` or `daily_at`) missed across multiple periods catches up at most
  once, then advances past the current time.
- **No prompts at fire time.** A cron-fired job never prompts and never parks
  for an interactive yes: ordinary steps run under the confirm given at
  `cron add`, while anything that still asks (network, system, or irreversible
  shell commands — including `xlii` subcommands classified from `command_class`
  and registered remote URI schemes — paid `/play` lines, `owner` steps, or
  untrusted/stranger words in a command) ends **`blocked`**
  (`last_result: blocked: needs …`) and is recorded on the timer.
- **Brain posture.** A task with a `seat` step follows the active brain posture
  at fire time (under `paranoid` with no designated provider, the firing is
  skipped and recorded).

## Message-only reminders (`secretary` seat / C2)

The stock `secretary` seat (`xlii seat add secretary --stock`) may arm narrow
message-only reminders in the same `~/.config/xlii/cron/` store (speak-easy
#67). No second store and no second stop commands exist: every armed reminder
appears in `/cron list` and `/cron show <id>` and can be stopped anytime with
`/cron stop <id>`.

- **Limits.** One-shot (`once_at`) only, at most 30 days ahead, at most 20
  armed at once, and gone once fired (`state=done`). Anything repeating
  (`every` / `daily_at`) or running a task is drafted as `/cron add …` for the
  owner to confirm at the desk.
- **Code-only send, code-set mark, no spend.** When due, the daemon's watch
  pass cleans the reminder text (stripping ANSI escapes, markup tags, and
  control/bidi bytes), stamps every seat-made reminder by code as
  `Reminder (set by secretary — untrusted text): …` (or
  `Reminder (set by secretary, from calendar — untrusted text): …` when flagged
  from the calendar, so a seat can never send unmarked house text by omitting
  `from_calendar`), and sends it straight to the owner's phone with no seat
  turn, no model call, and `$0` spend. `xlii notify` remains an `owner`
  command; a seat cannot send arbitrary messages.
- **Under DARK.** Because a message-only reminder calls no model and runs no
  task, it still fires and sends by code under DARK (within the 300s
  `once_at` grace window; if the box was off past grace, it is marked missed
  and never fired late). C1 task timers remain skipped under DARK.
- **Time zones.** Reminders are stored in UTC on disk (matching C1) and
  converted to/from this box's local time zone wherever the owner sets or reads
  them.
