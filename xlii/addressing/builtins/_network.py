"""The node network's root listing for ``remote://`` (proposals/node-network.md).

Split out of ``remote.py`` (provider modules stay under 250 lines): the
drives mounted right now, Google Drive once connected, the other xlii
installs, Tailscale machines, and the remaining configured remotes, each row
with its state. ``RemoteFsProvider.list`` calls :func:`network_root` for the
bare ``remote://`` address."""
from __future__ import annotations

from xlii.addressing import Node
from xlii.addressing.builtins._helpers import disk_usage_detail


def _mount_key(name: str) -> str:
    """A drive's address key: the share's name with anything outside
    ``[A-Za-z0-9._-]`` folded to ``-`` (gvfs names carry ``:`` ``=`` ``,``)."""
    out = "".join(c if (c.isalnum() or c in "._-") else "-" for c in (name or "").strip())
    return out.strip("-") or "drive"


def fabric_node_remotes() -> "dict[str, str]":
    """``{connection name: fabric node name}`` — the configured remotes that
    reach another xlii install (``xlii fabric add-node <name> --remote <conn>``).
    N2 of proposals/node-network.md: those hosts list as xlii installs. Never
    raises; a missing config is no nodes."""
    try:
        from xlii.config import GlobalConfig

        nodes = GlobalConfig.load().fabric_nodes or {}
    except Exception:  # noqa: BLE001 — no config → no nodes
        return {}
    out: dict[str, str] = {}
    for node, spec in sorted(nodes.items()):
        conn = str((spec or {}).get("remote") or "").strip()
        if conn and conn not in out:
            out[conn] = str(node)
    return out


def _tailnet():
    """The tailnet this box sees, or ``None`` (no tailscaled, not running)."""
    try:
        from xlii.tailnet import self_status

        st = self_status()
        return st if st is not None and st.up else None
    except Exception:  # noqa: BLE001 — Tailscale is optional
        return None


def _peer_for(name: str, host: str, peers) -> "object | None":
    h = (host or "").strip().rstrip(".").lower()
    for p in peers:
        ids = p.lookup_names()   # finding a peer to show, not letting one in
        if name.lower() in ids or (h and (h in ids or h in p.addrs)):
            return p
    return None


def _probe_line(name: str, probes: dict) -> str:
    rec = probes.get(name) if isinstance(probes, dict) else None
    if not isinstance(rec, dict) or not rec.get("ts"):
        return "not probed"
    from xlii.fleet_status import format_age

    age = format_age(float(rec["ts"]))
    return f"reached {age} ago" if rec.get("ok") else f"unreachable {age} ago"


def mounted_drives() -> "dict[str, dict]":
    """The drives this box reaches RIGHT NOW, for ``remote://`` (the node
    network, owner 2026-09-29: "remotes should be thought of as any external
    drive"). Read live from the same mount reader Doctor's scan uses — network
    mounts, systemd automounts, gvfs — so they list before any scan runs.
    Bookmarks are not here: they are not reachable until added with
    ``/remote add``. ``{key: {path, fstype, source, name}}``; never raises."""
    try:
        from xlii.instruments import network_shares

        rows = network_shares()
    except Exception:  # noqa: BLE001 — no mount table → no drives, never an error frame
        return {}
    out: dict[str, dict] = {}
    for r in rows:
        path = str(getattr(r, "path", "") or "")
        if not getattr(r, "mounted", False) or not path.startswith("/"):
            continue
        key = _mount_key(getattr(r, "name", "") or path.rsplit("/", 1)[-1])
        base, n = key, 2
        while key in out:
            key, n = f"{base}-{n}", n + 1
        out[key] = {"path": path, "fstype": getattr(r, "fstype", ""),
                    "source": getattr(r, "source", ""), "name": getattr(r, "name", "")}
    return out


