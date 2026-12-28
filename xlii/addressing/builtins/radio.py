"""``radio://`` — dj's station as one page (proposals/radio.md R2).

``radio://`` reads what the station says about itself: on or off, the track,
what is coming, who is listening and where to tune in. Read-only — the
station is started, skipped and stopped by the ``radio`` card (the Commander
Panel law: panes run the card, the card acts).
"""

from __future__ import annotations

from xlii.addressing import Address, Node, Resolution, ShellExport


def station_lines() -> list[str]:
    """What the station says, one line each — the off line when none is on."""
    from xlii import radio

    st = radio.read_state()
    if st is None:
        return ["off the air — start it with the radio card (a setlist or a folder)"]
    snap = radio.station_status(int(st.get("port") or 0)) or {}
    out = [f"on now: {snap.get('title') or '(between tracks)'}"]
    for i, t in enumerate(snap.get("upnext") or [], 1):
        out.append(f"next {i}: {t}")
    who = snap.get("listeners") or []
    out.append(f"listening: {', '.join(who)}" if who else "listening: nobody yet")
    out.append(f"phone page: {radio.page_url(st)}")
    out.extend(f"stream: {u}" for u in radio.listen_urls(st))
    return out


class RadioProvider:
    scheme = "radio"

    def resolve(self, address: Address) -> Resolution:
        if address.key.strip() or address.subpath:
            return Resolution(ok=False, address=address, kind="radio",
                              reason=f"radio://{address.target}: the radio is one page — radio://")
        return Resolution(ok=True, address=address, kind="radio")

    def stat(self, address: Address) -> Node:
        return Node(address=str(address), name="radio", kind="container", extra={"type": "radio"})

    def list(self, address: Address) -> list[Node]:
        del address
        return []

    def read(self, address: Address) -> bytes:
        if address.key.strip() or address.subpath:
            raise FileNotFoundError(f"radio://{address.target}: no such page")
        return ("\n".join(station_lines()) + "\n").encode()

    def exists(self, address: Address) -> bool:
        return not (address.key.strip() or address.subpath)

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")
