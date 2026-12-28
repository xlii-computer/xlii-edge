"""Offline tests for the throne home-screen status wire (speak-easy #78).

source: xlii/mojo_status.py, xlii/daemon.py
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from xlii import mojo_status as MS
from xlii import widget_wire
from xlii.house_map import HostEntry, HouseMap, NodeEntry
from xlii.radio import Settings
from xlii.voices import Voice


def _sample_map(*nodes: NodeEntry, body: str = "sample-desk", hostname: str = "sample-host") -> HouseMap:
    return HouseMap(
        host=HostEntry(hostname=hostname, body=body, throne=True),
        nodes=list(nodes),
    )


def test_ask_of_requires_both_marks():
    """source: spec — speak-easy #78: status asks require thread xlii-mojo-status and {"status": 1}."""
    good = json.dumps({"status": 1, "ask": ["nodes", "voice", "weather"], "weather": "home"})
    assert MS.ask_of(good, thread=MS.THREAD) == {"status": 1, "ask": ["nodes", "voice", "weather"], "weather": "home"}
    # Wrong or empty thread -> None
    assert MS.ask_of(good, thread="") is None
    assert MS.ask_of(good, thread="other-thread") is None
    # Boolean True is not integer 1
    assert MS.ask_of('{"status": true}', thread=MS.THREAD) is None
    assert MS.ask_of('{"status": 2}', thread=MS.THREAD) is None
    assert MS.ask_of('{"maps": 1}', thread=MS.THREAD) is None
    assert MS.ask_of("plain text", thread=MS.THREAD) is None
    assert MS.ask_of("{bad json", thread=MS.THREAD) is None


def test_build_answer_all_parts_present_and_absent():
    """source: spec — speak-easy #78: all three parts present, selective asks, and unknown parts omitted."""
    hmap = _sample_map(
        NodeEntry(name="sample-box-a", remote="sample-ssh-a"),
        NodeEntry(name="sample-box-b", remote="sample-ssh-b"),
        NodeEntry(name="sample-box-c", remote=""),
        body="sample-desk",
    )

    def _probe(remote: str, _timeout: float):
        if remote == "sample-ssh-a":
            return SimpleNamespace(ok=True)
        raise RuntimeError("connection refused")

    settings = Settings(voice=Voice(engine="xai", voice="eve"))
    reading = {
        "place": "Sampletown",
        "units": "F",
        "now": {"temp": 41, "sky": "Clear sky", "wind": 5},
        "summary": "Sampletown: 41°F, Clear sky, wind 5 mph",
    }

    ask = {"status": 1, "ask": ["nodes", "voice", "weather"], "weather": "home"}
    doc, words = MS.build_answer(
        ask,
        house_map_fn=lambda: hmap,
        probe=_probe,
        settings_fn=lambda: settings,
        state_fn=lambda: {"pid": 12345, "port": 8740},
        dark_fn=lambda: False,
        weather_fn=lambda: reading,
    )
    assert doc == {
        "status": 1,
        "nodes": [
            {"name": "sample-desk", "online": True},
            {"name": "sample-box-a", "online": True},
            {"name": "sample-box-b", "online": False},
            {"name": "sample-box-c", "online": False},
        ],
        "voice": {"name": "eve", "on_air": True},
        "weather": {"place": "Sampletown", "now": "41°F, Clear sky"},
    }
    assert "nodes=4" in words
    assert "voice=on_air" in words
    assert "weather=yes" in words
    assert widget_wire.size_of(doc) <= widget_wire.ANSWER_MAX
    # Remote names / addresses never appear in the serialized wire payload
    raw = widget_wire.body_of(doc)
    assert "sample-ssh-a" not in raw
    assert "sample-ssh-b" not in raw

    # All parts unknown -> omitted cleanly, leaving only {"status": 1}
    empty_doc, empty_words = MS.build_answer(
        ask,
        house_map_fn=lambda: (_ for _ in ()).throw(RuntimeError("unreadable")),
        settings_fn=lambda: (_ for _ in ()).throw(RuntimeError("unreadable")),
        weather_fn=lambda: None,
    )
    assert empty_doc == {"status": 1}
    assert empty_words == "empty"


