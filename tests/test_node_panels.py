"""Local and Network / nodes (owner, 2026-09-29).

Files became **Local** — this box: the desk's folder, home, and each local disk
with its free space. **Network / nodes** is everything else: drives, cloud,
xlii installs, Tailscale machines, remotes — each row with its state, plus the
verbs a map needs (add remote, connect Google Drive, probe all)."""

from __future__ import annotations

from types import SimpleNamespace

from xlii.addressing import Address
from xlii.addressing.builtins import remote as R
from xlii.addressing.builtins._helpers import disk_usage_detail, human_size
from xlii.addressing.builtins.local import LocalProvider, local_disks
from xlii.panes import NAVIGATE, PREFILL
from xlii.tailnet import TailnetPeer, TailnetSelf

MOUNTS = """/dev/nvme0n1p2 / btrfs rw 0 0
/dev/nvme0n1p2 /home btrfs rw,subvol=@home 0 0
/dev/nvme0n1p1 /boot/efi vfat rw 0 0
/dev/sdb1 /mnt/data ext4 rw 0 0
tmpfs /run tmpfs rw 0 0
/dev/loop3 /snap/core/1 squashfs ro 0 0
//nas/a /mnt/nas cifs rw 0 0
"""


def test_human_size_rounds_up_a_unit_instead_of_1000():
    """source: shape"""
    assert human_size(999.7e9) == "1.0 TB"
    assert human_size(868e9) == "868 GB"
    assert human_size(16.1e9) == "16.1 GB"


def test_disk_usage_detail_never_hangs(monkeypatch):
    """source: invariant disk usage detail never hangs"""
    import shutil
    import threading

    gate = threading.Event()
    monkeypatch.setattr(shutil, "disk_usage", lambda p: gate.wait(5))   # a dead NFS mount
    assert disk_usage_detail("/mnt/dead", timeout=0.05) == ""
    gate.set()


def test_local_disks_are_real_filesystems_one_per_device(monkeypatch):
    """source: spec proposals/node-network.md (Local and Network, the nodes panels, 2026-09-29)"""
    monkeypatch.setattr("xlii.instruments._read_mounts", lambda: MOUNTS)
    assert [(d["path"], d["fstype"]) for d in local_disks()] == [("/", "btrfs"), ("/mnt/data", "ext4")]


def test_local_root_is_this_folder_home_then_disks(tmp_path, monkeypatch):
    """source: spec proposals/node-network.md (Local and Network, the nodes panels, 2026-09-29)"""
    monkeypatch.setattr("xlii.addressing.builtins.local.user_places", lambda: [])
    monkeypatch.setattr("xlii.instruments._read_mounts", lambda: MOUNTS)
    monkeypatch.setattr("xlii.addressing.builtins.local._desk_address", lambda: f"file://{tmp_path}")
    monkeypatch.setattr("xlii.project_paths.user_home", lambda: tmp_path)
    monkeypatch.setattr("xlii.addressing.builtins.local.disk_usage_detail", lambda p: "9 GB free of 10 GB")
    rows = LocalProvider().list(Address.parse("local://"))
    assert [(n.name, n.address, n.extra["type"]) for n in rows] == [
        ("this folder", f"file://{tmp_path}", "local-desk"),
        ("home", f"file://{tmp_path}", "local-home"),
        ("/ (system)", "file:///", "local-disk"),
        ("/mnt/data", "file:///mnt/data", "local-disk"),
    ]
    assert rows[2].extra["detail"] == "9 GB free of 10 GB · btrfs"


