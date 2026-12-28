---
id: jev
name: Jev (TypeSafe System One)
description: "A calibrated System-One decider — score, classify, choose, and check typed questions about any state at pennies-and-milliseconds. Qualify a firehose (rank 200 RSS items, triage every inbox message) without a writer model in the loop. Verdicts out, never prose."
categories: [decision, classification, research]
effect: read-only
trust: subscription
auth_type: header
auth_env_vars:
  - TYPESAFE_API_KEY
actions:
  - id: set
    description: Store the TypeSafe API key in the vault (from typesafe.ai)
    params:
      TYPESAFE_API_KEY: {secret: true, store: true, required: true, description: "API key from typesafe.ai — stored in the vault, never in the manifest"}
    output: raw
  - id: score
    description: >-
      Score one state against typed questions. The workhorse call — batch several
      named questions in ONE round-trip. Each question is {type, instructions, criteria}:
      `noul` (a calibrated 0-1 belief; criteria = a map describing the axis),
      `choice` (pick one key; criteria = a map of key→description, returns confidence+probabilities),
      `score` (an ordinal; criteria = an ordered array of level descriptions, returns confidence+legend+probabilities).
      Returns the typed verdict blob verbatim for a task/code threshold — NEVER narrated by a writer.
    method: POST
    url: https://api.typesafe.ai/v1/systemone
    headers:
      Authorization: "Bearer ${TYPESAFE_API_KEY}"
      Content-Type: application/json
    params:
      state: {required: true, description: "The thing to decide about — a string, object, or array (an RSS item, an inbox message, a candidate, a whole conversation)."}
      questions: {required: true, description: "A map of {name: {type: noul|choice|score, instructions: '...', criteria: <map for noul/choice | ordered array for score>}}. Batch several — one round-trip answers them all."}
      model: {default: "jev-latest", description: "Jev model tag; jev-latest unless pinning a version."}
    response_shape: "{model, answers: {<name>: {type, noul | choice+confidence+probabilities | score+confidence+legend+probabilities}}, usage}"
    output: schema
  - id: rank
    description: >-
      Rank MANY items on one axis in a single batched call — a calibrated score
      per item, no writer in the loop. The builder expands one named `score`
      question per item (an array state under one question returns a single
      useless aggregate — probed live; never do that). items = JSON array of
      strings/objects or a comma list; axis = the dimension; levels = optional
      ordered legend array (default: a generic 1-10).
    method: POST
    url: https://api.typesafe.ai/v1/systemone
    headers:
      Authorization: "Bearer ${TYPESAFE_API_KEY}"
      Content-Type: application/json
    input_builder: jev-rank
    params:
      items: {required: true, description: "The things to rank — JSON array (strings or objects) or a comma list. Each becomes its own named question; per-call cap 64."}
      axis: {required: true, description: "The dimension to score on, e.g. 'usefulness in a machine shop'."}
      levels: {description: "Optional ordered JSON array of level descriptions (the legend that calibrates the number). Default: a generic 1-10."}
      model: {default: "jev-latest", description: "Jev model tag; jev-latest unless pinning a version."}
    response_shape: "{model, answers: {<item-slug>: {type: score, score, confidence, legend, probabilities}}, usage}"
    output: schema
    output_transforms:
      - {op: flatten_map, from: answers, into: rows, key_as: item, value_as: verdict}
      - {op: lift, from: verdict, list: rows}
    output_renderer: table
    output_renderer_args:
      header: jev rank
      list_key: rows
      columns:
        - {key: item, label: item, max_width: 40}
        - {key: score, label: score 0-9, max_width: 9}
        - {key: confidence, label: conf, max_width: 6}
  - id: evaluate
    description: >-
      Alias of `score` for the single-`noul`-question intent: "how much does this state
      satisfy <axis>?" Pass one noul question in `questions`; the returned noul IS the
      calibrated belief (no confidence field — the value is the belief). Threshold it in code/task.
    method: POST
    url: https://api.typesafe.ai/v1/systemone
    headers:
      Authorization: "Bearer ${TYPESAFE_API_KEY}"
      Content-Type: application/json
    params:
      state: {required: true, description: "The thing to evaluate."}
      questions: {required: true, description: "One or more noul questions {name: {type: noul, instructions, criteria}}."}
      model: {default: "jev-latest", description: "Jev model tag."}
    response_shape: "{model, answers: {<name>: {type: noul, noul: <0-1>}}, usage}"
    output: schema
  - id: choose
    description: >-
      Pick one option from a fixed set. Pass a `choice` question whose criteria is a
      map of key→description; returns {choice, confidence, probabilities{key:p}}. Code
      acts on the chosen key — the routing decision, not a paragraph about it.
    method: POST
    url: https://api.typesafe.ai/v1/systemone
    headers:
      Authorization: "Bearer ${TYPESAFE_API_KEY}"
      Content-Type: application/json
    params:
      state: {required: true, description: "The thing to classify/route."}
      questions: {required: true, description: "One or more choice questions {name: {type: choice, instructions, criteria: {key: description, ...}}}."}
      model: {default: "jev-latest", description: "Jev model tag."}
    response_shape: "{model, answers: {<name>: {type: choice, choice, confidence, probabilities}}, usage}"
    output: schema
  - id: check
    description: >-
      A yes/no gate as a `noul` question — "does this state pass <criterion>?" The
      returned noul is the pass-confidence; code compares it to a threshold (e.g. 0.5)
      it owns. A fail-safe pre-screen, never the final authority (laws own thresholds).
    method: POST
    url: https://api.typesafe.ai/v1/systemone
    headers:
      Authorization: "Bearer ${TYPESAFE_API_KEY}"
      Content-Type: application/json
    params:
      state: {required: true, description: "The thing to check."}
      questions: {required: true, description: "One or more noul questions phrased as pass/fail criteria."}
      model: {default: "jev-latest", description: "Jev model tag."}
    response_shape: "{model, answers: {<name>: {type: noul, noul: <0-1>}}, usage}"
    output: schema
