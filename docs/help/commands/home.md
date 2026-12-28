# /home

Open the **home hub** panel, or show and switch the **home brain** — who
answers your turns.

```
/home                          the home hub panel (same door as /panel home)
/home off                      close it (any /panel word works: off, --left, …)
/home brain                    brain · model · kind · key · workers · cache
/home claude                   switch the home brain to a /gigwork row
/home claude --model claude-opus-5 --workers pool --ttl 1h
/home xai                      back to Grok on your xAI keys
/home --dry-run claude         print what would change, write nothing
```

A switch **merges** into the `home` block of your config — `workers`,
`cache_ttl` and anything else you set stay as they were, so `/home claude`
then `/home xai` loses nothing. (One exception, said when it happens: a `1h`
cache does not exist on the xAI home, so it is dropped on the way back.)

A switch that moves spend to another account asks first, naming both brains
(`--yes` skips the question). A brain whose key is not set is refused by name
and nothing is written — store the key on `keys://` first. The next turn
answers on the new brain; no restart. The tape gets one dim line:
`brain: claude · claude-sonnet-5 (was xai)`.

The provider must be a `/gigwork` row: `/gigwork add anthropic` writes one
(native by default; `--compat` for the OpenAI-compatible layer).

From the shell, `xlii onboard --switch` changes brain and memory together.

A path that only *looks* like home (`/home/user/notes.md`) is not this command.

See also: `/panel`, `/gigwork`, `/workbench`.
