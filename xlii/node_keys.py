"""A node's capped xAI child — the throne mints it, the owner carries it, and
the management key never leaves the desk (proposals/node-install.md N1.5).

Owner, 2026-11-15, handed ``xlii auth mgmt set`` for the AWS box: "you have me
putting a mgmt key on aws?" — no. A node holds its own capped inference key
(node-install: "never the vault key, the management key, or the throne's SSH
key"); the throne mints it and can take it back (mojo-everywhere: "nodes can
have their own keys. but the throne should be able to make em 'go dark'").

``xlii node setup <name> --mint-xai``: the desk's management key (vault) mints
one chat key named ``xlii-node-<name>`` with a rate cap and an expiry. The
secret is shown once on the terminal and recorded nowhere; the throne keeps
only its id, name and expiry in ``GlobalConfig.node_children[<name>]``, so
``xlii keys prune`` protects it like the pool and ``--revoke-xai`` can delete
it (the node goes dark on the brain). On the node, ``xlii keys add node-<name>``
takes the secret hidden and seals it in that machine's own vault.

The swap (proposals/mojo-knows-its-house.md K8; owner, 2026-11-30: minting
keys is "doctor only") is the same child with no person carrying it, so no
model and no screen ever holds the secret. :func:`swap_child`:

1. mints a second child beside the one on record;
2. asks xAI one short question with the new key, from the throne. A billing
   refusal stops here and says so — a new key on the same team is refused the
   same way (2026-11-29: two days went on a key that was fine);
3. sends the secret over the node's SSH remote into ``xlii keys add
   node-<name> --replace-all --stdin`` on the node, which seals it in the
   node's own vault before it drops the old entry;
4. has the node test its brain (``xlii keys test --json``);
5. revokes the old child only when the node answered ``ok``.

A step that fails before 3 deletes the new key and leaves the node as it was.
The node is never without a key. What comes back names the key and its last
four characters; the secret is in no return value, record, log or message.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from xlii.bootstrap import (
    check_management_key,
    create_api_key,
    delete_api_key,
    discover_team_id,
    extract_api_key_id,
    parse_create_response,
    provisioned_key_names,
)
from xlii.config import GlobalConfig

# A child is one node's brain, not a worker ring: a handful of requests a
# second, a few hundred a minute, three months. The owner widens it on the
# console if a node earns it.
CHILD_QPS = 5
CHILD_QPM = 300
CHILD_EXPIRE_DAYS = 90


class ChildKeyError(Exception):
    """A refusal, said in one line."""


@dataclass
class ChildKey:
    """One minted child. ``secret`` is shown once; it is never repr'd or logged."""

    node: str
    name: str                       # the name on xAI: xlii-node-<node>
    api_key_id: Optional[str]
    expire_time: Optional[str]
    qps: int
    qpm: int
    secret: str = field(repr=False, default="")


def child_label(node: str) -> str:
    """The local label of a node's child: ``node-<node>``."""
    return f"node-{node}"


def child_server_name(node: str) -> str:
    """Its name on xAI: ``xlii-node-<node>`` — the provisioned prefix, so
    ``keys list`` and prune know it is xlii's."""
    return provisioned_key_names(child_label(node))[0]


def child_records(cfg: GlobalConfig) -> dict[str, dict]:
    """``{node: record}`` for every child the throne remembers (ids and names,
    never a secret)."""
    out: dict[str, dict] = {}
    for node, rec in (getattr(cfg, "node_children", None) or {}).items():
        if isinstance(rec, dict) and (rec.get("api_key_id") or rec.get("name")):
            out[str(node)] = dict(rec)
    return out


def _create(cfg: GlobalConfig, node: str, *, expire_days: int, qps: int, qpm: int,
            now: Optional[datetime]) -> tuple[ChildKey, dict, str, str]:
    """Create one child on xAI. ``(child, record, management key, team id)``;
    nothing is recorded here."""
    mgmt = check_management_key(cfg)            # absent → the vault remediation; rejected → how to replace it
    team_id = discover_team_id(cfg)
    name = child_server_name(node)
    resp = create_api_key(mgmt, team_id, name, qps=qps, qpm=qpm, expire_days=expire_days)
    entry = parse_create_response(resp, child_label(node))
    if entry is None:
        raise ChildKeyError(f"xAI answered the create of {name} without a key string — nothing recorded")
    record = {
        "name": name,
        "api_key_id": entry.get("api_key_id") or extract_api_key_id(resp),
        "expire_time": entry.get("expire_time"),
        "minted": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
        "qps": qps,
        "qpm": qpm,
    }
    child = ChildKey(node=node, name=name, api_key_id=record["api_key_id"],
                     expire_time=record["expire_time"], qps=qps, qpm=qpm,
                     secret=str(entry["api_key"]))
    return child, record, mgmt, team_id


