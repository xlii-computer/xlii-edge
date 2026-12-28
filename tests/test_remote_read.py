"""Seats read the node network through read_file / list_dir — the same
remote:// places the owner browses (proposals/node-network.md N4)."""

from __future__ import annotations

from types import SimpleNamespace as NS

from xlii.tool_handlers import files


def _ctx(tmp_path):
    return NS(project=NS(project_root=tmp_path, xli_dir=tmp_path / ".xlii"), cfg=NS(),
              tool_output_cap=None, seat="")


def _vfs(monkeypatch, *, nodes=None, data=b"", node=None):
    monkeypatch.setattr("xlii.addressing.vfs_stat",
                        lambda a, **k: node or NS(extra={}, size=len(data), kind="leaf"))
    monkeypatch.setattr("xlii.addressing.vfs_list", lambda a, **k: nodes or [])
    monkeypatch.setattr("xlii.addressing.vfs_read", lambda a, **k: data)
    monkeypatch.setattr(files, "_cap_output", lambda ctx, t: t)


def test_read_file_reads_a_remote_address(monkeypatch, tmp_path):
    """source: spec proposals/node-network.md N4 (read access for seats through the same remote:// addresses)"""
    _vfs(monkeypatch, data=b"line one\nline two\n")
    res = files.t_read_file(_ctx(tmp_path), {"path": "remote://nas/notes/todo.txt"})
    assert not res.is_error
    assert res.content.splitlines() == ["     1\tline one", "     2\tline two"]


def test_list_dir_lists_the_node_network(monkeypatch, tmp_path):
    """source: spec proposals/node-network.md N4 (today seats reach shares only through share_ls)"""
    _vfs(monkeypatch, nodes=[NS(name="photos", kind="container", address="remote://nas/photos"),
                             NS(name="a.txt", kind="leaf", address="remote://nas/a.txt")])
    res = files.t_list_dir(_ctx(tmp_path), {"path": "remote://nas"})
    assert res.content.splitlines() == ["photos/  remote://nas/photos", "a.txt  remote://nas/a.txt"]


def test_a_quarantined_drive_path_stays_shut(monkeypatch, tmp_path):
    """source: invariant porter's quarantine is never opened by a tool, on a remote drive as on local disk"""
    _vfs(monkeypatch, node=NS(extra={"path": "/mnt/nas/inbox/x"}, size=10, kind="leaf"))
    monkeypatch.setattr("xlii.seat_caps.refuse_quarantine",
                        lambda p: "porter's quarantine" if "inbox" in str(p) else None)
    res = files.t_read_file(_ctx(tmp_path), {"path": "remote://nas/inbox/x"})
    assert res.is_error and "quarantine" in res.content


def test_a_huge_or_binary_remote_file_is_not_dumped(monkeypatch, tmp_path):
    """source: invariant a remote read is capped and never pours binary into the turn"""
    _vfs(monkeypatch, node=NS(extra={}, size=files.REMOTE_READ_MAX_BYTES + 1, kind="leaf"))
    assert "remote read cap" in files.t_read_file(_ctx(tmp_path), {"path": "sftp://box/big.iso"}).content
    _vfs(monkeypatch, data=b"\x89PNG\x00\x00binary")
    assert "binary file" in files.t_read_file(_ctx(tmp_path), {"path": "gdrive://pic.png"}).content


def test_a_plain_path_is_untouched(monkeypatch, tmp_path):
    """source: invariant only a node-network scheme takes the remote path; a project path reads as before"""
    (tmp_path / "x.txt").write_text("hello\n")
    monkeypatch.setattr(files, "_resolve_in_project", lambda ctx, p: tmp_path / p)
    monkeypatch.setattr(files, "_files_mount", lambda ctx: "")
    assert files._remote_address("x.txt") == ""
    assert files._remote_address("remote://nas/x") == "remote://nas/x"
