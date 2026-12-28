# Gigwork & jams

Hire a non-home API brain for one bounded worker pass on xlii's tools. A
**jam** is a named pack of those hires: who + how many + merge policy +
budget cap. Keys live in the environment (`api_key_env`) — never in the
config file.

**Home vs gig:** `home.provider` (see `/howto home`) picks the orchestrator
larynx for the install — status **`home[kimi]`**. **`/gigwork kimi …`** is a
separate hire for one read-only worker pass — status **`gigwork[kimi]`**. The
same endpoint can appear in both roles; configuring Kimi as home does not
block `/gigwork deepseek …` or xAI pool workers when `keys[]` is set.

`/howto gigwork` and `/howto gigwork jam` attach this page.

## One brain — `/gigwork`

```text
/gigwork add kimi            # once: write the provider block; then export KIMI_API_KEY
/gigwork ls                  # configured providers + whether the key env is set
/gigwork kimi review this race for missed awaits
/gigwork allow kimi          # the orchestrator may now dispatch_subagent(gig="kimi")
/gigwork add kimi --price 0.6/2.5   # rates: USD per million tokens, input/output
```

Default kit is `explore` (search/read, no shell). `--kit bash` adds shell;
`--kit general` is the full read-only palette. Gigs cannot write files or
dispatch nested workers. `search_project` is a local tool (project memory via
`StorageBackend`); gigs keep it. xAI server tools (`web_search`, `x_search`,
`code_execute`) are stripped from a gig's schema.

`defaults.allow` is the orchestrator's permit. Empty = only you, via the
slash command, can hire. Alias: `/gig`.

A gig turn is priced from the provider's own `pricing` block
(`input_per_million`, `output_per_million`, optional
`cached_input_per_million`), else from `pricing[<model>]`; with neither, the
ledger records tokens and no dollar figure. `--price IN/OUT[/CACHED]` on
`/gigwork add` writes the block; re-adding without it keeps the rates.
`/gigwork ls` shows each provider's rate or `unpriced`. An `anthropic_native`
turn also bills its prompt-cache writes: a 5-minute write at
`cache_write_input_per_million`, a 1-hour write at
`cache_write_1h_input_per_million`. If only the 5-minute rate is given, the
1-hour rate is that rate × 1.6. With neither, writes bill at input × 1.25
(5-minute) and × 2 (1-hour).

`cache_ttl` (`"5m"` default, or `"1h"`) on an `anthropic_native` row sets the
TTL of the cached tool list and system rail, and of a face talk seat's
history (its thread for the sitting). Use `"1h"` when your replies come
5–60 minutes apart: a 5-minute entry has expired by then, so each reply
would write the history again instead of reading it. `home.cache_ttl` overrides it for the
sitting's own brain only: the session larynx and its tier rows. Home workers,
journal summaries, seat runs and jobs keep the row's TTL. Any other value
refuses, whatever the home brain. A rail shorter than the model's
minimum cacheable prefix is not cached at all: 512 tokens on Opus 5 and
Fable 5.x, up to 4096 on older models.

`mid_system` (`true` | `false`, optional) on an `anthropic_native` row
decides where the per-turn tail goes. Omitted, the model decides: Opus 5,
Opus 5.5, Opus 4.8, Sonnet 5.5, Haiku 5.5, Fable 5 and 5.1, Mythos 5 and
5.1 take a mid-conversation system message, so the system blocks hold the rail
alone and each turn's changed tail sections ride as a `role: "system"` message
after that turn's message. The history before it stays cached when the tail
changes, and an attached doc is sent once, not on every change. Sonnet 5 and
older, Haiku 4.5 and older Opus fold the tail into the system blocks, and so does any row
whose `base_url` is not `api.anthropic.com` (Foundry has no such message,
Bedrock only through passthrough). `true` forces the message (a model that
refuses it returns a 400 naming this key); `false` keeps the tail in the
system blocks.

`rungs` (optional) is the row's ladder: the model each tier means on this
brain. Its keys are `fast`, `expert` and `top`. Each value is a model id, or an
object with `model` and any of the request knobs below, which apply over the
row's own:

```json
"rungs": {"fast": "claude-haiku-5-5",
          "expert": {"model": "claude-sonnet-5-5", "effort": "high"}}
```

A rung the row leaves out comes from the stock ladder for its kind. An
`anthropic_native` row gets Haiku 5.5, Sonnet 5.5 at effort high and Opus 5.5
at xhigh. A `gemini_native` row gets 4 Hydrogen at low, 4 Carbon at high and 4 Neon
at xhigh, as Google's own tier guidance sets them. Any other row uses its own `model` for the missing rung, and
Config's ladder rows say so. On a foreign home, `/tier fast` and `/tier expert`
answer on the home row's rung. On an xAI home the ladder is the `economy` and
`reason` profiles. A rung model that refuses the row's knobs is refused by
name when the tier runs. A rung on a different model from the row's does not
use the row's `pricing` block; it bills at `pricing[<model>]`.

