"""RemoteFsProvider provider."""
from __future__ import annotations

from urllib.parse import quote, unquote

from xlii.addressing import Address, Node, Resolution, ShellExport

from xlii.addressing.builtins._network import (  # noqa: F401 — re-exported for callers and tests
    _mount_key,
    connection_nodes,
    fabric_node_remotes,
    mounted_drives,
    network_root,
)
from xlii.addressing.builtins._helpers import (
    _fs_delete,
    _fs_list,
    _fs_node,
    _reject_traversal,
    _safe_join,
)


class RemoteFsProvider:
    """A remote scheme (``ftp://`` ``sftp://`` ``dav://`` ``smb://``) — a configured host's
    filesystem, browseable + writable: one full :class:`~xlii.addressing.WritableVfs`.

    The address names a **connection, never credentials** (``address.key`` = a connection in
    ``GlobalConfig.ftp_connections``, secret in the vault; ``address.subpath`` = the remote
    path). ``<scheme>://`` is the server picker, filtered by the honest protocol→scheme map
    (D2 of proposals/remote-backends.md); ``<scheme>://<name>`` connects lazily via
    :data:`xlii.remotefs.manager` and lists the login home; deeper paths are remote dirs and
    files. Pickers filter; name-resolution stays lenient, so saved addresses never break.
    ``remote://`` is the node network: mounted drives, cloud, xlii installs, Tailscale
    peers and every connection (:mod:`xlii.addressing.builtins._network`).
    I/O blocks with timeouts (v1) — a slow host briefly stalls the surface, never hangs it.
    """

    remote: bool = True

    def __init__(self, scheme: str = "ftp"):
        self.scheme = scheme

    def _own_names(self, m) -> "list[str]":
        """This scheme's connections — the picker filter (honest schemes, D2).
        ``remote://`` is the exception by design: the manager's own union view,
        listing EVERY connection (each node still addressed by its honest wire
        scheme) — it's what the TUI's remote doorway opens, so no protocol's
        hosts can silently vanish from that surface."""
        if self.scheme == "remote":
            return list(m.names())
        from xlii.remotefs import protocols_for_scheme

        mine = set(protocols_for_scheme(self.scheme))
        return [n for n in m.names()
                if (m.spec(n) or {}).get("protocol", "ftp") in mine]

    @staticmethod
    def _manager():
        from xlii.remotefs import manager

        return manager

    def _mount(self, name: str):
        """The local root of drive *name* on ``remote://`` — a configured
        connection of the same name wins (saved addresses keep resolving)."""
        if self.scheme != "remote" or not name or name in self._manager().names():
            return None
        info = mounted_drives().get(name)
        if not info:
            return None
        from pathlib import Path

        return Path(info["path"])

    def _drive_path(self, root, address: Address):
        sub = "/".join(unquote(part) for part in (address.subpath or "").split("/"))
        return _safe_join(root, _reject_traversal(sub)) if sub else root

    def _drive_addr(self, name: str, root, child) -> str:
        rel = child.relative_to(root).as_posix()
        return (f"remote://{name}/" + "/".join(quote(part, safe="") for part in rel.split("/"))
                if rel and rel != "." else f"remote://{name}")

    def resolve(self, address: Address) -> Resolution:
        name = address.key.strip()
        if not name:
            return Resolution(ok=True, address=address, kind="remotefs")  # the server picker
        root = self._mount(name)
        if root is not None:
            return Resolution(ok=True, address=address, kind="remotefs")
        ok = name in self._manager().names()
        return Resolution(ok=ok, address=address, kind="remotefs",
                          reason="" if ok else f"no configured remote connection {name!r}")

    def stat(self, address: Address) -> Node:
        name = address.key.strip()
        if not name:
            return Node(address=f"{self.scheme}://", name=self.scheme, kind="container",
                        extra={"type": "remotefs"})
        root = self._mount(name)
        if root is not None:
            if not address.subpath:
                return Node(address=f"remote://{name}", name=name, kind="container",
                            extra={"type": "mount", "path": str(root)})
            p = self._drive_path(root, address)
            return _fs_node(p, self._drive_addr(name, root, p))
        if not address.subpath:
            return Node(address=str(address), name=name, kind="container",
                        extra={"type": "remote-host"})
        is_dir, size = self._manager().get(name).stat(address.subpath)
        leaf = address.subpath.rstrip("/").rsplit("/", 1)[-1]
        return Node(address=str(address), name=leaf,
                    kind="container" if is_dir else "leaf", size=size,
                    extra={"type": "remote-file"})

    def list(self, address: Address) -> "list[Node]":
        m = self._manager()
        name = address.key.strip()
        if not name:
            # The picker: only this scheme's own connections (D2 — dav:// lists
            # WebDAV hosts, not the FTP ones; remote:// lists them all). Every
            # node is addressed by its connection's HONEST scheme — for a wire
            # scheme that's self.scheme (filtered), for remote:// it's per-node.
            hosts = connection_nodes(m, self._own_names(m))
            if self.scheme != "remote":
                return hosts
            # remote:// = the node network (builtins/_network.py).
            return network_root(hosts, set(m.names()))
        root = self._mount(name)
        if root is not None:
            here = self._drive_path(root, address)
            return _fs_list(here, lambda c: self._drive_addr(name, root, c))
        conn = m.get(name)
        base = f"{self.scheme}://{name}"
        if address.subpath:
            base += f"/{address.subpath.strip('/')}"
        nodes = [
            Node(address=f"{base}/{n}", name=n,
                 kind="container" if is_dir else "leaf", size=size,
                 extra={"type": "remote-file"})
            for n, is_dir, size in conn.listdir(address.subpath)
        ]
        return sorted(nodes, key=lambda n: (n.kind != "container", n.name.lower()))

    def read(self, address: Address) -> bytes:
        name = address.key.strip()
        if not name:
            raise IsADirectoryError(f"{self.scheme}://: the server picker — use ls")
        root = self._mount(name)
        if root is not None:
            p = self._drive_path(root, address)
            if p.is_dir():
                raise IsADirectoryError(f"{address}: a folder on the drive — use ls")
            return p.read_bytes()
        if not address.subpath:
            raise IsADirectoryError(f"{address}: a remote home directory — use ls")
        return self._manager().get(name).read(_reject_traversal(address.subpath))

    def exists(self, address: Address) -> bool:
        name = address.key.strip()
        if not name:
            return True
        m = self._manager()
        root = self._mount(name)
        if root is not None:
            try:
                return self._drive_path(root, address).exists()
            except ValueError:
                return False
        if name not in m.names():
            return False
        if not address.subpath:
            return True
        try:
            return m.get(name).exists(address.subpath)
        except (OSError, RuntimeError):
            return False

    def shell_export(self, address: Address) -> ShellExport:
        name = address.key.strip()
        root = self._mount(name)
        if root is not None:
            # a drive is local: hand the shell the real path, like file://
            return ShellExport(kind="path", path=self._drive_path(root, address))
        if not name or not address.subpath:
            # The picker / a remote login home — nothing local to hand a shell.
            return ShellExport(kind="address")
        sub = _reject_traversal(address.subpath)
        try:
            is_dir, _size = self._manager().get(name).stat(sub)
            if is_dir:
                return ShellExport(kind="address")  # a remote dir can't materialize locally
            # Fetch the remote bytes (network I/O, timeouts apply) into a local
            # snapshot — a read-only freeze-frame; edits never round-trip to the host.
            content = self.read(address)
        except (OSError, RuntimeError):
            raise
        except Exception as e:
            # Post-connect wire failures surface protocol types (paramiko's
            # SSHException is NOT an OSError) — remap to the family the seam maps,
            # the same normalization the smb/webdav handlers apply per-op.
            raise OSError(f"{address}: {e}") from e
        from pathlib import PurePosixPath

        suffix = PurePosixPath(sub).suffix or ".bin"
        return ShellExport(kind="content", content=content, suffix=suffix)

    def write(self, address: Address, data: bytes) -> None:
        name, sub = address.key.strip(), _reject_traversal(address.subpath)
        if not name or not sub:
            raise IsADirectoryError(f"{address}: write needs a remote file path")
        root = self._mount(name)
        if root is not None:
            from xlii import atomicio

            atomicio.write_bytes_atomic(self._drive_path(root, address), data, mode=0o644)
            return
        self._manager().get(name).write(sub, data)

    def delete(self, address: Address, recursive: bool = False) -> None:
        name, sub = address.key.strip(), _reject_traversal(address.subpath)
        if not name or not sub:
            raise IsADirectoryError(f"{address}: delete needs a remote path (not the picker/home)")
        root = self._mount(name)
        if root is not None:
            _fs_delete(self._drive_path(root, address), recursive)
            return
        conn = self._manager().get(name)
        is_dir, _size = conn.stat(sub)
        if is_dir:
            if recursive:
                conn.rmtree(sub)
            else:
                conn.rmdir(sub)  # fails on a non-empty dir, matching file:// semantics
        else:
            conn.delete(sub)

    def mkdir(self, address: Address) -> None:
        name, sub = address.key.strip(), _reject_traversal(address.subpath)
        if not name or not sub:
            raise IsADirectoryError(f"{address}: mkdir needs a remote path")
        root = self._mount(name)
        if root is not None:
            self._drive_path(root, address).mkdir(parents=True, exist_ok=False)
            return
        self._manager().get(name).makedirs(sub)
