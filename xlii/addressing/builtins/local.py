"""``local://`` — this box (the throne): the desk's folder, home, local disks.

Owner, 2026-09-29: rename Files → "Local", paired with "Network / nodes" —
Local is this machine, Network is everything else. The root lists three kinds
of place, each with its free space, and each opens as a normal ``file://``
listing (or the desk's own address when the desk lives elsewhere):

* **this folder** — the desk Files mounts (``desk_files.files_address``).
* **home** — the owner's home directory.
* **places** — Documents · Pictures · Downloads · Music · Videos · Desktop,
  read from the OS's own map (``user_places``, node-network N5), only the
  folders that exist; a place on another filesystem says "a mount".
* **disks** — local filesystems from the mount table (ext4, btrfs, xfs,
  vfat, ntfs, …), one row per device (btrfs subvolumes mount one device many
  times), system/container plumbing skipped.
"""

from __future__ import annotations

from xlii.addressing import Address, Node, Resolution, ShellExport
from xlii.addressing.builtins._helpers import disk_usage_detail
from xlii.user_places import short_path, user_places

__all__ = ["LocalProvider", "local_disks", "user_places"]

LOCAL_FSTYPES = frozenset({
    "ext2", "ext3", "ext4", "btrfs", "xfs", "vfat", "exfat", "ntfs", "ntfs3",
    "fuseblk", "f2fs", "zfs", "jfs", "reiserfs", "hfsplus", "apfs",
})
_SKIP_PREFIXES = ("/snap/", "/var/lib/docker", "/var/lib/containers", "/run/",
                  "/proc", "/sys", "/dev", "/boot/efi")


def local_disks() -> "list[dict]":
    """``[{path, device, fstype}]`` — one per device, shortest mountpoint wins."""
    try:
        from xlii.instruments import _decode_mount, _read_mounts

        text = _read_mounts()
    except Exception:  # noqa: BLE001 — no mount table → no disks
        return []
    by_dev: dict[str, dict] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[2] not in LOCAL_FSTYPES:
            continue
        dev, target = parts[0], _decode_mount(parts[1])
        if target.startswith(_SKIP_PREFIXES):
            continue
        cur = by_dev.get(dev)
        if cur is None or len(target) < len(cur["path"]):
            by_dev[dev] = {"path": target, "device": dev, "fstype": parts[2]}
    return sorted(by_dev.values(), key=lambda d: (d["path"] != "/", d["path"]))


def _desk_address() -> str:
    try:
        from xlii.active_session import active_session
        from xlii.desk_files import files_address

        state = active_session()
        if state is not None:
            return files_address(getattr(state, "project", None),
                                 shell_cwd=getattr(state, "shell_cwd", None))
    except Exception:  # noqa: BLE001 — no session: the process cwd is the desk
        pass
    import os

    return f"file://{os.getcwd()}"


class LocalProvider:
    scheme = "local"

    def resolve(self, address: Address) -> Resolution:
        ok = not address.target
        return Resolution(ok=ok, address=address, kind="local",
                          reason="" if ok else "local:// lists places; open a row")

    def stat(self, address: Address) -> Node:
        return Node(address="local://", name="Local", kind="container", extra={"type": "local"})

    def list(self, address: Address) -> "list[Node]":
        if address.target:
            return []
        from xlii.project_paths import user_home

        desk = _desk_address()
        home = str(user_home())
        rows = []
        desk_path = desk[len("file://"):] if desk.startswith("file://") else ""
        rows.append(Node(address=desk, name="this folder", kind="container",
                         extra={"type": "local-desk",
                                "detail": desk_path or desk}))
        rows.append(Node(address=f"file://{home}", name="home", kind="container",
                         extra={"type": "local-home",
                                "detail": " · ".join(x for x in (home, disk_usage_detail(home)) if x)}))
        for p in user_places():
            rows.append(Node(address=f"file://{p['path']}", name=p["label"], kind="container",
                             extra={"type": "local-place", "place": p["key"],
                                    "detail": short_path(p["path"]) + (" · a mount" if p["mount"] else "")}))
        for d in local_disks():
            name = "/ (system)" if d["path"] == "/" else d["path"]
            rows.append(Node(address=f"file://{d['path']}", name=name, kind="container",
                             extra={"type": "local-disk", "detail": " · ".join(
                                 x for x in (disk_usage_detail(d["path"]), d["fstype"]) if x)}))
        return rows

    def read(self, address: Address) -> bytes:
        raise IsADirectoryError("local://: a list of places — open a row")

    def exists(self, address: Address) -> bool:
        return not address.target

    def shell_export(self, address: Address) -> ShellExport:
        return ShellExport(kind="address")
