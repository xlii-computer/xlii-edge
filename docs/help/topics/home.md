# Open home — brain, memory, and extras

xlii is composable on three independent axes. **Home** is the config role for
which chat API drives the orchestrator (the larynx). **Gigwork** is a separate
hire for one bounded worker pass. **Project storage** picks the memory backend
for `search_project` / sync. Do not collapse them into one provider blob.

`/howto home` attaches this page.

## Your three choices

Onboarding asks these once, each with what it costs and how to change it
later — nothing here is permanent.

| Choice | The honest trade | Change later |
| --- | --- | --- |
| **Brain** — who answers your turns | Grok (xAI), Claude (Anthropic), Gemini (Google), OpenAI, Bedrock, Kimi, Meta Muse, and local models (Ollama, vLLM, llama.cpp, LM Studio) all run as home brains. Native adapters bring prompt caching, reasoning controls, ladders and server tools; workers stay on a pool or follow the home. | `/home <provider>` |
| **Scale** — how workers get credentials | a pool of worker keys minted by your xAI management key is simple on one desk; workers can instead run on the home brain itself. Per-box identities (no keys at all) come later, once a second box runs a brain. | `/home <provider> --workers pool\|home` |
| **Memory** — where search_project looks | your local files are always the truth; the remote store is a searchable mirror, and you choose whose: xAI Collections, Pinecone, or local only (no extra keys). | `xlii onboard --switch --storage collections\|pinecone\|local` |

`/home brain` shows what you chose; `/home <provider>` switches the brain
without touching anything else in the `home` block.

## Three axes (capability matrix)

| Axis | Question | Config | xAI default | Foreign option |
| --- | --- | --- | --- | --- |
| **Brain** | Which API drives the orchestrator / default workers? | `home.provider` in `config.json` | absent or `"xai"` — today's `ClientPool` path | OpenAI-compat gigwork name (`kimi`, `ollama`, …) |
| **Memory** | Where does project RAG live? | `project.storage` | `collections` (default) | `local` · `pinecone` |
| **Extras** | Imagine, Live Search, management mint, billing | capability tags on the home backend | present on xAI home | omitted + honest status on foreign home |

Absent a `home` block, behavior is byte-identical to today's xAI-configured
install. Opt in; no migration cliff.

### Extras matrix (xAI-only vs orchestrator)

These are **xAI extras** — capability-tagged, not vendor adapters. When the
orchestrator home lacks a cap, the tool is **omitted from schemas** and the
command surface **fails closed or stays hidden** with an honest status line.
No fake endpoints, no hangs on `api.x.ai`.

| Extra | Surface | xAI home | Anthropic home (native) | Other foreign home (orchestrator) |
| --- | --- | --- | --- | --- |
| Project recall | `search_project` (local `StorageBackend`) | yes | yes | yes |
| Live Search plane | `web_search` / `x_search` / `code_execute` | yes | `web_search` and `code_execute` run on Anthropic's server tools; `x_search` refused by name (no X search) | stripped from orchestrator schema |
| Imagine | `/imagine`, `generate_image` | yes | schema stripped; `/imagine` hidden | schema stripped; `/imagine` hidden from slash registry |
| STT | voice notes on `xlii ask` | yes | audio kept; transcription skipped with message | audio kept as attachment; transcription skipped with message |
| Live Search deep hop | `/tier heavy`, auto deep search | yes | prints *this home has no Live Search extra.* | prints *this home has no Live Search extra.* |
| Management mint | bare `xlii setup` (xAI key ritual) | yes | skipped — `/home anthropic` | skipped — use `xlii setup --provider` |
| Billing hub | `/account`, management API | yes | unavailable without xAI management key | unavailable without xAI management key |

Dual-plane workers (`home.workers = "pool"` with populated `keys[]`) keep xAI
server and media tools on **workers** only — Kimi mouth, grok hands. The
orchestrator larynx still follows the foreign column above.

Parked: a future media or Live Search adapter for foreign vendors is a **new
proposal** — this matrix documents today's honest degradation only.

## Home vs gig

| Surface | Meaning | Status badge |
| --- | --- | --- |
| **`home.provider`** | Orchestrator larynx for this install | `home[kimi]` |
| **`/gigwork kimi …`** | One hired worker pass on xlii's tools | `gigwork[kimi]` |
| **`/plan --with kimi`** | Hired planner chair for that plan session | `PLAN·gigwork[kimi]` |

