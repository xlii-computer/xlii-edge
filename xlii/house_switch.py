"""The house switch reaches the nodes, and the cut — proposals/mojo-everywhere.md
H0b and H1.

Owner, 2026-11-08: "nodes can have their own keys. but the throne should be
able to make em 'go dark' so i just dont have live nodes that get hacked" —
"so the live/dark can get turned on/off via the daemon".

**The order (H0b).** The house is the throne plus its roster nodes
(``GlobalConfig.fabric_nodes``). The throne's daemon sends ``/dark`` to each
node's daemon address and waits a short time for the node's own answer
(``daemon_gate.apply_meter``'s line). This module is the part with no wire in
it: which address a node has, what an answer means, and the one line the owner
reads — each node *confirmed*, *answered something else*, *did not answer*, or
*has no address*. The daemon (``xlii/daemon.py``) sends and waits; the desk
reaches the running daemon through ``xlii/house_door.py``.

A node's daemon address is the ``daemon`` field of its roster entry
(``xlii fabric add-node <name> --remote … --daemon <jid>``), else the house
ledger's ``node`` / ``daemon`` account that names the node. On the node, the
throne's address is listed once: ``[house] throne = "<jid>"`` in daemon.toml
(``daemon_gate.throne_lane``) — on the plain command lane that address may send
``/dark`` and nothing else (sealed 1:1 farm results ride ``xlii.farm.direct``).
Waking a node is never relayed: ``/live`` is typed to the node itself,
behind its own ``/admin <code>``.

**The cut (H1).** ``/dark <node> --cut`` is for a node that may be
compromised: after the order, the throne makes the node's keys useless where
they live, whether or not the node answered —

* xAI: the node's child key (``xlii/node_keys.py``, the ids recorded at
  ``xlii node setup <node> --mint-xai``) is deleted with the management key;
* Anthropic: the key id recorded with ``xlii node setup <node>
  --anthropic-key-id apikey_…`` is set ``inactive`` through the Admin API
  (keys are made in the Console, never by API, so the id is recorded by hand);
* XMPP: the node's house accounts are dropped on the server
  (``jid_house.remove_account``).

Exactly the recorded ids are touched. A step that cannot run says why and what
to do by hand; the others still run. The roster entry and the SSH remote stay,
so the owner can still reach the machine.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

ORDER = "/dark"
CONFIRM_MARK = "house meter → DARK"
ANSWER_WAIT_S = 20.0

CONFIRMED = "confirmed"
ANSWERED = "answered"
SILENT = "silent"
NO_ADDRESS = "no-address"
NOT_SENT = "not-sent"

ANTHROPIC_VAULT_NS = "xlii:anthropic"
ANTHROPIC_ADMIN_ENV = "ANTHROPIC_ADMIN_API_KEY"
ANTHROPIC_ADMIN_STORE_CMD = f"xlii auth set {ANTHROPIC_VAULT_NS} {ANTHROPIC_ADMIN_ENV}"
_ANTHROPIC_KEY_ID = re.compile(r"^apikey_[A-Za-z0-9]{6,}$")

_ADDR_TTL_S = 30.0
_addr_cache: dict[str, Any] = {"at": 0.0, "value": frozenset()}


class HouseSwitchError(Exception):
    """A refusal, said in one line."""


# ------------------------------------------------------------------ the roster

def _roster(cfg: Any) -> dict[str, dict]:
    raw = getattr(cfg, "fabric_nodes", None) or {}
    return {str(k): (v if isinstance(v, dict) else {}) for k, v in raw.items()} if isinstance(raw, dict) else {}


def node_address(cfg: Any, name: str) -> str:
    """The node's daemon address: its roster entry's ``daemon``, else the
    ledger account (role ``node`` or ``daemon``) that names it. '' when the
    throne knows none."""
    from xlii.daemon_gate import valid_bare_jid
    from xlii.jid_house import accounts

    spec = _roster(cfg).get(name) or {}
    explicit = str(spec.get("daemon") or "").strip().lower()
    if explicit and valid_bare_jid(explicit):
        return explicit
    want = name.strip().lower()
    for row in (accounts(cfg) or {}).values():
        if str(row.get("role") or "") in ("node", "daemon") and str(row.get("node") or "") == want:
            jid = str(row.get("jid") or "").strip().lower()
            if jid and valid_bare_jid(jid):
                return jid
    return ""


def node_addresses(cfg: Any) -> dict[str, str]:
    """``{node: address}`` for every roster node ('' where none is known)."""
    return {name: node_address(cfg, name) for name in sorted(_roster(cfg))}


def resolve_node(cfg: Any, word: str) -> str:
    """The roster name *word* means (its name or one of its recorded other
    names, any case), or ''."""
    want = (word or "").strip().lower()
    if not want:
        return ""
    for name, spec in _roster(cfg).items():
        aliases = spec.get("aliases") if isinstance(spec.get("aliases"), list) else []
        if want in {name.lower(), *(str(a).lower() for a in aliases)}:
            return name
    return ""


def known_addresses(cfg: Any = None, *, now: Optional[float] = None) -> frozenset:
    """Every roster node's daemon address, kept for half a minute: the
    daemon asks on each inbound message whether the sender is one of its own
    nodes. Never raises; an unreadable config is no nodes."""
    t = time.monotonic() if now is None else now
    if cfg is None and t - float(_addr_cache["at"]) < _ADDR_TTL_S and _addr_cache["at"]:
        return _addr_cache["value"]  # type: ignore[return-value]
    try:
        if cfg is None:
            from xlii.config import GlobalConfig

            value = frozenset(a for a in node_addresses(GlobalConfig.load()).values() if a)
            _addr_cache.update(at=t, value=value)
            return value
        return frozenset(a for a in node_addresses(cfg).values() if a)
    except Exception:  # noqa: BLE001 — the daemon's gate never waits on a config read
        return frozenset()


def forget_addresses() -> None:
    _addr_cache.update(at=0.0, value=frozenset())


# ------------------------------------------------------------------- the order

@dataclass
class Order:
    """One node's order and how it ended."""

    node: str
    address: str
    outcome: str = ""
    said: str = ""


