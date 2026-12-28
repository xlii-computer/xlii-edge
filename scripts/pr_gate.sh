#!/usr/bin/env bash
# The PR gate — the same checks CI runs (.github/workflows/test.yml), locally,
# in fail-fast order, with a receipt.
#
#   scripts/pr_gate.sh            run every check; on green, stamp the marker
#                                 (pytest skipped when only proposals/ changed)
#   scripts/pr_gate.sh --check    exit 0 iff the marker matches the CURRENT tree
#   scripts/pr_gate.sh --quick    everything except pytest (iteration aid; never
#                                 stamps the marker)
#
# The marker (.git/pr-gate.ok) records a fingerprint of the exact working tree
# the gate passed on: HEAD's tree + tracked diff + untracked file contents. Change one
# byte and it is stale. The Claude Code PreToolUse hook (scripts/pr_gate_hook.sh)
# refuses `git push` and `gh pr create` until --check passes, so nothing CI will
# run on can leave the machine unseen by the gate. Keep the step list in sync with test.yml (and security-scans.yml's Trivy + Gitleaks) — those files are the
# contract, this one is their local mirror.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

# The git dir, as scripts/gate_path.py finds it: .git in a clone,
# .git/worktrees/<name> in a worktree (where .git is a file — 2026-10-22, a
# green gate in a worktree stamped nothing and pre-push refused it).
GIT_DIR="$(git -C "$ROOT" rev-parse --absolute-git-dir 2>/dev/null || echo "$ROOT/.git")"
MARK="$GIT_DIR/pr-gate.ok"
LOG="$GIT_DIR/pr-gate.log"

# The repo's own interpreter: bare `pytest` / bare `python` bypass the conftest
# isolation and have clobbered a real config.json before (2026-07-20).
PY="${XLII_PY:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || PY="$(command -v python3 || command -v python)"
BIN="$(dirname "$PY")"
# Every step imports THIS tree's xlii: the .venv's editable install points at the
# main checkout, so in a worktree the `xlii` entry point (plugin --lint) and
# lint-imports checked the main checkout's code, not the branch's (2026-10-27).
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
tool() { if [ -x "$BIN/$1" ]; then echo "$BIN/$1"; else command -v "$1"; fi; }

fingerprint() {
    {
        git rev-parse 'HEAD^{tree}'   # content, not the commit: an amend/rebase with the same tree keeps the marker
        git diff HEAD --binary --no-color
        git ls-files -o --exclude-standard -z | LC_ALL=C sort -z | xargs -0 -r sha256sum
    } 2>/dev/null | sha256sum | cut -c1-16
}

mode="full"
case "${1:-}" in
    --check) mode="check" ;;
    --quick) mode="quick" ;;
    "") ;;
    *) echo "usage: scripts/pr_gate.sh [--check|--quick]" >&2; exit 64 ;;
esac

if [ "$mode" = "check" ]; then
    now="$(fingerprint)"
    if [ -f "$MARK" ] && [ "$(cut -d' ' -f1 "$MARK")" = "$now" ]; then
        echo "pr-gate: fresh ($(cat "$MARK"))"
        exit 0
    fi
    if [ -f "$MARK" ]; then
        echo "pr-gate: STALE — tree changed since the gate passed ($(cat "$MARK")); run scripts/pr_gate.sh" >&2
    else
        echo "pr-gate: NOT RUN for this tree; run scripts/pr_gate.sh" >&2
    fi
    exit 1
fi

: > "$LOG"
t0=$(date +%s)
passed=""
step() {
    local name="$1"; shift
    printf '▶ %s\n' "$name"
    local out
    if out="$("$@" 2>&1)"; then
        printf '%s\n' "$out" >> "$LOG"
        [ "$name" = "pytest" ] && passed="$(printf '%s\n' "$out" | grep -oE '[0-9]+ passed' | tail -1 | cut -d' ' -f1)"
        printf '  ✓ %s\n' "$name"
    else
        printf '%s\n' "$out" | tee -a "$LOG" | tail -40
        printf '\n✗ pr-gate FAILED at: %s   (full log: %s)\n' "$name" "$LOG" >&2
        rm -f "$MARK"
        exit 1
    fi
}

