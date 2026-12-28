"""Key onboarding — every credential socket enumerated, one closed door each."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import xlii.key_slots as KS
from xlii.key_slots import STORE_NS_ALLOW, key_form_spec, key_slots, store_key


@pytest.fixture
def fresh_vault(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet

    import xlii.vault as vault_mod

    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(vault_mod.ENV_VAR, Fernet.generate_key().decode())
    return vault_mod


def _gig_cfg():
    return SimpleNamespace(gigwork={"providers": {"kimi": {
        "kind": "openai_compat",
        "base_url": "https://api.moonshot.ai/v1",
        "api_key_env": "KIMI_API_KEY",
        "model": "kimi-k2",
    }}})


def test_store_key_allowlist_and_receipt(fresh_vault):
    """source: shape"""
    receipt = store_key("gig", "KIMI_API_KEY", "sk-1")
    assert receipt == "stored gig.KIMI_API_KEY"
    assert fresh_vault.Vault.unlock().get("gig")["KIMI_API_KEY"] == "sk-1"
    with pytest.raises(ValueError, match="not allowed"):
        store_key("jev", "TYPESAFE_API_KEY", "x")  # plugins keep their own form
    with pytest.raises(ValueError, match="non-empty"):
        store_key("gig", "KIMI_API_KEY", "  ")
    assert "gig" in STORE_NS_ALLOW


def test_gig_resolution_vault_first_env_second(fresh_vault, monkeypatch):
    """source: shape"""
    from xlii.chat_backend import resolve_gig_key

    monkeypatch.delenv("KIMI_API_KEY", raising=False)
    assert resolve_gig_key("kimi", "KIMI_API_KEY") == ""
    monkeypatch.setenv("KIMI_API_KEY", "sk-env")
    assert resolve_gig_key("kimi", "KIMI_API_KEY") == "sk-env"
    store_key("gig", "KIMI_API_KEY", "sk-vault")
    assert resolve_gig_key("kimi", "KIMI_API_KEY") == "sk-vault", "vault wins"


def test_key_slots_enumerates_gig_and_plugin(fresh_vault, monkeypatch, tmp_path):
    """source: shape"""
    import xlii.plugin as plugin_mod

    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    (plugins_dir / "demo_auth.md").write_text(
        "---\nid: demo_auth\nname: D\neffect: read-only\ntrust: subscription\n"
        "auth_env_vars:\n  - DEMO_KEY\nactions:\n"
        "  - id: set\n    description: store\n    params:\n"
        "      DEMO_KEY: {secret: true, store: true, required: true, description: k}\n"
        "    output: raw\n---\nx\n")
    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", plugins_dir)
    monkeypatch.delenv("KIMI_API_KEY", raising=False)

    slots = key_slots(_gig_cfg())
    by_env = {s["env"]: s for s in slots}
    assert by_env["DEMO_KEY"]["kind"] == "plugin"
    assert by_env["DEMO_KEY"]["door"] == "pluginform://demo_auth/set"
    assert by_env["DEMO_KEY"]["set"] is False
    assert by_env["KIMI_API_KEY"]["kind"] == "gig"
    assert by_env["KIMI_API_KEY"]["door"] == "keyform://gig/KIMI_API_KEY"
    assert by_env["KIMI_API_KEY"]["set"] is False

    store_key("gig", "KIMI_API_KEY", "sk")
    slots2 = {s["env"]: s for s in key_slots(_gig_cfg())}
    assert slots2["KIMI_API_KEY"]["set"] is True


def test_key_form_spec_is_a_closed_form():
    """source: shape"""
    spec = key_form_spec("gig", "KIMI_API_KEY")
    assert spec["plugin"] == "key"
    assert "xlii-key-store" in spec["html"]
    assert 'type="password"' in spec["html"]
    assert "never shown to agents" in spec["html"]


def test_keys_pane_mounts_through_addressing(tmp_path, fresh_vault, monkeypatch):
    """source: shape
    The evalgrid lesson: prove the path the face takes, not the class."""
    import tests.test_face_panes as T

    import xlii.plugin as plugin_mod

    plugins_dir = tmp_path / "plugins2"
    plugins_dir.mkdir()
    (plugins_dir / "demo_auth.md").write_text(
        "---\nid: demo_auth\nname: D\neffect: read-only\ntrust: subscription\n"
        "auth_env_vars:\n  - DEMO_KEY\nactions:\n"
        "  - {id: set, description: s, params: {DEMO_KEY: {secret: true, "
        "store: true, required: true, description: k}}, output: raw}\n---\nx\n")
    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", plugins_dir)
    deck, _server, _state = T._deck(tmp_path)
    assert deck.open_pane("keys")
    pane = deck._dock.slots.get("keys")
    assert type(pane).__name__ == "KeysPane"
    ps = deck._project("keys", pane)
    assert any("DEMO_KEY" in r.text for r in ps.rows)


def test_keyform_mounts_with_full_address_and_carries_form(tmp_path, fresh_vault):
    """source: shape"""
    import tests.test_face_panes as T
    from xlii.panes.dock import NAVIGATE, Outcome

    deck, _server, _state = T._deck(tmp_path)
    assert deck.open_pane("keys")
    deck._dispatch("keys", Outcome(NAVIGATE, address="keyform://gig/KIMI_API_KEY"))
    # NAVIGATE is same-slot (the seat-form pattern): keyform replaces keys
    pane = (deck._dock.slots.get("keyform") or deck._dock.slots.get("keys"))
    assert pane is not None and type(pane).__name__ == "KeyFormPane"
    ps = deck._project("keys", pane)
    assert ps.form is not None
    assert "KIMI_API_KEY" in (ps.form.get("html") or "")


def test_server_key_store_verb(tmp_path, fresh_vault):
    """source: shape"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    state = _fake_state(tmp_path)
    sent: list[dict] = []
    server = FaceServer(boot=SimpleNamespace(state=state))
    server.send = sent.append  # type: ignore[method-assign]
    server._dispatch_client_message(
        "key_store",
        {"type": "key_store", "ns": "gig", "env": "KIMI_API_KEY", "value": "sk-9"},
        conn_glass=False, mode="code",
    )
    acks = [e for e in sent if e.get("type") == "key_stored"]
    assert acks and not acks[-1].get("error")
    assert any("stored gig.KIMI_API_KEY" in (e.get("text") or "") for e in sent)
    assert fresh_vault.Vault.unlock().get("gig")["KIMI_API_KEY"] == "sk-9"
    # allowlist refusal is an honest ack, not silence
    server._dispatch_client_message(
        "key_store", {"type": "key_store", "ns": "jev", "env": "X", "value": "v"},
        conn_glass=False, mode="code",
    )
    assert any(e.get("type") == "key_stored" and "not allowed" in (e.get("error") or "")
               for e in sent)
    from xlii.serve_face.glass import GLASS_FULL_VERBS

    assert "key_store" not in GLASS_FULL_VERBS, "secrets stay off the phone glass"


