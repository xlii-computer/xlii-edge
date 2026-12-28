"""Watch-only sensor shapes for W0.

xlii watches, never holds. No keys, no signing, no network here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from xlii.atomicio import write_text_atomic
from xlii.config import global_config_dir

WATCH_LIST_VERSION = 1
WATCH_FILE = "wallet_watch.json"
CHAINS = frozenset({"bitcoin", "ethereum", "solana"})
KINDS = frozenset({"address", "xpub", "contract"})
_FORBIDDEN_KEYS = frozenset(
    {
        "private_key",
        "privkey",
        "seed",
        "mnemonic",
        "xprv",
        "keystore",
        "passphrase",
        "secret",
    }
)
# Private material spelled as a VALUE: an extended private key (BIP32 xprv and
# its SLIP-132 cousins) or a run of 12+ lowercase words, the shape of a BIP39
# phrase. A watch holds public material only; one of these is refused by name.
_PRIVATE_PREFIXES = ("xprv", "tprv", "yprv", "zprv", "uprv", "vprv", "Yprv", "Zprv", "Uprv", "Vprv")
_PHRASE_WORDS = 12
_WATCH_FIELDS = frozenset(
    {"watch_id", "chain", "kind", "target", "label", "poll_s", "enabled"}
)
_LIST_FIELDS = frozenset({"v", "watches"})


class WalletWatchError(ValueError):
    """Malformed or refused watch list."""


def _scan_forbidden_keys(obj: Any, path: str = "") -> None:
    """Refuse a secret-shaped key at any depth. Mirrors roster's scan."""
    if isinstance(obj, dict):
        for key, val in obj.items():
            key_s = str(key)
            if key_s.strip().lower().replace("-", "_") in _FORBIDDEN_KEYS:
                raise WalletWatchError(
                    f"wallet watch refuses secret key {key_s!r} at {path or 'root'!r}"
                )
            _scan_forbidden_keys(val, f"{path}.{key_s}" if path else key_s)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _scan_forbidden_keys(item, f"{path}[{i}]")
    elif isinstance(obj, str) and _looks_private(obj):
        raise WalletWatchError(
            f"wallet watch refuses private material at {path or 'root'!r} "
            "(an extended private key or a seed phrase) — a watch holds public material only"
        )


def _looks_private(value: str) -> bool:
    v = value.strip()
    if v.startswith(_PRIVATE_PREFIXES):
        return True
    words = v.split()
    return len(words) >= _PHRASE_WORDS and all(w.isalpha() and w.islower() for w in words)


@dataclass(frozen=True)
class Watch:
    watch_id: str
    chain: str
    kind: str
    target: str
    poll_s: int
    label: str = ""
    enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "watch_id": self.watch_id,
            "chain": self.chain,
            "kind": self.kind,
            "target": self.target,
            "label": self.label,
            "poll_s": self.poll_s,
            "enabled": self.enabled,
        }


def parse_watch(data: Any) -> Watch:
    """Parse one watch object. Duplicate watch_ids are allowed."""
    if not isinstance(data, dict):
        raise WalletWatchError("watch must be an object")
    _scan_forbidden_keys(data)
    for key in data:
        if key not in _WATCH_FIELDS:
            raise WalletWatchError(f"unknown watch field {key!r}")
    watch_id = data.get("watch_id")
    if not isinstance(watch_id, str) or not watch_id.strip():
        raise WalletWatchError("watch_id must be a non-empty str")
    chain = data.get("chain")
    if not isinstance(chain, str) or chain not in CHAINS:
        raise WalletWatchError(f"unknown chain {chain!r}")
    kind = data.get("kind")
    if kind not in KINDS:
        raise WalletWatchError(f"unknown kind {kind!r}")
    target = data.get("target")
    if not isinstance(target, str) or not target.strip():
        raise WalletWatchError("target must be a non-empty str")
    if "poll_s" not in data or type(data["poll_s"]) is not int or data["poll_s"] < 1:
        raise WalletWatchError("poll_s must be a positive int")
    if "label" not in data:
        label = ""
    else:
        label = data["label"]
        if not isinstance(label, str):
            raise WalletWatchError("label must be a str")
    if "enabled" not in data:
        enabled = False
    else:
        enabled = data["enabled"]
        if type(enabled) is not bool:
            raise WalletWatchError("enabled must be a bool")
    return Watch(
        watch_id=watch_id.strip(),
        chain=chain,
        kind=kind,
        target=target.strip(),
        poll_s=data["poll_s"],
        label=label,
        enabled=enabled,
    )