`thinking` (`"adaptive"` | `"off"`), `effort` (`"low"` | `"medium"` |
`"high"` | `"xhigh"` | `"max"`), `thinking_display` (`"summarized"` |
`"omitted"`) and `max_tokens` (a whole number) on an `anthropic_native` row
are the request knobs, all optional. Omitted: adaptive thinking is sent
wherever the model has it (Opus 4.8 and 4.7 run without thinking unless the
request asks), no effort is sent (the model's default: `high`, `medium` on
Opus 5.5), the display is the API's `"omitted"`, and `max_tokens` is 32,000
on a streamed turn and 16,000 on a worker pass (thinking counts against it).
A `max_tokens` over the SDK's non-streaming limit (21,333) streams fine but
refuses a worker pass by name. A row that pins `temperature` and sets no
`thinking` runs with thinking off (thinking takes no sampling parameter);
setting both is refused. A `brain_tiers` row on
an `anthropic_native` brain takes the same four keys over the provider row's,
e.g. `{"brain": "gig:claude", "effort": "xhigh"}` for a coding tier; the
ledger line names the tier and the effort. Each value is checked against the
model when the config is read and again before every request, and a
combination the model refuses is refused by name: `thinking: off` on Opus
5.5 or Fable 5.x, `effort: xhigh` on Opus 4.6, any effort on Haiku 4.5,
`thinking: off` with effort above `high` on Opus 5, `thinking_display` on a
model without it, a `max_tokens` over the model's output cap, and a
`temperature` on any model that rejects sampling (Opus 4.7 and newer, Sonnet
5, Fable). Any other row kind refuses the four keys. Forced tool choice is
never sent: a required tool becomes `auto` plus a line naming it. A reply cut
off by its token cap shows `(cut off: max_tokens reached)` to you on every
provider; the note stays out of the conversation, so the model never reads it
back as its own words. Only known model ids get these defaults and checks: a
newer id the table does not list yet passes the knobs through as written.

A `gemini_native` turn bills Google's long-context tier: a prompt over 200k
tokens on Gemini 2.5 Pro or 3 Pro bills every token of that call at the higher
rate ($2.50 / $15.00 / $0.25 cached per million on 2.5 Pro, $4.00 / $18.00 /
$0.40 on 3 Pro). A row's own `pricing` block can carry the same tier:
`long_context_tokens`, `long_input_per_million`, `long_output_per_million` and
`long_cached_input_per_million`; `/gigwork ls` then shows `(past 200k: …)`.
Gemini 3.8 Flash and 4 Argon list prices change on a date (4 Argon on
2026-12-01, 3.8 Flash on 2027-01-01); the rate of the day a brain starts is
the one it bills.

`context_cache` (optional, `gemini_native` rows only) turns on Google's
explicit context caching. Omitted or `false`: off, and every request goes as it
always did (Google's own implicit caching still applies). `true`, or
`{"min_tokens": 32768, "ttl_s": 600}`: when the system instruction, the tool
list and the history before your newest message come to `min_tokens` or more
(default 32,768; never under the model's own minimum), xlii stores them as one
cache for `ttl_s` seconds (60–3600, default 600) and each request that starts
with them names the cache and sends only the rest. A face talk seat's thread
reads one cache across turns. The cached tokens bill at the cached rate; the
cache's storage bills on the call that made it (or, when that call fails, on
the next one to the same model that completes), for its tokens over the whole
TTL ($1.00 per million tokens per hour on 2.5 Flash, $4.50 on 2.5 Pro, $0.50
on 3.8 Flash). A create whose answer is lost bills its storage as if made.
Only 2.5 Pro, 2.5 Flash and 3.8 Flash take an explicit cache; on any other
model `context_cache` is refused by name (4 Argon caches implicitly only). A
cache that is refused or gone sends the plain request once; a cache made
larger deletes the one it replaces; nothing outlives its TTL. A turn that
makes a cache, or whose cache step fails, says so in a note after the reply;
`xlii doctor` shows the row's cache next to the model's caps.

A face talk seat on a `gemini_native` brain keeps one thread for the sitting,
as on an Anthropic brain: the system instruction is the rail alone, and each
turn's changed context (bearings, recall, the desk note) rides after your
message in that turn, where it stays. The history is then one stable prefix
that Google reads from cache on the next turn, and each tool round goes back
with its thought signatures. The REPL and one-shots on Gemini send the system
prompt whole, as before.

## A pack — `/jam` (nested `/gigwork jam`)

A jam is not swarm, not fleet, not a crew UI. Caps are mandatory.
`write: false` is locked.

```text
/jam ls
/jam second-opinion is this migration safe to run twice?
/gigwork jam second-opinion is this migration safe to run twice?
```

Stock `second-opinion`: home explore + one gig, merge `synth_conflicts`
(agreements, conflicts, verdict). `home` is the home brain, whatever it is,
and the merge runs on it; `xai` is xAI only. The stock `"gig"` slot binds to the first
allowlisted — else the sole — configured provider, so the recipe works the
moment one `/gigwork add` exists.

Other stock presets: `debate` (gig speaks first, same merge), `scout` (two
gig passes, `concat_digest`, no synthesis call). Compose your own with
`/jam add <name> <backend[:kit][@model]>… [--merge …] [--cap N]`.

The orchestrator may pass `jam="second-opinion"` on `dispatch_subagent`
only when every foreign member is on `gigwork.defaults.allow`. Investigate
sub-queries on a heavy deep-search hop accept `jam=` / `gig=` on
`request_deep_search`, and fall through to `gigwork.defaults.investigate_jam`
or `investigate_gig` when the call site is unset (not both). Hire is
allowlist-gated; a failed hire does not fall back to home.
Do not pass `gig=` and `jam=` together.

## Not this

| Surface | What it is |
| --- | --- |
| `/delegate` / `/cursor` | External **CLI** products. Their tools, their login. |
| `/consult` | One-shot HTTP opinion. No tool loop. |
| `/swarm` | Parallel **writers** in worktrees. |

## See also

- `/howto home` — orchestrator larynx vs gig hire
- `/describe gigwork` · `/describe jam`
- `/howto review` — `/consult` as a one-shot second brain
- GUIDE "Gigwork" section
