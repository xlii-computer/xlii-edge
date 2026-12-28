"""``/redacted`` — the exact payload the last redacted turn sent
(proposals/paranoid-mode.md P2).

The owner, 2026-10-17: "the redacted should atleast be shown as a 'button' to
see what the redacted version was." The mark under a redacted turn runs this;
it prints the payload byte for byte as the brain received it, placeholders
highlighted. The tape and the journal keep the original: local truth.
"""

from __future__ import annotations

import re
from typing import Any

from rich.markup import escape

from xlii.commands import REPLCommand, register_repl_command

_PH = re.compile(r"<(?:home|user|host|id:\d+)>")


def redacted_text(ctx: dict[str, Any]) -> tuple[bool, str]:
    """(found, the payload) for the session's agent."""
    from xlii.redact import last_payload

    state = ctx.get("state")
    agent = getattr(state, "agent", None) if state is not None else ctx.get("agent")
    rec = last_payload(agent)
    if rec is None:
        return False, 'no redacted turn yet — a brain marked "redact": true gets one'
    return True, str(rec.get("body") or "")


def _handler(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx.get("console")
    found, text = redacted_text(ctx)
    if console is None:
        return True
    if not found:
        console.print(f"[dim]{escape(text)}[/dim]")
        return True
    console.print("[dim]what left on the last redacted turn, byte for byte "
                  "(placeholders in yellow; the tape keeps the original):[/dim]")
    parts, last = [], 0
    for m in _PH.finditer(text):
        parts.append(escape(text[last:m.start()]))
        parts.append(f"[bold yellow]{escape(m.group(0))}[/bold yellow]")
        last = m.end()
    parts.append(escape(text[last:]))
    console.print("".join(parts))
    return True


def _cfg_of(ctx: dict[str, Any]) -> Any:
    state = ctx.get("state")
    agent = getattr(state, "agent", None) if state is not None else ctx.get("agent")
    cfg = getattr(agent, "cfg", None)
    if cfg is None:
        from xlii.config import GlobalConfig

        cfg = GlobalConfig.load()
    return cfg


def redact_look(ctx: dict[str, Any]) -> str:
    """``/redact``: what a redacted brain never sees, before a turn is sent
    (owner 2026-11-03: "the redact sounds good too"). Shown here only: this
    list is the map, and the map never leaves the desk."""
    from xlii.redact import RedactionError, describe, marked_brains

    cfg = _cfg_of(ctx)
    try:
        rows = describe(cfg)
    except RedactionError as e:
        return str(e)
    width = max((len(ph) for ph, _r, _s in rows), default=6)
    lines = ["a brain marked redact never sees these — each is swapped before the turn leaves:"]
    lines += [f"  {ph.ljust(width)}  {real}   ({src})" for ph, real, src in rows]
    brains = marked_brains(cfg)
    lines.append("marked brains: " + (", ".join(brains) if brains else
                                      'none — add "redact": true to a gigwork provider row'))
    lines.append("more strings: redact_also in config.json · what left last time: /redacted")
    return "\n".join(lines)


def _look_handler(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx.get("console")
    if console is not None:
        console.print(escape(redact_look(ctx)))
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="redact",
            handler=_look_handler,
            description="What a redacted brain never sees: the swap list and the marked brains (paranoid mode).",
            usage="/redact",
            category="general",
            repls=["code", "chat"],
        )
    )
    register_repl_command(
        REPLCommand(
            name="redacted",
            handler=_handler,
            description="The exact payload the last redacted turn sent (paranoid mode).",
            usage="/redacted",
            category="general",
            repls=["code", "chat"],
        )
    )
