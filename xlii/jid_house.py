"""House XMPP accounts — the rider mints JIDs, not an agent over SSH.

In-band registration stays OFF. This box (the throne) either:

- runs ``prosodyctl register`` on the configured admin remote (owned
  Prosody, e.g. home.xlii-remote.com), or
- prints the exact command for a BYO server.

Passwords never land in config.json. They go in the vault under
``xlii:xmpp`` (JID localpart as the slot). A node cannot self-enroll.
"""

from __future__ import annotations

import re
import secrets
import shlex
from dataclasses import dataclass
from typing import Any, Callable, Optional

from xlii.daemon_gate import valid_bare_jid

VAULT_XMPP_NS = "xlii:xmpp"

# ``seat``: a roster seat's own address (proposals/seat-jids.md S0) — the
# ledger row names the seat; roster.json never repeats the JID.
ROLES = ("me", "throne", "daemon", "node", "face", "seat")

_LOCAL = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_NODE_N = re.compile(r"^node([0-9]+)$")


class JidError(ValueError):
    """Bad house config, bad localpart, or Prosody refused the mint."""


@dataclass
class Mint:
    """One minted (or adopted) account."""

    jid: str
    localpart: str
    domain: str
    role: str
    node: str = ""
    seat: str = ""
    registered: bool = False
    command: str = ""
    password_stored: bool = False


def xmpp_cfg(cfg: Any) -> dict[str, Any]:
    raw = getattr(cfg, "xmpp", None) or {}
    return dict(raw) if isinstance(raw, dict) else {}


def house_domain(cfg: Any) -> str:
    return str(xmpp_cfg(cfg).get("domain") or "").strip().lower()


def house_admin_remote(cfg: Any) -> str:
    return str(xmpp_cfg(cfg).get("admin_remote") or "").strip()


