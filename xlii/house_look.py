"""Mojo's own look at the house (proposals/mojo-knows-its-house.md K3).

Owner, 2026-11-30: "mojo should be able to look at its own house". Asked
whether the box was up, Mojo could only hand the question to a seat and wait;
it held no read of its own.

Four views, each built by code and each read-only:

* **nodes** — this machine, then every roster node: whether it answers over
  its remote, the xlii it runs and its service units (node install's probe,
  fixed read-only commands; one throwaway connection a node, capped, all at
  once), and whether its brain answers (K4, ``xlii/brain_test.py``): this
  machine's own test — run here when none was kept in the last day, one
  short ask, a fraction of a cent — and each node's own kept result, read
  from its file and kept on this machine for Mojo's next sitting.
* **board** — the tickets open or running, and the last ones closed with the
  first line of what the seat said or why it did not finish.
* **projects** — the registered projects, the last talked-in first: folder,
  node, open tickets posted against it.
* **account** — the xAI account read with this machine's management key:
  prepaid credit, spending limit and the month's usage, in words
  (``xai_mgmt.account_words``).

:func:`look` renders one view or all four. Nothing here changes a machine, a
key, a ticket or the config, and nothing here raises: a view that cannot be
read says why. What it writes is its own record of what it read (the brain
test results under ``<config>/house/``). A change is a seat's, through its
own ceremony.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

__all__ = ["VIEWS", "account_lines", "board_lines", "look", "nodes_lines", "projects_lines"]

VIEWS = ("nodes", "board", "projects", "account")
NODE_TIMEOUT_S = 12.0           # one node's connect and probe, then it "did not answer"
CLOSED_SHOWN = 5
PROJECTS_SHOWN = 15
LINE_MAX = 140
NOT_PROJECTS = ("chat/", "agent/", "scratch/")


def _one_line(text: Any, cap: int = LINE_MAX) -> str:
    line = " ".join(str(text or "").replace("`", "'").split())
    return (line[: cap - 1].rstrip() + "…") if len(line) > cap else line


def _age(then: Optional[float], now: Optional[float] = None) -> str:
    if not then:
        return "?"
    d = max(0.0, (time.time() if now is None else now) - then)
    if d < 90:
        return "just now"
    if d < 5400:
        return f"{d / 60:.0f} min ago"
    if d < 129600:
        return f"{d / 3600:.0f} h ago"
    return f"{d / 86400:.0f} d ago"


def _epoch(iso: str) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _cfg(cfg: Any) -> Any:
    if cfg is not None:
        return cfg
    from xlii.config import GlobalConfig

    return GlobalConfig.load()


# ---------------------------------------------------------------------- nodes


def _probe_node(remote: str, timeout: float) -> Any:
    """Node install's read-only probe over one throwaway connection (never the
    session's socket cache, as fleet_status probes)."""
    from xlii.node_install import probe
    from xlii.remotefs import RemoteFsConnection, _vault_secret, manager

    spec = manager.spec(remote)
    if not isinstance(spec, dict):
        raise RuntimeError(f"no remote named {remote}")
    conn = RemoteFsConnection(remote, {**spec, "timeout": timeout}, secret=_vault_secret(spec.get("vault_ref")))
    try:
        conn.connect()
        return probe(conn.run)
    finally:
        conn.close()


def _own_brain(cfg: Any) -> str:
    """This machine's brain, tested now when no test was kept in the last day
    (K4: the daily test, started by the look when no daemon ran it)."""
    try:
        from xlii import brain_test as B

        if B.due():
            B.run_test(_cfg(cfg))
        return B.result_words(B.last_result())
    except Exception:  # noqa: BLE001
        return "brain: could not be tested"


def _node_brain(name: str, p: Any) -> str:
    """A node's own kept brain test as the probe read it, kept here too so
    Mojo's next sitting knows it without a connection."""
    try:
        from xlii import brain_test as B

        B.keep_node(name, getattr(p, "brain", None))
        if getattr(p, "brain", None) is None:
            return "brain never tested on this node (its xlii has no brain test yet, or its daemon has not run one)"
        return B.result_words(p.brain)
    except Exception:  # noqa: BLE001
        return "brain: could not be read"