def plan(cfg: Any, target: str = "") -> list[Order]:
    """The orders for ``/dark`` (every roster node) or ``/dark <node>`` (one).
    Raises :class:`HouseSwitchError` when *target* names no roster node."""
    if target:
        name = resolve_node(cfg, target)
        if not name:
            have = ", ".join(sorted(_roster(cfg))) or "none"
            raise HouseSwitchError(f"no roster node is called {target!r} (xlii fabric nodes: {have})")
        return [Order(name, node_address(cfg, name))]
    return [Order(name, addr) for name, addr in node_addresses(cfg).items()]


def read_answer(text: str) -> tuple[str, str]:
    """``(outcome, what it said)`` for a node's reply to the order."""
    said = " ".join(str(text or "").split())
    if CONFIRM_MARK in said:
        return CONFIRMED, said
    return ANSWERED, said


def settle(order: Order, answer: Optional[str]) -> Order:
    """Record an order's end: the node's answer, or None when the wait ran out."""
    if order.outcome in (NO_ADDRESS, NOT_SENT):
        return order
    if answer is None:
        order.outcome = SILENT
    else:
        order.outcome, order.said = read_answer(answer)
    return order


def _order_words(o: Order) -> str:
    if o.outcome == CONFIRMED:
        return f"{o.node} confirmed dark"
    if o.outcome == ANSWERED:
        return f"{o.node} answered, not dark: {o.said[:120]}"
    if o.outcome == NO_ADDRESS:
        return f"{o.node} has no daemon address (xlii fabric add-node {o.node} --remote <remote> --daemon <jid>)"
    if o.outcome == NOT_SENT:
        return f"{o.node} was not sent the order ({o.said[:80] or 'send failed'})"
    return f"{o.node} did not answer"


