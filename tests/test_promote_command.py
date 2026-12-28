"""`/promote` — the owner activates a lint pack draft (proposals/lint.md L5).

Over the real ``promote_pack`` engine (no mock): a proven draft activates and
reports its landing path; a draft whose proof fails is REFUSED and the findings
print as the fix. The command reads the project root from ``ctx['state']``.
"""

from __future__ import annotations

from types import SimpleNamespace

from xlii.repl_cmds import promote


class _Console:
    def __init__(self):
        self.lines = []

    def print(self, *a, **k):
        self.lines.append(" ".join(str(x) for x in a))

    @property
    def text(self):
        return "\n".join(self.lines)


_DRAFT = """---
id: {pid}
kind: shell
suffixes: [".deploy"]
vocabulary: [set, rm]
state:
  - {{word: set, persists: errexit}}
requirements:
  - {{word: rm, needs: errexit}}
specimens:
  clean: {clean}
  dirty: {dirty}
---
rm must run after set armed errexit.
"""


def _ctx(root):
    state = SimpleNamespace(project=SimpleNamespace(project_root=str(root)),
                            cfg=None)
    return {"console": _Console(), "state": state}


def _draft(root, pid="d"):
    d = root / ".xlii" / "packs" / "drafts"
    d.mkdir(parents=True, exist_ok=True)
    clean = root / "ok.deploy"; clean.write_text("set\nrm x\n")
    dirty = root / "bad.deploy"; dirty.write_text("rm y\nset\n")
    (d / f"{pid}.pack.md").write_text(
        _DRAFT.format(pid=pid, clean=clean, dirty=dirty))
    return d / f"{pid}.pack.md"


def test_promote_needs_a_name(tmp_path):
    """source: shape"""
    ctx = _ctx(tmp_path)
    assert promote._promote_handler("/promote", ctx) is True
    assert "usage" in ctx["console"].text.lower()


def test_promote_activates_a_proven_draft(tmp_path):
    """source: shape"""
    _draft(tmp_path, "d")
    ctx = _ctx(tmp_path)
    assert promote._promote_handler("/promote d", ctx) is True
    assert "promoted" in ctx["console"].text
    assert (tmp_path / ".xlii" / "packs" / "d.pack.md").is_file()


def test_promote_refuses_and_prints_the_fix(tmp_path):
    # a draft with no specimens fails the proof — the refusal names the rule
    """source: invariant promote refuses and prints the fix"""
    d = tmp_path / ".xlii" / "packs" / "drafts"
    d.mkdir(parents=True, exist_ok=True)
    (d / "n.pack.md").write_text(
        "---\nid: n\nkind: shell\nsuffixes: [\".deploy\"]\n"
        "vocabulary: [set, rm]\nstate:\n  - {word: set, persists: e}\n"
        "requirements:\n  - {word: rm, needs: e}\n---\nbody\n")
    ctx = _ctx(tmp_path)
    assert promote._promote_handler("/promote n", ctx) is True
    text = ctx["console"].text
    assert "refused" in text and "promote.specimens" in text
    assert not (tmp_path / ".xlii" / "packs" / "n.pack.md").exists()


def test_promote_without_a_desk_is_a_named_refusal(tmp_path):
    """source: shape"""
    ctx = {"console": _Console(), "state": SimpleNamespace(project=None, cfg=None)}
    assert promote._promote_handler("/promote d", ctx) is True
    assert "no desk" in ctx["console"].text.lower()


def test_promote_is_registered():
    """source: shape"""
    from xlii.commands import iter_repl_commands
    from xlii.repl_cmds import register_all

    register_all()
    cmd = next((c for c in iter_repl_commands() if c.name == "promote"), None)
    assert cmd is not None and "code" in cmd.repls