`home.provider` names an entry under **`gigwork.providers`** — not a second
endpoint map. The reserved name **`xai`** is the builtin home; do not `/gigwork
add xai`. A Kimi-home user can still `/gigwork deepseek …` or run xAI workers
when `keys[]` is populated.

Homonyms (do not confuse):

- **Home desk** / `scratch/home` / `home://` — roam folder and panel hub, not
  the larynx config.
- **`HomeBackend`** — existing xAI ChatBackend wrapper when `home.provider` is
  xAI.

## Parallel first-run (no management key)

When you do not have (or do not want) an xAI management key, provision a
foreign home in one step:

```text
export KIMI_API_KEY=...
xlii setup --provider kimi
```

`--provider` writes the gigwork block (same shape as `/gigwork add`), sets
`home.provider`, skips the xAI key mint, runs the companion naming ritual, and
does **not** pin `orchestrator_model` / `worker_model` / `chat_model`. The
orchestrator uses the provider's `model` field. Refuses `--provider xai`.

Bare `xlii setup` with a management key is unchanged (today's xAI ritual). If
home is already foreign, bare setup skips the mint and prints a reminder.

Optional model override:

```text
xlii setup --provider ollama --model llama3.2
```

Rollback: delete the `home` block from `config.json`.

## Workers under foreign home

`home.workers` controls default worker dispatch when no gig is named:

- omit + xAI home → `"pool"` (multi-key swarm)
- omit + foreign home → `"home"` (same larynx, one client; concurrency still
  capped by `max_parallel_workers`)
- explicit `"pool"` or `"home"` wins
- foreign + `"pool"` + empty `keys[]` → **boot error** (names `home.workers` /
  `keys[]`)

New persona projects under foreign home init as **local FTS** (or your chosen
`storage`), never as an xAI Collection. Existing Collections personas keep their
`collection_id`; with empty `keys[]` search degrades to LocalIndex instead of
refusing the session.

## Memory backends (project field)

| `project.storage` | Backend | Typical init |
| --- | --- | --- |
| `collections` (default) | xAI Collections | `xlii init` |
| `local` | SQLite FTS5 floor | `xlii init --local` |
| `pinecone` | shared index + per-project namespace | `xlii init --storage pinecone` |
| `drive` | local index + copies on your Google Drive | `xlii init --storage drive` |

**Local files are truth.** Remote memory (Collections or Pinecone) is a mirror
+ RAG layer — sync pushes from disk; search can degrade to the local FTS floor
when the remote is unreachable.

Global Pinecone + embedding config lives under **`memory.pinecone`** and
**`memory.embedding`** in `config.json` — never a top-level key named `storage`
(that word is the project field and the `xlii.storage` LocalIndex module).

See `/howto storage-backends` for the protocol, conformance suite, and Pinecone
on-ramp.

## Teardown — do not mix janitors

| Command | Scope |
| --- | --- |
| **`xlii memory gc`** | Pinecone namespaces tagged with this install's `install_id` |
| **`xlii memory reindex`** | Re-embed this project's Pinecone namespace |
| **`xlii gc`** | Orphan **xAI Collections** only |
| **`xlii sweep`** | Inventory / cleanup of Collections, registry ghosts, keys |
| **`xlii destroy-all`** | Collections revoke + local wipe for this body — **Collections only** |
| **`xlii project rm`** | Drop a project; deletes its Collection(s) **or** owned Pinecone namespaces |

`xlii destroy-all` does **not** drop a Pinecone shared index or walk foreign
namespaces — run `xlii memory gc` separately or a Pinecone-only machine looks
clean while vectors remain.

## Doctor and status

- Empty `keys[]` is **ok** when `home.provider` is foreign (*no xAI chat keys —
  home is …*).
- Foreign home with unset `api_key_env` is **bad**.
- Status shows **`home[kimi]`** beside **`gigwork[kimi]`** — larynx vs hire.
- Session cost may show **`?`** under foreign home when pricing is unknown.

## See also

- `/howto install` — bare `xlii setup` vs `--provider`
- `/howto gigwork` — hiring a brain for one pass (not home)
- `/howto storage-backends` — Pinecone on-ramp + adapter authoring
- `/howto config-models` — keys, models, env vars
- `/describe setup` · `/describe destroy-all`