def nodes_lines(cfg: Any = None, *, probe: Optional[Callable[[str, float], Any]] = None,
                timeout: float = NODE_TIMEOUT_S) -> list[str]:
    """This machine and every roster node. *probe* answers ``(remote,
    timeout)`` with a ``node_install.Probe`` or raises."""
    from concurrent.futures import ThreadPoolExecutor
    from concurrent.futures import TimeoutError as FuturesTimeout

    try:
        from xlii import __version__ as version
        from xlii.house_map import _host_piece, _node_piece, current

        m = current()
    except Exception as e:  # noqa: BLE001 — the view says why it is empty
        return [f"nodes: the house map could not be read ({type(e).__name__})"]
    lines = [f"this machine: {_host_piece(m.host)} · xlii {version}", f"  {_own_brain(cfg)}"]
    if not m.nodes:
        if m.host.node:
            # a node's empty roster is not a missing one (live 2026-12-07: the
            # box reported "Fabric nodes: none recorded" as a thing in its way)
            return lines + ["nodes: none recorded on this machine, as on any node: the throne keeps the "
                            "roster and reads its nodes from its side"]
        return lines + ["nodes: none recorded (xlii fabric add-node)"]
    probe = probe or _probe_node
    pool = ThreadPoolExecutor(max_workers=min(8, len(m.nodes)), thread_name_prefix="house-look")
    try:
        futures = {n.name: pool.submit(probe, n.remote, timeout) for n in m.nodes if n.remote}
        deadline = time.monotonic() + timeout + 3.0
        for n in m.nodes:
            head = f"node {_node_piece(n)}"
            fut = futures.get(n.name)
            if fut is None:
                lines.append(f"{head}: no remote recorded, so it cannot be reached from here")
                continue
            try:
                p = fut.result(timeout=max(0.1, deadline - time.monotonic()))
            except FuturesTimeout:
                lines.append(f"{head}: no answer over remote {n.remote} in {timeout:.0f} s")
                continue
            except Exception as e:  # noqa: BLE001 — unreachable is an answer
                lines.append(f"{head}: does not answer over remote {n.remote} — {_one_line(e, 100)}")
                continue
            lines.append(f"{head}: answers over remote {n.remote} · xlii {p.there()}")
            if p.units:
                lines.append("  units: " + " · ".join(
                    f"{unit.removesuffix('.service')} {state}" for unit, state, _path in p.units))
            lines.append(f"  {_node_brain(n.name, p)}")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return lines


# ---------------------------------------------------------------------- board


def _said(result: Any) -> str:
    try:
        from xlii.reply_home import seat_reply

        text = seat_reply(result)
    except Exception:  # noqa: BLE001
        text = str(getattr(result, "text", "") or "")
    return _one_line(next((ln for ln in text.splitlines() if ln.strip()), ""), 110)


