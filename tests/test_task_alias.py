"""/alias — promote a saved task into a slash command (task-args P2)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii import tasks as T
from xlii.commands import find_repl_command, unregister_repl_command
from xlii.repl_cmds import alias as A
from xlii.repl_cmds import register_all

register_all()  # builtins present so the shadow guard has something to see


class _Console:
    def __init__(self):
        self.lines = []

    def print(self, *a, **k):
        self.lines.append(" ".join(str(x) for x in a))

    @property
    def text(self):
        return "\n".join(self.lines)


def _ctx(xli):
    return {"console": _Console(),
            "state": SimpleNamespace(project=SimpleNamespace(xli_dir=xli))}


def _xli(tmp_path):
    d = tmp_path / ".xlii"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_task(xli, name, body='[[step]]\nrun="printf hi"\n'):
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / f"{name}.toml").write_text(f'name="{name}"\n{body}')


@pytest.fixture(autouse=True)
def _cleanup_aliases():
    yield
    # only drop project-sourced test aliases — never nuke a builtin (e.g. /git)
    for n in ("myt", "grep-explain", "ghost"):
        cmd = find_repl_command("/" + n, "code")
        if cmd is not None and cmd.source == "project":
            unregister_repl_command(n)


def test_alias_command_registered():
    """source: spec proposals/done/task-args-and-alias.md P2 (/alias)"""
    assert find_repl_command("/alias", "code") is not None
    assert find_repl_command("/alias", "chat") is not None


def test_create_registers_and_persists(tmp_path):
    """source: spec proposals/done/task-args-and-alias.md P2 (/alias)"""
    xli = _xli(tmp_path)
    _write_task(xli, "myt")
    A._cmd_alias("/alias myt", _ctx(xli))
    cmd = find_repl_command("/myt", "code")
    assert cmd is not None and cmd.source == "project"
    assert A._read_aliases(xli) == [{"name": "myt", "task": "myt"}]


def test_from_task_flag_form(tmp_path):
    """source: spec proposals/done/task-args-and-alias.md P2 (/alias)"""
    xli = _xli(tmp_path)
    _write_task(xli, "myt")
    A._cmd_alias("/alias --from-task myt", _ctx(xli))
    assert find_repl_command("/myt", "code") is not None


def test_create_unknown_task_refused(tmp_path):
    """source: invariant create unknown task refused"""
    xli = _xli(tmp_path)
    ctx = _ctx(xli)
    A._cmd_alias("/alias nope", ctx)
    assert find_repl_command("/nope", "code") is None
    assert A._read_aliases(xli) == []
    assert "no saved task" in ctx["console"].text


def test_create_refuses_builtin_shadow(tmp_path):
    """source: invariant create refuses builtin shadow"""
    xli = _xli(tmp_path)
    _write_task(xli, "git")  # task name collides with the /git builtin
    ctx = _ctx(xli)
    A._cmd_alias("/alias git", ctx)
    assert find_repl_command("/git", "code").source == "builtin"  # builtin untouched
    assert A._read_aliases(xli) == []
    assert "builtin" in ctx["console"].text


def test_rm_removes(tmp_path):
    """source: spec proposals/done/task-args-and-alias.md P2 (/alias)"""
    xli = _xli(tmp_path)
    _write_task(xli, "myt")
    A._cmd_alias("/alias myt", _ctx(xli))
    A._cmd_alias("/alias rm myt", _ctx(xli))
    assert find_repl_command("/myt", "code") is None
    assert A._read_aliases(xli) == []


def test_list_shows_aliases(tmp_path):
    """source: shape"""
    xli = _xli(tmp_path)
    _write_task(xli, "myt")
    A._cmd_alias("/alias myt", _ctx(xli))
    ctx = _ctx(xli)
    A._cmd_alias("/alias list", ctx)
    assert "/myt" in ctx["console"].text


def test_load_task_aliases_registers_and_skips_missing(tmp_path):
    """source: shape"""
    xli = _xli(tmp_path)
    _write_task(xli, "myt")
    A._write_aliases(xli, [{"name": "myt", "task": "myt"},
                           {"name": "ghost", "task": "ghost"}])
    A.load_task_aliases(xli)
    assert find_repl_command("/myt", "code") is not None    # task exists
    assert find_repl_command("/ghost", "code") is None       # task gone → skipped


def test_handler_forwards_args_to_do_run(tmp_path, monkeypatch):
    """source: spec proposals/done/task-args-and-alias.md P2 (/alias)"""
    xli = _xli(tmp_path)
    _write_task(xli, "myt")
    A._cmd_alias("/alias myt", _ctx(xli))
    calls = []
    import xlii.repl_cmds.tasks as tasks_mod
    monkeypatch.setattr(tasks_mod, "_do_run", lambda rest, ctx: calls.append(rest))
    find_repl_command("/myt", "code").handler("/myt needle scope=src/", _ctx(xli))
    assert calls == ["myt needle scope=src/"]


# --------------------------------------------------------------------------- #
#  --global tier: survives scratch/never-sync desks and restarts
# --------------------------------------------------------------------------- #


@pytest.fixture
def _global_tier(tmp_path, monkeypatch):
    gdir = tmp_path / "global-config"
    gdir.mkdir()
    monkeypatch.setattr("xlii.config.GLOBAL_CONFIG_DIR", gdir)
    yield gdir
    cmd = find_repl_command("/myt", "code")
    if cmd is not None and cmd.source == "project":
        unregister_repl_command("myt")


def test_create_global_writes_the_global_tier(tmp_path, _global_tier):
    """source: spec proposals/done/task-args-and-alias.md P2 (/alias)"""
    xli = _xli(tmp_path)
    _write_task(xli, "myt")
    ctx = _ctx(xli)
    A._cmd_alias("/alias myt --global", ctx)
    assert (_global_tier / "aliases.toml").is_file()
    assert not (xli / "aliases.toml").is_file(), "global create must not touch the desk"
    assert "global" in ctx["console"].text
    assert find_repl_command("/myt", "code") is not None


def test_global_alias_loads_for_a_fresh_desk(tmp_path, _global_tier):
    """source: spec proposals/done/task-args-and-alias.md P2 (/alias)"""
    xli = _xli(tmp_path)
    _write_task(xli, "myt")
    A._cmd_alias("/alias myt --global", _ctx(xli))
    unregister_repl_command("myt")  # simulate restart

    other = tmp_path / "elsewhere" / ".xlii"
    other.mkdir(parents=True)
    _write_task(other, "myt")  # task reachable on the new desk (stock-like)
    assert A.load_global_task_aliases(other) is True
    assert find_repl_command("/myt", "code") is not None


def test_global_alias_skips_desk_without_the_task(tmp_path, _global_tier):
    """source: shape"""
    xli = _xli(tmp_path)
    _write_task(xli, "myt")
    A._cmd_alias("/alias myt --global", _ctx(xli))
    unregister_repl_command("myt")

    bare = tmp_path / "bare" / ".xlii"
    bare.mkdir(parents=True)
    assert A.load_global_task_aliases(bare) is False
    assert find_repl_command("/myt", "code") is None


def test_rm_global(tmp_path, _global_tier):
    """source: spec proposals/done/task-args-and-alias.md P2 (/alias)"""
    xli = _xli(tmp_path)
    _write_task(xli, "myt")
    ctx = _ctx(xli)
    A._cmd_alias("/alias myt --global", ctx)
    A._cmd_alias("/alias rm myt --global", ctx)
    assert A._read_aliases(_global_tier) == []
    assert find_repl_command("/myt", "code") is None


def test_list_shows_both_tiers(tmp_path, _global_tier):
    """source: shape"""
    xli = _xli(tmp_path)
    _write_task(xli, "myt")
    _write_task(xli, "grep-explain")
    ctx = _ctx(xli)
    A._cmd_alias("/alias myt --global", ctx)
    A._cmd_alias("/alias grep-explain", ctx)
    ctx["console"].lines.clear()
    A._cmd_alias("/alias list", ctx)
    text = ctx["console"].text
    assert "/myt" in text and "global" in text
    assert "/grep-explain" in text and "project" in text
