---
id: procedure-order
kind: procedure
comparisons: [procedure-order]
# A checklist / traveler / runbook — steps that must happen in order. NOT code,
# NOT a shell script. Same walk engine as shell-safety, different vocabulary:
# this is the genericity proof (proposals/lint.md L4) — a non-code domain that
# lints with a pack-only change, `git diff xlii/lint.py` empty.
#
# The vocabulary is the step words this procedure knows.
vocabulary:
  - start
  - work
  - inspect
  - approve
  - ship
# Each completed step turns its flag on until (if ever) something cancels it.
# ``reject`` cancels approval — the classic re-work loop.
state:
  - {word: work, persists: work-done, note: "the build step is complete"}
  - {word: inspect, persists: inspected, note: "QA has looked at it"}
  - {word: approve, persists: approved, "off": reject, note: "sign-off; a reject sends it back"}
# A step is only legal once its prerequisite step is done.
requirements:
  - {word: inspect, needs: work-done, note: "cannot inspect what was never built"}
  - {word: approve, needs: inspected, note: "cannot approve what was never inspected"}
  - {word: ship, needs: approved, note: "cannot ship without an approval"}
---

# procedure-order

The genericity gate's proof. A procedure — a shop traveler, a release runbook,
an onboarding checklist — is sticky state on paper: each step stays done until
an event undoes it, and a later step is illegal before its prerequisite. That
is exactly `set -e must precede the rm`, written as a job instead of a script.

Same walk engine, zero engine edits. If linting this required touching
xlii/lint.py, the domain leaked into the engine — the gate would have failed.
The domain lives here, in the pack.
