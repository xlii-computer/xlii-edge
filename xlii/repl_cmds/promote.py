"""/promote — the owner activates a lint pack draft (proposals/lint.md L5).

The author seat (``packauthor``) writes drafts to ``.xlii/packs/drafts/`` and
never activates one. Promotion is the OWNER's verb: it re-runs the draft's own
proof — pack-check, the closed walk on the owner-pointed clean/dirty pair, and
the rubric ring on the residue — and moves the draft to ``.xlii/packs/`` only
on a clean pass. A stored ``calibrated`` bit is ignored; promote re-measures.
"""

from __future__ import annotations

import shlex
from typing import Any

from xlii.commands import REPLCommand, register_repl_command


def _project_root(ctx: dict[str, Any]) -> Any:
    state = ctx.get("state")
    return getattr(getattr(state, "project", None), "project_root", None)


def _promote_handler(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx["console"]
    try:
        parts = shlex.split(line)
    except ValueError:
        parts = line.split()
    name = parts[1].strip() if len(parts) > 1 else ""
    if not name:
        console.print(
            "[dim]usage:[/dim] /promote <pack-name>   "
            "(a draft in .xlii/packs/drafts/; re-runs its proof, then activates)"
        )
        return True

    root = _project_root(ctx)
    if root is None:
        console.print("[red]/promote needs a project — no desk is open[/red]")
        return True

    from xlii.config import GlobalConfig
    from xlii.lint import promote_pack

    cfg = getattr(ctx.get("state"), "cfg", None) or GlobalConfig.load()
    res = promote_pack(name, project_root=root, cfg=cfg)
    if res.ok:
        console.print(f"[green]promoted[/green] {res.pack_id} → {res.activated_path}")
        return True
    # Refused: the findings ARE the fix — print each rule + its evidence.
    console.print(f"[red]promote refused[/red] {res.pack_id}")
    for f in res.findings:
        console.print(f"  [yellow]{f.rule_id}[/yellow] {f.evidence}")
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="promote",
            handler=_promote_handler,
            description="Activate a lint pack draft after re-running its proof.",
            usage="/promote <pack-name>",
            category="general",
            repls=["code", "chat"],
        )
    )
