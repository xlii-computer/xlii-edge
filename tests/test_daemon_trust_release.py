"""A new device left out of one encrypted reply is left out of that reply only
(xlii/daemon.py XEP_0384Impl): the secure default must never store a lasting
DISTRUSTED for a device nobody judged, or its pairing code can't be read."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("slixmpp")
pytest.importorskip("omemo")
pytest.importorskip("slixmpp_omemo")

from omemo.types import TrustLevel  # noqa: E402

from xlii import daemon as daemon_mod  # noqa: E402
from xlii.daemon import XEP_0384Impl  # noqa: E402

OWNER = "me@home.example"
KEY = b"\x01" * 32


class _SM:
    """The two session-manager calls the hooks make, over an in-memory trust table."""

    def __init__(self):
        self.trust: dict[tuple[str, bytes], str] = {}

    async def set_trust(self, bare_jid, identity_key, level):
        self.trust[(bare_jid, bytes(identity_key))] = level

    async def get_device_information(self, bare_jid):
        return tuple(
            SimpleNamespace(bare_jid=j, identity_key=k, trust_level_name=v)
            for (j, k), v in self.trust.items() if j == bare_jid
        )


def _plugin(blind_trust: bool = False):
    p = object.__new__(XEP_0384Impl)   # no plugin init — the hooks under test
    p.__dict__["blind_trust"] = blind_trust
    sm = _SM()

    async def get_sm():
        return sm

    p.get_session_manager = get_sm
    return p, sm


def _device():
    return SimpleNamespace(bare_jid=OWNER, identity_key=KEY, device_id=1000001)


def test_a_new_device_is_left_out_of_one_reply_then_back_to_undecided():
    """source: owner 2026-11-08 — "fix the distrust bug" (a phone that texted throne before pairing was DISTRUSTED and its pairing code never decrypted; Cheogram, then xlii-mojo)"""
    p, sm = _plugin()

    async def flow():
        await p._prompt_manual_trust([_device()], None)
        during = sm.trust[(OWNER, KEY)]
        await p.release_held_back()
        return during

    assert asyncio.run(flow()) == TrustLevel.DISTRUSTED.value     # out of this one encryption
    assert sm.trust[(OWNER, KEY)] == TrustLevel.UNDECIDED.value   # not a lasting verdict


def test_an_owner_decision_made_meanwhile_is_never_undone():
    """source: owner 2026-11-08 — the release only undoes the daemon's own hold-back, never an owner pin"""
    p, sm = _plugin()

    async def flow():
        await p._prompt_manual_trust([_device()], None)
        await sm.set_trust(OWNER, KEY, TrustLevel.TRUSTED.value)   # `xlii daemon trust` lands first
        await p.release_held_back()

    asyncio.run(flow())
    assert sm.trust[(OWNER, KEY)] == TrustLevel.TRUSTED.value


def test_blind_trust_still_trusts_and_holds_nothing_back():
    """source: spec xlii/daemon.py _prompt_manual_trust (blind_trust on: trusting new devices is what blind_trust means)"""
    p, sm = _plugin(blind_trust=True)

    async def flow():
        await p._prompt_manual_trust([_device()], None)
        await p.release_held_back()

    asyncio.run(flow())
    assert sm.trust[(OWNER, KEY)] == TrustLevel.TRUSTED.value


def test_send_encrypted_releases_even_when_encryption_fails():
    """source: owner 2026-11-08 — the release runs after every encryption, a failed one included, so nothing is left distrusted"""
    calls: list[str] = []

    class _Plugin:
        async def refresh_device_lists(self, *a, **k):
            return None

        async def encrypt_message(self, msg, recipients):
            calls.append("encrypt")
            raise RuntimeError("no session")

        async def release_held_back(self):
            calls.append("release")

    client_dict = {"xep_0384": _Plugin()}

    class _Client:
        boundjid = "throne@home.example/desk"

        def __getitem__(self, key):
            return client_dict[key]

        def make_message(self, **kw):
            class _M(dict):
                def set_to(self, j):
                    pass

                def set_from(self, j):
                    pass
            return _M()

    asyncio.run(daemon_mod.send_encrypted(_Client(), OWNER, "hello"))
    assert calls == ["encrypt", "release"]
