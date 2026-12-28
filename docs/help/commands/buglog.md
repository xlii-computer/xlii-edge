# /buglog

The buglog is one local book of **bugs**, **gripes** and **notes**, kept for
the whole machine under `~/.config/xlii/buglog/`. Each row records the project
it happened in. Doctor holds the book and Howie reads it. Only you and the
program write to it. The book never leaves the box by itself.

Available in the **code** and **chat** REPLs, and on the face in talk or lab.

## Usage

```
/buglog the tab button did nothing        # a bug, kept
/buglog gripe the config pane is too long  # a gripe
/buglog note try the hub on the right      # a note
/buglog                                    # the open rows: kept, then drafts
/buglog keep b4                            # a draft becomes kept
/buglog close b3 fixed by the restart      # close, with a one-line outcome
/buglog fix b7                             # run Doctor's paired fix (asks first), close with the outcome
/buglog graduate b7                        # a closed bug and its fix become help /howto fix finds
/buglog goal b9                            # Howie found a bug on b9: queue it for a writer
/buglog link b9 https://github.com/…/pull/12   # the pull request, written back to the row
/buglog export b3                          # one row as an issue body
xlii buglog export b3                      # the same, from the shell
/buglog file b3                            # the report and a link that files it on xlii-reports
/buglog file b3 --with ~/.config/xlii/tasks/my-task.toml   # your change rides the same issue
/buglog link b3 https://github.com/xlii-computer/xlii-reports/issues/7   # where it went
```

A row you type is **kept**. A row the program files is a **draft** — xlii
files its own when a turn fails, a tool errors, a job fails, a watch source
errors, the gate goes red, or `/howto fix` finds nothing (your `[n]` on a
suggested shell command files a note). Nothing acts on a draft until you or
Doctor keep it. `buglog.self = false` in `config.json` turns self-filing off.

**Fixing.** When Doctor's health check finds a problem that explains a row, the
row is *paired*: it carries the finding and its exact command. `/buglog fix <id>`
runs that command — only when it is on Doctor's safe-repair list (config and
CLI repairs, never sudo, never code edits), and only after you say yes — then
closes the row with the outcome. A fix that is not on the list is handed to
you as text. The same open row filed
again is counted (`seen ×2`), not written twice. `close`, `keep`, `fix` and `export`
are verbs only when a row id in `b<N>` form follows them, so
`/buglog close 2 windows and the tab stays open` files a bug. A bare
`/buglog note`, `gripe`, `close`, `keep` or `export` shows the usage and files
nothing.

**Graduating.** `/buglog graduate <id>` turns a closed bug and the outcome you
closed it with into a page under `~/.config/xlii/buglog/graduated/`. The next
`/howto fix` whose words match that symptom shows it first, as **fixed here
before**, with the fix and Doctor's command when the row had one. Only a
closed bug with an outcome graduates — a row closed without one has no fix to
teach. Text passes the same secret redaction as export. On a checkout of
xlii, `/buglog graduate <id> --docs` also adds the row to the shipped
troubleshooting guide under **From the buglog**, a docs change you read and
ship like any other.

## Reading a red test

When the gate or a test run goes red on a checkout of xlii, five stock tasks
read it. They are task files you can open, edit and run yourself, and they are
the same files Howie runs:

```
/tasks run squad-cut nodes="tests/test_x.py::test_a tests/test_y.py::test_b"
/tasks run squad-card nodes=tests/test_x.py::test_a
/tasks run squad-cite name=run_destroy
/tasks run squad-rule node=tests/test_x.py::test_a
/tasks run squad-pair symptom="vault key file missing"
xlii buglog cut tests/test_x.py::test_a       # the same jobs, from the shell
```

- **cut** sorts red tests into three buckets: a `shape` test inside the files
  you changed (the test pinned the old shape; probably your edit), a test
  with a claim (`spec`, `owner`, `invariant` …) inside your change (look
  closer), and a red test outside your change.
- **card** gives one test's file and line, its sentence, its source line
  word for word, and the failing assertion copied from the last gate log.
- **cite** finds where a name is defined and which tests name it.
- **rule** puts a test's source line beside the document text it cites, then
  asks whether the code matches.
- **pair** finds the Doctor finding a symptom matches and its fix command. It
  never runs the fix.

cut, card and pair are code, no model. cite and rule end with a question
read from the task file, so editing the task file changes what is asked.
Ask Howie about a red test and he sends these tasks (his `debug_squad`
tool, which no other seat has), reads the result, and answers **your edit**
or **a bug** with the file and line behind it. He never writes the patch.

**From a bug to a pull request.** When you name a row while asking Howie
about a red test, he puts his answer on it: **a bug** or **your edit**, the
test, and why. The test's kind is read from its own source line, not taken
from Howie. `/buglog goal <id>` then queues the row as an inbox goal on this
checkout of xlii, carrying the row, Howie's finding and the test's card. It
waits for you to run `xlii loop --drain-inbox`. A writer works on a branch
`buglog/<id>`, runs the gate, opens the pull request and writes its link back
with `xlii buglog link <id> <url>` (or `/buglog link`). The row stays open
until you close it. `goal` refuses a row without Howie's finding, a finding of
"your edit", and a `shape` test: that test pins the old shape, so a red one is
your change's echo and not a bug. Without a checkout there is no pull request,
and the row says so.

