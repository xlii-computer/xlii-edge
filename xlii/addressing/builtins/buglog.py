"""``buglog://`` — the book as a browseable list (proposals/buglog.md B0).

``buglog://`` lists the open rows (kept and drafts); ``buglog://<id>`` reads
one row, its text and every attached layer. Read-only through the VFS — a
row is filed, kept and closed through ``/buglog`` (the Commander Panel law:
panes prefill, the command writes).
"""

from __future__ import annotations

from xlii.addressing import Address, Node, Resolution, ShellExport


def buglog_address(row_id: str) -> str:
    return "buglog://" + str(row_id or "")


class BuglogProvider:
    scheme = "buglog"

    def resolve(self, address: Address) -> Resolution:
        from xlii.buglog import get, normalize_id

        key = address.key.strip()
        if address.subpath:
            return Resolution(ok=False, address=address, kind="buglog",
                              reason=f"buglog://{address.target}: no such page")
        if not key:
            return Resolution(ok=True, address=address, kind="buglog")
        ok = bool(normalize_id(key)) and get(key) is not None
        return Resolution(ok=ok, address=address, kind="buglog",
                          reason="" if ok else f"{key}: no such row in the buglog")

    def stat(self, address: Address) -> Node:
        key = address.key.strip()
        return Node(address=str(address), name=key or "buglog",
                    kind="leaf" if key else "container", extra={"type": "buglog"})

    def list(self, address: Address) -> list[Node]:
        from xlii.buglog import list_rows

        if address.key.strip():
            return []
        return [Node(address=buglog_address(r["id"]), name=str(r["id"]), kind="leaf",
                     extra={"type": "buglog", "kind": r.get("kind"), "status": r.get("status")})
                for r in list_rows()]

    def read(self, address: Address) -> bytes:
        from xlii.buglog import get, list_rows, render_row, row_line

        key = address.key.strip()
        if address.subpath:
            raise FileNotFoundError(f"buglog://{address.target}: no such page")
        if not key:
            rows = list_rows()
            if not rows:
                return b"buglog: (empty)\n"
            return ("\n".join(row_line(r) for r in rows) + "\n").encode()
        r = get(key)
        if r is None:
            raise FileNotFoundError(f"buglog://{key}: no such row")
        return (render_row(r) + "\n").encode()

    def exists(self, address: Address) -> bool:
        from xlii.buglog import get

        key = address.key.strip()
        if address.subpath:
            return False
        return True if not key else get(key) is not None

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")
