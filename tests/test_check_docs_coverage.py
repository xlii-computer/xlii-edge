"""The coverage ratchet: 'no fake commands' → 'no undocumented commands'.

Every top-level subcommand and every registered slash command must be named in
some hand-written doc or help page. These tests pin the pure diff (teeth +
allowlist behaviour) and assert the live tree is fully covered.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import check_docs  # noqa: E402
from check_docs import (  # noqa: E402
    _coverage_errors,
    _referenced_commands,
    _strip_generated,
    check_command_coverage,
)
from xlii.repl_cmds import register_all  # noqa: E402

register_all()


def test_flags_undocumented_subcommand_and_slash():
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)"""
    errs = _coverage_errors(
        ref_subs=set(), ref_slash=set(),
        all_subs={"ghostsub"}, all_slash={"ghostslash"},
    )
    joined = " ".join(errs)
    assert "xlii ghostsub" in joined
    assert "/ghostslash" in joined


def test_documented_command_passes():
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)"""
    assert _coverage_errors(
        ref_subs={"foo"}, ref_slash={"bar"},
        all_subs={"foo"}, all_slash={"bar"},
    ) == []


def test_allowlist_grandfathers_a_gap(monkeypatch):
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)"""
    monkeypatch.setattr(check_docs, "COVERAGE_ALLOWLIST_SUBS", {"legacy"})
    # `legacy` is a real subcommand, undocumented, but allowlisted → no error.
    assert _coverage_errors(set(), set(), {"legacy"}, set()) == []


def test_stale_allowlist_entry_is_reported(monkeypatch):
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)"""
    monkeypatch.setattr(check_docs, "COVERAGE_ALLOWLIST_SUBS", {"nowdocumented"})
    # It became documented — the allowlist must shrink, so this is flagged.
    errs = _coverage_errors({"nowdocumented"}, set(), {"nowdocumented"}, set())
    assert any("allowlisted but now documented" in e for e in errs)


def test_allowlist_entry_for_gone_command_is_reported(monkeypatch):
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)"""
    monkeypatch.setattr(check_docs, "COVERAGE_ALLOWLIST_SLASH", {"deleted"})
    errs = _coverage_errors(set(), set(), set(), set())  # 'deleted' no longer exists
    assert any("no longer a slash" in e for e in errs)


def test_generated_regions_do_not_count_as_coverage():
    # A command mentioned ONLY inside a generated region is not "documented".
    """source: shape"""
    text = (
        "<!-- BEGIN GENERATED: x -->\n"
        "| `xlii ghostonly` | — | ... |\n"
        "<!-- END GENERATED: x -->\n"
    )
    subs, _ = _referenced_commands(_strip_generated(text))
    assert "ghostonly" not in subs
    # …but the same reference outside the region does count.
    subs2, _ = _referenced_commands("Run `xlii ghostonly` to do the thing.")
    assert "ghostonly" in subs2


def test_live_tree_is_fully_covered():
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)
    The whole point: on this branch every command is documented."""
    assert check_command_coverage() == []


# --- /describe manifest coverage (docs-sweep S5) ---------------------------
# Prose coverage above says a command is *mentioned somewhere*; this ratchet
# says every CLI subcommand also has a commands/<name>.md manifest entry so
# `/describe <name>` can fuse live registry facts with prose. onboard and
# housekeep shipped /describe-blind (#540) because nothing guarded this seam.

import yaml  # noqa: E402

_MANIFEST_PATH = Path(__file__).resolve().parent.parent / "docs" / "help" / "manifest.yaml"

# Grandfathered gaps at ratchet birth (2026-09-13; 56 remain — the manifest
# command docs are a curated subset today). This list only SHRINKS: a new CLI
# subcommand without a manifest entry is a failure, never a new row here.
# onboard + housekeep were the first two paid off (docs-sweep S1, #549).
DESCRIBE_ALLOWLIST: set[str] = {
    "account", "artifact", "ask", "auth", "bootstrap", "cat", "chat", "code",
    "config", "cp", "daemon", "dark", "doctor", "email", "export", "fabric",
    "find", "ftp", "gc", "help", "import", "init", "jid", "job",
    "journal", "keys", "live", "ls", "make", "mcp", "memory", "mkdir",
    "models", "mv", "new", "node", "notify", "pair", "pr", "rm",
    "role", "roster", "scan", "scratch", "seat", "serve", "serve-inbox",
    "setup", "shell-init", "skin", "stat", "status", "sweep", "sync", "team",
    "wiki",
}


def _manifest_command_names(path: Path = _MANIFEST_PATH) -> set[str]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return set(data.get("commands") or {})


def _describe_gap_errors(all_subs: set[str], manifest_cmds: set[str],
                         allowlist: set[str]) -> list[str]:
    """Pure coverage diff (testable): manifest gaps + stale allowlist."""
    errors: list[str] = []
    for name in sorted(all_subs - manifest_cmds - allowlist):
        errors.append(f"describe: `xlii {name}` has no commands/{name}.md entry in "
                      "docs/help/manifest.yaml — /describe has no prose for it "
                      "(add the entry + doc, or allowlist it)")
    # Keep the allowlist honest so it can only shrink.
    for name in sorted(allowlist):
        if name in manifest_cmds:
            errors.append(f"describe: `xlii {name}` is allowlisted but now in the "
                          "manifest — drop it from DESCRIBE_ALLOWLIST")
        elif name not in all_subs:
            errors.append(f"describe: `xlii {name}` is allowlisted but no longer a "
                          "subcommand — drop it from DESCRIBE_ALLOWLIST")
    return errors


def test_describe_flags_missing_manifest_entry():
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)"""
    errs = _describe_gap_errors({"ghostsub"}, set(), set())
    assert any("xlii ghostsub" in e and "manifest" in e for e in errs)


def test_describe_covered_command_passes():
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)"""
    assert _describe_gap_errors({"foo"}, {"foo"}, set()) == []


def test_describe_allowlist_grandfathers_a_gap():
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)"""
    assert _describe_gap_errors({"legacy"}, set(), {"legacy"}) == []


def test_describe_stale_allowlist_entry_is_reported():
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)"""
    errs = _describe_gap_errors({"nowdocumented"}, {"nowdocumented"}, {"nowdocumented"})
    assert any("now in the manifest" in e for e in errs)


def test_describe_allowlist_entry_for_gone_command_is_reported():
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)"""
    errs = _describe_gap_errors(set(), set(), {"deleted"})
    assert any("no longer a subcommand" in e for e in errs)


def test_live_manifest_covers_all_subcommands():
    """source: spec proposals/done/howto-help-corpus.md (the docs coverage ratchet)
    Every CLI subcommand has a /describe manifest entry (minus the ratchet)."""
    from check_docs import _real_subcommands

    errs = _describe_gap_errors(
        _real_subcommands(), _manifest_command_names(), DESCRIBE_ALLOWLIST,
    )
    assert errs == []
