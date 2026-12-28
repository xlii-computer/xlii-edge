# Housekeeping — registry, tapes, gc

A dev machine accumulates test debris: projects registered then deleted from
disk, `.xlii` folders never registered at all, persona chat tapes from
experiments, orphan Collections whose local project is long gone.
`xlii housekeep` sweeps exactly that — and nothing sharper. It is the natural
tidy after a merge sweep or fleet round: prune the registry, clear scratch
tapes, preview gc.

`/howto housekeep` attaches this page.

## What it sweeps

| Target | Verb | Default posture |
| --- | --- | --- |
| Unregistered `.xlii` projects on disk | `--scan` / `--scan-yes` | Dry-run list; register on confirm |
| Registry rows whose path is gone | `--prune-registry` | Confirmed per row (`--dry-run` to plan) |
| Persona turn tapes | `--forget NAMES` (or `all`) | Confirmed (`--dry-run` to plan) |
| Orphan Collections | `--gc-dry-run` → `--gc-yes` | Two-step; no destructive default |
| Health | `--doctor` (`--online` probes Collections) | Read-only |

Bare `xlii housekeep` opens an interactive menu covering the same ground;
`--menu` forces it even with flags set. Full flags: `/describe housekeep`.

## Where it sits in the lifecycle

`xlii onboard` is the lifecycle wizard (install · switch · repair · update ·
leave · housekeep) — its menu item 6 and `--housekeep` open this same wizard.
Housekeep **tidies**; it never removes the install. The deliberate contrast is
`/destroy-all` (and CLI `xlii destroy-all`): that is the deny-ladder teardown
that revokes keys and wipes local state. Housekeep's `--leave` only *prints*
the teardown inventory so you can see what a real leave would touch.

## When to run it

- After a merge sweep or fleet round — agents leave registered test projects
  and tapes behind.
- After heavy `/persona` or gig experiments — `--forget <names>` clears the
  scratch tapes without touching real islands.
- Before minting a version stamp on a machine that has hosted test suites —
  a clean registry keeps `doctor` and `status` honest.

## Gotchas

- **Local backends aren't gc'd here.** `--gc-*` walks xAI Collections;
  Pinecone/local memory has its own `xlii memory gc`.
- **Tapes are the seat's memory.** `--forget` on a house-team seat persona
  erases what that seat remembers between hires — deliberate, but not undo-able.

See also: `/howto install` · `/howto sessions-projects` · `/describe onboard` ·
`/describe destroy-all`.