---

# Jev — a System One decider on the specialist rails

Jev (TypeSafe's *System One*) is a **calibrated decider**, not a chat brain. You
hand it a `state` and one or more **typed questions**, and it returns a typed
**verdict** — a number, a chosen key, an ordinal — with calibrated confidence, in
~200–490ms for a handful of questions. It does not write prose, and its output
must never be handed back to a writer model to be narrated. **Grok writes; Jev
decides.**

The whole point is *qualifying a firehose*: scoring 200 RSS items, ranking 50
search hits, classifying every inbox message, keep/drop-ing every tool result in
a compaction pass — work that is absurd to do with a per-item writer call, but
practical at Jev's pennies-and-milliseconds. Pipe it through `/tasks`:

```
arxiv.search  →  jev.score (relevance noul per item)  →  keep top 3
```

No frontier model in that loop. The verdict is the product.

## Setup

```
/plugin call jev.set          # stores TYPESAFE_API_KEY in the vault (once)
```

The key lives in the vault, **never in this file**. With no key, the plugin is
simply absent — it never crashes and never silently skips a real safety check
(a check that matters falls back to the real judge; see the law below).

## The four decide verbs (all one POST under the hood)

All hit `POST https://api.typesafe.ai/v1/systemone`. The verb names document
intent; the shape is always `{state, model, questions}`, and **you may batch
several named questions in one call** — that is the cheap path, use it.

### `score` — the workhorse

Batch mixed question types in one round-trip:

```
/plugin call jev.score \
  state="Fanuc Oi-MF alarm 411 servo — excessive position error on X" \
  questions='{
    "cnc_relevant": {"type": "noul",
       "instructions": "How relevant is this to CNC machining / g-code / this shop?",
       "criteria": {"high": "directly about CNC/g-code/machine faults", "low": "unrelated"}},
    "urgency": {"type": "score",
       "instructions": "How urgent for a working shop?",
       "criteria": ["not urgent", "worth a look", "same-day", "line-down"]}
  }'
```

Per answer TYPE in the response:

- **noul** → `{"type":"noul","noul":<0-1>}` — the value **is** the calibrated
  belief; there is no separate confidence.
- **choice** → `{"choice":<key>, "confidence":<0-1>, "probabilities":{key:p}}`.
- **score** → `{"score":<float>, "confidence":<0-1>, "legend":{i:label},
  "probabilities":{i:p}}`.

### `evaluate` / `check` — single-axis noul

"How much does this satisfy X?" / "Does this pass X?" — a `noul` question. The
returned number is what your **code or task** thresholds. Jev only scores; the
threshold is yours.

### `choose` — pick one from a fixed set

A `choice` question with `criteria` = `{key: description, …}`. Returns the chosen
key plus a probability per key. Route on the key.

## The law (why `output: raw`, never `interpret`)

The verdict is a decision, not a draft. It goes to a task step or code that
compares it to a threshold **the code owns** — it must never be fed to a writer
to be re-narrated. That is the discipline the whole plugin exists to keep:

1. **One laptop, no key, still runs.** No `TYPESAFE_API_KEY` ⇒ the plugin is
   absent, not a crash, and never a skipped safety check.
2. **Secrets are vault-only** — never in this markdown, never on a task ticket.
3. **Code owns thresholds; Jev only scores.** Cheap ≠ "route safety checks
   through it": pytest/CI stay the oracles; Jev qualifies streams and
   pre-screens, it does not decide what is correct.

## Cost

Effectively free at these volumes — score every RSS item, classify every inbox
message, re-rank every pane, freely. The design assumes abundance: batch many
questions per call and run at volume. No rate/spend guards — the only guards
that matter are calibration (proven on real data) and the fail-safe (Jev-down ⇒
fall back to the real judge, never "no check").