def report_line(orders: list[Order]) -> str:
    """The one line the owner reads: each node confirmed or not. '' for no nodes."""
    if not orders:
        return ""
    return "nodes: " + " · ".join(_order_words(o) for o in orders)


def node_answered(pending: dict, sender: str, body: str) -> bool:
    """A roster node's daemon said something. True when it answered an open
    order (the order's future is resolved); False when no order was open —
    the message is then nothing the throne acts on."""
    waiting = pending.get(sender)
    if waiting is not None and not waiting.done():
        waiting.set_result(body)
        return True
    return False


async def order_nodes(orders: list[Order], *, send: Callable[[str, str], Any], pending: dict,
                      audit: Optional[Callable[[str, Optional[str], str], None]] = None,
                      wait_s: Optional[float] = None) -> list[Order]:
    """Send :data:`ORDER` to each order's address (*send* is the daemon's
    encrypted send) and wait once, for all of them together, for the answers
    that :func:`node_answered` resolves through *pending*. Each order ends
    confirmed, answered, silent, not sent or with no address."""
    import asyncio

    loop = asyncio.get_running_loop()
    waiting: dict[str, tuple[Order, Any]] = {}
    for order in orders:
        if not order.address:
            order.outcome = NO_ADDRESS
            continue
        fut = loop.create_future()
        pending[order.address] = fut
        try:
            await send(order.address, ORDER)
        except Exception as e:  # noqa: BLE001 — one node's wire never stops the others' orders
            order.outcome, order.said = NOT_SENT, type(e).__name__
            pending.pop(order.address, None)
            continue
        if audit is not None:
            audit(order.address, ORDER, f"house order sent to {order.node}")
        waiting[order.address] = (order, fut)
    if waiting:
        await asyncio.wait([fut for _o, fut in waiting.values()],
                           timeout=ANSWER_WAIT_S if wait_s is None else wait_s)
    for address, (order, fut) in waiting.items():
        settle(order, fut.result() if fut.done() else None)
        if pending.get(address) is fut:
            pending.pop(address, None)
    return orders


async def run_meter(host: Any, sender: str, decision: Any) -> str:
    """A daemon's ``/dark`` · ``/dark <node>`` · ``/dark <node> --cut`` ·
    ``/live``. Dark at once: this machine, then every roster node through its
    own daemon, each reported confirmed or not. Live only behind a spent
    elevation, and only this machine. The cut needs an elevation too.

    *host* is the daemon, duck-typed: ``cfg.node_name``, ``_house_config()``,
    ``_elevated_or_refuse(sender, verb)``, ``_order_nodes(orders)``,
    ``_audit(sender, body, status)``."""
    import asyncio

    from xlii.daemon_gate import apply_meter

    state, target, cut = decision.meter_state, decision.meter_target, decision.meter_cut
    me = getattr(host.cfg, "node_name", "") or ""
    if state == "live":
        if target:
            gcfg = host._house_config()
            name = resolve_node(gcfg, target) if gcfg is not None else ""
            reply = live_node_words(name or target, node_address(gcfg, name) if name else "")
        else:
            reply = apply_meter("live", sender, node=me, elevation_refused=host._elevated_or_refuse(sender, "live"))
        host._audit(sender, "/live", reply[:200])
        return reply
    gcfg = host._house_config()
    lines: list[str] = []
    if target:
        try:
            if gcfg is None:
                raise HouseSwitchError("this machine has no node roster")
            orders = plan(gcfg, target)
        except HouseSwitchError as e:
            host._audit(sender, "/dark", f"refused: {e}")
            return f"[daemon] {e}"
    else:
        lines.append(apply_meter("dark", sender, node=me))
        orders = plan(gcfg) if gcfg is not None else []
    # one code, one act: spent before the wait so a slow node cannot outlast it
    cut_refused = host._elevated_or_refuse(sender, "dark --cut") if cut else None
    if orders:
        await host._order_nodes(orders)
        lines.append("[daemon] " + report_line(orders))
    if cut:
        name = orders[0].node
        if cut_refused is not None:
            why = cut_refused.removeprefix("[daemon] ")
            again = "" if "not armed" in why else f" — /admin <code>, then /dark {name} --cut again"
            lines.append(f"[daemon] {name} is NOT cut: {why}{again}")
        else:
            result = await asyncio.to_thread(cut_node, gcfg, name, actor=f"daemon:{sender}")
            lines.append("[daemon] " + "\n".join(result.lines()))
    reply = "\n".join(lines)
    host._audit(sender, "/dark", reply[:300])
    return reply


