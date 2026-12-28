# /jam

A **jam**: named brains answer the same question, then one merge.

Who + how many + merge policy + budget cap. `write: false`. Not swarm, not
fleet, not a crew UI. Nested form:
`/gigwork jam second-opinion <question>`.

The orchestrator may `dispatch_subagent(jam="second-opinion")` when
every foreign member is on `gigwork.defaults.allow`. Investigate hops on
a deep-search turn accept the same pin, or
`gigwork.defaults.investigate_jam` when the call site is unset.

## Usage

```
/jam <name> <question>
/jam ls
/jam add <name> <backend[:kit][@model|@rung]>… [--merge synth_conflicts|concat_digest] [--cap N]
/jam rm <name>
/gigwork jam second-opinion <question>
```

Stock jams:
- `second-opinion`: the home brain's explore pass and the default gig's,
  merged with `synth_conflicts`.
- `debate`: the same two brains, gig first.
- `scout`: two gig passes, joined as a digest.
- `fast` and `expert`: one home member on that rung. These are the tiers of
  the same names.
- `heavy`: four home members on `expert` with the `research` kit, merged on
  `top`. This is the heavy tier. Before it runs, it prints what it should cost.
  One member per run may fan out with `deep_research`: up to six searches,
  then one gap-filling wave, planned on that member's own brain. The first
  member to call it takes it, and the receipt names that member.

`gig` slots bind to your default provider, so `/gigwork add` one first.

Kits: `explore` (read and search the project), `research` (explore plus
the live web, using the provider's own search), `bash`, `general`.

Members: `home` is the home brain, whatever it is (Claude on a Claude
home). `xai` is xAI only. Any other name is a configured gig. `@` takes a
model id or a rung of that brain's ladder (`fast`, `expert` or `top`; see
`rungs` in `/help gigwork`). For example, `home@top` is Opus 5.5 on a Claude
home, and `kimi@fast` is Kimi's fast rung.

The merge runs on the `top` rung (`merge_rung` in the jam's config). It runs
on the jam's own brain when every member is on one gig, and on the home
brain otherwise. A one-member jam has no merge: its answer is the jam's. A
member or merge that cannot be reached (no key, no xAI client) stops the
jam by name before the first pass.

Every jam is also a tier. `/tier second-opinion` or
`>>second-opinion <question>` runs the jam and puts the merged answer in
the thread as the reply. A one-member jam runs as a full turn on that
member's brain and rung. Shadow a stock jam to move its tier: a
`gigwork.jams.fast` entry with members `[kimi@fast]` makes `/tier fast`
answer on Kimi.

Crews live in `gigwork.jams` (`/jam add` writes them).

## When

Second opinion, a debate, or a scout sweep. If you want one hired brain,
use `/gigwork`. If you want writers in worktrees, that is `/swarm`.
