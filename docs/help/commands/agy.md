# /agy

Drive Google Antigravity (`agy`) from inside your xlii session. `/agy` is a
permanent alias for `/delegate agy`: it spawns xlii's ACP bridge (`xlii.agy_acp`)
in the current project, drives the `agy` CLI over multi-turn `stream-json`, and
streams its read/propose/edit loop back into the REPL. Works from both the
`code` and `chat` REPLs.

Like `/cursor`, `/agy` is a model-host harness and honors `--model <name>`
(default `gemini-4-neon-xhigh`, Google's top tier; also `gemini-4-carbon-high`,
`gemini-4-hydrogen-*`, `gemini-4-argon-*`, `gemini-pro-orchestrator-neon`,
`gemini-3.8-flash-*`, `claude-opus-5-5-high`, `claude-sonnet-5-5-high`,
`gpt-oss-120b-medium` — the list `agy models` prints). A family name picks its
top level: `--model gemini-4-neon` is `-xhigh`, `--model gemini-4-carbon` is
`-high`. Sarah's coding router runs its agy lane on this default.
Use `--plan` or `--ask` for read-only turns.

## Usage

```
/agy [--plan|--ask|--agent] [--model <name>] [--context] [--reject] <task>
/agy new <name> [--plan|--ask] [--model <m>] [--context]
/agy @<name> <task>              drive (or open) a named session
/agy @<name> --bg <task>         drive it as a background job (keep working)
/agy ls | close <name> | switch <name>
/agy on [<name>] | off           harness-as-a-mode (bare input drives it)
/agy swarm <plan.md> [--vectors a1,c] [--go] [--keep]
/agy plugin                      export .agents/plugins/xlii/ bundle
```

- `--context` — hand xlii's live tab manifest to the harness **and** register
  xlii's DeepContext MCP into `.agents/mcp_config.json` (same handoff shape as
  `/cursor --context` and `/grok-build --context`).
- `/agy plugin` (or `xlii agy plugin` from the shell) — export xlii as a
  first-class Antigravity workspace plugin under `.agents/plugins/xlii/`
  (`plugin.json`, `mcp_config.json` registering `xlii-deep-contexts`, `hooks.json`
  wiring `scripts/pr_gate_hook.sh` to `PreToolUse` on `run_command|Bash`, and
  `rules/AGENTS.md`).
- Session verbs, foreground mode, background jobs, and swarms mirror `/cursor` —
  swap the command name only.
- The model's thinking arrives as ACP thought updates, never as answer text:
  the REPL shows one dim `· thinking…` mark per run of them, as it does for any
  ACP harness that sends them. A turn's token usage, when `agy` reports it,
  prints after the answer as `note: usage: 1,200 in · 300 out · 800 cached`
  and stays on the bridge's session totals.

## Driver: the agy CLI (default) or the Antigravity SDK in-process

By default every `/agy` turn (and every `delegate_harness` call to `agy`) runs
the `agy` CLI through xlii's ACP bridge. With the `google-antigravity` Python
SDK installed in xlii's interpreter, the owner can run the session
**in-process** on the SDK instead. The SDK needs protobuf 7; `xai-sdk` 1.19
and older refuse it (`import xai_sdk` raises *Unsupported protobuf version*)
and 1.21 accepts it, so install the two together:
`pip install google-antigravity "xai-sdk>=1.21"`. Then set in
`~/.config/xlii/config.json`:

```json
{ "agy_driver": "sdk" }
```

`"cli"` (or the key absent) keeps the CLI. With `"sdk"`:

- **Same posture as the CLI.** `--plan` / `--ask` turns get read-only tools only
  (view, list, search, find — no writes, no commands, no MCP, no web). An agent
  turn asks the same permission question the bridge asks; allowed, it adds file
  create/edit and `run_command` — what `agy --mode auto` does, nothing wider.
  `--reject` reads only. Every turn runs under an explicit deny-all policy with
  one allow per enabled tool; file tools stay inside the project.
- **Gemini models only.** The `--model` id's suffix is the thinking level
  (`gemini-4-argon-high` → `gemini-4-argon`, high; `-xhigh` is the SDK's
  extra_high). Claude, gpt-oss and the orchestrator ids run on the CLI.
- **A Gemini API key, not the agy sign-in.** The SDK reads the key the gemini
  brain reads: the vault first (`xlii auth set gig GEMINI_API_KEY`), the
  `GEMINI_API_KEY` environment variable second. It is spent only while the
  house is LIVE: a session already open on the SDK refuses its turn while DARK.
- **Thoughts and usage.** Thinking streams as `agent_thought_chunk` events on
  the same path the bridge feeds; each turn ends with one note —
  `agy sdk · in … · cached … · out … · thoughts …`.
- **Falls back to the CLI.** SDK not installed, a non-Gemini model, the house
  DARK, no key, or the SDK failing to start: the turn runs on the agy CLI, with one
  `note: agy sdk driver not used — <why>; this runs on the agy CLI`.

`/status` shows the driver under `harness/agy` when it is set to `sdk`.

## See also

- `/delegate` — the unified harness surface; `/agy` is its Antigravity alias.
- `/cursor` — Cursor Composer (model-host; supports `--model`).
- `/claude` — Claude Code; ACP via Zed's `claude-code-acp` adapter, else one-shot `claude -p`.
- `/grok-build` — Grok Build over the same ACP session machinery.

Deep dive: `/howto bridges`