def test_voice_on_air_and_no_credential_ids():
    """source: spec — speak-easy #78: voice reports on_air only when station runs + not DARK + on-air engine,
    and never leaks opaque ElevenLabs or custom voice IDs."""
    # Station stopped -> on_air False
    v_stopped = MS.read_voice(
        settings_fn=lambda: Settings(voice=Voice(engine="xai", voice="eve")),
        state_fn=lambda: None,
        dark_fn=lambda: False,
    )
    assert v_stopped == {"name": "eve", "on_air": False}

    # House DARK -> on_air False even if station state exists
    v_dark = MS.read_voice(
        settings_fn=lambda: Settings(voice=Voice(engine="xai", voice="eve")),
        state_fn=lambda: {"pid": 123},
        dark_fn=lambda: True,
    )
    assert v_dark == {"name": "eve", "on_air": False}

    # Device engine -> never on air
    v_dev = MS.read_voice(
        settings_fn=lambda: Settings(voice=Voice(engine="device", voice="")),
        state_fn=lambda: {"pid": 123},
        dark_fn=lambda: False,
    )
    assert v_dev == {"name": "device", "on_air": False}

    # Gemini engine -> prebuilt voice name
    v_gem = MS.read_voice(
        settings_fn=lambda: Settings(voice=Voice(engine="gemini", voice="Kore")),
        state_fn=lambda: {"pid": 123},
        dark_fn=lambda: False,
    )
    assert v_gem == {"name": "Kore", "on_air": True}

    # ElevenLabs: resolves human name from cache; never leaks voice_id
    sample_id = "sampleVoiceId123456"
    v_el_named = MS.read_voice(
        settings_fn=lambda: Settings(voice=Voice(engine="elevenlabs", voice=sample_id)),
        state_fn=lambda: {"pid": 123},
        dark_fn=lambda: False,
        elevenlabs_cache_fn=lambda: ({"voice_id": sample_id, "name": "Sample Voice", "category": "premade"},),
    )
    assert v_el_named == {"name": "Sample Voice", "on_air": True}
    assert sample_id not in json.dumps(v_el_named)

    # ElevenLabs uncached -> engine label only, never raw voice_id
    v_el_uncached = MS.read_voice(
        settings_fn=lambda: Settings(voice=Voice(engine="elevenlabs", voice=sample_id)),
        state_fn=lambda: {"pid": 123},
        dark_fn=lambda: False,
        elevenlabs_cache_fn=lambda: (),
    )
    assert v_el_uncached == {"name": "elevenlabs", "on_air": True}
    assert sample_id not in json.dumps(v_el_uncached)

    # ElevenLabs with empty voice -> omitted
    assert MS.read_voice(
        settings_fn=lambda: Settings(voice=Voice(engine="elevenlabs", voice="")),
        state_fn=lambda: {"pid": 123},
        dark_fn=lambda: False,
    ) is None

    # xAI custom 8-char opaque ID -> engine label only
    v_xai_custom = MS.read_voice(
        settings_fn=lambda: Settings(voice=Voice(engine="xai", voice="ab12cd34")),
        state_fn=lambda: {"pid": 123},
        dark_fn=lambda: False,
    )
    assert v_xai_custom == {"name": "xai", "on_air": True}


def test_privacy_guards_no_addresses_or_coordinates():
    """source: invariant — speak-easy #78: node addresses and weather coordinates are never sent on the wire."""
    # Node names that look like IPs/URLs/JIDs are dropped
    hmap = _sample_map(
        NodeEntry(name="192.0.2.10", remote="ssh-ip"),
        NodeEntry(name="https://sample.example.test", remote="ssh-url"),
        NodeEntry(name="user@sample.example.test", remote="ssh-jid"),
        NodeEntry(name="sample-node", remote="ssh-ok"),
        body="198.51.100.1",
        hostname="198.51.100.1",
    )
    nodes = MS.read_nodes(house_map_fn=lambda: hmap, probe=lambda _r, _t: True)
    assert nodes == [{"name": "sample-node", "online": True}]

    # Weather with no town set -> omitted
    assert MS.read_weather(
        {"status": 1, "weather": "home"},
        weather_fn=lambda: {"place": "", "now": {"temp": 50, "sky": "Clear sky"}},
    ) is None

    # Weather with coordinates in place -> omitted
    assert MS.read_weather(
        {"status": 1, "weather": "home"},
        weather_fn=lambda: {"place": "40.7128, -74.0060", "now": {"temp": 50, "sky": "Clear sky"}},
    ) is None

    # Weather with non-home ask -> omitted
    assert MS.read_weather(
        {"status": 1, "weather": "elsewhere"},
        weather_fn=lambda: {"place": "Sampletown", "now": {"temp": 50, "sky": "Clear sky"}},
    ) is None