def accounts(cfg: Any) -> dict[str, dict[str, Any]]:
    raw = xmpp_cfg(cfg).get("accounts") or {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, row in raw.items():
        k = str(key).strip().lower()
        if not k:
            continue
        if isinstance(row, str):
            out[k] = {"jid": row.strip().lower(), "role": "", "node": "", "seat": ""}
            continue
        if not isinstance(row, dict):
            continue
        out[k] = {
            "jid": str(row.get("jid") or "").strip().lower(),
            "role": str(row.get("role") or "").strip().lower(),
            "node": str(row.get("node") or "").strip().lower(),
            "seat": str(row.get("seat") or "").strip(),
            "bench": bool(row.get("bench")),
        }
    return out


def set_bench(cfg: Any, seat: str, on: bool) -> str:
    """Bench (or unbench) a seat's address: its presence goes unavailable
    while the rest of the house works (seat-jids S1). Returns the JID, or
    ``""`` when the seat has none."""
    local = seat_localpart(cfg, seat)
    if not local:
        return ""
    block = xmpp_cfg(cfg)
    acc = dict(block.get("accounts") or {})
    row = dict(acc.get(local) or {})
    if on:
        row["bench"] = True
    else:
        row.pop("bench", None)
    acc[local] = row
    block["accounts"] = acc
    cfg.xmpp = block
    save = getattr(cfg, "save", None)
    if callable(save):
        save()
    return str(row.get("jid") or "")


def seat_jid(cfg: Any, seat: str) -> str:
    """The seat's own address from the ledger, or ``""`` when it has none."""
    want = (seat or "").strip()
    for row in accounts(cfg).values():
        if row.get("role") == "seat" and row.get("seat") == want:
            return str(row.get("jid") or "")
    return ""


def seat_state_dir() -> Any:
    """Where the daemon keeps OMEMO stores: beside its own state file
    (``daemon.run`` passes ``cfg.state_file.parent`` to ``start_mouths``)."""
    from pathlib import Path

    from xlii.daemon_gate import DEFAULT_CONFIG_PATH, DEFAULT_OMEMO_STATE, DaemonConfig

    try:
        return Path(DaemonConfig.load(DEFAULT_CONFIG_PATH.expanduser()).state_file).expanduser().parent
    except (OSError, ValueError, KeyError):
        return DEFAULT_OMEMO_STATE.expanduser().parent


def seat_state_file(state_dir: Any, localpart: str) -> Any:
    """The seat mouth's OMEMO store (``seat_mouths`` writes it on first connect)."""
    from pathlib import Path

    return Path(state_dir) / f"omemo-seat-{localpart}.json"


def seat_contact(cfg: Any, seat: str, *, state_dir: Any) -> tuple[Optional[dict[str, Any]], str]:
    """A seat's phone-contact link: ``xmpp:<seat jid>?omemo-sid-<id>=<fp>``.

    Scanning it in Conversations adds the seat as a contact and verifies its
    OMEMO key in one step. It is public (an address and a public key), so no
    pairing window opens: a seat trusts the phone devices the daemon already
    trusts for the owner (``seat_mouths`` ``_house_vouches``). Returns
    ``(contact, "")`` or ``(None, why)`` naming the missing step."""
    from xlii.pairing_gate import load_own_identity, omemo_verify_uri

    name = (seat or "").strip()
    jid = seat_jid(cfg, name)
    local = seat_localpart(cfg, name)
    if not jid or not local:
        return None, f"{name} has no address yet — `/seat jid {name}` mints one"
    ident = load_own_identity(seat_state_file(state_dir, local))
    if ident is None:
        return None, (f"{name}'s address has no OMEMO key yet — start (or restart) "
                      "the daemon so the seat connects once")
    device_id, fingerprint = ident
    return {
        "seat": name,
        "jid": jid,
        "device_id": device_id,
        "fingerprint": fingerprint,
        "uri": omemo_verify_uri(jid, device_id, fingerprint),
    }, ""


def seats_with_addresses(cfg: Any) -> list[str]:
    """Roster seats that have a ledger address, in ledger order."""
    return [str(row.get("seat") or "") for row in accounts(cfg).values()
            if row.get("role") == "seat" and row.get("seat")]


def seat_localpart(cfg: Any, seat: str) -> str:
    """The ledger key of the seat's account (its vault slot), or ``""``."""
    want = (seat or "").strip()
    for local, row in accounts(cfg).items():
        if row.get("role") == "seat" and row.get("seat") == want:
            return local
    return ""


def normalize_localpart(raw: str) -> str:
    s = (raw or "").strip().lower()
    if not _LOCAL.fullmatch(s):
        raise JidError(
            f"localpart {raw!r} must be lowercase letters/digits/hyphens, "
            "start with a letter, max 32"
        )
    return s


def face_localpart(node: str) -> str:
    """The body's JID localpart. One account per limb — not a second ``*desk``."""
    return normalize_localpart(node)


def daemon_localpart(node: str) -> str:
    return normalize_localpart(node)


def is_limb_name(name: str) -> bool:
    """True for ``node1``, ``node2``, … — not a hostname, not the throne."""
    return bool(_NODE_N.fullmatch((name or "").strip().lower()))


def taken_limb_names(cfg: Any) -> set[str]:
    """Roster keys + ledger ``node`` fields that are already limbs."""
    taken: set[str] = set()
    try:
        for key in (getattr(cfg, "fabric_nodes", None) or {}):
            k = str(key).strip().lower()
            if is_limb_name(k):
                taken.add(k)
    except Exception:
        # An unreadable roster contributes no taken names; whatever was collected so far still counts.
        pass
    for row in accounts(cfg).values():
        n = str(row.get("node") or "").strip().lower()
        if is_limb_name(n):
            taken.add(n)
        lp = str(row.get("jid") or "").split("@", 1)[0].strip().lower()
        if is_limb_name(lp):
            taken.add(lp)
    return taken


def next_node_name(cfg: Any) -> str:
    """The next ``nodeN`` that is not on the roster or ledger."""
    taken = taken_limb_names(cfg)
    n = 1
    while f"node{n}" in taken:
        n += 1
    return f"node{n}"


def split_jid(jid: str) -> tuple[str, str]:
    s = (jid or "").strip().lower()
    if not valid_bare_jid(s):
        raise JidError(f"not a bare JID: {jid!r}")
    local, _, domain = s.partition("@")
    return local, domain


def register_command(localpart: str, domain: str, password: str) -> str:
    """The operator-facing Prosody mint. Password is quoted. Never log it."""
    return (
        "sudo -n prosodyctl register "
        f"{shlex.quote(localpart)} {shlex.quote(domain)} {shlex.quote(password)}"
    )


def deluser_command(jid: str) -> str:
    """The operator-facing Prosody removal for one house account."""
    return f"sudo -n prosodyctl deluser {shlex.quote(jid)}"


def remove_account(
    cfg: Any,
    localpart: str,
    *,
    exec_fn: Optional[Callable[[str], bytes]] = None,
) -> tuple[bool, str]:
    """Take one house account off the server, the ledger and the vault
    (footprints P5, the throne's half of parents-kill-children). Returns
    ``(deleted on the server, the deluser command)``: with no admin remote
    (a BYO server) the server half is the operator's — the command is the
    residual — and the ledger and vault are still cleared."""
    local = normalize_localpart(localpart)
    row = accounts(cfg).get(local) or {}
    jid = str(row.get("jid") or f"{local}@{house_domain(cfg)}")
    cmd = deluser_command(jid)
    runner = exec_fn if exec_fn is not None else _default_exec(cfg)
    deleted = False
    if runner is not None:
        runner(cmd)
        deleted = True
    block = xmpp_cfg(cfg)
    acc = dict(block.get("accounts") or {}) if isinstance(block.get("accounts"), dict) else {}
    acc.pop(local, None)
    block["accounts"] = acc
    cfg.xmpp = block
    save = getattr(cfg, "save", None)
    if callable(save):
        save()
    try:
        from xlii.vault import Vault

        Vault.unlock(create_if_missing=False).unset(VAULT_XMPP_NS, local)
    except Exception:  # noqa: BLE001 — a vault that will not open has no slot to clear
        pass
    return deleted, cmd


def new_password() -> str:
    return secrets.token_urlsafe(18)


def set_house(
    cfg: Any,
    *,
    domain: str = "",
    admin_remote: str = "",
) -> dict[str, Any]:
    block = xmpp_cfg(cfg)
    if domain:
        d = domain.strip().lower()
        if "." not in d and d != "localhost":
            raise JidError(f"domain {domain!r} looks incomplete")
        block["domain"] = d
    if admin_remote:
        block["admin_remote"] = admin_remote.strip()
    cfg.xmpp = block
    save = getattr(cfg, "save", None)
    if callable(save):
        save()
    return block


def _store_password(localpart: str, password: str) -> bool:
    try:
        from xlii.vault import Vault

        Vault.unlock().set(VAULT_XMPP_NS, localpart, password)
        return True
    except Exception:
        return False


def password_for(localpart: str) -> str:
    try:
        from xlii.vault import Vault

        slot = Vault.unlock(create_if_missing=False).get(VAULT_XMPP_NS) or {}
        return str(slot.get(localpart) or "")
    except Exception:
        return ""


@dataclass(frozen=True)
class AccountPassword:
    """One XMPP login's password and where it came from — never its value in
    :meth:`where`. ``source`` is ``"vault"``, ``"env"``, ``"env file"`` or
    ``""`` (none). ``env_differs``: the vault answered and ``env_name`` is
    also set, to something else — a stale copy."""

    value: str
    source: str
    jid: str
    localpart: str = ""
    env_name: str = ""
    env_differs: bool = False

    def where(self) -> str:
        if self.source == "vault":
            return f"the vault ({VAULT_XMPP_NS} {self.localpart})"
        if self.source == "env":
            return f"${self.env_name}"
        if self.source == "env file":
            return f"${self.env_name} in ~/.config/xlii/fabric.env or daemon.env"
        return "nowhere"

    def missing(self) -> str:
        """The no-password line: both places, by name."""
        return (f"no XMPP password for {self.jid} — not in the vault ({VAULT_XMPP_NS}) "
                f"and ${self.env_name or 'password_env'} is not set")


def account_password(
    jid: str,
    password_env: str = "",
    *,
    cfg: Any = None,
    environ: Optional[dict] = None,
    env_files: bool = False,
) -> AccountPassword:
    """The password for a house login: the vault's ``xlii:xmpp`` slot first —
    the one the rider minted, the one the seats already log in with — then the
    ``password_env`` variable, then (``env_files``) ``fabric.env`` /
    ``daemon.env``. The vault answers only for a ledgered account whose
    address is this JID, so a localpart on another server never borrows it.

    2026-11-23: throne read only ``$XMPP_THRONE_PASSWORD``; ``~/.bashrc`` and
    ``fabric.env`` held different copies, a face-started daemon got the stale
    one and was refused for hours while the vault held the right one."""
    import os

    env = os.environ if environ is None else environ
    bare = (jid or "").strip().lower().split("/", 1)[0]
    env_val = str(env.get(password_env) or "").strip() if password_env else ""
    try:
        local, _domain = split_jid(bare)
    except JidError:
        local = ""
    vault_val = ""
    if local:
        try:
            if cfg is None:
                from xlii.config import GlobalConfig

                cfg = GlobalConfig.load()
            row = accounts(cfg).get(local) or {}
        except Exception:  # noqa: BLE001 — no config: the env answers
            row = {}
        if row.get("jid") == bare:
            vault_val = password_for(local).strip()
    if vault_val:
        return AccountPassword(vault_val, "vault", bare, local, password_env,
                               env_differs=bool(env_val) and env_val != vault_val)
    if env_val:
        return AccountPassword(env_val, "env", bare, local, password_env)
    if env_files and password_env:
        try:
            from xlii.daemon_lifecycle import env_file_candidates, parse_export_env_file

            for f in env_file_candidates():
                val = parse_export_env_file(f).get(password_env, "").strip()
                if val:
                    return AccountPassword(val, "env file", bare, local, password_env)
        except Exception:  # noqa: BLE001 — unreadable files: none
            pass
    return AccountPassword("", "", bare, local, password_env)


def _write_ledger(cfg: Any, mint: Mint) -> None:
    block = xmpp_cfg(cfg)
    acc = dict(block.get("accounts") or {}) if isinstance(block.get("accounts"), dict) else {}
    acc[mint.localpart] = {
        "jid": mint.jid,
        "role": mint.role,
        "node": mint.node,
    }
    if mint.seat:
        acc[mint.localpart]["seat"] = mint.seat
    block["accounts"] = acc
    cfg.xmpp = block
    save = getattr(cfg, "save", None)
    if callable(save):
        save()


def add_account(
    cfg: Any,
    localpart: str,
    *,
    role: str = "node",
    node: str = "",
    domain: str = "",
    password: str = "",
    adopt: bool = False,
    register: bool = True,
    exec_fn: Optional[Callable[[str], bytes]] = None,
    seat: str = "",
) -> Mint:
    """Mint or adopt a house JID. ``adopt`` records without touching Prosody.
    A ``seat`` account belongs to a seat on the roster (``seat``, else the
    localpart), one address per seat."""
    role_n = (role or "node").strip().lower()
    if role_n not in ROLES:
        raise JidError(f"role must be one of {', '.join(ROLES)}")
    local = normalize_localpart(localpart)
    node_n = (node or "").strip().lower()
    if node_n:
        node_n = normalize_localpart(node_n)
    if role_n == "face" and not node_n:
        if local.endswith("desk") and len(local) > 4:
            node_n = local[:-4]
        else:
            raise JidError("face role needs --node (the limb this glass sits on)")
    if role_n == "node" and not node_n:
        node_n = local
    seat_n = ""
    if role_n == "seat":
        seat_n = (seat or local).strip()
        from xlii.roster import load_roster

        if seat_n not in load_roster().seats:
            raise JidError(f"no seat {seat_n!r} on the roster — `/seat add {seat_n}` first")
        held = seat_jid(cfg, seat_n)
        if held and not adopt:
            raise JidError(f"seat {seat_n} already has {held}")
    dom = (domain or house_domain(cfg) or "").strip().lower()
    if not dom:
        raise JidError("no XMPP domain — run `xlii jid house --domain …` first")
    jid = f"{local}@{dom}"
    if not valid_bare_jid(jid):
        raise JidError(f"not a bare JID: {jid}")

    have = accounts(cfg).get(local)
    if have and have.get("jid") == jid and not adopt:
        raise JidError(f"{jid} is already on the ledger — `xlii jid ls`")

    pw = (password or "").strip() or new_password()
    cmd = register_command(local, dom, pw)
    minted = Mint(
        jid=jid,
        localpart=local,
        domain=dom,
        role=role_n,
        node=node_n,
        seat=seat_n,
        command=cmd,
    )
    if adopt:
        minted.password_stored = _store_password(local, pw) if password else False
        _write_ledger(cfg, minted)
        return minted

    ran = False
    if register:
        runner = exec_fn if exec_fn is not None else _default_exec(cfg)
        if runner is not None:
            try:
                runner(cmd)
                ran = True
            except Exception as e:
                raise JidError(
                    f"Prosody register failed ({type(e).__name__}: {e}). "
                    f"Run this on the XMPP host:\n  {cmd}"
                ) from e
    minted.registered = ran
    minted.password_stored = _store_password(local, pw)
    _write_ledger(cfg, minted)
    return minted


def _default_exec(cfg: Any) -> Optional[Callable[[str], bytes]]:
    remote = house_admin_remote(cfg)
    if not remote:
        return None

    def _run(command: str) -> bytes:
        from xlii.remotefs import manager

        conn = manager.get(remote)
        try:
            return conn.run(command)
        finally:
            manager.close(remote)

    return _run


def list_accounts(cfg: Any) -> list[Mint]:
    dom = house_domain(cfg)
    out: list[Mint] = []
    for local, row in sorted(accounts(cfg).items()):
        jid = row.get("jid") or (f"{local}@{dom}" if dom else local)
        try:
            lp, d = split_jid(jid) if "@" in jid else (local, dom)
        except JidError:
            lp, d = local, dom
        out.append(Mint(
            jid=jid,
            localpart=lp,
            domain=d,
            role=str(row.get("role") or ""),
            node=str(row.get("node") or ""),
            seat=str(row.get("seat") or ""),
            registered=True,
            password_stored=bool(password_for(lp)),
        ))
    return out
