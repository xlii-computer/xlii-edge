"""``DaemonSetupPane`` — remote phone + XMPP daemon setup."""

from __future__ import annotations

from typing import Any, Optional

from xlii.addressing import Address, Node
from xlii.panes import PREFILL, RETARGET_SLOT, Action, Outcome, Rendered, RenderedRow, Selection


class DaemonSetupPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="daemonsetup")
        self._pairing: dict[str, Any] = {}
        self._snapshot: dict[str, Any] = {}
        if address is not None:
            self.mount(address)

    @property
    def address(self) -> Address:
        return self._address

    def mount(self, address: "str | Address", *, select: Optional[str] = None) -> None:
        del select
        self._address = address if isinstance(address, Address) else Address.parse(str(address))
        self._reload()

    def set_pairing(self, pairing: dict[str, Any]) -> None:
        self._pairing = dict(pairing or {})

    def set_snapshot(self, snapshot: dict[str, Any]) -> None:
        self._snapshot = dict(snapshot or {})

    def _reload(self) -> None:
        from xlii.daemon_setup_form import form_spec

        spec = form_spec(self._snapshot or None, self._pairing or None)
        self._spec = spec
        snap = spec.get("snapshot") or {}
        rows: list[tuple[str, str]] = [
            ("status", "refresh"),
            (
                "daemon",
                "running" if snap.get("daemon_running") else "stopped",
            ),
            (
                "glass",
                "open" if snap.get("sitting_glass") else (
                    "door" if snap.get("sitting_open") else "closed"
                ),
            ),
        ]
        self._rows = rows

    def render(self) -> Rendered:
        self._reload()
        painted = [
            RenderedRow(
                text=label, address=f"daemonsetup://{i}", kind="leaf",
                selected=(i == 0),
            )
            for i, (label, _hint) in enumerate(self._rows)
        ]
        return Rendered(
            title="daemonsetup:// — remote & phone",
            rows=tuple(painted),
            empty=False,
            form=getattr(self, "_spec", None),
        )

    def selection(self) -> Selection:
        return Selection(node=Node(
            address="daemonsetup://", name="remote", kind="container",
            extra={"type": "daemonsetup"},
        ))

    def actions(self) -> list[Action]:
        return [
            Action("refresh", "Refresh", Outcome(PREFILL, "daemonsetup://", text="/panel daemonsetup")),
            Action("jids", "XMPP addresses", Outcome(RETARGET_SLOT, address="jidmake://")),
            Action("remotes", "SSH remotes", Outcome(RETARGET_SLOT, address="remotemake://")),
        ]

    def handle(self, key: str) -> bool:
        return key in ("refresh",)