def test_a_status_ask_never_opens_the_vault_to_probe_a_node(monkeypatch):
    """source: review of speak-easy #78 (2026-12-19): the house's rule for reads nobody at the desk
    started (opening_shop._key_state, 2026-09-27): the vault may sit behind the OS keyring, and a
    locked keyring answers a vault read with an unlock dialog on the owner's desktop. The phone asks
    on its own every few minutes, so a node whose remote keeps its password in the vault is not
    probed unless the vault's key is already in the environment, and reads online: false; a node
    whose remote needs no vault is probed as before."""
    from xlii import node_install, remotefs

    monkeypatch.delenv("XLII_VAULT_KEY", raising=False)
    monkeypatch.delenv("XLI_VAULT_KEY", raising=False)
    specs = {
        "ssh-pw": {"protocol": "sftp", "host": "deskbox", "vault_ref": "ssh-pw"},
        "ssh-key": {"protocol": "sftp", "host": "laptop", "key_path": "/home/user/.ssh/id_sample"},
    }
    monkeypatch.setattr(remotefs.manager, "spec", lambda name: specs.get(name))
    opened: list[str] = []

    def _vault_secret(ref):
        opened.append(ref)
        raise RuntimeError("the vault could not be opened")

    class _Conn:
        def __init__(self, name, spec, secret=None):
            self.name = name

        def connect(self):
            return None

        def run(self, _cmd):
            return b""

        def close(self):
            return None

    monkeypatch.setattr(remotefs, "_vault_secret", lambda ref: _vault_secret(ref) if ref else None)
    monkeypatch.setattr(remotefs, "RemoteFsConnection", _Conn)
    monkeypatch.setattr(node_install, "probe", lambda _run: SimpleNamespace())
    hmap = _sample_map(NodeEntry(name="deskbox", remote="ssh-pw"), NodeEntry(name="laptop", remote="ssh-key"))

    nodes = MS.read_nodes(house_map_fn=lambda: hmap, timeout=1.0)
    assert opened == []
    assert nodes == [
        {"name": "sample-desk", "online": True},
        {"name": "deskbox", "online": False},
        {"name": "laptop", "online": True},
    ]

    # With the vault's key already in this process's environment, the node is probed as before.
    monkeypatch.setenv("XLII_VAULT_KEY", "sample-not-a-key")
    monkeypatch.setattr(remotefs, "_vault_secret", lambda ref: "sample-secret" if ref else None)
    nodes = MS.read_nodes(house_map_fn=lambda: hmap, timeout=1.0)
    assert {"name": "deskbox", "online": True} in nodes


def test_answer_stays_under_40kb_cap():
    """source: invariant — speak-easy #78: huge node rosters are trimmed so the wire reply never exceeds 40 kB."""
    many = [NodeEntry(name=f"sample-node-{i:04d}-long-label", remote="") for i in range(1500)]
    hmap = _sample_map(*many, body="sample-desk")
    doc, _words = MS.build_answer(
        {"status": 1, "ask": ["nodes"]},
        house_map_fn=lambda: hmap,
        probe=lambda _r, _t: False,
    )
    assert widget_wire.size_of(doc) <= widget_wire.ANSWER_MAX
    assert len(doc["nodes"]) < len(many)