def test_the_local_explorer_groups_this_box_and_disks(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.panes.explorer import ExplorerPane

    monkeypatch.setattr("xlii.addressing.builtins.local.user_places", lambda: [])
    monkeypatch.setattr("xlii.instruments._read_mounts", lambda: MOUNTS)
    monkeypatch.setattr("xlii.addressing.builtins.local._desk_address", lambda: f"file://{tmp_path}")
    rows = ExplorerPane("local://").render().rows
    heads = [r.text for r in rows if r.kind == "caption"]
    assert heads == ["── this box", "── disks"]


def test_local_root_lists_the_users_places_between_home_and_disks(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.panes.explorer import ExplorerPane

    monkeypatch.setattr("xlii.instruments._read_mounts", lambda: MOUNTS)
    monkeypatch.setattr("xlii.addressing.builtins.local._desk_address", lambda: f"file://{tmp_path}")
    monkeypatch.setattr("xlii.addressing.builtins.local.user_places", lambda: [
        {"key": "pictures", "label": "Pictures", "path": f"{tmp_path}/Bilder", "mount": False},
        {"key": "music", "label": "Music", "path": "/mnt/nas/music", "mount": True}])
    monkeypatch.setattr("xlii.user_places._home", lambda: tmp_path)
    rows = LocalProvider().list(Address.parse("local://"))
    assert [(n.name, n.address, n.extra["type"]) for n in rows[2:4]] == [
        ("Pictures", f"file://{tmp_path}/Bilder", "local-place"),
        ("Music", "file:///mnt/nas/music", "local-place")]
    assert rows[2].extra["detail"] == "~/Bilder" and rows[3].extra["detail"] == "/mnt/nas/music · a mount"
    heads = [r.text for r in ExplorerPane("local://").render().rows if r.kind == "caption"]
    assert heads == ["── this box", "── places", "── disks"]


def _peer(name, ip, online):
    return TailnetPeer(node_name=name, dns_name=f"{name.lower()}.tail.ts.net", stable_id=name,
                       addrs=(ip,), user="u", tags=(), online=online)


def _network(monkeypatch, *, peers=(), probes=None):
    specs = {"laptop": {"protocol": "sftp", "host": "192.0.2.22"},
             "node1": {"protocol": "sftp", "host": "192.0.2.22"},
             "ec2": {"protocol": "sftp", "host": "18.0.0.1"}}
    fake = SimpleNamespace(names=lambda: sorted(specs), spec=lambda n: specs.get(n))
    monkeypatch.setattr(R.RemoteFsProvider, "_manager", staticmethod(lambda: fake))
    monkeypatch.setattr("xlii.addressing.builtins._network.fabric_node_remotes", lambda: {"node1": "node1"})
    st = TailnetSelf(up=True, ipv4="100.1.1.1", addrs=("100.1.1.1",), dns_name="me", node_name="me",
                     peers=tuple(peers))
    monkeypatch.setattr("xlii.tailnet.self_status", lambda: st)
    monkeypatch.setattr("xlii.fleet_status.load_probe_cache", lambda: {"probes": probes or {}})


def test_tailscale_merges_into_matching_hosts_and_lists_the_rest(monkeypatch):
    """source: shape"""
    import time

    _network(monkeypatch,
             peers=[_peer("laptop", "100.64.0.10", True), _peer("MSP", "100.64.0.11", False)],
             probes={"ec2": {"ok": True, "ts": time.time() - 7200}})
    nodes = {n.name: n for n in R.RemoteFsProvider("remote").list(Address.parse("remote://"))}
    # laptop matches by name; node1 shares laptop's host so it inherits the state
    assert "tailscale online" in nodes["laptop"].extra["detail"]
    assert "tailscale online" in nodes["node1"].extra["detail"]
    assert nodes["ec2"].extra["detail"] == "sftp 18.0.0.1 · reached 2h ago"
    msp = nodes["MSP"]
    assert msp.extra["type"] == "tailnet-peer" and msp.kind == "leaf"
    assert msp.extra["detail"].startswith("offline · 100.64.0.11")
    order = [n.extra["type"] for n in R.RemoteFsProvider("remote").list(Address.parse("remote://"))]
    assert order == ["xlii-node", "tailnet-peer", "remote-host", "remote-host"]


def test_no_tailscale_means_no_tailscale_rows(monkeypatch):
    """source: spec proposals/node-network.md (Local and Network, the nodes panels, 2026-09-29)"""
    _network(monkeypatch)
    monkeypatch.setattr("xlii.tailnet.self_status", lambda: None)
    types = [n.extra["type"] for n in R.RemoteFsProvider("remote").list(Address.parse("remote://"))]
    assert "tailnet-peer" not in types


def test_the_network_pane_offers_the_map_verbs(monkeypatch):
    """source: shape"""
    from xlii.panes.node_network import NodeNetworkPane

    _network(monkeypatch, peers=[_peer("MSP", "100.64.0.11", False)])
    monkeypatch.setattr("xlii.gdrive.is_connected", lambda: False)
    pane = NodeNetworkPane("remote://")
    names = [a.name for a in pane.actions()]
    assert names[-3:] == ["add-remote", "gdrive", "probe"]
    acts = {a.name: a for a in pane.actions()}
    assert acts["add-remote"].outcome.kind == NAVIGATE and acts["add-remote"].outcome.address == "remotemake://"
    assert acts["gdrive"].outcome.kind == PREFILL and acts["gdrive"].outcome.text == "/remote gdrive connect"
    assert acts["probe"].outcome.text == "/status --probe"
    # a Tailscale machine with no remote: Add remote, prefilled with its tailnet address
    msp = next(i for i, n in enumerate(pane._nodes) if n.name == "MSP")
    pane.select_index(msp)
    first = pane.actions()[0]
    assert first.label == "Add remote" and first.outcome.text == "/remote add msp --host 100.64.0.11 --protocol sftp"
    assert pane.handle("enter") is False                 # no "go in" — falls through to Add remote
    # once Google Drive is connected its verb drops out
    monkeypatch.setattr("xlii.gdrive.is_connected", lambda: True)
    assert "gdrive" not in [a.name for a in NodeNetworkPane("remote://").actions()]


def test_the_dock_opens_remote_root_as_the_network_pane():
    """source: shape"""
    from xlii.addressing import Node
    from xlii.panes.dock import Dock
    from xlii.panes.node_network import NodeNetworkPane

    dock = Dock()            # registers the default pane types itself
    pane = dock._pane_for(Node(address="remote://", name="remote", kind="container"))
    assert isinstance(pane, NodeNetworkPane)
    inner = dock._pane_for(Node(address="remote://Audio", name="Audio", kind="container"))
    assert type(inner).__name__ == "ExplorerPane"


def test_labels_hub_rows_and_words():
    """source: shape"""
    from xlii.face_panes.views import FACE_PANE_LABELS, pane_for_panel_command
    from xlii.home_catalog import HOME_CATALOG

    assert FACE_PANE_LABELS["local"] == "Local"
    assert FACE_PANE_LABELS["remote"] == "Network / nodes"
    assert FACE_PANE_LABELS["remotemake"] == "Add remote"
    labels = [e.label for e in HOME_CATALOG]
    assert "Files" not in labels and "Remotes" not in labels
    assert labels.index("Local") < labels.index("Network / nodes")
    for word, pane in (("local", "local"), ("network", "remote"), ("nodes", "remote"),
                       ("files", "explorer")):                     # files still works
        assert pane_for_panel_command(f"/panel {word}") == pane