@dataclass(frozen=True)
class Observation:
    watch_id: str
    at: str
    height_or_slot: int
    value: Any
    confs: int


@dataclass(frozen=True)
class Unavailable:
    reason: str

    def __bool__(self) -> bool:
        # Fail-closed: an outage is never a falsy value and never a zero balance.
        return True


@runtime_checkable
class Observer(Protocol):
    def read(self, watch: Watch) -> Observation | Unavailable: ...


class FakeObserver:
    """Walk a preloaded fixture. Exhaustion and a missing id are Unavailable."""

    def __init__(self, fixture: Mapping[str, Sequence[Observation | Unavailable]]) -> None:
        items: dict[str, tuple[Observation | Unavailable, ...]] = {}
        for watch_id, seq in fixture.items():
            copied: list[Observation | Unavailable] = []
            for index, item in enumerate(seq):
                if not isinstance(item, (Observation, Unavailable)):
                    raise WalletWatchError(
                        f"fixture for {watch_id!r} item {index} must be Observation or Unavailable"
                    )
                copied.append(item)
            items[watch_id] = tuple(copied)
        self._items = items
        self._cursor = {watch_id: 0 for watch_id in items}

    def read(self, watch: Watch) -> Observation | Unavailable:
        items = self._items.get(watch.watch_id)
        if items is None:
            return Unavailable("no fixture")
        index = self._cursor[watch.watch_id]
        if index >= len(items):
            return Unavailable("exhausted")
        self._cursor[watch.watch_id] = index + 1
        return items[index]


def watch_list_path() -> Path:
    return global_config_dir() / WATCH_FILE


def watch_list_to_dict(watches: Sequence[Watch]) -> dict[str, Any]:
    return {"v": WATCH_LIST_VERSION, "watches": [w.to_dict() for w in watches]}


def dumps_watch_list(watches: Sequence[Watch]) -> str:
    return json.dumps(watch_list_to_dict(watches), indent=2) + "\n"


def parse_watch_list(data: dict[str, Any] | str) -> list[Watch]:
    """Parse a v1 watch list. An empty watches array is legal."""
    parsed: Any = data
    if isinstance(data, str):
        try:
            parsed = json.loads(data)
        except json.JSONDecodeError as exc:
            raise WalletWatchError(f"watch list is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise WalletWatchError("watch list must be an object")
    _scan_forbidden_keys(parsed)
    for key in parsed:
        if key not in _LIST_FIELDS:
            raise WalletWatchError(f"unknown watch list field {key!r}")
    version = parsed.get("v")
    if type(version) is not int or version != WATCH_LIST_VERSION:
        raise WalletWatchError("watch list v must be 1")
    watches = parsed.get("watches")
    if not isinstance(watches, list):
        raise WalletWatchError("watches must be a list")
    return [parse_watch(item) for item in watches]


def load_watch_list(path: Path | None = None) -> list[Watch]:
    """Load the watch list. A missing file is an empty list."""
    target = path or watch_list_path()
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise WalletWatchError(f"could not read watch list: {exc}") from exc
    return parse_watch_list(text)


def dump_watch_list(watches: Sequence[Watch], path: Path | None = None) -> None:
    """Write the watch list. Does not create the parent directory itself."""
    write_text_atomic(path or watch_list_path(), dumps_watch_list(watches))
