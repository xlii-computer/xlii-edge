#!/usr/bin/env bash
# Which ref the local gate's proposals-only rule compares against (2026-11-02).
#
# The branch's own upstream when it has one: everything already there passed a
# full gate before it was pushed (the push hook), so a push that adds only
# proposals/ since then needs no pytest. Work lands on dev (CLAUDE.md), and dev
# carries code main does not — compared against origin/main, a one-file proposal
# on dev ran the full suite (owner: "time is money"). A branch with no upstream
# yet compares against origin/main, as before. CI does not use this: a PR into
# main is scoped against main (test.yml).
#
#   scripts/scope_base.sh        prints the ref, or nothing when neither exists
up="$(git rev-parse --abbrev-ref --symbolic-full-name '@{upstream}' 2>/dev/null || true)"
if [ -n "$up" ] && git rev-parse --verify -q "$up" >/dev/null 2>&1; then
    echo "$up"
elif git rev-parse --verify -q origin/main >/dev/null 2>&1; then
    echo "origin/main"
fi