def board_lines(cfg: Any = None, *, closed: int = CLOSED_SHOWN, now: Optional[float] = None) -> list[str]:
    """The job board: every ticket open or running, then the last closed."""
    try:
        from xlii.farm import job_board_root
        from xlii.job_board import JobBoard

        board = JobBoard(job_board_root(_cfg(cfg)))
        waiting, running = board.list_open(), board.list_claimed()
    except Exception as e:  # noqa: BLE001
        return [f"board: could not be read ({type(e).__name__})"]
    lines = [f"board: {len(waiting) + len(running)} open ({len(running)} running, {len(waiting)} waiting)"]
    for state, tickets in (("running", running), ("waiting", waiting)):
        for t in tickets:
            who = t.assignee or t.posted_by or "?"
            lines.append(f"  {t.id} {who} · {state} · posted {_age(_epoch(t.created_at), now)} · "
                         f"\"{_one_line(t.task, 90)}\"")
    try:
        done = sorted((p for p in board.done_dir.glob("*.json")), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        done = []
    shown = 0
    for path in done:
        if shown >= closed:
            break
        try:
            found = board.get(path.stem)
        except Exception:  # noqa: BLE001 — a torn record is skipped
            found = None
        if found is None or found[2] is None:
            continue
        _lane, t, result = found
        if shown == 0:
            lines.append(f"last closed (job_result <id> reads one in full; {len(done)} on the board):")
        shown += 1
        who = t.assignee or t.posted_by or "?"
        when = _age(_epoch(result.finished_at) or path.stat().st_mtime, now)
        if result.status == "done":
            tail = f"said: \"{_said(result)}\"" if _said(result) else "said nothing"
        else:
            tail = f"{result.status}: {_one_line(result.reason, 110) or 'no reason given'}"
        lines.append(f"  {t.id} {who} · {when} · asked \"{_one_line(t.task, 60)}\" · {tail}")
    if not shown:
        lines.append("last closed: none")
    return lines


# ------------------------------------------------------------------- projects


def _touched(root: Path) -> Optional[float]:
    for sub in (root / ".xlii" / "turns", root / ".xlii"):
        try:
            return sub.stat().st_mtime
        except OSError:
            continue
    return None


def projects_lines(cfg: Any = None, *, shown: int = PROJECTS_SHOWN, now: Optional[float] = None,
                   desk: str = "") -> list[str]:
    """The registered projects, the last talked-in first. A persona's island
    (``chat/<name>``), a seat's desk (``agent/<seat>``) and a scratch desk
    (``scratch/…``) are registry rows that are not projects, and are left out."""
    try:
        from xlii.registry import Registry

        entries = [e for e in Registry.load().entries if not str(e.name).startswith(NOT_PROJECTS)]
    except Exception as e:  # noqa: BLE001
        return [f"projects: the registry could not be read ({type(e).__name__})"]
    if not entries:
        return ["projects: none registered (xlii init in a folder)"]
    open_by: dict[str, int] = {}
    try:
        from xlii.farm import job_board_root
        from xlii.job_board import JobBoard

        board = JobBoard(job_board_root(_cfg(cfg)))
        for t in board.list_open() + board.list_claimed():
            name = str(getattr(t.workplace, "project", "") or "")
            if name:
                open_by[name] = open_by.get(name, 0) + 1
    except Exception:  # noqa: BLE001 — the list stands without ticket counts
        pass
    rows = []
    for e in entries:
        root = Path(e.path)
        here = not e.node and root.is_dir()
        rows.append((_touched(root) if here else None, e, here))
    rows.sort(key=lambda r: (-(r[0] or 0.0), r[1].name.lower()))
    lines = [f"projects: {len(rows)} registered"]
    for touched, e, here in rows[:shown]:
        bits = [_one_line(e.name, 50) + (" (this desk)" if desk and e.name == desk else ""), _one_line(e.path, 90)]
        if e.node:
            bits.append(f"on node {_one_line(e.node, 30)}")
        elif not here:
            bits.append("folder missing")
        else:
            bits.append(f"last talked in {_age(touched, now)}" if touched else "never opened")
        if open_by.get(e.name):
            bits.append(f"{open_by[e.name]} open ticket{'' if open_by[e.name] == 1 else 's'}")
        lines.append("  " + " · ".join(bits))
    if len(rows) > shown:
        lines.append(f"  … {len(rows) - shown} more (xlii projects)")
    return lines


# -------------------------------------------------------------------- account


def account_lines(cfg: Any = None) -> list[str]:
    """The xAI account in words, read with this machine's management key."""
    try:
        cfg = _cfg(cfg)
        key = str(getattr(cfg, "management_api_key", "") or "").strip()
    except Exception as e:  # noqa: BLE001
        return [f"account: the config could not be read ({type(e).__name__})"]
    if not key:
        return ["account: this machine holds no xAI management key, so it reads no balance or limit "
                "(the throne does: xlii account status there)"]
    try:
        from xlii import xai_mgmt as mgmt
        from xlii.cmds.account import _month_to_date

        team_id = mgmt.resolve_active_team(key, getattr(cfg, "team_id", None))
        if not team_id:
            return ["account: xAI names no team for this management key"]
        start, end, _label = _month_to_date()
        words = mgmt.account_words(mgmt.account_facts(key, team_id, start=start, end=end))
    except Exception as e:  # noqa: BLE001 — a refused read is said, never raised
        return [f"account: xAI could not be read — {_one_line(re.sub(r'[0-9a-f-]{30,}', '<id>', str(e)), 110)}"]
    lines = ["account: xAI (this machine's management key)"] + [f"  {w}" for w in words]
    lines.append("  other providers: xlii reads no balance or limit for them")
    return lines


# ----------------------------------------------------------------------- look


def look(view: str = "", cfg: Any = None, *, desk: str = "") -> str:
    """One view, or all four when *view* is empty or ``all``."""
    want = (view or "all").strip().lower()
    if want != "all" and want not in VIEWS:
        return f"house_look: view is one of {', '.join(VIEWS)}, or all"
    parts: list[str] = []
    for name in VIEWS:
        if want not in ("all", name):
            continue
        if name == "nodes":
            parts.append("\n".join(nodes_lines(cfg)))
        elif name == "board":
            parts.append("\n".join(board_lines(cfg, closed=CLOSED_SHOWN if want == "board" else 3)))
        elif name == "projects":
            parts.append("\n".join(projects_lines(cfg, shown=PROJECTS_SHOWN if want == "projects" else 6,
                                                   desk=desk)))
        else:
            parts.append("\n".join(account_lines(cfg)))
    return "\n\n".join(parts)