def test_agents_list_house_jids_only_and_64_cap():
    """source: spec — speak-easy #78 part 2: agents list returns roster seats with bare lowercase
    house-domain JIDs, marks unenabled seats without valid house JIDs, omits empty rosters, and caps at 64."""
    fake_roster = SimpleNamespace(
        seats={
            "scribe": SimpleNamespace(name="scribe", lane=True),
            "atlas": SimpleNamespace(name="atlas", lane=False),
            "market": SimpleNamespace(name="market", lane=False),
        }
    )
    fake_cfg = SimpleNamespace(
        xmpp={
            "domain": "sample.example.test",
            "accounts": {
                "scribe": {"role": "seat", "seat": "scribe", "jid": "Scribe@Sample.Example.Test/res"},
                "market": {"role": "seat", "seat": "market", "jid": "market@other-domain.test"},
            },
        }
    )

    ask = {"status": 1, "ask": ["agents"]}
    doc, words = MS.build_answer(
        ask,
        roster_fn=lambda: fake_roster,
        cfg_fn=lambda: fake_cfg,
    )
    assert doc == {
        "status": 1,
        "agents": [
            {"name": "atlas", "jid": "", "app": True, "enabled": False, "lane": "closed"},
            {"name": "market", "jid": "", "app": True, "enabled": False, "lane": "closed"},
            {"name": "scribe", "jid": "scribe@sample.example.test", "app": True, "enabled": True, "lane": "open"},
        ],
    }
    assert words == "agents=3"
    assert "other-domain.test" not in widget_wire.body_of(doc)
    assert "scribe@sample.example.test" not in words

    # Empty or unreadable roster -> "agents" omitted
    empty_doc, empty_words = MS.build_answer(
        ask,
        roster_fn=lambda: SimpleNamespace(seats={}),
        cfg_fn=lambda: fake_cfg,
    )
    assert empty_doc == {"status": 1}
    assert empty_words == "empty"

    unreadable_doc, _ = MS.build_answer(
        ask,
        roster_fn=lambda: (_ for _ in ()).throw(RuntimeError("bad roster")),
        cfg_fn=lambda: fake_cfg,
    )
    assert unreadable_doc == {"status": 1}

    # More than 64 seats -> capped at 64
    big_roster = SimpleNamespace(seats={f"seat-{i:03d}": SimpleNamespace(name=f"seat-{i:03d}") for i in range(80)})
    big_doc, _ = MS.build_answer(
        ask,
        roster_fn=lambda: big_roster,
        cfg_fn=lambda: SimpleNamespace(xmpp={}),
    )
    assert len(big_doc["agents"]) == MS.AGENTS_MAX
    assert widget_wire.size_of(big_doc) <= widget_wire.ANSWER_MAX


def test_enable_agent_of_and_classify_dispatch(tmp_path):
    """source: spec — speak-easy #78 part 3: phone invite routes owner to enable_agent by code
    in both slash and bare grammars, refuses guests without a model turn, and ignores normal chat."""
    from xlii.daemon_gate import classify_dispatch

    assert MS.enable_agent_of("Please enable scribe for the app.") == "scribe"
    assert MS.enable_agent_of("enable atlas for the app") == "atlas"
    assert MS.enable_agent_of("Please enable ../etc for the app.") == ""
    assert MS.enable_agent_of("Can you tell me how to enable scribe for the app?") == ""
    assert MS.enable_agent_of("[ws] Please enable scribe for the app.") == ""

    for grammar in ("slash", "bare"):
        dec_owner = classify_dispatch(
            "Please enable scribe for the app.",
            verbs_dir=tmp_path,
            fallback_enabled=True,
            sender="sample_owner@example.test",
            grammar=grammar,
            is_admin=True,
        )
        assert dec_owner.kind == "enable_agent"
        assert dec_owner.enable_seat == "scribe"

        dec_guest = classify_dispatch(
            "Please enable scribe for the app.",
            verbs_dir=tmp_path,
            fallback_enabled=True,
            sender="sample_guest@example.test",
            grammar=grammar,
            is_admin=False,
        )
        assert dec_guest.kind == "unknown"
        assert "not permitted" in (dec_guest.reply or "")


