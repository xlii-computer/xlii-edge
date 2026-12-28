# xlii housekeep

`xlii housekeep` is the **housekeeping wizard** — tidy a dev machine after
testing. It discovers `.xlii` projects on disk, prunes dead registry rows,
clears persona chat tapes, and previews/runs Collections gc. Bare invocation
opens an interactive menu. It tidies; it never tears down — nuclear removal
stays on `xlii destroy-all` and `xlii onboard --leave`.

```
xlii housekeep                    # interactive menu
xlii housekeep --scan             # list unregistered projects (dry-run)
xlii housekeep --gc-dry-run       # preview orphan Collections
```

## Flags

| Flag | What it does |
| --- | --- |
| `--menu` | Force the interactive menu even when other flags are set |
| `--scan` | List unregistered projects on disk (dry-run) |
| `--scan-yes` | Register all discovered projects without prompting |
| `--include-chat` | With `--scan`: include `~/.xlii/chat` persona islands |
| `--prune-registry` | Drop registry rows whose project path is gone |
| `--forget NAMES` | Clear persona turn tapes (comma-separated, or `all`) |
| `--gc-dry-run` | Preview orphan Collections |
| `--gc-yes` | Delete orphan Collections (implies `--yes` for that step) |
| `--leave` | Print the onboard leave / teardown inventory |
| `--doctor` | Run `xlii doctor` |
| `--online` | With `--doctor`: probe Collections |
| `--dry-run` | Plan only, for `--prune-registry` / `--forget` |
| `-y`, `--yes` | Skip confirmation prompts |

## Gotchas

- **Tidy, not teardown.** Nothing here revokes keys or wipes the install;
  `--leave` only prints the inventory map.
- **`--forget` takes names.** `--forget mojo` or `--forget all` — there is no
  bare `--forget`.
- **gc is two-step by design.** `--gc-dry-run` to see the orphans,
  `--gc-yes` to delete them; there is no single destructive default.

See also: `/describe onboard` (the lifecycle wizard that embeds this),
`/describe destroy-all` (the deny ladder this deliberately is not),
`/howto housekeep`.
