"""``node_check`` — Doctor's read of another machine (proposals/node-install.md N1).

Runs node install's probe (:data:`xlii.node_install.PROBE`, read-only
commands written in code) over the node's SSH remote and reports in words:
reachable or not, Python, free space, an installer, the xlii already there
(on PATH, and the one its ``xlii-*`` systemd services start, with each unit's
state — mojo-knows-its-house K2), whether this throne rosters it. It ends with
the command the owner runs — ``xlii node install`` — which Doctor offers and
never runs (that command refuses anything but a person at the desk anyway). A
box that runs xlii as a service is installed already: the install line is not
offered there.

The box's answers are someone else's machine talking: every field is parsed
or cut to a few safe characters before it reaches the report.
"""

from __future__ import annotations

import re
from typing import Any

from xlii.tool_context import ToolContext, ToolResult

from ._common import _cap_output

_SAFE = re.compile(r"[^A-Za-z0-9 ._+-]")


def _clean(text: str, n: int = 60) -> str:
    return _SAFE.sub("", text or "")[:n]


def t_node_check(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    from xlii.config import GlobalConfig
    from xlii.node_install import InstallError, probe
    from xlii.remotefs import manager

    name = str(args.get("name") or "").strip().lower()
    cfg = GlobalConfig.load()
    nodes = cfg.fabric_nodes or {}
    remote = str(args.get("remote") or "").strip() or str((nodes.get(name) or {}).get("remote") or "")
    if not name or not remote:
        return ToolResult("node_check: name (node1, …) and the remote that reaches it are required "
                          "(remote defaults to the node's roster entry)", is_error=True)
    try:
        conn = manager.get(remote)
    except (OSError, FileNotFoundError, ValueError) as e:
        return ToolResult(f"node_check {name}: unreachable over {remote!r} — {e}", is_error=True)
    try:
        p = probe(conn.run)
    except InstallError as e:
        return ToolResult(f"node_check {name}: {e}", is_error=True)
    finally:
        manager.close(remote)
    lines = [
        f"node_check {name} over {remote}: reachable",
        f"system: {_clean(p.os)}",
        f"python: {_clean(p.python, 20) or 'none'}",
        f"installer: {p.installer or 'none'}",
        f"free in the home: {p.free_mb if p.free_mb is not None else '?'} MB",
        f"xlii there: {p.there()}",          # built from parsed parts: a version, a checked path, counts
        f"rostered on this throne: {'yes' if name in nodes else 'no'}",
    ]
    lines += [f"unit: {unit} · {state}" for unit, state, _path in p.units]      # shapes checked by parse_units
    try:
        # the node's own kept brain test (K4): can its brain answer, as it last found
        from xlii.brain_test import result_words

        lines.append(result_words(p.brain) if p.brain is not None else
                     "brain never tested on this node (its daemon keeps the result once it runs an xlii "
                     "with the brain test)")
    except Exception:  # noqa: BLE001 — the report stands without the line
        pass
    if p.service_path:
        # a box that runs xlii from its own services is installed: pipx/uv is
        # not its road, so the install is not offered, and its installer
        # problems are not this box's problems (mojo-knows-its-house K2)
        lines.append("this node runs xlii as a service; xlii node install (pipx/uv) is not needed "
                     "and would put a second xlii beside it")
        return ToolResult(_cap_output(ctx, "\n".join(lines)))
    lines += [f"problem: {_clean(x, 120)}" for x in p.problems]
    lines.append(f"next (the owner runs it at the desk; you offer it, never run it): "
                 f"xlii node install {name} --remote {remote}"
                 + (" — fix the problems above first" if p.problems else ""))
    return ToolResult(_cap_output(ctx, "\n".join(lines)))


def t_node_key_swap(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Doctor's key lane (proposals/mojo-knows-its-house.md K8; owner,
    2026-11-30: minting keys is "doctor only"): a roster node gets a new xAI
    child and the old one is taken back — ``node_keys.swap_child`` over the
    node's remote. The secret goes from xAI to the node's vault; this tool's
    result, like every step, names the key and its last four characters only.

    The owner's yes is asked here, on their live surface, and only ``y`` mints.
    A turn with no owner present (a background ticket) is refused before
    anything is minted, with the two doors that do have one."""
    from xlii import tools
    from xlii.config import GlobalConfig
    from xlii.tools import no_owner_line, owner_absent

    name = str(args.get("name") or "").strip().lower()
    cfg = GlobalConfig.load()
    nodes = cfg.fabric_nodes or {}
    if not name or name not in nodes:
        known = ", ".join(sorted(nodes)) or "none"
        return ToolResult(f"node_key_swap: name a roster node (its roster name, not an alias): {known}",
                          is_error=True)
    line = f"xlii node setup {name} --swap-xai"
    absent = owner_absent(ctx)
    if absent:
        return ToolResult(
            f"node_key_swap: a key swap needs the owner's yes, and {no_owner_line(absent)} — nothing was "
            f"minted. With the owner there: ask doctor in its own room, or the owner runs: {line}",
            is_error=True)
    try:
        answer = str(tools._confirm(
            f"doctor asks to swap {name}'s xAI key: mint a new capped child, send it into {name}'s vault "
            "over its remote, test it there, then revoke the old one (the key is shown to no one) — "
            "approve? [y/N] ") or "")
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer.strip().lower() != "y":
        return ToolResult(f"node_key_swap: the owner did not say yes — nothing was minted. The owner's line: {line}",
                          is_error=True)
    try:
        from xlii.cmds.nodes import swap_over_remote

        done = swap_over_remote(cfg, name)
    except Exception as e:  # noqa: BLE001 — ChildKeyError / BootstrapError say the step and the state it left
        return ToolResult(f"node_key_swap {name}: {_clean_line(str(e))}", is_error=True)
    head = (f"node_key_swap {name}: swapped — {done.name} (…{done.last4})" if done.node_class == "ok"
            else f"node_key_swap {name}: the new key {done.name} (…{done.last4}) is in place, with a caveat")
    return ToolResult(_cap_output(ctx, "\n".join([head, *[f"- {s}" for s in done.steps],
                                                 "the key itself was shown to no one"])))


def _clean_line(text: str, n: int = 400) -> str:
    """An error's own sentence, cut; key-shaped words never pass."""
    return re.sub(r"xai-[A-Za-z0-9_-]{6,}", "<key>", " ".join((text or "").split()))[:n]