def order_from_desk(cfg: Any, target: str = "", *,
                    ask: Optional[Callable[[str], dict]] = None) -> str:
    """The desk's ``/dark`` reaching the nodes: asks the running daemon
    (``xlii/house_door.py``) to order *target*, or every roster node, and
    returns the line to show ('' when this machine rosters no node). Raises
    :class:`HouseSwitchError` when *target* names no roster node."""
    orders = plan(cfg, target)
    if not orders:
        return ""
    if not any(o.address for o in orders):
        for o in orders:
            o.outcome = NO_ADDRESS
        return report_line(orders)
    if ask is None:
        from xlii.house_door import order_dark as ask
    out = ask(target)
    if out.get("error"):
        names = ", ".join(o.node for o in orders)
        return (f"nodes NOT ordered ({names}): {out['error']}. Text /dark to the throne's address, "
                "or to each node's own.")
    return str(out.get("line") or "")


def live_node_words(node: str, address: str) -> str:
    """Why ``/live <node>`` is not relayed, and what to type instead."""
    where = address or f"{node}'s own daemon address"
    return (f"[daemon] /live is not passed on to a node. Wake {node} at {where}: /admin <code> there, "
            "then /live.")


# ------------------------------------------------------------------- the ids

def anthropic_key_ids(cfg: Any) -> dict[str, str]:
    """``{node: Anthropic key id}`` the throne has on record."""
    raw = getattr(cfg, "node_key_ids", None) or {}
    out: dict[str, str] = {}
    for node, rec in (raw.items() if isinstance(raw, dict) else ()):
        kid = str((rec or {}).get("anthropic") or "").strip() if isinstance(rec, dict) else ""
        if kid:
            out[str(node)] = kid
    return out


def record_anthropic_key(cfg: Any, node: str, key_id: str) -> str:
    """Record (or with '' forget) the id of the Anthropic key a node holds.
    The id only: a pasted key is refused. Returns the id now on record."""
    node = (node or "").strip().lower()
    if not node:
        raise HouseSwitchError("which node?")
    kid = (key_id or "").strip()
    if kid.startswith("sk-ant-"):
        raise HouseSwitchError("that is the key itself — nothing recorded. The id is on the Console's "
                               "API keys page and starts with apikey_")
    if kid and not _ANTHROPIC_KEY_ID.match(kid):
        raise HouseSwitchError(f"{kid!r} is not an Anthropic key id (apikey_…, from the Console's API keys page)")
    ids = dict(getattr(cfg, "node_key_ids", None) or {})
    rec = dict(ids.get(node) or {}) if isinstance(ids.get(node), dict) else {}
    if kid:
        rec["anthropic"] = kid
    else:
        rec.pop("anthropic", None)
    if rec:
        ids[node] = rec
    else:
        ids.pop(node, None)
    cfg.node_key_ids = ids
    cfg.save()
    return kid