def _record(cfg: GlobalConfig, node: str, record: Optional[dict]) -> None:
    children = dict(getattr(cfg, "node_children", None) or {})
    if record is None:
        children.pop(node, None)
    else:
        children[node] = record
    cfg.node_children = children
    cfg.save()


def mint_child(cfg: GlobalConfig, node: str, *, expire_days: int = CHILD_EXPIRE_DAYS,
               qps: int = CHILD_QPS, qpm: int = CHILD_QPM,
               now: Optional[datetime] = None) -> ChildKey:
    """Mint a node's capped child with the throne's management key and record
    its id, name and expiry — never the secret. One child per node: a second
    mint is refused until :func:`revoke_child` or the expiry (the swap,
    :func:`swap_child`, is the one door that holds two for its length)."""
    node = (node or "").strip().lower()
    if not node:
        raise ChildKeyError("which node? a limb name (node1, node2, …)")
    have = child_records(cfg).get(node)
    if have:
        when = have.get("expire_time") or "no expiry"
        raise ChildKeyError(
            f"{node} already has a child on xAI ({have.get('name')}, expires {when}) — "
            f"`xlii node setup {node} --revoke-xai` first, or let it expire"
        )
    child, record, _mgmt, _team = _create(cfg, node, expire_days=expire_days, qps=qps, qpm=qpm, now=now)
    _record(cfg, node, record)
    return child


def revoke_child(cfg: GlobalConfig, node: str, *, dark_ok: bool = False) -> dict:
    """Delete a node's child on xAI and forget it: the node goes dark on the
    brain. Returns the record that was dropped. *dark_ok*: the cut
    (xlii/house_switch.py) deletes under a DARK meter too."""
    node = (node or "").strip().lower()
    have = child_records(cfg).get(node)
    if not have:
        raise ChildKeyError(f"{node} has no child on record — nothing to revoke")
    kid = have.get("api_key_id")
    if not kid:
        raise ChildKeyError(f"{node}'s child {have.get('name')} has no id on record — "
                            "delete it on console.x.ai")
    mgmt = check_management_key(cfg)
    team_id = discover_team_id(cfg)
    dark = {"dark_ok": True} if dark_ok else {}
    delete_api_key(mgmt, team_id, kid, **dark)
    # a child a swap could not take back (swap_child's "previous") goes too
    prev = have.get("previous") if isinstance(have.get("previous"), dict) else None
    if prev and prev.get("api_key_id"):
        try:
            delete_api_key(mgmt, team_id, prev["api_key_id"], **dark)
        except Exception:  # noqa: BLE001 — the current child is gone; this one may be already
            pass
    children = dict(getattr(cfg, "node_children", None) or {})
    children.pop(node, None)
    cfg.node_children = children
    cfg.save()
    return have


def handoff_lines(child: ChildKey) -> list[str]:
    """What the owner reads after a mint: the secret once, then what they type
    on the node. Plain text; the caller prints it with markup off."""
    when = (child.expire_time or "")[:10] or "no expiry"
    tail = f" · id {child.api_key_id}" if child.api_key_id else ""
    return [
        f"minted {child.name} on xAI — {child.qps} qps · {child.qpm} qpm · expires {when}{tail}",
        "the key, shown once; the throne does not keep it:",
        f"  {child.secret}",
        f"on {child.node}, hidden:  xlii keys add {child_label(child.node)} --replace-all",
        "then restart that daemon",
        f"to take it back:  xlii node setup {child.node} --revoke-xai",
    ]


# ----------------------------------------------------------------- the swap

ADDED = "XLII-KEY-ADDED"
NOT_ADDED = "XLII-KEY-NOT-ADDED"
_XLII_ON_PATH = 'PATH="$HOME/.local/bin:$PATH" xlii'


@dataclass
class SwapResult:
    """What a swap did, in words that hold no secret."""

    node: str
    name: str
    last4: str                      # of the new key: enough to tell it from the old on a console
    node_class: str                 # the node's own brain test on the new key
    revoked_old: bool
    steps: list[str] = field(default_factory=list)


def _node_xlii(service_path: str) -> str:
    """The xlii to run on the node: the one its services start when the probe
    found one (a plain absolute path, quoted), else the one on PATH."""
    import re
    import shlex

    if service_path and re.fullmatch(r"/[A-Za-z0-9._/+-]{1,200}/xlii", service_path):
        return shlex.quote(service_path)
    return _XLII_ON_PATH