def test_enable_agent_address_mints_only_and_never_opens_lane():
    """source: invariant — speak-easy #78 part 3: invite mints address only (behind TOTP elevation
    and DARK check), never opens seat.lane, never leaks passwords, and handles existing/unknown seats."""
    atlas_seat = SimpleNamespace(name="atlas", lane=False)
    scribe_seat = SimpleNamespace(name="scribe", lane=False)
    dj_seat = SimpleNamespace(name="dj", lane=True)
    fake_roster = SimpleNamespace(seats={"atlas": atlas_seat, "scribe": scribe_seat, "dj": dj_seat})
    fake_cfg = SimpleNamespace(
        xmpp={
            "domain": "sample.example.test",
            "accounts": {
                "scribe": {"role": "seat", "seat": "scribe", "jid": "scribe@sample.example.test"},
                "dj": {"role": "seat", "seat": "dj", "jid": "dj@sample.example.test"},
            },
        }
    )

    # 1. Mint new address (registered on Prosody) -> lane stays False, tells owner it waits for desk
    mint_calls: list[tuple[str, str, str]] = []

    def _fake_add(_cfg, localpart, *, role, seat):
        mint_calls.append((localpart, role, seat))
        return SimpleNamespace(
            jid=f"{localpart}@sample.example.test",
            localpart=localpart,
            domain="sample.example.test",
            registered=True,
            password_stored=True,
        )

    reply, outcome = MS.enable_agent_address(
        "atlas",
        elevate_check=lambda: None,
        roster_fn=lambda: fake_roster,
        cfg_fn=lambda: fake_cfg,
        dark_fn=lambda: False,
        add_account_fn=_fake_add,
    )
    assert mint_calls == [("atlas", "seat", "atlas")]
    assert atlas_seat.lane is False
    assert "atlas@sample.example.test" in reply
    assert "/seat lane on atlas" in reply
    assert "waits for the desk" in reply
    assert "lane=closed" in outcome

    # 2. BYO server (registered=False): never echoes a real password, prints PASSWORD placeholder
    def _fake_add_byo(_cfg, localpart, *, role, seat):
        return SimpleNamespace(
            jid=f"{localpart}@sample.example.test",
            localpart=localpart,
            domain="sample.example.test",
            registered=False,
            password_stored=True,
        )

    reply_byo, _ = MS.enable_agent_address(
        "atlas",
        elevate_check=lambda: None,
        roster_fn=lambda: fake_roster,
        cfg_fn=lambda: fake_cfg,
        dark_fn=lambda: False,
        add_account_fn=_fake_add_byo,
    )
    assert "PASSWORD" in reply_byo
    assert "/seat lane on atlas" in reply_byo
    # source: review of speak-easy #78 part 3 (2026-12-19): the reply says where PASSWORD is, as
    # the desk's /seat jid does; the password itself never goes into the chat.
    assert "`xlii jid show atlas --reveal`" in reply_byo

    # 2b. The vault did not take the password: asking again here would only answer "already has
    # address", so the reply names the desk's step that clears the row first.
    # source: review of speak-easy #78 part 3 (2026-12-19): the desk's /seat jid says the same.
    def _fake_add_no_vault(_cfg, localpart, *, role, seat):
        return SimpleNamespace(
            jid=f"{localpart}@sample.example.test",
            localpart=localpart,
            domain="sample.example.test",
            registered=True,
            password_stored=False,
        )

    reply_no_vault, _ = MS.enable_agent_address(
        "atlas",
        elevate_check=lambda: None,
        roster_fn=lambda: fake_roster,
        cfg_fn=lambda: fake_cfg,
        dark_fn=lambda: False,
        add_account_fn=_fake_add_no_vault,
    )
    assert "`xlii jid rm atlas`" in reply_no_vault
    assert "re-mint" not in reply_no_vault

    # 3. Elevation refused (no TOTP /admin) -> does NOT call add_account
    mint_calls.clear()
    reply_no_totp, outcome_no_totp = MS.enable_agent_address(
        "atlas",
        elevate_check=lambda: "[daemon] send `/admin <code>` first.",
        roster_fn=lambda: fake_roster,
        cfg_fn=lambda: fake_cfg,
        dark_fn=lambda: False,
        add_account_fn=_fake_add,
    )
    assert mint_calls == []
    assert "/admin" in reply_no_totp
    assert "elevation" in outcome_no_totp

    # 4. Already has address (lane closed) -> no mint, no elevation spent
    elevate_calls = 0

    def _count_elevate():
        nonlocal elevate_calls
        elevate_calls += 1
        return None

    reply_existing_closed, _ = MS.enable_agent_address(
        "scribe",
        elevate_check=_count_elevate,
        roster_fn=lambda: fake_roster,
        cfg_fn=lambda: fake_cfg,
        dark_fn=lambda: False,
        add_account_fn=_fake_add,
    )
    assert elevate_calls == 0
    assert mint_calls == []
    assert "scribe@sample.example.test" in reply_existing_closed
    assert "waits for the desk" in reply_existing_closed

    # 5. Already has address (lane open) -> tells owner to add from Agents list
    reply_existing_open, _ = MS.enable_agent_address(
        "dj",
        elevate_check=_count_elevate,
        roster_fn=lambda: fake_roster,
        cfg_fn=lambda: fake_cfg,
        dark_fn=lambda: False,
        add_account_fn=_fake_add,
    )
    assert elevate_calls == 0
    assert "lane is open" in reply_existing_open

    # 6. DARK house -> blocked before roster/mint/elevation
    reply_dark, outcome_dark = MS.enable_agent_address(
        "atlas",
        elevate_check=_count_elevate,
        roster_fn=lambda: fake_roster,
        cfg_fn=lambda: fake_cfg,
        dark_fn=lambda: True,
        add_account_fn=_fake_add,
    )
    assert elevate_calls == 0
    assert mint_calls == []
    assert "dark" in reply_dark.lower()
    assert "DARK" in outcome_dark

    # 7. Unknown seat -> refused before elevation/mint
    reply_unknown, _ = MS.enable_agent_address(
        "ghost",
        elevate_check=_count_elevate,
        roster_fn=lambda: fake_roster,
        cfg_fn=lambda: fake_cfg,
        dark_fn=lambda: False,
        add_account_fn=_fake_add,
    )
    assert elevate_calls == 0
    assert mint_calls == []
    assert "no seat 'ghost'" in reply_unknown