def anthropic_admin_key(environ: Optional[dict] = None) -> str:
    """The Anthropic Admin API key: the vault's reserved ``xlii:anthropic``
    slot, else ``ANTHROPIC_ADMIN_API_KEY``. '' when neither has it."""
    import os

    try:
        from xlii.vault import Vault

        slot = Vault.unlock(create_if_missing=False).get(ANTHROPIC_VAULT_NS)
        value = str((slot or {}).get(ANTHROPIC_ADMIN_ENV) or "").strip()
        if value:
            return value
    except Exception:  # noqa: BLE001 — a sealed or absent vault: the env still answers
        pass
    env = os.environ if environ is None else environ
    return str(env.get(ANTHROPIC_ADMIN_ENV) or "").strip()


def deactivate_anthropic_key(admin_key: str, key_id: str, *, http_client: Any = None) -> str:
    """Set one Anthropic API key ``inactive`` (Admin API). Returns the status
    Anthropic reports. Raises :class:`HouseSwitchError` in one line."""
    import anthropic

    client = anthropic.Anthropic(api_key=admin_key, http_client=http_client, max_retries=1, timeout=30.0)
    try:
        key = client.beta.organization.api_keys.update(key_id, status="inactive")
    except anthropic.NotFoundError:
        raise HouseSwitchError(f"Anthropic has no key {key_id}") from None
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        raise HouseSwitchError("Anthropic refused the admin key (it must be an Admin API key, "
                               "sk-ant-admin…)") from None
    except anthropic.APIStatusError as e:
        raise HouseSwitchError(f"Anthropic answered {e.status_code}") from None
    except anthropic.APIConnectionError as e:
        raise HouseSwitchError(f"Anthropic was not reached ({type(e).__name__})") from None
    return str(getattr(key, "status", "") or "")


# -------------------------------------------------------------------- the cut

def node_accounts(cfg: Any, node: str) -> list[tuple[str, str]]:
    """``(localpart, jid)`` of every house account that is this node's: the
    ledger's node / daemon / face rows naming it, and its roster ``daemon``
    address when that is on the house domain."""
    from xlii.jid_house import accounts, house_domain

    want = node.strip().lower()
    out: dict[str, str] = {}
    for local, row in sorted((accounts(cfg) or {}).items()):
        if str(row.get("node") or "") == want and str(row.get("role") or "") in ("node", "daemon", "face"):
            out[local] = str(row.get("jid") or f"{local}@{house_domain(cfg)}")
    explicit = str((_roster(cfg).get(node) or {}).get("daemon") or "").strip().lower()
    domain = house_domain(cfg)
    if explicit and domain and explicit.endswith("@" + domain):
        out.setdefault(explicit.split("@", 1)[0], explicit)
    return sorted(out.items())


def cut_plan(cfg: Any, node: str) -> list[str]:
    """What a cut of *node* touches, one line each, before anything is done."""
    from xlii.node_keys import child_records

    lines: list[str] = []
    child = child_records(cfg).get(node)
    if child:
        lines.append(f"xAI: delete {child.get('name') or 'the child key'} (id {child.get('api_key_id') or '?'})")
        prev = child.get("previous") if isinstance(child.get("previous"), dict) else None
        if prev and prev.get("api_key_id"):
            lines.append(f"xAI: delete the key a swap left behind (id {prev['api_key_id']})")
    kid = anthropic_key_ids(cfg).get(node)
    if kid:
        lines.append(f"Anthropic: set {kid} inactive")
    for _local, jid in node_accounts(cfg, node):
        lines.append(f"XMPP: drop the account {jid}")
    return lines


@dataclass
class CutStep:
    what: str          # xai | anthropic | xmpp
    ok: bool
    line: str


@dataclass
class CutResult:
    node: str
    steps: list[CutStep] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(s.ok for s in self.steps)

    def lines(self) -> list[str]:
        if not self.steps:
            return [f"cut {self.node}: nothing is on record for it (no xAI child, no Anthropic key id, "
                    "no house account) — nothing was revoked"]
        head = f"cut {self.node}: " + ("done" if self.ok else "NOT complete")
        return [head, *(f"  {s.line}" for s in self.steps)]