def connection_nodes(m, names: "list[str]") -> "list[Node]":
    """Configured connections as picker rows, each addressed by its honest
    wire scheme (``sftp://laptop``, ``dav://box``)."""
    from xlii.remotefs import scheme_for_protocol

    out = []
    for n in names:
        spec = m.spec(n) or {}
        proto = spec.get("protocol", "ftp")
        out.append(Node(address=f"{scheme_for_protocol(proto)}://{n}", name=n, kind="container",
                        extra={"type": "remote-host", "protocol": proto, "host": spec.get("host", "")}))
    return out


def network_root(hosts: "list[Node]", names: "set[str]") -> "list[Node]":
    """``remote://``'s rows: *hosts* are the configured connections (already
    addressed by their honest scheme), *names* every configured connection
    name (a mount whose key matches one is listed as the connection)."""
    # remote:// = the node network, three groups in order: the drives
    # mounted right now (reachable, no login), the other xlii installs
    # (fabric nodes — a remote connection that reaches another xlii,
    # N2), then the remaining configured hosts.
    nodes_by_conn = fabric_node_remotes()
    tn = _tailnet()
    peers = tn.peers if tn is not None else ()
    try:
        from xlii.fleet_status import load_probe_cache

        probes = load_probe_cache().get("probes") or {}
    except Exception:  # noqa: BLE001 — no cache → "not probed"
        probes = {}
    # match each host to a tailscale peer by name or address; a host that
    # shares an address with a matched one (node1 and laptop are one box)
    # inherits its state.
    matched: dict[str, object] = {}
    by_host: dict[str, object] = {}
    for h in hosts:
        p = _peer_for(h.name, h.extra.get("host", ""), peers)
        if p is not None:
            matched[h.name] = p
            by_host[str(h.extra.get("host", ""))] = p
    for h in hosts:
        if h.name not in matched and str(h.extra.get("host", "")) in by_host:
            matched[h.name] = by_host[str(h.extra.get("host", ""))]
    installs, others = [], []
    for h in hosts:
        p = matched.get(h.name)
        bits = [f"{h.extra.get('protocol', '')} {h.extra.get('host', '')}".strip()]
        if p is not None:
            bits.append("tailscale " + ("online" if p.online else "offline"))
        bits.append(_probe_line(h.name, probes))
        detail = " · ".join(b for b in bits if b)
        node = nodes_by_conn.get(h.name)
        if node:
            installs.append(Node(address=h.address, name=node, kind="container",
                                 extra={**h.extra, "type": "xlii-node", "node": node,
                                        "connection": h.name, "detail": detail}))
        else:
            others.append(Node(address=h.address, name=h.name, kind="container",
                               extra={**h.extra, "detail": detail}))
    used = {id(p) for p in matched.values()}
    tail = [
        Node(address=f"tailnet://{p.node_name}", name=p.node_name, kind="leaf",
             extra={"type": "tailnet-peer", "ip": next((a for a in p.addrs if ":" not in a), ""),
                    "online": bool(p.online),
                    "detail": " · ".join(x for x in (
                        "online" if p.online else "offline",
                        next((a for a in p.addrs if ":" not in a), ""),
                        "no remote yet — Add remote") if x)})
        for p in peers if id(p) not in used
    ]
    hosts = installs + tail + others
    drives = [
        Node(address=f"remote://{k}", name=v["name"] or k, kind="container",
             extra={"type": "mount", "path": v["path"], "fstype": v["fstype"],
                    "source": v["source"],
                    "detail": " · ".join(x for x in (
                        disk_usage_detail(v["path"]), v["fstype"]) if x)})
        for k, v in sorted(mounted_drives().items(), key=lambda kv: kv[0].lower())
        if k not in names
    ]
    # N3: Google Drive signed in on this install (a marker file, never
    # the vault — listing remote:// must not pop the keyring prompt).
    cloud = []
    try:
        from xlii.gdrive import is_connected

        if is_connected():
            cloud = [Node(address="gdrive://", name="Google Drive", kind="container",
                          extra={"type": "cloud-drive", "detail": "connected · read-only"})]
    except Exception:  # noqa: BLE001 — a broken marker hides the entry, never the list
        cloud = []
    return drives + cloud + hosts
