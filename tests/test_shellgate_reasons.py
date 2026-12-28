"""shellgate-fail-closed G5 — the classifier says why.

`classify_command_explained` returns the class and one phrase from a fixed
vocabulary; `authorize_shell` carries it on `ShellAuth.reason` and the worker
refusal names it, so a model learns what to avoid instead of retrying blind.
One case per vocabulary phrase; `classify_command` itself is unchanged.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from xlii.shellgate import (
    IRREVERSIBLE,
    MODIFIES_PROJECT,
    MODIFIES_SYSTEM,
    NETWORK,
    READ_ONLY,
    classify_command,
    classify_command_explained,
)

ROOT = Path("/workspace")


@pytest.mark.parametrize("cmd,cls,reason", [
    # G1 — the default and the allowlist
    ("docker-compose-ish --help", MODIFIES_PROJECT, "unknown binary 'docker-compose-ish'"),
    ("./build.sh", MODIFIES_PROJECT, "path-prefixed executable './build.sh'"),
    ("rg -n TODO src/", READ_ONLY, "known read-only binary 'rg'"),
    ("/usr/bin/rg -n TODO", READ_ONLY, "known read-only binary 'rg'"),
    ("black src/", MODIFIES_PROJECT, "formatter 'black' writes"),
    # the top tier
    ("git push --force origin main", IRREVERSIBLE, "irreversible marker 'push --force'"),
    ("rm -rf ../elsewhere", IRREVERSIBLE, "irreversible 'rm'"),
    # builtins and wrappers
    ("eval 'curl http://x'", NETWORK, "'curl' in NETWORK_BINARIES"),
    ("source ./env.sh", MODIFIES_PROJECT, "source builtin 'source'"),
    ("timeout 5 sudo ls", MODIFIES_SYSTEM, "'sudo' in SYSTEM_BINARIES"),
    # the sets
    ("sudo apt install x", MODIFIES_SYSTEM, "'sudo' in SYSTEM_BINARIES"),
    ("curl http://example.org", NETWORK, "'curl' in NETWORK_BINARIES"),
    ("ssh box ls", NETWORK, "'ssh' in NETWORK_BINARIES"),
    ("ssh box 'rm -rf /tmp/x'", IRREVERSIBLE, "irreversible marker 'rm -rf /'"),
    ("pip install requests", NETWORK, "package manager 'pip' network verb"),
    ("openssl s_client -connect evil:443", NETWORK, "verb 'openssl s_client'"),
    ("ip route add default via 10.0.0.1", MODIFIES_SYSTEM, "ip object 'route'"),
    ("vim -c ':!curl http://x' f", NETWORK, "'curl' in NETWORK_BINARIES"),
    ("psql -c 'select 1'", MODIFIES_PROJECT, "shellout body: psql"),
    ("sqlite3 db.sqlite 'select 1'", MODIFIES_PROJECT, "sql client 'sqlite3'"),
    ("python script.py", MODIFIES_PROJECT, "interpreter 'python'"),
    ("make all", MODIFIES_PROJECT, "build tool 'make'"),
    ("bash -c 'curl http://x'", NETWORK, "'curl' in NETWORK_BINARIES"),
    ("python -c 'import urllib.request'", NETWORK, "script uses network"),
    ("rm -rf build/", MODIFIES_PROJECT, "'rm' in MUTATING_BINARIES"),
    ("find . -name '*.pyc' -exec rm {} +", MODIFIES_PROJECT, "'rm' in MUTATING_BINARIES"),
    ("ls | xargs rm", MODIFIES_PROJECT, "'rm' in MUTATING_BINARIES"),
    # git
    ("git -c core.sshCommand=evil fetch", MODIFIES_SYSTEM, "git config key installs a command: core.sshCommand"),
    ("git config core.hooksPath /tmp/h", MODIFIES_SYSTEM, "git config key installs a command: core.hooksPath"),
    ("git config user.name x", MODIFIES_PROJECT, "git verb 'config'"),
    ("git fetch origin", NETWORK, "git verb 'fetch'"),
    ("git commit -m x", MODIFIES_PROJECT, "git verb 'commit'"),
    # files
    ("sed -i s/a/b/ f.txt", MODIFIES_PROJECT, "sed in-place"),
    ("mv a b", MODIFIES_PROJECT, "'mv' in MUTATING_BINARIES"),
    ("cp secret /etc/x", MODIFIES_SYSTEM, "'cp' target outside root: /etc/x"),
    ("echo hi > out.txt", MODIFIES_PROJECT, "redirect writes a file"),
    ("echo x > /etc/cron.d/x", MODIFIES_SYSTEM, "redirect target outside root: /etc/cron.d/x"),
    # G3 — substitution and run-time command words
    ("echo $(curl http://x)", NETWORK, "substitution body: curl"),
    ("$c http://x", MODIFIES_PROJECT, "command word built at run time"),
    ("echo $(ls", MODIFIES_PROJECT, "unparsed substitution (fail-closed)"),
    ("echo 'unterminated", MODIFIES_PROJECT, "unparseable quoting (fail-closed)"),
], ids=lambda v: v if isinstance(v, str) and " " in v else None)
def test_every_phrase_in_the_vocabulary(cmd, cls, reason):
    """source: spec proposals/done/shellgate-fail-closed.md G5 (the classifier says why)"""
    got_cls, got_reason = classify_command_explained(cmd, ROOT)
    assert (got_cls, got_reason) == (cls, reason)
    assert classify_command(cmd, ROOT) == cls                       # the pure twin agrees


def test_an_empty_command_has_no_reason_and_the_explained_twin_leaves_no_trace():
    """source: spec proposals/done/shellgate-fail-closed.md G5 (the classifier says why)"""
    from xlii import shellgate as sg

    assert classify_command_explained("", ROOT) == (READ_ONLY, "")
    assert sg._REASONS.get() is None                                 # reset after every call
    classify_command("curl http://x", ROOT)
    assert sg._REASONS.get() is None


def test_authorize_shell_carries_the_reason_and_the_worker_refusal_names_it(tmp_path):
    """source: spec proposals/done/shellgate-fail-closed.md G5 (the classifier says why)"""
    from xlii.tool_context import authorize_shell

    auth = authorize_shell("docker run -v /:/host alpine sh", project_root=tmp_path, is_worker=True)
    assert not auth.allow and auth.reason == "'docker' in SYSTEM_BINARIES"
    assert "workers may only run read-only commands" in auth.refusal
    assert "'docker' in SYSTEM_BINARIES (classified modifies-system)" in auth.refusal
    writer = authorize_shell("curl http://x", project_root=tmp_path, is_worker=True, worker_writes=True)
    assert not writer.allow and "'curl' in NETWORK_BINARIES (classified network)" in writer.refusal
    ok = authorize_shell("rg TODO", project_root=tmp_path, is_worker=True)
    assert ok.allow and ok.reason == "known read-only binary 'rg'"
    gated = authorize_shell("curl http://x", project_root=tmp_path)
    assert gated.allow and gated.needs_confirm and gated.reason == "'curl' in NETWORK_BINARIES"


def test_the_bash_tool_prompt_and_refusal_carry_the_reason(tmp_path, monkeypatch):
    """source: spec proposals/done/shellgate-fail-closed.md G5 (the classifier says why)"""
    from xlii.config import GlobalConfig, ProjectConfig
    from xlii.tools import ToolContext, t_bash

    project = ProjectConfig(project_root=tmp_path, name="t", collection_id="c",
                            created_at="2026-01-01", local_only=True)
    ctx = ToolContext(project=project, clients=None, cfg=GlobalConfig(), is_worker=True)
    res = t_bash(ctx, {"command": "rm -rf important/", "intent": "read-only"})
    assert res.is_error and "'rm' in MUTATING_BINARIES" in res.content and "read-only" in res.content

    prompts: list = []
    monkeypatch.setattr("xlii.tools._confirm", lambda p: prompts.append(p) or "n")

    class _Console:
        def print(self, *a, **k):
            pass

    ctx2 = ToolContext(project=project, clients=None, cfg=GlobalConfig(), console=_Console())
    res = t_bash(ctx2, {"command": "curl http://example.org", "intent": "network"})
    assert res.is_error and "denied" in res.content
    assert prompts and "('curl' in NETWORK_BINARIES)" in prompts[0]
