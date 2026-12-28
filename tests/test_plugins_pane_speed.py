"""The plugins pane reads every card's frontmatter on each open and each
subscribe toggle: the YAML is remembered by its text, and the key caption
opens the vault once — not once per card (owner 2026-10-18: "the plugin pane
is just painfully laggingly slow. hard to subscribe to things")."""

from __future__ import annotations

import yaml

from xlii.plugin import list_stock_plugins
from xlii.plugin_manifest import load_frontmatter_yaml


def _frontmatter(raw: str) -> str:
    lines = raw.splitlines()
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    return "\n".join(lines[1:end])


def test_the_fast_loader_reads_every_stock_card_as_safe_load_does():
    """source: invariant the C SafeLoader and the remembered parse give exactly what yaml.safe_load gives, on every shipped card"""
    cards = [(pid, raw) for pid, raw in list_stock_plugins() if raw.startswith("---")]
    assert len(cards) > 40
    for pid, raw in cards:
        fm = _frontmatter(raw)
        assert load_frontmatter_yaml(fm) == yaml.safe_load(fm), pid


def test_each_caller_gets_its_own_copy_and_an_edit_is_parsed_again():
    """source: invariant a remembered parse is never shared state: a caller that changes its copy changes nothing for the next, and new text is new YAML"""
    fm = "id: wx\nactions:\n  - id: get\n    params: {}\n"
    first = load_frontmatter_yaml(fm)
    first["actions"].append("tampered")
    first["id"] = "other"
    again = load_frontmatter_yaml(fm)
    assert again == {"id": "wx", "actions": [{"id": "get", "params": {}}]}
    assert load_frontmatter_yaml(fm.replace("wx", "wy"))["id"] == "wy"


def test_the_key_caption_opens_the_vault_once_for_many_cards(monkeypatch):
    """source: owner 2026-10-18 "the plugin pane is ust painfully laggingly slow. hard to subscribe to things" — the caption unlocked the vault once per subscribed card"""
    from xlii.panes import plugins as plugins_pane
    from xlii.panes.plugins import PluginsPane

    class _P:
        def __init__(self, pid: str) -> None:
            self.id = pid

        def auth_env_vars(self):
            return [f"{self.id.upper()}_KEY"]

        def effect_trust(self):
            return ("read-only", "subscription")

        def description(self):
            return ""

    class _Vault:
        def get(self, pid):
            return {"A_KEY": "x"} if pid == "a" else {}

    opened = []

    def unlock(cls=None, *, create_if_missing=True):
        opened.append(create_if_missing)
        return _Vault()

    cards = [_P(c) for c in "abcdefgh"]
    monkeypatch.setattr(plugins_pane, "_subscribed", lambda: {c.id for c in cards})
    monkeypatch.setattr("xlii.plugin.list_plugins", lambda: cards)
    monkeypatch.setattr("xlii.vault.Vault.unlock", classmethod(unlock))
    rows = PluginsPane("plugins://").render().rows
    assert "keys · 1/8 set" in rows[0].text
    assert opened == [False]
