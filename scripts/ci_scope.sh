#!/usr/bin/env bash
# Is this change proposals-only? Prints `proposals` or `code`.
#
#   scripts/ci_scope.sh <base>            committed diff <base>...HEAD (CI)
#   scripts/ci_scope.sh <base> --tree     plus uncommitted + untracked files (local gate)
#
# `proposals` means every changed path is under proposals/ — design text no test
# reads (tests that touch proposals build their own in tmp dirs). Those changes
# skip pytest and the smoke/scan jobs in CI and pytest in scripts/pr_gate.sh:
# a proposal PR ran the full suite twice (desk + CI) and the owner paid for it
# (2026-10-24, "$100 from github last month"). Anything else, or an empty or
# unreadable diff, is `code` and pays the full run.
set -uo pipefail

base="${1:-}"
tree="${2:-}"
[ -n "$base" ] || { echo code; exit 0; }

files="$(git diff --name-only "$base"...HEAD 2>/dev/null)" || { echo code; exit 0; }
if [ "$tree" = "--tree" ]; then
    files="$files
$(git diff --name-only HEAD 2>/dev/null)
$(git ls-files --others --exclude-standard 2>/dev/null)"
fi
files="$(printf '%s\n' "$files" | sed '/^$/d' | sort -u)"

[ -n "$files" ] || { echo code; exit 0; }
if printf '%s\n' "$files" | grep -qv '^proposals/'; then
    echo code
else
    echo proposals
fi