def test_handle_dresses_thread_and_drops_stale():
    """source: spec — speak-easy #78: handle() sends dressed JSON with <thread> and <no-store/>, and drops held asks."""
    sent: list[tuple[str, str, ET.Element]] = []
    audits: list[str] = []

    async def _fake_send(_client, to: str, body: str, *, dress=None):
        stanza = SimpleNamespace(xml=ET.Element("{jabber:client}message"))
        if dress is not None:
            dress(stanza)
        sent.append((to, body, stanza.xml))
        return True

    ask = {"status": 1, "ask": ["voice"]}
    ok = asyncio.run(MS.handle(
        object(),
        "sample_owner@example.test",
        MS.THREAD,
        ask,
        held=False,
        audit=audits.append,
        send=_fake_send,
        settings_fn=lambda: Settings(voice=Voice(engine="xai", voice="eve")),
        state_fn=lambda: {"pid": 1},
        dark_fn=lambda: False,
    ))
    assert ok is True
    assert len(sent) == 1
    to, body, xml = sent[0]
    assert to == "sample_owner@example.test"
    assert json.loads(body) == {"status": 1, "voice": {"name": "eve", "on_air": True}}
    thread_el = xml.find("{jabber:client}thread")
    assert thread_el is not None and thread_el.text == MS.THREAD
    assert xml.find(f"{{{widget_wire.NS_HINTS}}}no-store") is not None

    # Held / stale ask -> dropped, nothing sent
    sent.clear()
    ok_stale = asyncio.run(MS.handle(
        object(),
        "sample_owner@example.test",
        MS.THREAD,
        ask,
        held=True,
        audit=audits.append,
        send=_fake_send,
    ))
    assert ok_stale is False
    assert sent == []