# CI order (test.yml): ruff → lint-imports → contracts → pytest → docs → plugin
# lint. Locally the fast checks go first so a lint miss costs seconds, not the
# six-minute suite.
step "ruff"            "$(tool ruff)" check xlii/ tests/
step "lint-imports"    "$(tool lint-imports)"
step "check_contracts" "$PY" scripts/check_contracts.py
step "check_docs"      "$PY" scripts/check_docs.py
step "plugin --lint"   "$(tool xlii)" plugin --lint
# CI's other workflow (security-scans.yml): Trivy over the tree, CRITICAL/HIGH
# with a fix, fails the run. A CVE published overnight against uv.lock turned
# every PR red there while this gate said green (#918, 2026-10-31). Same
# settings; the venvs are skipped (CI's checkout has none). Without trivy on
# PATH the step is named as not mirrored, never silently skipped.
if command -v trivy >/dev/null 2>&1; then
    step "trivy"       trivy fs --quiet --scanners vuln --severity CRITICAL,HIGH --ignore-unfixed \
                       --exit-code 1 --skip-dirs .venv --skip-dirs venv --skip-dirs node_modules .
else
    echo "  (trivy not on PATH — CI's security scan is NOT mirrored here; install it to catch a CVE before CI does)"
fi
# CI's other security scan (security-scans.yml): Gitleaks over git history,
# plus staged/unstaged/untracked working-tree changes so a secret or an
# un-allowlisted test fixture is caught before commit and before push
# (speak-easy #23, 2026-12-13). Always --redact so no secret value ever prints.
# Untracked files are enumerated via git so .venv/ is never walked.
run_gitleaks() {
    gitleaks detect --source=. --config=.gitleaks.toml --redact -v --no-banner --exit-code=1 || return $?
    gitleaks git --pre-commit --config=.gitleaks.toml --redact -v --no-banner --exit-code=1 || return $?
    gitleaks git --pre-commit --staged --config=.gitleaks.toml --redact -v --no-banner --exit-code=1 || return $?
    local f
    while IFS= read -r -d '' f; do
        [ -f "$f" ] || continue
        gitleaks dir "$f" --config=.gitleaks.toml --redact -v --no-banner --exit-code=1 || return $?
    done < <(git ls-files -o --exclude-standard -z)
}
if command -v gitleaks >/dev/null 2>&1; then
    step "gitleaks"    run_gitleaks
else
    echo "  (gitleaks not on PATH — CI's secret scan is NOT mirrored here; install it to catch a secret before CI does)"
fi
if [ "$mode" = "quick" ]; then
    echo "pr-gate: quick pass green (pytest skipped; marker NOT stamped)"
    exit 0
fi
# A change that touches only proposals/ skips pytest, here as in CI (test.yml):
# design text no test reads ran the six-minute suite twice per proposal PR, and
# the owner paid for it (2026-10-24). Same rule both places: scripts/ci_scope.sh.
# Compared against the branch's upstream when it has one (scripts/scope_base.sh):
# on dev, everything already pushed passed a full gate (2026-11-02).
scope_base="$(bash scripts/scope_base.sh)"
if [ -n "$scope_base" ] && [ "$(bash scripts/ci_scope.sh "$scope_base" --tree)" = "proposals" ]; then
    fp="$(fingerprint)"
    printf '%s proposals-only, pytest skipped %s\n' "$fp" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$MARK"
    echo "pr-gate: GREEN in $(( $(date +%s) - t0 ))s — proposals-only since $scope_base, pytest skipped; marker $fp stamped ($MARK)"
    exit 0