## Where it shows

- The **Buglog** panel (`/panel buglog`, `buglog://`, a hub row under tools):
  kept rows, then drafts, then the newest closed ones. Its buttons prefill
  `/buglog keep`, `close` and `export` lines; the panel writes nothing.
- Every seat run's `[house]` ledger carries `bugs: N open, M drafts`.
- Doctor and Howie have a `buglog` tool. Howie reads (`list`). Doctor also
  adds rows, always as drafts, and closes the drafts the program filed; a row
  you filed or kept is yours to close. Any other seat is refused.
- `buglog.md` on Doctor's desk (`~/.xlii/agents/doctor/desk/`) is the book
  as a page, rewritten by code after every change.

## The report mark

The face's footer ends with a dim **report** mark beside the connection word.
It is there for the whole sitting and never opens by itself, not even on an
error. It is for what no error line shows: a wrong answer, a control that did
nothing, a menu that did not open. A click opens a small sheet with one line
to type, this click's switches, and **send**. Send files one **draft** (kind
bug, filed by you). Nothing else starts.

What a report keeps, by layer:

| Layer | Default | What this click keeps |
| --- | --- | --- |
| always | on | The look as text: the time, the version (with `+alt.<hash>` on a modified install), the mode, the seat on screen, the open panel and its address, the last 20 tape rows, any approval or sheet that was open (and whose seat asked), every other seat with a talk turn running off screen (its ask, how long, and whether it waits on an approval), and the house jobs running. Your last ten actions (a command sent, a control pressed, a panel opened), each marked `reply`, `no effect` (nothing came back within two seconds) or `waiting`. The line you typed. The last turn receipt, when you tick **the answer was wrong**. |
| window | off | A picture of the xlii window only (kept 0600 on this box), taken on the desktop face (X11) by its window class; with several candidates, the one this process owns, else none. Without a compositor a window lying on top of xlii's can show in it. Elsewhere the switch is disabled with the reason `not on this face yet`. |
| box | off | One sample at the click: free memory, swap, and the name and resident size of the hungriest other process. Its command line only with `box_argv` on. |
| keys | off | The last seconds typed into the face's input. While `keys` is off in Config the page keeps nothing at all. A password field and the `/admin unlock`, `/admin set-key` and `/admin <code>` lines are never kept. |

The defaults live in `config.json` under `buglog` (Config → the **report**
rows): `report` (the mark itself, on), `screenshot`, `box`, `box_argv`,
`keys` (all off) and `keys_seconds` (30). A switch that is off means the row
does not have that layer. A report never waits on a busy seat and never
touches a running turn; `/buglog` is also accepted while a seat works. More
than six reports in a minute are refused by name. The action ring and the typed seconds live in the
page only and are read when you click the mark. The terminal faces have no
mark; `/buglog` is their door.

## Export

`xlii buglog export <id>` prints one row as Markdown you may paste into an
issue, or pipe to `gh issue create --body-file -`. Secret redaction runs over
every text layer first, and when in doubt it redacts: provider-prefixed keys,
a key the input wrapped over a line, JWTs, AWS secrets, quoted and bare
`password` / `secret` / `token` / `api_key` values, `sig=` and `key=` query
values, header lines, URL credentials, and any long token mixing upper case,
lower case and digits (hashes, UUIDs and lowercase paths stay). The last line
says `redacted: N spans`, so you know to read the body before you paste it.
A picture is named, never attached. Nothing is sent anywhere.

## Sending a change

A fix you made yourself goes to
[xlii-reports](https://github.com/xlii-computer/xlii-reports) as an issue with
the report, not as a pull request. That repo holds no source; the maintainers
port the change into xlii and run the full gate on it there.

`/buglog file <id> --with <path>…` (or `xlii buglog file <id> --with <path>…`)
adds the change to the report, one diff per file, through the same redaction:

- a card, task, role, persona or skill in your config (`plugins/x.md`,
  `tasks/x.toml`, `roles/x.md`, `personas/x.md`, `skills/<name>/SKILL.md`)
  is diffed against the stock copy it shadows. With no stock copy it goes
  whole, as a new file, with the folder it would ship in;
- a file in a checkout of xlii is diffed against the checkout's `HEAD`;
- a file inside a pip install goes whole: the install keeps hashes, not the
  original.

The link opens the repo's **change** form with the report, the change and
where it belongs filled in. You press Submit. A change too long for the link
is left out of it by name, never cut mid-diff: `xlii buglog export <id> --with
<path>…` prints the whole thing to paste. A binary file, a folder, a file over
64 kB, or one that matches its stock copy is refused, and then nothing rides.
Afterwards `/buglog link <id> <issue URL>` writes the issue onto the row
(`filed:` on its page).