def test_dispatch_incoming_owner_guest_stranger_and_stale(tmp_path):
    """source: invariant — speak-easy #78: dispatch_incoming answers only the owner's paired JID, drops guest/stranger/stale/malformed,
    and claims every xlii-mojo-status message so no model turn can ever run."""
    from xlii.daemon_gate import DaemonConfig

    cfg = DaemonConfig(
        jid="throne@example.test",
        password_env="PW",
        state_file=tmp_path / "state",
        verbs_dir=tmp_path / "verbs",
        audit_log=tmp_path / "audit.log",
        allowed_jids=["sample_owner@example.test", "sample_guest@example.test"],
        max_per_minute=20,
        lockout_threshold=5,
        lockout_duration_s=300,
        fallback_enabled=False,
        fallback_workspace=tmp_path,
        admin_jids=["sample_owner@example.test"],
    )
    sent: list[tuple[str, str, ET.Element]] = []
    audits: list[str] = []

    async def _fake_send(_client, to: str, body: str, *, dress=None):
        stanza = SimpleNamespace(xml=ET.Element("{jabber:client}message"))
        if dress is not None:
            dress(stanza)
        sent.append((to, body, stanza.xml))
        return True

    hooks = {
        "house_map_fn": lambda: _sample_map(NodeEntry(name="sample-node", remote="ssh-a"), body="sample-desk"),
        "probe": lambda _r, _t: True,
        "settings_fn": lambda: Settings(voice=Voice(engine="xai", voice="eve")),
        "state_fn": lambda: {"pid": 1},
        "dark_fn": lambda: False,
        "weather_fn": lambda: {"place": "Sampletown", "now": {"temp": 41, "sky": "Clear sky"}},
    }
    ask_body = json.dumps({"status": 1, "ask": ["nodes", "voice", "weather"], "weather": "home"})

    # 1. Owner -> claimed and answered
    claimed = asyncio.run(MS.dispatch_incoming(
        object(), cfg, "sample_owner@example.test", MS.THREAD, ask_body,
        delay_stamp=None, audit=audits.append, send=_fake_send, **hooks,
    ))
    assert claimed is True
    assert len(sent) == 1
    assert json.loads(sent[0][1])["weather"] == {"place": "Sampletown", "now": "41°F, Clear sky"}

    # 2. Guest (allowlisted, not admin/owner) -> claimed (no model turn), nothing sent
    sent.clear()
    audits.clear()
    claimed_guest = asyncio.run(MS.dispatch_incoming(
        object(), cfg, "sample_guest@example.test", MS.THREAD, ask_body,
        delay_stamp=None, audit=audits.append, send=_fake_send, **hooks,
    ))
    assert claimed_guest is True
    assert sent == []
    assert any("rejected non-owner" in a for a in audits)

    # 3. Stranger (not in allowed_jids or admin_jids) -> claimed (no model turn), nothing sent
    sent.clear()
    audits.clear()
    claimed_stranger = asyncio.run(MS.dispatch_incoming(
        object(), cfg, "sample_stranger@example.test", MS.THREAD, ask_body,
        delay_stamp=None, audit=audits.append, send=_fake_send, **hooks,
    ))
    assert claimed_stranger is True
    assert sent == []
    assert any("rejected non-owner" in a for a in audits)

    # 4. Stale (> 5 min) -> claimed, dropped silently
    sent.clear()
    audits.clear()
    now_t = 1_700_000_000.0
    claimed_stale = asyncio.run(MS.dispatch_incoming(
        object(), cfg, "sample_owner@example.test", MS.THREAD, ask_body,
        delay_stamp=now_t - 400.0, now=now_t, audit=audits.append, send=_fake_send, **hooks,
    ))
    assert claimed_stale is True
    assert sent == []
    assert any("dropped stale ask" in a for a in audits)

    # 5. Malformed JSON on status thread -> claimed (no model turn), nothing sent
    sent.clear()
    audits.clear()
    claimed_bad = asyncio.run(MS.dispatch_incoming(
        object(), cfg, "sample_owner@example.test", MS.THREAD, "not json",
        delay_stamp=None, audit=audits.append, send=_fake_send, **hooks,
    ))
    assert claimed_bad is True
    assert sent == []
    assert any("ignored malformed ask" in a for a in audits)

    # 6. Non-status thread -> not claimed (normal chat continues)
    sent.clear()
    claimed_other = asyncio.run(MS.dispatch_incoming(
        object(), cfg, "sample_owner@example.test", "other-thread", ask_body,
        delay_stamp=None, audit=audits.append, send=_fake_send, **hooks,
    ))
    assert claimed_other is False
    assert sent == []