def test_back_from_a_door_returns_to_keys(tmp_path, fresh_vault):
    """source: shape
    keys → a store form (same slot) → back must remount keys://, never
    the form's own parent (pluginform walks to the plugins catalog and
    strands the slot)."""
    import tests.test_face_panes as T
    from xlii.panes.dock import NAVIGATE, Outcome

    deck, _server, _state = T._deck(tmp_path)
    assert deck.open_pane("keys")
    deck._dispatch("keys", Outcome(NAVIGATE, address="keyform://gig/KIMI_API_KEY"))
    pane = deck._dock.slots.get("keys")
    assert type(pane).__name__ == "KeyFormPane"
    deck._op_key("keys", pane, "back")
    pane2 = deck._dock.slots.get("keys")
    assert type(pane2).__name__ == "KeysPane", "back returns to the slot list"


def test_reopening_keys_heals_a_stranded_slot(tmp_path, fresh_vault):
    """source: shape
    The reported wedge: the keys slot ends up holding the plugins pane;
    /panel keys must remount keys:// instead of revealing the impostor."""
    import tests.test_face_panes as T
    from xlii.panes.dock import NAVIGATE, Outcome

    deck, _server, _state = T._deck(tmp_path)
    assert deck.open_pane("keys")
    # strand it: navigate the slot clean off the keys scheme
    deck._dispatch("keys", Outcome(NAVIGATE, address="plugins://"))
    stranded = deck._dock.slots.get("keys")
    assert type(stranded).__name__ != "KeysPane"
    assert deck.open_pane("keys")
    healed = deck._dock.slots.get("keys")
    assert type(healed).__name__ == "KeysPane"


# --------------------------------------------------------------------------- #
#  a pasted provider key is asked of its provider before it is stored
# --------------------------------------------------------------------------- #

PASTED = "sk-PASTED-9z8y7x6w5v4u3t2s1r0q"


def _answers(monkeypatch, reason="", text=""):
    import xlii.provider_models as pm

    asked: list = []

    def check_key(provider, key, **kw):
        asked.append((provider.name, key))
        return reason, text

    monkeypatch.setattr(pm, "check_key", check_key)
    return asked


def _held(vault_mod, env="KIMI_API_KEY"):
    return vault_mod.Vault.unlock().get("gig").get(env)


def test_an_accepted_provider_key_is_stored_and_read_back_by_its_shape(fresh_vault, monkeypatch):
    """source: owner 2026-12-03 "yes, do both" (the open item: `xlii auth set` stored a hidden paste unchecked)"""
    asked = _answers(monkeypatch)
    stored, lines = KS.store_gig_key_checked("KIMI_API_KEY", f"  {PASTED}\n", _gig_cfg())
    assert stored and asked == [("kimi", PASTED)] and _held(fresh_vault) == PASTED
    assert lines == [f"kimi accepted it; stored gig.KIMI_API_KEY: {len(PASTED)} characters, ends 1r0q"]
    assert PASTED not in " ".join(lines)


