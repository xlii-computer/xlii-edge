"""Watch list and observer protocol (proposals/wallet-observability.md W0)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import xlii.wallet_watch as ww


def _body(**over):
    body = {
        "watch_id": "w1",
        "chain": "bitcoin",
        "kind": "address",
        "target": "bc1qexample",
        "label": "rent",
        "poll_s": 60,
        "enabled": False,
    }
    body.update(over)
    return body


def _refused(call, key, path):
    with pytest.raises(ww.WalletWatchError) as raised:
        call()
    assert f"refuses secret key {key!r} at {path!r}" in str(raised.value)


@pytest.mark.parametrize("key", sorted(ww._FORBIDDEN_KEYS))
@pytest.mark.parametrize("where", ["root", "nested", "list"])
def test_forbidden_key_refused(key, where):
    """source: spec proposals/wallet-observability.md W0 (every forbidden key refused at root, nested, and inside a list)"""
    if where == "root":
        obj = {key: "x"}
        path = "root"
        list_path = "watches[0]"
    elif where == "nested":
        obj = {"note": {key: "x"}}
        path = "note"
        list_path = "watches[0].note"
    else:
        obj = {"tags": [{key: "x"}]}
        path = "tags[0]"
        list_path = "watches[0].tags[0]"
    _refused(lambda: ww.parse_watch(obj), key, path)
    _refused(lambda: ww.parse_watch_list({"v": 1, "watches": [obj]}), key, list_path)
    if where == "root":
        _refused(lambda: ww.parse_watch_list(json.dumps({key: "x"})), key, "root")


def test_watch_parse_roundtrip(tmp_path):
    """source: spec proposals/wallet-observability.md W0 (watch parse and roundtrip)"""
    enabled = ww.parse_watch(_body(enabled=True))
    disabled = ww.parse_watch(_body(enabled=False))
    assert ww.parse_watch(enabled.to_dict()) == enabled
    assert ww.parse_watch(disabled.to_dict()) == disabled
    assert list(enabled.to_dict()) == [
        "watch_id",
        "chain",
        "kind",
        "target",
        "label",
        "poll_s",
        "enabled",
    ]
    both = [enabled, disabled]
    assert ww.parse_watch_list(ww.watch_list_to_dict(both)) == both
    dumped = ww.dumps_watch_list(both)
    assert dumped.endswith("\n")
    assert ww.parse_watch_list(dumped) == both
    path = tmp_path / "wallet_watch.json"
    ww.dump_watch_list(both, path)
    assert ww.load_watch_list(path) == both
    omitted = _body()
    del omitted["label"]
    del omitted["enabled"]
    parsed = ww.parse_watch(omitted)
    assert parsed.label == ""
    assert parsed.enabled is False
    assert parsed == ww.Watch(
        watch_id="w1",
        chain="bitcoin",
        kind="address",
        target="bc1qexample",
        poll_s=60,
    )


def test_unknown_chain_refused():
    """source: spec proposals/wallet-observability.md W0 (unknown chain refused at parse time)"""
    with pytest.raises(ww.WalletWatchError, match="unknown chain"):
        ww.parse_watch(_body(chain="dogecoin"))
    with pytest.raises(ww.WalletWatchError, match="unknown chain"):
        ww.parse_watch(_body(chain="Bitcoin"))


def test_unknown_kind_refused():
    """source: spec proposals/wallet-observability.md W0 (unknown kind refused at parse time)"""
    with pytest.raises(ww.WalletWatchError, match="unknown kind"):
        ww.parse_watch(_body(kind="wif"))


@pytest.mark.parametrize("bad", [0, -1, True, False, 1.5, "60"])
def test_poll_s_must_be_a_positive_int(bad):
    """source: spec proposals/wallet-observability.md W0 (poll_s must be a positive int)"""
    with pytest.raises(ww.WalletWatchError, match="poll_s must be a positive int"):
        ww.parse_watch(_body(poll_s=bad))
    assert ww.parse_watch(_body(poll_s=1)).poll_s == 1


def test_enabled_defaults_false():
    """source: spec proposals/wallet-observability.md W0 (enabled defaults false)"""
    raw = _body()
    del raw["enabled"]
    assert ww.parse_watch(raw).enabled is False
    assert ww.parse_watch(_body(enabled=True)).enabled is True
    with pytest.raises(ww.WalletWatchError, match="enabled must be a bool"):
        ww.parse_watch(_body(enabled=1))


def test_unavailable_is_not_falsy():
    """source: spec proposals/wallet-observability.md W0 (Unavailable propagates without becoming a falsy value)"""
    u = ww.Unavailable("rpc timeout")
    assert bool(u) is True
    assert bool(ww.Unavailable("")) is True
    assert u != 0
    assert u != None  # noqa: E711 — pin inequality with None, not identity
    assert u != ""
    assert u != False  # noqa: E712 — pin inequality with False, not identity
    watch = ww.parse_watch(_body())
    assert ww.FakeObserver({"w1": [u]}).read(watch) is u


def test_fake_observer_walks_fixture_in_order():
    """source: spec proposals/wallet-observability.md W0 (fake observer walks a fixture in order)"""
    watch = ww.parse_watch(_body())
    obs_a = ww.Observation("w1", "t0", 1, 1, 0)
    unavailable = ww.Unavailable("rpc timeout")
    obs_b = ww.Observation("w1", "t1", 2, 2, 1)
    observer = ww.FakeObserver({"w1": [obs_a, unavailable, obs_b]})
    assert observer.read(watch) is obs_a
    assert observer.read(watch) is unavailable
    assert observer.read(watch) is obs_b
    assert isinstance(observer, ww.Observer)


def test_fake_observer_exhausted_returns_unavailable():
    """source: spec proposals/wallet-observability.md W0 (fixture exhaustion is Unavailable, not a repeated observation)"""
    watch = ww.parse_watch(_body())
    last = ww.Observation("w1", "t0", 1, 1, 0)
    observer = ww.FakeObserver({"w1": [last]})
    assert observer.read(watch) is last
    exhausted = observer.read(watch)
    assert isinstance(exhausted, ww.Unavailable)
    assert exhausted.reason == "exhausted"
    assert bool(exhausted) is True
    assert exhausted is not last
    again = observer.read(watch)
    assert again == exhausted
    assert again is not exhausted

    empty = ww.FakeObserver({"w1": []})
    first = empty.read(watch)
    assert isinstance(first, ww.Unavailable)
    assert first.reason == "exhausted"
    assert bool(first) is True
    second = empty.read(watch)
    assert second == first
    assert second is not first

    other = ww.parse_watch(_body(watch_id="missing"))
    missing = ww.FakeObserver({"w1": [last]}).read(other)
    assert isinstance(missing, ww.Unavailable)
    assert missing.reason == "no fixture"
    assert bool(missing) is True
    missing_again = ww.FakeObserver({"w1": [last]}).read(other)
    assert missing_again == missing
    assert missing_again is not missing


def test_load_missing_file_is_empty_list(tmp_path):
    """source: spec proposals/wallet-observability.md W0 (missing watch file loads as an empty list)"""
    path = tmp_path / "wallet_watch.json"
    assert ww.load_watch_list(path) == []
    assert not path.exists()


def test_default_path_is_under_global_config_dir(tmp_path, monkeypatch):
    """source: spec proposals/wallet-observability.md W0 (default watch list path is under global_config_dir)"""
    monkeypatch.setattr(ww, "global_config_dir", lambda: tmp_path)
    assert ww.watch_list_path() == tmp_path / "wallet_watch.json"
    assert ww.load_watch_list() == []
    watch = ww.parse_watch(_body())
    ww.dump_watch_list([watch])
    assert ww.load_watch_list() == [watch]


def test_module_source_has_no_path_home():
    """source: invariant wallet_watch never calls Path.home"""
    text = Path(ww.__file__).read_text()
    assert "Path.home" not in text


def test_bad_watch_list_shapes_refused():
    """source: spec proposals/wallet-observability.md W0 (watch list must be a v1 object with a watches list)"""
    with pytest.raises(ww.WalletWatchError):
        ww.parse_watch_list("[]")
    with pytest.raises(ww.WalletWatchError):
        ww.parse_watch_list("not json")
    with pytest.raises(ww.WalletWatchError):
        ww.parse_watch_list({"v": 2, "watches": []})
    with pytest.raises(ww.WalletWatchError):
        ww.parse_watch_list({"v": 1, "watches": {}})


@pytest.mark.parametrize("key", ["Seed", "SEED", "private-key", "Private_Key", " mnemonic "])
def test_a_secret_key_is_refused_in_any_case_or_spelling(key):
    """source: invariant a secret-shaped key is refused however it is capitalised or hyphenated"""
    with pytest.raises(ww.WalletWatchError, match="secret key"):
        ww.parse_watch({"watch_id": "w", "chain": "bitcoin", "kind": "address", "target": "bc1q",
                     "poll_s": 60, key: "x"})


@pytest.mark.parametrize("field,value", [
    ("target", "xprv9s21ZrQH143K3QTDL4LXw2F7HEK3wJUD2nW2nRk4stbPy6cq3jPPqjiChkVvvNKmPGJxWUtg6LnF5kejMRNNU3TGtRBeJgk33yuGBxrMPHi"),
    ("target", "tprv8ZgxMBicQKsPd9TeAdPADNnSyH9SSUUbTVeFszDE23Ki6TBB5nCefAdHkK8Fm3qMQR6sHwA56zqRmKmxnHk37JkiFzvncDqoKmPWubu7hDF"),
    ("label", "abandon ability able about above absent absorb abstract absurd abuse access accident"),
])
def test_private_material_as_a_value_is_refused(field, value):
    """source: spec proposals/wallet-observability.md W0 ("A watch file containing a seed phrase must fail loudly, not get quietly ignored")"""
    data = {"watch_id": "w", "chain": "bitcoin", "kind": "xpub", "target": "xpub661MyMwAqRbc", "poll_s": 60,
            field: value}
    with pytest.raises(ww.WalletWatchError, match="private material"):
        ww.parse_watch(data)


def test_public_material_and_short_labels_still_pass():
    """source: invariant the value check refuses private shapes only — an xpub, an address and a plain label pass"""
    w = ww.parse_watch({"watch_id": "w", "chain": "bitcoin", "kind": "xpub", "target": "xpub661MyMwAqRbcFtXgS5sYJABqqG9YLmC4Q1Rdap9gSE8NqtwybGhePY2gZ29ESFjqJoCu1Rupje8YtGqsefD265TMg7usUDFdp6W1EGMcet8",
                     "poll_s": 60, "label": "cold storage savings for the house"})
    assert w.kind == "xpub" and w.label.startswith("cold")
