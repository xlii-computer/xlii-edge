# /gigwork

Hire a configured **non-xAI** brain for one read-only worker pass on xlii's
own tools. Home plane stays xAI. Alias: `/gig`.

## Usage

```
/gigwork <provider> [--kit explore|bash|general] <task>
/gigwork ls
/gigwork presets
/gigwork add <preset> [--as name] [--model m] [--native|--compat] [--ttl 5m|1h] [--key-env NAME] [--workspace-env NAME|none] [--price IN/OUT]
/gigwork add --custom <name> <base_url> <api_key_env> <model> [--price IN/OUT]
/gigwork rm <name>
/gigwork allow <name> | deny <name>
/gigwork jam <name> <question> | ls | add … | rm <name>
/gigwork panel
```

Default kit is `explore` (no shell). Keys come from the environment
(`api_key_env`) — an inline key in the file is refused.

`--key-env NAME` points a preset row at another key: the env var / vault
slot it reads (`xlii auth set gig NAME` stores it). Two rows of one preset
can bill two keys — `/gigwork add anthropic --as claude-credits --key-env
ANTHROPIC_CREDITS_API_KEY`. It takes a name in capitals; a pasted key is
refused.

`--workspace-env none` sends an Anthropic row's calls with no
`anthropic-workspace-id` header — for a key made inside a workspace, when the
house's global `ANTHROPIC_WORKSPACE_ID` belongs to an org-level key and would
be refused (404 "Workspace … not found"). `--workspace-env NAME` names another
slot (`xlii auth set gig NAME`). Left out, a row uses the global slot.

`--price IN/OUT[/CACHED]` (USD per million tokens, e.g. `0.6/2.5`) writes
the provider's `pricing` block; its turns are billed at those rates, else at
`pricing[<model>]`. Re-adding without `--price` keeps existing rates. `ls`
shows the rate or `unpriced`.

`--native` / `--compat` pick the wire form of a preset with a native
adapter (`anthropic`, `gemini`): native keeps prompt caching and thinking,
compat is the vendor's OpenAI-compatible layer. A new `anthropic` or
`gemini` row is native. Re-adding a row keeps its kind, `cache_ttl`, base
URL and rates unless a flag names a new one; `--native` on a preset with no
native adapter is refused by name. `--ttl` sets the prompt-cache TTL
(`1h` on native Anthropic rows only).

An `add` that names a model (`--model`, or `--custom`) checks it against
the provider's live model list when the key is there and the list answers:
a model the list does not name gets a warning, and is kept as written.
`/model --list --provider <name>` shows the list.

`allow` / `deny` toggle `gigwork.defaults.allow` — what the orchestrator
may pass as `dispatch_subagent(gig=…)`. Nested `/gigwork jam` is the
same as `/jam`.

## When

A second brain on xlii's tools. For a pack of brains, `/jam
second-opinion`. For a one-shot with no tools, `/consult`.