def test_daemon_on_message_owner_only_and_zero_model_calls(tmp_path, monkeypatch):
    """source: invariant — speak-easy #78: end-to-end throne gate answers owner only and never calls _dispatch."""
    pytest.importorskip("omemo")
    pytest.importorskip("slixmpp_omemo")

    from xlii import daemon as D
    from xlii.daemon_gate import DaemonConfig, RateLimiter

    monkeypatch.setenv("XLII_PAIRING_PATH", str(tmp_path / "xlii-pairing.json"))

    class _Stanza:
        def __init__(self, *, sender: str, thread: str = MS.THREAD, delay_iso: str = "") -> None:
            self._values = {"type": "chat", "from": sender}
            root = ET.Element("{jabber:client}message")
            if thread:
                ET.SubElement(root, "{jabber:client}thread").text = thread
            if delay_iso:
                ET.SubElement(root, "{urn:xmpp:delay}delay", {"stamp": delay_iso})
            self.xml = root

        def __getitem__(self, key: str) -> str:
            return self._values[key]

    class _Inner:
        def __init__(self, body: str) -> None:
            self._body = body
            self.xml = ET.Element("{jabber:client}message")

        def __getitem__(self, key: str) -> str:
            return self._body if key == "body" else ""

    class _FakeXEP:
        def __init__(self, body: str) -> None:
            self.body = body
            self.decrypt_calls = 0

        def is_encrypted(self, _stanza: object) -> set[str]:
            return {"eu.siacs.conversations.axolotl"}

        async def decrypt_message(self, stanza: object):
            self.decrypt_calls += 1
            bare = stanza["from"].split("/")[0]
            return (
                _Inner(self.body),
                SimpleNamespace(
                    trust_level_name="TRUSTED",
                    device_id=42,
                    bare_jid=bare,
                    identity_key="samplekey",
                ),
            )

    class _FakeThrone(D.CommandDaemon):
        def __init__(self, body: str) -> None:
            self.cfg = DaemonConfig(
                jid="throne@example.test",
                password_env="PW",
                state_file=tmp_path / "state",
                verbs_dir=tmp_path / "verbs",
                audit_log=tmp_path / "audit.log",
                allowed_jids=["sample_owner@example.test", "sample_guest@example.test"],
                admin_jids=["sample_owner@example.test"],
                max_per_minute=20,
                lockout_threshold=5,
                lockout_duration_s=300,
                fallback_enabled=False,
                fallback_workspace=tmp_path,
                blind_trust=False,
            )
            self.rate_limiter = RateLimiter(max_per_minute=20, lockout_threshold=5, lockout_duration_s=300)
            self._xep = _FakeXEP(body)
            self.audits: list[tuple[str, object, str]] = []
            self.dispatch_calls = 0

        def __getitem__(self, key: str):
            assert key == "xep_0384"
            return self._xep

        def _audit(self, sender, body, outcome) -> None:
            self.audits.append((sender, body, outcome))

        def _node_addresses(self) -> set[str]:
            return set()

        def _deal_door_open(self, _sender: str) -> bool:
            return False

        def _pair_invited(self, _sender: str) -> bool:
            return False

        async def _try_pair_grant(self, *_args, **_kwargs) -> bool:
            return False

        async def _dispatch(self, *_args, **_kwargs) -> str:
            self.dispatch_calls += 1
            raise AssertionError("_dispatch (model turn) must never run for a status ask")

    sent: list[tuple[str, str, ET.Element]] = []

    async def _fake_send(_client, to_jid: str, body: str, *, dress=None, **_kw):
        stanza = SimpleNamespace(xml=ET.Element("{jabber:client}message"))
        if dress is not None:
            dress(stanza)
        sent.append((to_jid, body, stanza.xml))
        return True

    monkeypatch.setattr(D, "send_encrypted", _fake_send)
    monkeypatch.setattr(
        MS,
        "build_answer",
        lambda _ask, **_kw: (
            {
                "status": 1,
                "nodes": [{"name": "sample-desk", "online": True}],
                "voice": {"name": "eve", "on_air": True},
                "weather": {"place": "Sampletown", "now": "41°F, Clear sky"},
            },
            "nodes=1 voice=on_air weather=yes",
        ),
    )

    ask_body = json.dumps({"status": 1, "ask": ["nodes", "voice", "weather"], "weather": "home"})

    # 1. Owner's paired phone -> answered on xlii-mojo-status, zero model calls
    throne = _FakeThrone(ask_body)
    asyncio.run(throne._on_message(_Stanza(sender="sample_owner@example.test/phone")))
    assert throne.dispatch_calls == 0
    assert len(sent) == 1
    to, body, xml = sent[0]
    assert to == "sample_owner@example.test"
    assert json.loads(body)["status"] == 1
    assert xml.find("{jabber:client}thread").text == MS.THREAD
    assert xml.find(f"{{{widget_wire.NS_HINTS}}}no-store") is not None

    # 2. Guest (allowlisted, not owner) -> gets nothing, zero model calls
    sent.clear()
    throne_guest = _FakeThrone(ask_body)
    asyncio.run(throne_guest._on_message(_Stanza(sender="sample_guest@example.test/phone")))
    assert throne_guest.dispatch_calls == 0
    assert sent == []
    assert any("rejected non-owner" in o for _, _, o in throne_guest.audits)

    # 3. Stranger (not allowlisted) -> gets nothing, not even decrypted, zero model calls
    sent.clear()
    throne_stranger = _FakeThrone(ask_body)
    asyncio.run(throne_stranger._on_message(_Stanza(sender="sample_stranger@example.test/phone")))
    assert throne_stranger.dispatch_calls == 0
    assert throne_stranger._xep.decrypt_calls == 0
    assert sent == []

    # 4. Stale (> 5 min delayed) owner ask -> dropped silently, zero model calls
    sent.clear()
    old_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600))
    throne_stale = _FakeThrone(ask_body)
    asyncio.run(throne_stale._on_message(_Stanza(sender="sample_owner@example.test/phone", delay_iso=old_iso)))
    assert throne_stale.dispatch_calls == 0
    assert sent == []
    assert any("dropped stale ask" in o for _, _, o in throne_stale.audits)
