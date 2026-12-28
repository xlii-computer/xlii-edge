"""The Network / nodes panel — ``remote://`` with its own actions.

Owner, 2026-09-29: one overview of everything this box reaches — drives,
cloud, other xlii installs, Tailscale machines, remotes — each row with its
state, each opening into the file browser. It is the explorer (same rows,
same navigation into a drive or host) plus the verbs a map needs:

* **Add remote** — the add-a-connection form (``remotemake://``).
* **Connect Google Drive** — prefills ``/remote gdrive connect`` (not shown
  once connected).
* **Probe all** — prefills ``/status --probe`` (reachability is opt-in: a
  real connect per host can be slow).
* On a Tailscale machine with no remote yet: **Add remote** prefilled with its
  tailnet address, so the owner reviews and presses enter.

Local (``local://``, this box) is the plain explorer; this pane is only the
network side.
"""

from __future__ import annotations

import re

from xlii.addressing import Address
from xlii.panes import NAVIGATE, PREFILL, Action, Outcome
from xlii.panes.explorer import ExplorerPane

__all__ = ["NodeNetworkPane"]


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", (name or "").lower()).strip("-") or "node"


class NodeNetworkPane(ExplorerPane):
    """The explorer on ``remote://`` plus the network verbs at its root."""

    def actions(self) -> "list[Action]":
        at_root = self._address.scheme == "remote" and not self._address.key
        node = self._focused()
        extra = (node.extra or {}) if node is not None else {}
        if at_root and extra.get("type") == "tailnet-peer":
            ip = str(extra.get("ip") or "")
            line = f"/remote add {_slug(node.name)} --host {ip} --protocol sftp"
            acts = [Action("add-peer", "Add remote", Outcome(PREFILL, text=line))]
        else:
            acts = [a for a in super().actions() if a.name != "view" or node is None
                    or extra.get("type") != "tailnet-peer"]
        if at_root:
            acts.append(Action("add-remote", "Add remote…", Outcome(NAVIGATE, address="remotemake://")))
            if not _gdrive_connected():
                acts.append(Action("gdrive", "Connect Google Drive",
                                   Outcome(PREFILL, text="/remote gdrive connect")))
            acts.append(Action("probe", "Probe all", Outcome(PREFILL, text="/status --probe")))
        return acts

    def handle(self, key: str) -> bool:
        # Enter on a Tailscale machine is not "go in" — it has no files until a
        # remote exists; the surface falls through to the first action (Add remote).
        if key == "enter":
            node = self._focused()
            if node is not None and (node.extra or {}).get("type") == "tailnet-peer":
                return False
        return super().handle(key)


def _gdrive_connected() -> bool:
    try:
        from xlii.gdrive import is_connected

        return is_connected()
    except Exception:  # noqa: BLE001
        return False


def is_network_root(address: "str | Address") -> bool:
    a = address if isinstance(address, Address) else Address.parse(str(address))
    return a.scheme == "remote" and not a.key