def test_a_refused_provider_key_is_not_stored_and_the_working_one_is_kept(fresh_vault, monkeypatch):
    """source: live 2026-12-01 an id pasted into a hidden prompt was stored and replaced the key that worked"""
    store_key("gig", "KIMI_API_KEY", "sk-the-one-that-works")
    _answers(monkeypatch, "key", "kimi: the key was refused (401)")
    stored, lines = KS.store_gig_key_checked("KIMI_API_KEY", PASTED, _gig_cfg())
    assert not stored and _held(fresh_vault) == "sk-the-one-that-works"
    assert lines[0] == f"kimi refused it: nothing stored. What arrived: {len(PASTED)} characters, ends 1r0q."
    assert lines[1] == "kimi: the key was refused (401)"
    assert lines[2] == "The KIMI_API_KEY already in the vault was left as it is."
    assert PASTED not in " ".join(lines)


def test_an_unreachable_provider_keeps_a_held_key_and_fills_an_empty_slot_unchecked(fresh_vault, monkeypatch):
    """source: spec xlii/bootstrap.py store_management_key_checked (unreachable: kept when there is a key to keep, stored unchecked when the slot is empty)"""
    _answers(monkeypatch, "network", "kimi: network trouble (ConnectError)")
    stored, lines = KS.store_gig_key_checked("KIMI_API_KEY", PASTED, _gig_cfg())
    assert stored and _held(fresh_vault) == PASTED
    assert lines[0].startswith("stored gig.KIMI_API_KEY UNCHECKED: could not reach kimi.")
    stored, lines = KS.store_gig_key_checked("KIMI_API_KEY", "sk-another-one-0000aaaa", _gig_cfg())
    assert not stored and _held(fresh_vault) == PASTED
    assert lines[0].startswith("could not reach kimi to check it: nothing stored.")
    assert lines[-1] == "The KIMI_API_KEY already in the vault was left as it is."


def test_a_value_nothing_can_check_is_stored_and_said_to_be_unchecked(fresh_vault, monkeypatch):
    """source: invariant a provider with no model list, a dark house, or a name no provider reads never blocks a store; the answer says it was not checked"""
    asked = _answers(monkeypatch, "no_endpoint", "kimi: this provider has no model list endpoint (404)")
    stored, lines = KS.store_gig_key_checked("KIMI_API_KEY", PASTED, _gig_cfg())
    assert stored and lines == [f"stored gig.KIMI_API_KEY, not checked: {len(PASTED)} characters, ends 1r0q",
                                "kimi: this provider has no model list endpoint (404)"]
    del asked[:]
    workspace = "wrkspc_0123456789abcdef"
    stored, lines = KS.store_gig_key_checked("ANTHROPIC_WORKSPACE_ID", workspace, _gig_cfg())
    assert stored and not asked and _held(fresh_vault, "ANTHROPIC_WORKSPACE_ID") == workspace
    # no provider reads it, so it may be anything: its length only, never its last characters
    assert lines == [f"stored gig.ANTHROPIC_WORKSPACE_ID, not checked (no provider configured here reads it): "
                     f"{len(workspace)} characters"]


def test_auth_set_checks_a_gig_key_and_says_the_length_of_any_other_value(fresh_vault, monkeypatch, capsys):
    """source: owner 2026-12-01 "its never accepted my new key. it just keeps saying 'saved in vault'.. when the paste was unssuccessful" (said of the management key; the same hidden prompt takes a provider key)"""
    from argparse import Namespace

    from xlii.cmds.provision import auth as auth_mod

    monkeypatch.setattr("xlii.console_prompt.stdin_is_tty", lambda: True)
    monkeypatch.setattr("xlii.config.GlobalConfig.load", classmethod(lambda cls, *a, **k: _gig_cfg()))
    monkeypatch.setattr("getpass.getpass", lambda *a, **k: PASTED)
    _answers(monkeypatch, "key", "kimi: the key was refused (401)")
    assert auth_mod.cmd_auth(Namespace(auth_action="set", plugin_id="gig", env_var="KIMI_API_KEY")) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert "kimi refused it: nothing stored." in out and PASTED not in out and _held(fresh_vault) is None
    _answers(monkeypatch)
    assert auth_mod.cmd_auth(Namespace(auth_action="set", plugin_id="gig", env_var="KIMI_API_KEY")) == 0
    assert "kimi accepted it" in capsys.readouterr().out and _held(fresh_vault) == PASTED
    monkeypatch.setattr("getpass.getpass", lambda *a, **k: "hunter2-is-a-password")
    assert auth_mod.cmd_auth(Namespace(auth_action="set", plugin_id="mail", env_var="MAIL_PASSWORD")) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "stored MAIL_PASSWORD for plugin mail" in out and "21 characters" in out and "word" not in out
    assert fresh_vault.Vault.unlock().get("mail")["MAIL_PASSWORD"] == "hunter2-is-a-password"
