# /router

The coding router's card: who it is on for, its mode, each lane, the prefer
rows and the limits. The router lets a conductor seat (sarah) carry its work
across every coding subscription and API key you hold — each step on a lane
you are signed in to, the next lane when one runs out. It is off until you
switch it on, and while it is off the conductor works exactly as before.

Available in the **code** and **chat** REPLs. On the face, `/router` opens the
router pane instead (the same as `/panel router`).

## Usage

```
/router                                         # the card (the face: the pane)
/seat edit sarah --router on                    # the switch; off keeps the settings
/seat edit sarah --router-mode fine-tune --router-prefer tests=codex
```

The card reads, one lane a line, in the order the lanes are tried:

```
coding router: on for sarah · mode fine-tune
lanes, in the order they are tried:
  cursor  signed in
  codex  cooling until 14:20
  gemini  missing
prefer rows (read in fine-tune mode): tests → codex
API cap: $3.00/day ($0.40 today) · ask before an API lane: no
```

A lane is **signed in** (a key or the CLI's own login file is there), **found**
(on this machine; its login cannot be told — it may live in a keychain),
**cooling until hh:mm** (it answered quota, rate-limited or signed out; it is
skipped until then, and its step went on to the next lane), **signed out** (an API lane's gig has no key) or **missing** (not on
this machine).

## Changing it: two doors, one file

The settings live in config.json's `coding_router` section. Two doors write
it, through the same writer:

- **Talking to sarah.** Say how to route — "use Codex for tests from now on",
  "plan on the API", "try claude before cursor" — and sarah proposes it: the
  exact `/seat edit sarah --router-…` line lands on the tape with **approve**
  and **edit**. Under it, a line xlii reads from the proposal and your settings
  says what changes (`routing: mode: availability → fine-tune; tests steps: no
  row → codex`), so you approve facts, never her words. Nothing changes until
  you approve it; on a house job the line rides the job's result instead. A
  prefer row is read in fine-tune mode, so a row asked for under another mode
  brings `--router-mode fine-tune` with it.
- **The pane.** The switch for each conductor seat, the three modes, the lanes
  in order — each with its mark, **up**, **down** and **remove**, and **try it
  now** for a cooling lane — **add lane**, a lane for each kind of step (plan,
  edit, tests, review, and any kind you add), the API dollars a day and ask
  before an API lane. Each change is saved at once, and one line on the tape
  says what changed.

Every flag `/seat edit` takes is in the house-team help (`/howto house-team`).

## The lanes strip

While the router is on, the face's status bar carries one quiet strip: each
lane's name with a small mark — filled for signed in, hollow for found, the
time it comes back for a cooling lane, struck through for signed out or
missing — and the lane a step runs on now lit. Hover a lane for its words;
click the strip to open the pane. While the router is off the strip is not
there.
