# xlii onboard

`xlii onboard` is the **lifecycle wizard** — the human front door for this
install. Bare invocation opens a menu: **install / first-time setup · switch
brain, memory, or launch · repair keys & team · check updates & doctor · leave
inventory · housekeep**. It composes existing commands (`setup`, `doctor`,
`housekeep`); secrets stay env-only. `xlii setup` remains the one-shot
provisioning path for scripts; onboard is the interactive superset.

```
xlii onboard                      # interactive lifecycle menu
xlii onboard --provider kimi      # foreign home — no xAI management key needed
xlii onboard --json --dry-run     # machine-readable plan, no writes (CI / smoke)
```

## The interview

`xlii onboard --interview` is the first-run conversation. xlii looks at this
machine first (keys, agent CLIs, the programs the stock cards drive, a music
folder, Tailscale), then asks only about what it found. The steps, in order:

- the hello;
- the brain (the one step with no "later");
- keys and the evaluator;
- the house plan: who the house agents and helpers think with, and where a new
  project remembers things. Each line is checked against a working key and
  shown before anything is written: home brain, ladder, heavy (a jam), house
  agents, workers, memory, and the mixed jam when a second brain is ready. You
  are asked only where there is a real choice. On a machine with no xAI key the
  house agents and workers go on the home brain, never on an xAI brain that
  cannot answer. Memory is the default for new projects (`memory.store`); a
  project may choose its own, and existing projects keep theirs. Your Google
  Drive is offered once `xlii auth google drive-files` is signed in
  (`/describe storage-backends`);
- throne or node;
- reach;
- the extras the answers need;
- the agents whose hands fit;
- the cards and tasks;
- one thing done now: the radio on with your music, the lines that make another machine a node, or the home brain's own hello (the one paid call, only on its own yes).

Each answer is written before the next question. A key goes into the vault
and is never echoed. Nothing is installed without a yes on that line.

The evaluator answer sets the watch's scoring, and `evaluator_backend` (the
judge `/panel grid`, lint rubrics and the claim check ask) only while that is
unset or still the one an earlier interview set: a judge set by hand stays,
and a change is named in the closing Done line. A key the run already stored
is not asked for again: the Gemini judge reads the same `GEMINI_API_KEY` as a
Gemini home brain.

`/onboard` runs the same steps inside a session: the TUI asks each question
in a modal, the face in a sheet over the tape, and the same answers write the
same config as the terminal. Typing `stop` (or `cancel`, `quit`, `exit`) at
any question, the face's Cancel or Stop, Esc in the TUI, or Ctrl+C / Ctrl+D in
a terminal ends the run with what was answered kept. A home brain picked there takes the session over, as `/home`
does.

While no interview is on record, the TUI and the face offer it once per
session: a dim line under the TUI's splash, a proposal row on the face with
**approve**, **edit** and **not now**. `/onboard hide` (what "not now" sends)
stops the offer for good; `/onboard` still runs.

```
xlii onboard --interview          # in a terminal
/onboard                          # in the TUI or the face
/onboard hide                     # stop offering it
```

## Modes

Bare `xlii onboard` asks; its first choice, first-time setup, is the
interview (the same as `/onboard`). Flags skip the menu:

| Flag | Mode |
| --- | --- |
| `--mode install\|switch\|repair\|update\|leave` | Explicit mode (overrides the shortcuts below) |
| `--switch` | Change brain, default memory, and/or launch prefs (local files untouched) |
| `--repair` | Skip the intent question; rediscover team / reprovision pool when possible |
| `--update` | Check package/extras freshness and run doctor |
| `--leave` | Plan-only teardown inventory — prints, deletes nothing |
| `--housekeep` | Open the housekeeping wizard (see `/describe housekeep`) |

## Install knobs

| Flag | What it sets |
| --- | --- |
| `--intent xai\|foreign\|local` | Non-interactive intent (foreign requires `--provider`) |
| `--provider <preset>` | Gigwork preset for foreign intent (e.g. `kimi`, `ollama`) |
| `--model <name>` | Override the preset model for foreign/local intent |
| `--storage collections\|local\|pinecone` | Default project memory for new inits |
| `--workers N` | Worker keys to mint on the xAI path (default 8) |
| `--clear-keys` | Clear cached `keys[]` before reprovisioning |
| `--journal <name>` | Mojo nickname for this body (same as `xlii setup --journal`) |
| `--launch-session scratch\|chat\|code` | Bare `xlii` session kind |

## Scripts and CI

`--dry-run` prints the planned steps without writing; `--json` emits the plan
machine-readably. Combine them for smoke checks:

```
xlii onboard --intent foreign --provider kimi --json --dry-run
```

## Gotchas

- **Foreign intent needs `--provider`.** `--intent foreign` alone is refused.
- **`--leave` is not teardown.** It prints the inventory map; actual removal
  stays on `xlii destroy-all` (see `/describe destroy-all`).
- **`xai` is refused as a `--provider` value** — the xAI path is the default
  intent, not a gigwork preset.

See also: `/howto install` (first-hour walkthrough), `/howto home` (brain ×
memory × extras axes), `/describe housekeep`.
