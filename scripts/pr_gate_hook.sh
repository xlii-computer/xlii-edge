#!/usr/bin/env bash
# Claude Code PreToolUse hook (matcher: Bash), and Antigravity's (matcher:
# run_command). Reads the tool call as JSON on stdin. If the command INVOKES `git push`, `gh pr create` or `gh pr merge` — at a command
# position: start of line, after `;` `&&` `||` `|` `(` `$(`, or after
# `then`/`do` — it refuses unless the PR gate has passed on the exact current
# tree (scripts/pr_gate.sh --check). A mere mention of the phrase (a heredoc
# PR body, a comment, an echo) is not an invocation and passes. Every other
# command passes through untouched. Exit 2 = block, with the reason on stderr.
#
# Wire it per machine — .claude/ is gitignored here — in .claude/settings.json:
#   {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
#       {"type": "command", "command": "bash scripts/pr_gate_hook.sh", "timeout": 30}]}]}}
#
# Antigravity (agy, the IDE, the app) sends the command as toolCall.args.CommandLine
# and reads its answer from stdout: {"decision": "allow"} delegates to its own
# permission policy, {"decision": "deny", "reason": "..."} blocks, both with exit 0
# (antigravity.google/docs/hooks). A tool_input.CommandLine payload is answered
# the same way. Wire it in the workspace's .agents/hooks.json only — never the
# global ~/.gemini/config/hooks.json: that one fires in every workspace, where the
# relative path is not found, and an absolute one would gate other repos' pushes
# on this clone's marker:
#   {"pr-gate": {"PreToolUse": [{"matcher": "run_command", "hooks": [
#       {"type": "command", "command": "bash scripts/pr_gate_hook.sh", "timeout": 30}]}]}}
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${XLII_PY:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || PY="$(command -v python3 || command -v python)"

verdict="$(cat | "$PY" -c '
import json, re, sys
cmd, shape = "", "claude"
try:
    data = json.load(sys.stdin)
    call = data.get("toolCall")
    if isinstance(call, dict):
        shape = "agy"
        cmd = (call.get("args") or {}).get("CommandLine", "") or ""
    else:
        tool_input = data.get("tool_input", {})
        cmd = tool_input.get("command", "") or ""
        if not cmd and "CommandLine" in tool_input:
            shape = "agy"
            cmd = tool_input.get("CommandLine", "") or ""
except Exception:
    pass
# The tree the command acts on: `git -C <dir> push`, else the last `cd <dir>`
# before it, else the tree the session started in (2026-10-31: a gated worktree push was
# refused, and an ungated one could pass, on the marker of the launch tree).
import os, shlex
target = ""
m = re.search(r"\bgit\s+-C\s+(\"[^\"]+\"|\x27[^\x27]+\x27|\S+)\s+push\b", cmd)
if m:
    target = m.group(1)
else:
    cds = re.findall(r"(?:^|[;&|(]\s*)cd\s+(\"[^\"]+\"|\x27[^\x27]+\x27|[^\s;&|)]+)", cmd, re.M)
    if cds:
        target = cds[-1]
if target:
    try:
        target = os.path.expanduser(shlex.split(target)[0])
    except (ValueError, IndexError):
        target = ""
# Strip heredoc bodies and quoted strings: a PR description, a commit message or
# an echo that names the command is a mention, not a call.
cmd = re.sub(r"<<-?\s*[\x27\"]?(\w+)[\x27\"]?.*?\n\1\s*$", "", cmd, flags=re.S | re.M)
cmd = re.sub(r"\"(?:[^\"\\\\]|\\\\.)*\"|\x27[^\x27]*\x27", "", cmd)
invoke = re.compile(r"(?:^|[;&|(]\s*|\$\(\s*|\bthen\s+|\bdo\s+)\s*(?:command\s+|env\s+\S+\s+)*(?:gh\s+pr\s+(?:create|merge)|git\s+(?:-C\s+\S+\s+)?push)\b", re.M)
print(("pr" if invoke.search(cmd) else "other") + "\t" + shape + "\t" + target)
' 2>/dev/null)"
IFS=$'\t' read -r verdict shape target <<< "$verdict"

# Antigravity wants a decision on every call; Claude Code wants silence.
let_through() {
    [ "$shape" = "agy" ] && echo '{"decision": "allow"}'
    exit 0
}

[ "$verdict" = "pr" ] || let_through

# The gate of the tree the command targets, when that tree is a checkout with
# its own gate; else this one.
gate="$ROOT/scripts/pr_gate.sh"
if [ -n "${target:-}" ] && top="$(git -C "$target" rev-parse --show-toplevel 2>/dev/null)" \
        && [ -f "$top/scripts/pr_gate.sh" ]; then
    gate="$top/scripts/pr_gate.sh"
fi
if out="$(bash "$gate" --check 2>&1)"; then
    let_through
fi
if [ "$shape" = "agy" ] && printf '%s\n%s' "PR GATE: refusing the push/PR — $out" \
        "Run scripts/pr_gate.sh (the same checks CI runs); it stamps the marker on green." \
        | "$PY" -c 'import json, sys; print(json.dumps({"decision": "deny", "reason": sys.stdin.read()}))'; then
    exit 0
fi
{
    echo "PR GATE: refusing the push/PR — $out"
    echo "Run scripts/pr_gate.sh (the same checks CI runs); it stamps the marker on green."
} >&2
exit 2
