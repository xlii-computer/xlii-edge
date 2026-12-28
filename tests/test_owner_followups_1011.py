"""Follow-ups from trying the slopcannon card on the desk, 2026-10-11: `xlii
auth set` in the face's shell, a fix suggestion with options xlii does not
have, stock cards shipped but never installed, a /play answer cut at 300."""

from __future__ import annotations

from argparse import Namespace
from types import SimpleNamespace

import pytest

import xlii.plugin as plugin_mod
from xlii.plugin import _lint_style
from xlii.plugin_manifest import parse_manifest


def test_auth_set_without_a_terminal_says_where_to_store_the_key(monkeypatch, capsys):
    """source: owner 2026-10-11 "bundle those follow-ups into one branch" (the face's ! shell printed a getpass echo warning and aborted)"""
    from cryptography.fernet import Fernet

    import xlii.vault as vault_mod
    from xlii.cmds.provision import auth as auth_mod

    monkeypatch.setenv(vault_mod.ENV_VAR, Fernet.generate_key().decode())
    monkeypatch.setattr("xlii.console_prompt.stdin_is_tty", lambda: False)
    monkeypatch.setattr("getpass.getpass", lambda *a, **k: pytest.fail("getpass must not run without a terminal"))
    code = auth_mod.cmd_auth(Namespace(auth_action="set", plugin_id="slopcannon", env_var="SLOPCANNON_AGENT_TOKEN"))
    out = " ".join(capsys.readouterr().out.split())
    assert code == 1 and "needs a terminal" in out and "keys panel" in out


@pytest.mark.parametrize("command, refused", [
    ("xlii auth set slopcannon --password SLOPCANNON_AGENT_TOKEN", True),
    ("xlii auth set slopcannon --secret SLOPCANNON_AGENT_TOKEN", True),
    ("xlii auth set slopcannon SLOPCANNON_AGENT_TOKEN", False),
    ("xlii plugin --install-stock", False),
    ("/usr/local/bin/xlii nosuchverb", True),
    ("ls -la --whatever", False),                                         # not xlii: left to the suggester
    ("xlii 'unclosed", False),
])
def test_a_suggested_xlii_command_must_parse(command, refused):
    """source: owner 2026-10-11 "bundle those follow-ups into one branch" (the suggester offered --password and --secret, which xlii has not)"""
    from xlii.shell_toolkit import xlii_command_refusal

    assert bool(xlii_command_refusal(command)) is refused


def test_a_fix_with_an_option_xlii_lacks_is_not_offered(monkeypatch):
    """source: owner 2026-10-11 "bundle those follow-ups into one branch" (the suggester offered --password and --secret, which xlii has not)"""
    import xlii.shell_toolkit as st

    printed: list[str] = []
    monkeypatch.setattr(st, "suggest_fix", lambda *a, **k: "xlii auth set slopcannon --password SLOPCANNON_AGENT_TOKEN")
    monkeypatch.setattr(st, "_present_failure_nudge", lambda *a, **k: pytest.fail("no nudge for a command that cannot parse"))
    state = SimpleNamespace(console=SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0]))),
                            shell_cwd=None, last_listing="")
    ev = SimpleNamespace(command="xlii auth set slopcannon SLOPCANNON_AGENT_TOKEN", stderr="aborted", returncode=1,
                         stdout="", cwd=None)
    st.offer_failure_nudge(state, ev)
    assert printed and "no fix offered" in printed[-1]


def test_doctor_names_stock_cards_shipped_but_not_installed_and_can_install_them(monkeypatch, tmp_path):
    """source: owner 2026-10-11 "no new plugins" (mugshots and slopcannon were on main and in no list)"""
    from xlii.doctor import apply_doctor_fix, is_runnable_fix

    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", tmp_path / "plugins")
    plugin_mod.install_stock_plugins()
    assert plugin_mod.stock_cards_not_installed() == []
    (tmp_path / "plugins" / "mugshots.md").unlink()
    (tmp_path / "plugins" / "slopcannon.md").unlink()
    (tmp_path / "plugins" / "pillow.md").write_text("my own edit")
    assert plugin_mod.stock_cards_not_installed() == ["mugshots", "slopcannon"]
    assert is_runnable_fix("xlii plugin --install-stock")
    assert apply_doctor_fix("xlii plugin --install-stock") == "installed 2 stock card(s): mugshots, slopcannon"
    assert (tmp_path / "plugins" / "pillow.md").read_text() == "my own edit"     # never over the owner's card
    assert plugin_mod.stock_cards_not_installed() == []


def test_an_instrument_card_may_carry_a_store_only_key_form():
    """source: invariant an instrument card's store-only action needs no argv and every other action still does"""
    from xlii.instruments import _frontmatter

    raw = plugin_mod.Plugin(id="slopcannon").read_raw()
    meta, m = _frontmatter(raw), parse_manifest(raw)
    assert _lint_style(meta, m) == [] and m.get_action("set-token").is_store_only
    assert not m.get_action("caps").is_store_only                         # it plays argv
    bad = {**meta, "actions": [*meta["actions"], {"id": "nothing", "risk": "observe", "params": {"x": {"required": True}}}]}
    assert "action 'nothing': transport argv needs argv: [..]" in _lint_style(bad, parse_manifest(raw))


def test_a_play_answer_shows_a_ledger_not_its_first_300_characters(monkeypatch):
    """source: owner 2026-10-11 "bundle those follow-ups into one branch" (usage came back as raw JSON cut at 300 characters)"""
    from xlii.repl_cmds.play import PLAY_SHOWN, _play_handler

    body = "\n".join(f"  2026-10-1{i % 10} debit: available -{i} — scene {i}" for i in range(12))
    monkeypatch.setattr("xlii.plugin_call.invoke_action", lambda *a, **k: SimpleNamespace(body=body, error=""))
    printed: list[str] = []
    console = SimpleNamespace(print=lambda *a, **k: printed.append(" ".join(str(x) for x in a)))
    _play_handler("/play slopcannon usage folder=film", {"console": console, "project": None})
    assert 300 < len(body) <= PLAY_SHOWN and "scene 11" in printed[-1] and not printed[-1].endswith("…")
