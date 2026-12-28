"""remote:// is the node network (owner, 2026-09-29): "remotes should be
thought of as any external drive". The drives this box has mounted right now
list at the root of remote:// ahead of the configured hosts, open like any
folder, and walk back to remote:// — served from the local filesystem."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.addressing import Address
from xlii.addressing.builtins import remote as R
from xlii.instruments import ShareRow


@pytest.fixture
def drives(tmp_path, monkeypatch):
    audio = tmp_path / "sample_share" / "Audio"
    (audio / "Music -- A-Z" / "O").mkdir(parents=True)
    (audio / "treeinfo.wc").write_text("x")
    (audio / ".hidden").mkdir()
    gv = tmp_path / "gvfs" / "smb-share:server=nas,share=video"
    gv.mkdir(parents=True)
    rows = [
        ShareRow("Audio", str(audio), "autofs", True, "automount"),
        ShareRow("video on nas", str(gv), "gvfs", True, "gvfs"),
        ShareRow("O: Office", "smb://nas/office/", "smb", False, "bookmark"),  # not reachable yet
    ]
    monkeypatch.setattr("xlii.instruments.network_shares", lambda: rows)
    fake = SimpleNamespace(names=lambda: ["box"], spec=lambda n: {"protocol": "sftp", "host": "h"})
    monkeypatch.setattr(R.RemoteFsProvider, "_manager", staticmethod(lambda: fake))
    return audio


def test_root_lists_mounted_drives_before_configured_hosts(drives):
    """source: spec proposals/node-network.md (remote:// is the node network)"""
    p = R.RemoteFsProvider("remote")
    nodes = p.list(Address.parse("remote://"))
    assert [(n.name, n.address, n.extra["type"]) for n in nodes] == [
        ("Audio", "remote://Audio", "mount"),
        ("video on nas", "remote://video-on-nas", "mount"),
        ("box", "sftp://box", "remote-host"),
    ]
    # a wire-scheme picker never grows drives
    assert [n.name for n in R.RemoteFsProvider("sftp").list(Address.parse("sftp://"))] == ["box"]


def test_a_drive_opens_reads_writes_and_refuses_traversal(drives):
    """source: invariant a drive opens reads writes and refuses traversal"""
    p = R.RemoteFsProvider("remote")
    names = [n.name for n in p.list(Address.parse("remote://Audio"))]
    assert names[:2] == [".hidden", "Music -- A-Z"] and "treeinfo.wc" in names
    sub = Address.parse("remote://Audio/Music -- A-Z")
    assert [n.address for n in p.list(sub)] == ["remote://Audio/Music%20--%20A-Z/O"]
    assert p.read(Address.parse("remote://Audio/treeinfo.wc")) == b"x"
    assert p.exists(Address.parse("remote://Audio/treeinfo.wc"))
    p.write(Address.parse("remote://Audio/notes/new.txt"), b"hi")
    assert (drives / "notes" / "new.txt").read_bytes() == b"hi"
    with pytest.raises(ValueError):
        p.list(Address.parse("remote://Audio/../../etc"))
    assert p.stat(Address.parse("remote://Audio")).extra["type"] == "mount"
    assert p.resolve(Address.parse("remote://Audio")).ok
    assert not p.resolve(Address.parse("remote://nope")).ok


def test_mounted_drive_names_with_query_and_fragment_chars_round_trip(drives):
    """source: property mounted drive names with query and fragment chars round trip"""
    special = drives / "Music -- A-Z" / "what?#.txt"
    special.write_text("found")
    p = R.RemoteFsProvider("remote")
    row = next(n for n in p.list(Address.parse("remote://Audio/Music -- A-Z")) if n.name == special.name)
    assert row.address == "remote://Audio/Music%20--%20A-Z/what%3F%23.txt"
    assert p.read(Address.parse(row.address)) == b"found"


def test_a_configured_connection_of_the_same_name_wins(drives, monkeypatch):
    """source: spec proposals/node-network.md (remote:// is the node network)"""
    fake = SimpleNamespace(names=lambda: ["Audio"], spec=lambda n: {"protocol": "ftp", "host": "h"})
    monkeypatch.setattr(R.RemoteFsProvider, "_manager", staticmethod(lambda: fake))
    p = R.RemoteFsProvider("remote")
    assert p._mount("Audio") is None                           # saved addresses keep resolving
    assert [n.extra["type"] for n in p.list(Address.parse("remote://"))] == ["mount", "remote-host"]


def test_the_explorer_walks_back_to_the_remote_root():
    """source: spec proposals/node-network.md (remote:// is the node network)"""
    from xlii.panes.explorer import ExplorerPane

    assert str(ExplorerPane._parent(Address.parse("remote://Audio/Music -- A-Z/O"))) == "remote://Audio/Music -- A-Z"
    assert str(ExplorerPane._parent(Address.parse("remote://Audio"))) == "remote://"


# --- N2: other xlii installs are their own group -----------------------------------------


def test_fabric_node_hosts_list_as_xlii_installs_between_drives_and_remotes(drives, monkeypatch):
    """source: spec proposals/node-network.md (remote:// is the node network)"""
    fake = SimpleNamespace(names=lambda: ["laptop", "node1-sftp"],
                           spec=lambda n: {"protocol": "sftp", "host": "h"})
    monkeypatch.setattr(R.RemoteFsProvider, "_manager", staticmethod(lambda: fake))
    monkeypatch.setattr("xlii.addressing.builtins._network.fabric_node_remotes", lambda: {"node1-sftp": "node1"})
    nodes = R.RemoteFsProvider("remote").list(Address.parse("remote://"))
    assert [(n.name, n.extra["type"]) for n in nodes] == [
        ("Audio", "mount"), ("video on nas", "mount"),
        ("node1", "xlii-node"),          # named for the NODE, addressed by its connection
        ("laptop", "remote-host"),
    ]
    node = nodes[2]
    assert node.address == "sftp://node1-sftp" and node.extra["connection"] == "node1-sftp"


def test_fabric_node_remotes_reads_config(monkeypatch):
    """source: spec proposals/node-network.md (remote:// is the node network)"""
    cfg = SimpleNamespace(fabric_nodes={"node1": {"remote": "n1"}, "ec2": {"remote": "cloudbox"},
                                        "bad": {}})
    monkeypatch.setattr("xlii.config.GlobalConfig.load", classmethod(lambda cls: cfg))
    assert R.fabric_node_remotes() == {"cloudbox": "ec2", "n1": "node1"}


def test_the_explorer_heads_each_group_with_an_inert_caption(drives, monkeypatch):
    """source: spec proposals/node-network.md (remote:// is the node network)"""
    from xlii.panes.explorer import ExplorerPane

    fake = SimpleNamespace(names=lambda: ["laptop", "n1"], spec=lambda n: {"protocol": "sftp", "host": "h"})
    monkeypatch.setattr(R.RemoteFsProvider, "_manager", staticmethod(lambda: fake))
    monkeypatch.setattr("xlii.addressing.builtins._network.fabric_node_remotes", lambda: {"n1": "node1"})
    rows = ExplorerPane("remote://").render().rows
    # each row is "<name>/" plus its state after "   · " (free space, host, probe)
    assert [(r.kind, r.text.split("   · ")[0]) for r in rows] == [
        ("caption", "── drives"), ("container", "Audio/"), ("container", "video on nas/"),
        ("caption", "── xlii installs"), ("container", "node1/"),
        ("caption", "── remotes"), ("container", "laptop/"),
    ]
    assert "free of" in rows[1].text and "sftp h" in rows[4].text and "not probed" in rows[6].text
    assert all(r.address == "" for r in rows if r.kind == "caption")   # no hidden-files toggle, no action
    # inside a drive the dotfile toggle is back
    inner = ExplorerPane("remote://Audio").render().rows
    assert inner[0].address == "key:hidden"
