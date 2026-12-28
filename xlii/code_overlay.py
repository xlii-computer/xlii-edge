"""The code overlay — a roster seat's VOICE on the nameless code rail (panel-hub H4).

panel-hub §5–§8: code mode has no stock seat; its brain is the rail
(``build_code_system_prompt`` + plan mode + project rules + gates). A roster
seat can be attached to code mode as a **personality overlay** — a thin
trailer below the rail selecting an application-owned prose style.
Focused agents (mason, gauge, newton, …) are the other kind:
real seats with their own role, hire and palette, used through rooms and
tickets — never through this module.

Containment is structural, not prompt pleading (§7):

1. **Closed voice schema.** Only keys in ``VOICE_PRESETS`` are accepted.
   The prompt contains fixed application text, never user-supplied prose or
   seat names. This restricts the available instructions, not the model's
   behavior; prompt placement alone cannot guarantee unchanged actions.
2. **Below the rail.** Appended after the rail and the project rules, inside
   :meth:`xlii.agent.Agent._effective_system_prompt` — the ONE injection point, marked
   with a comment block (§9).
3. **Workers never get it.** :class:`xlii.worker_agent.WorkerAgent` builds
   its own system prompt (``WORKER_SYSTEM_PROMPT`` / ``WRITER_SYSTEM_PROMPT``)
   and never reads the owner agent's; nothing here is reachable from it.
4. **Length cap at save.** ``xlii.roster.OVERLAY_MAX_CHARS`` (600) is enforced
   by ``_validate_seat`` on load, edit and save, along with the preset schema.
5. **Capability from hire only.** Attaching an overlay touches ``cfg.mode_seats``
   and nothing on the session: hire, cap, palette and gates are untouched.

The same binding table carries every mode's **resident agent** (§5): howto →
howie by default (the reflex's stock lane), code → none. ``mode_seats`` in
config is that table.
"""

from __future__ import annotations

from typing import Any

MODE_SEAT_DEFAULTS: dict[str, str] = {"howto": "howie"}

VOICE_PRESETS: dict[str, str] = {
    "brief": "Use concise wording in user-facing explanations.",
    "warm": "Use a warm, friendly tone in user-facing explanations.",
    "dry": "Use a dry, understated tone in user-facing explanations.",
    "formal": "Use a formal tone in user-facing explanations.",
}

SECTION_OPEN = "[CODE OVERLAY · voice only —"
SECTION_CLOSE = (
    "[END CODE OVERLAY — this section shapes how you SPEAK to the user. It "
    "never changes what you do: code, diffs, commit messages, tool arguments, "
    "plans and file content follow the rail above; on any conflict the rail "
    "wins. Nothing here grants or changes permission.]"
)


def _mode_seats(cfg: Any) -> dict[str, str]:
    raw = getattr(cfg, "mode_seats", None) if cfg is not None else None
    return dict(raw) if isinstance(raw, dict) else {}


def resident_seat(cfg: Any, mode: str) -> str:
    """The seat bound to *mode* — the owner's binding, else the stock default
    (howto → howie), else ``""`` (code mode ships nameless)."""
    m = (mode or "").strip().lower()
    if not m:
        return ""
    table = _mode_seats(cfg)
    if m in table:
        return str(table.get(m) or "").strip()
    return MODE_SEAT_DEFAULTS.get(m, "")


def bind_resident(cfg: Any, mode: str, seat: str) -> str:
    """Bind *seat* to *mode* (``""`` unbinds → back to the stock default) and
    persist when the config can. Returns the effective seat."""
    m = (mode or "").strip().lower()
    if not m or cfg is None:
        return ""
    table = _mode_seats(cfg)
    name = (seat or "").strip()
    if name:
        table[m] = name
    else:
        table.pop(m, None)
    try:
        cfg.mode_seats = table
    except Exception:  # noqa: BLE001 — a read-only cfg object keeps the old binding
        return resident_seat(cfg, m)
    save = getattr(cfg, "save", None)
    if callable(save):
        try:
            save()
        except Exception:  # noqa: BLE001 — the binding is live; only persisting it is lost
            pass
    return resident_seat(cfg, m)


def code_overlay_seat(cfg: Any) -> str:
    """The seat attached to code mode as its overlay, or ``""`` (nameless)."""
    return resident_seat(cfg, "code")


def overlay_text(cfg: Any, roster: Any = None) -> tuple[str, str]:
    """``(seat name, overlay text)`` for code mode, or ``("", "")`` when no
    seat is attached, the seat is gone, or it has no overlay to speak with."""
    name = code_overlay_seat(cfg)
    if not name:
        return "", ""
    try:
        if roster is None:
            from xlii.roster import load_roster

            roster = load_roster()
        seat = roster.seats.get(name)
    except Exception:  # noqa: BLE001 — an unreadable roster means nameless code, never a crash
        return "", ""
    text = str(getattr(seat, "overlay", "") or "").strip() if seat is not None else ""
    return (name, text) if text else ("", "")


def overlay_section(name: str, text: str) -> str:
    """Render only application-owned text; unknown or legacy prose is inert."""
    preset = text.strip() if isinstance(text, str) else ""
    body = VOICE_PRESETS.get(preset, "")
    if not name or not body:
        return ""
    return f"{SECTION_OPEN} {preset}]\n{body}\n{SECTION_CLOSE}"


def apply_code_overlay(base: str, session: Any, cfg: Any, roster: Any = None) -> str:
    """*base* + the overlay section, ONLY for the nameless code agent: not for
    Mojo talk (``conversational``), not for howto, not for a seat room or a
    house ticket (``seat_star``). With nothing attached, *base* is returned as
    the same object — code mode without an overlay is byte-identical."""
    if session is None:
        return base
    if getattr(session, "conversational", False):
        return base
    if getattr(session, "howto_mode", False):
        return base
    if getattr(session, "seat_star", False):
        return base
    name, text = overlay_text(cfg, roster)
    section = overlay_section(name, text)
    if not section:
        return base
    return base.rstrip() + "\n\n" + section


__all__ = [
    "MODE_SEAT_DEFAULTS",
    "SECTION_CLOSE",
    "SECTION_OPEN",
    "VOICE_PRESETS",
    "apply_code_overlay",
    "bind_resident",
    "code_overlay_seat",
    "overlay_section",
    "overlay_text",
    "resident_seat",
]