def _one_line(e: BaseException) -> str:
    return (str(e).strip().splitlines() or [type(e).__name__])[0][:200]


def cut_node(cfg: Any, node: str, *, actor: str,
             revoke_xai: Optional[Callable[[Any, str], dict]] = None,
             deactivate: Optional[Callable[[str, str], str]] = None,
             admin_key: Optional[Callable[[], str]] = None,
             drop_account: Optional[Callable[[Any, str], tuple[bool, str]]] = None) -> CutResult:
    """Make *node*'s keys useless where they live: the recorded xAI child, the
    recorded Anthropic key id, the node's house accounts. Never raises; each
    step that could not run says why and what to do by hand. The callables
    are the three vendors' doors (tests give fakes)."""
    from xlii.power import audit

    name = resolve_node(cfg, node) or node.strip().lower()
    result = CutResult(name)

    from xlii.node_keys import child_records

    child = child_records(cfg).get(name)
    if child:
        label = str(child.get("name") or "the child key")
        try:
            if revoke_xai is not None:
                revoke_xai(cfg, name)
            else:
                from xlii.node_keys import revoke_child

                revoke_child(cfg, name, dark_ok=True)
            result.steps.append(CutStep("xai", True, f"xAI: {label} deleted (id {child.get('api_key_id')})"))
        except Exception as e:  # noqa: BLE001 — the other vendors are still cut
            result.steps.append(CutStep("xai", False, f"xAI: {label} NOT deleted — {_one_line(e)}. "
                                        f"Delete id {child.get('api_key_id') or '?'} on console.x.ai"))

    kid = anthropic_key_ids(cfg).get(name)
    if kid:
        key = (admin_key or anthropic_admin_key)()
        if not key:
            result.steps.append(CutStep("anthropic", False, f"Anthropic: {kid} NOT set inactive — no admin key "
                                        f"({ANTHROPIC_ADMIN_STORE_CMD}). Deactivate it on the Console"))
        else:
            try:
                status = (deactivate or deactivate_anthropic_key)(key, kid)
                record_anthropic_key(cfg, name, "")
                result.steps.append(CutStep("anthropic", True, f"Anthropic: {kid} is {status or 'inactive'}"))
            except Exception as e:  # noqa: BLE001
                result.steps.append(CutStep("anthropic", False, f"Anthropic: {kid} NOT set inactive — "
                                            f"{_one_line(e)}. Deactivate it on the Console"))

    dropped_address = False
    explicit = str((_roster(cfg).get(name) or {}).get("daemon") or "").strip().lower()
    for local, jid in node_accounts(cfg, name):
        try:
            if drop_account is not None:
                deleted, cmd = drop_account(cfg, local)
            else:
                from xlii.jid_house import remove_account

                deleted, cmd = remove_account(cfg, local)
            if deleted:
                result.steps.append(CutStep("xmpp", True, f"XMPP: {jid} dropped on the house server"))
            else:
                result.steps.append(CutStep("xmpp", False, f"XMPP: {jid} NOT dropped — no admin remote. "
                                            f"Run on the XMPP host: {cmd}"))
            dropped_address = dropped_address or (deleted and jid == explicit)
        except Exception as e:  # noqa: BLE001
            result.steps.append(CutStep("xmpp", False, f"XMPP: {jid} NOT dropped — {_one_line(e)}"))
    if dropped_address:
        try:
            nodes = dict(getattr(cfg, "fabric_nodes", None) or {})
            spec = dict(nodes.get(name) or {})
            spec.pop("daemon", None)
            nodes[name] = spec
            cfg.fabric_nodes = nodes
            cfg.save()
        except Exception:  # noqa: BLE001 — the account is gone; a stale address only reads "did not answer"
            pass
    forget_addresses()
    done = ", ".join(f"{s.what} {'ok' if s.ok else 'FAILED'}" for s in result.steps) or "nothing on record"
    audit(actor, f"cut {name}: {done}")
    return result