fi
# NOT mirrored: scripts/smoke_repl.sh + scripts/smoke_daemon.sh (CI's second job).
# They assume a FRESH machine — no user config, no [daemon] extra — and use the
# bare `xlii` / `python` on PATH. Run on a real desk they read the owner's config:
# on 2026-09-26 smoke_daemon's `xlii notify` half sent a real OMEMO message
# instead of printing the install hint. CI-only, by design.
# CI's runner has no provider keys. A dev shell does (XAI_MANAGEMENT_API_KEY,
# ANTHROPIC_API_KEY, …) and a dozen tests branch on them — green here, red
# there. Scrub them for pytest so the gate sees what CI sees.
scrub=()
while IFS= read -r v; do [ -n "$v" ] && scrub+=(-u "$v"); done < <(env | grep -oE '^(XAI|OPENAI|ANTHROPIC|KIMI|MOONSHOT|PINECONE|TYPESAFE|JEV|GROK|GEMINI|META_MUSE|AWS_BEARER_TOKEN_BEDROCK)[A-Z0-9_]*=' | sed 's/=$//')
[ ${#scrub[@]} -gt 0 ] && echo "  (pytest runs keyless, as CI does: $(( ${#scrub[@]} / 2 )) provider vars scrubbed)"
# ... and colour-blind, as CI's runner is: a shell that forces colour (FORCE_COLOR=3 from a
# terminal session, 2026-10-09) makes Rich paint numbers inside captured output, and 17 tests
# that assert on plain text ("$3,000.00", a CLI hint) go red here and green in CI.
for v in FORCE_COLOR CLICOLOR_FORCE PY_COLORS; do [ -n "${!v+x}" ] && scrub+=(-u "$v"); done
# ... and tool-blind, as CI's runner is: it has none of the programs the stock cards drive
# (ffmpeg, magick, mpv, …) and this desk has most of them, so a test that leans on one
# was green here and red there (#827 ffmpeg 2026-10-11, #835 magick 2026-10-13). Pytest
# runs on a PATH with those programs hidden (scripts/gate_path.py; .git/pr-gate-path/).
gate_path="$("$PY" scripts/gate_path.py)" || { echo "✗ pr-gate: scripts/gate_path.py failed" >&2; exit 1; }
echo "  (pytest runs tool-blind, as CI does: $("$PY" scripts/gate_path.py --names | wc -l | tr -d ' ') desk programs hidden)"
# ... and extras-blind: CI installs only the extras test.yml names (dev, tui, audio), this
# .venv holds them all, so a test that imported omemo went green here and red there
# (#911, 2026-10-27). The modules only the other extras bring are hidden from pytest
# (scripts/gate_extras.py → scripts/gate_site/sitecustomize.py, in pytest and in every
# process a test starts).
hide="$("$PY" scripts/gate_extras.py)" || { echo "✗ pr-gate: scripts/gate_extras.py failed" >&2; exit 1; }
echo "  (pytest runs extras-blind, as CI does: $("$PY" scripts/gate_extras.py --names | wc -l | tr -d ' ') modules of uninstalled extras hidden)"
# Desk-wide heavy-job line: one full suite (or mobile build) at a time on the
# desk, first come first served, kernel-held lock so a crash never leaves a
# stale lock. Fast checks above and --quick / proposals-only never wait.
# Queue status lines stream live on fd 3 (stderr) so step() never swallows
# them, and a caller already wrapped in desk-line passes straight through.
gate_label="pr-gate:$(basename "$ROOT")"
if command -v desk-line >/dev/null 2>&1; then
    desk_line_cmd=(desk-line)
else
    desk_line_cmd=("$PY" "$ROOT/scripts/desk_line.py")
fi
exec 3>&2
step "pytest"          "${desk_line_cmd[@]}" --status-fd 3 "$gate_label" -- \
                       env ${scrub[@]+"${scrub[@]}"} PATH="$gate_path" XLII_GATE_HIDE_MODULES="$hide" \
                       PYTHONPATH="$PWD/scripts/gate_site${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m pytest -q -p no:cacheprovider
exec 3>&-

fp="$(fingerprint)"
printf '%s %s passed %s\n' "$fp" "${passed:-?}" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$MARK"
echo "pr-gate: GREEN in $(( $(date +%s) - t0 ))s — ${passed:-?} passed; marker $fp stamped ($MARK)"
# test-provenance T1: the tests this tree adds vs origin/main, as sentences with their
# sources — paste under **Tests** in the PR body. Silent when origin/main is unknown.
if git rev-parse --verify -q origin/main >/dev/null 2>&1; then
    new_tests="$("$PY" scripts/list_tests.py --new origin/main 2>/dev/null || true)"
    if [ -n "$new_tests" ]; then
        echo "tests added vs origin/main (paste under **Tests** in the PR body):"
        echo "$new_tests"
    fi
fi