def swap_child(cfg: GlobalConfig, node: str, *, run, service_path: str = "", test_new=None,
               expire_days: int = CHILD_EXPIRE_DAYS, qps: int = CHILD_QPS, qpm: int = CHILD_QPM,
               now: Optional[datetime] = None) -> SwapResult:
    """Give *node* a new child and take the old one back, with the node never
    keyless and the secret never shown (the module docstring has the steps).

    *run* is the node's SSH exec (``RemoteFsConnection.run``); *test_new*
    answers a key with a brain test class (``brain_test.test_secret``). Raises
    :class:`ChildKeyError` naming the step that stopped it and what state
    that leaves; the message never holds the secret."""
    from xlii import brain_test as B

    node = (node or "").strip().lower()
    if not node:
        raise ChildKeyError("which node? its roster name (xlii fabric nodes)")
    old = child_records(cfg).get(node)
    child, record, mgmt, team_id = _create(cfg, node, expire_days=expire_days, qps=qps, qpm=qpm, now=now)
    secret = child.secret
    last4 = secret[-4:] if len(secret) >= 12 else "????"
    steps = [f"minted a second child {child.name} (…{last4}) on xAI"]

    def undo(why: str) -> ChildKeyError:
        try:
            if child.api_key_id:
                delete_api_key(mgmt, team_id, child.api_key_id)
                tail = "the new key was deleted on xAI"
            else:
                tail = f"the new key {child.name} has no id on record: delete it on console.x.ai"
        except Exception as e:  # noqa: BLE001 — said, so the owner can delete it by hand
            tail = f"the new key {child.name} (…{last4}) could NOT be deleted ({type(e).__name__}): delete it on console.x.ai"
        return ChildKeyError(f"{why} — {node} keeps the key it had; {tail}".replace(secret, "<key>"))

    try:
        tested = (test_new or (lambda s: B.test_secret(cfg, s)))(secret)
        cls = getattr(tested, "cls", str(tested))
    except Exception as e:  # noqa: BLE001
        raise undo(f"the new key could not be tested ({type(e).__name__})") from None
    if cls == B.OUT_OF_CREDIT:
        raise undo("a new key will not help: xAI refuses this team on billing (out of credit or at its "
                   "spending limit), and a key on the same team is refused the same way")
    if cls != B.OK:
        raise undo(f"the new key did not answer from this machine ({cls})")
    steps.append("the new key answers from this machine")

    program = _node_xlii(service_path)
    label = child_label(node)
    add = f"{program} keys add {label} --replace-all --stdin >/dev/null 2>&1 && echo {ADDED} || echo {NOT_ADDED}"
    try:
        said = run(add, stdin=(secret + "\n").encode("utf-8"), timeout=120).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001 — the node did not take it
        raise undo(f"the node did not answer the key hand-over ({type(e).__name__})") from None
    if ADDED not in said or NOT_ADDED in said:
        raise undo("the node's xlii would not seal the key in its vault (its xlii may be older than "
                   "`keys add --stdin`, or its vault did not open over SSH)")
    steps.append(f"sealed in {node}'s own vault as {label} (its old entry dropped there)")

    node_class = B.FAILED
    try:
        kept = B.parse_kept(run(f"{program} keys test --json 2>/dev/null || true", timeout=120)
                            .decode("utf-8", "replace"))
        node_class = kept.cls if kept is not None else B.FAILED
    except Exception:  # noqa: BLE001 — the node holds the new key either way
        node_class = B.UNREACHABLE
    record["swapped"] = record["minted"]
    revoked = False
    if node_class == B.OK:
        steps.append(f"{node}'s brain answers ok on the new key")
        if old and old.get("api_key_id"):
            try:
                delete_api_key(mgmt, team_id, old["api_key_id"])
                revoked = True
                steps.append(f"revoked the old child {old.get('name')} on xAI")
            except Exception as e:  # noqa: BLE001 — the new key is in place; the old one is named
                record["previous"] = {k: old.get(k) for k in ("name", "api_key_id", "expire_time", "minted")}
                steps.append(f"the old child {old.get('name')} could NOT be revoked ({type(e).__name__}): "
                             f"it is still live on xAI — delete it on console.x.ai")
        elif old:
            record["previous"] = {k: old.get(k) for k in ("name", "api_key_id", "expire_time", "minted")}
            steps.append(f"the old child {old.get('name')} has no id on record: delete it on console.x.ai")
    else:
        if old:
            record["previous"] = {k: old.get(k) for k in ("name", "api_key_id", "expire_time", "minted")}
        steps.append(f"{node}'s own brain test on the new key said: {node_class} — the new key is in its "
                     "vault and answers from this machine"
                     + ("; the old child was NOT revoked and is still live on xAI" if old else ""))
    _record(cfg, node, record)
    return SwapResult(node=node, name=child.name, last4=last4, node_class=node_class, revoked_old=revoked,
                      steps=steps)

