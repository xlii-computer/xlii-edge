# /brain · xlii brain

The **brain posture**: who does the thinking for the whole house. It sits
beside LIVE/DARK. The meter says whether anything thinks; the posture says
who does.

```
/brain                         where the house stands, and what is designated
/brain multi                   multi-brain: every seat, tier and gig on its own brain
/brain one                     one-brain: everything through the one designated provider
/brain paranoid                paranoid: everything through the paranoid provider, strict
xlii brain                     the same, from a shell
xlii brain one                 flip from a shell
xlii brain designate one kimi                      name the one-brain provider
xlii brain designate one ollama --model llama3:70b pin one model for every rung
xlii brain designate one kimi --lenient            what cannot move carries on elsewhere
xlii brain designate paranoid ollama               name the paranoid provider
```

**Designate first, in calm weather.** A position names its provider once,
in config (`brain_posture` in `config.json`). `xlii brain designate` refuses a
provider whose key is not set (a keyless local one, such as Ollama, passes),
then asks it one short question so a flip never finds a dead failsafe.
One-brain is strict unless you say `--lenient`. Paranoid is always strict.
Designating leaves a line in the house audit, as a flip does. If the
designated provider's row or key goes away later, a flip still goes through,
and every brain turn is then refused with a sentence that names the posture
and the provider.

**The flip names no provider and rewrites nothing.** It writes one small file
beside the power file. No seat, tier or gig setting changes, so `/brain multi`
puts every brain back exactly as it was. The file outlives a restart. A flip to
a position with nothing designated is refused and says how to designate one.

While the house is on one-brain or paranoid:

- a seat, tier, gig or jam member naming another provider runs on the
  designated one, at the same rung (fast, expert, top), or on the pinned model;
- a seat naming `model:<id>` runs there too: its pin is set aside while the
  posture holds;
- `home.then` (the next brain when one refuses) is off: a fallback to another
  brain would undo the flip;
- a `/consult` judge moves with everything else, and its answer says it was not
  an independent judge. Only a judge that *is* the designated gigwork row stays;
  a judge named after a vendor moves, whatever the row is called;
- the evaluator's judges (Jev, Clef, Gemini) are asked on the designated
  provider instead: the `evaluate` tool, lint passes, the claim check and
  rankings. Their verdicts say `stated`: a chat model's own probabilities,
  not a calibrated vendor's. A state with pictures is refused. Under paranoid
  the routing check uses the house map's own score and the watch scores
  headlines by keyword, so neither sends anything.

**Running sessions and daemons follow changes automatically.** After a flip
from another window or a new `xlii brain designate` (new provider, model pin,
strictness, or edited/removed provider row), a running process picks up the
change on its next brain pick or plain turn with no restart (printing a short
line when a session moves). A turn already in flight finishes on the backend
it started with, and an in-flight seat run finishes on the backend it was given
when multi-brain returns (the next run picks afresh). A connection to
`xlii serve --ws` keeps the brain it opened with in the same way: opened under
one-brain or paranoid, it stays on the designated provider after multi-brain
returns, until it reconnects.

**In a face.** The menubar's `m · 1 · p` pill beside LIVE/DARK shows the
posture and flips it, on the desk only (a phone's glass shows the posture and
names no provider). Config has a row for the one-brain provider, one for
strict or lenient, and one for the paranoid provider. Designating there saves
first, then asks the provider one short question and shows the result; a
failed test does not undo the designation (under DARK or paranoid the
designation is saved without running the test until it is off). "Not set" is
not offered for the position in force: flip to multi-brain first to clear it.
In the terminal, Enter on a provider row only cycles a choice; the row beneath
it designates, once.

**A flip while a turn is running.** `/brain` can be typed while a turn runs,
and the pill can be pressed. A flip to **paranoid** (from a face or from
`xlii brain paranoid` in a shell) acts as a brake across every running process
— the face you flipped in, other windows, the daemon, seats, workers and phone
turns. The posture file is the signal, checked in the kernel and worker loop
before every model call (including the first) and before tool execution:

- a model call already sent cannot be taken back — its answer still arrives
  and is recorded honestly on the ledger, but no tool runs after it and no
  further call goes to the old provider;
- a turn already running on the paranoid provider is never stopped (asking
  `/brain paranoid` again leaves it running; designating another provider for
  paranoid while it runs stops it);
- a shell line the owner typed (`!…`) is left alone — only agent turns stop;
- a flip to one-brain or back to multi-brain stops nothing: running turns
  finish where they started, and the next turns move (back to each seat's own
  brain under multi-brain, or to the designated provider).

**Not yet in this build.** The flip moves every brain pick, but it does not
yet stop what cannot move:

- xAI's server-side tools (web search), media, voices, speech-to-text and the
  stores still go where they always went, under
  strict too. Nothing refuses yet, so `--lenient` changes nothing yet, and
  paranoid does not yet mean that nothing leaves the paranoid provider.

`$XLII_BRAIN_POSTURE` (`multi`, `one` or `paranoid`) sets the posture for one
run. Where it and the file disagree, the stricter wins: an environment can
tighten a run, never loosen the house. A posture file that cannot be read
counts as paranoid.

Only a person at the desk flips the posture, as with `/dark`. No seat can.
The words are `/brain` and `xlii brain`; "posture" on its own is the Lab and
Mojo switch.

See also `/home` (who home is when the posture is multi-brain) and `/dark`.
