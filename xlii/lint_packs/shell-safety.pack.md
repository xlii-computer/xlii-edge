---
id: shell-safety
kind: shell
comparisons: [shell-safety]
# The words a POSIX-ish shell script knows that this pack reasons about.
# Not exhaustive — the walk (L1) flags a word outside vocabulary only when
# the comparison asks it to; here vocabulary anchors the state/requirement
# rules below.
vocabulary:
  - cd
  - export
  - set
  - rm
  - source
  - trap
# What persists until changed — the general form of modality, as shell state.
# ``set -e`` turns errexit ON; ``set +e`` turns it back off.
state:
  - {word: cd, persists: cwd, note: "the working directory sticks until the next cd"}
  - {word: export, persists: env, note: "an exported var stays set down the file"}
  - {word: "set -e", persists: errexit, "off": "set +e", note: "changes what a later failure does"}
# What must hold before a thing is legal. A destructive command wants errexit
# already on, so a mid-script failure aborts instead of barreling ahead — the
# finding fires when such a command runs while errexit is still off (set -e came
# too late, or never).
requirements:
  - {word: rm, needs: errexit, note: "a destructive rm should run under set -e"}
limits:
  # The envelope for this comparison. Filled per-instance; blanks are fine at
  # design time — a machine card or project bind supplies real values.
  max_pipeline_depth: null
---

# shell-safety

A starter shell pack: the sticky words, the one ordering requirement, and an
empty envelope for a project to fill. The L1 walk reads this to flag `set -e`
placed after the command it was meant to guard, a `cd` whose failure isn't
handled, and an exported var used before it is set.

This pack ships as a TEMPLATE — proof the engine is domain-blind, not the
product. The product is the second pointer a user fills for their own domain.
