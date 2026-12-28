"""``FaceConfigPane`` — session knobs + a read-only xAI account snapshot.

Face draws cycle knobs as native ``<select>`` menus (no click-to-cycle flash).
TUI still cycles on Enter. Account rows are fetch-on-demand (the panel must
open instantly). Money/key mutation stays off this pane — ``/account`` is
still read-only. Mid-use mojo rename is NOT a cycle — it orphans ``chat/<id>``.
"""

from __future__ import annotations

from typing import Any, Optional

from xlii.addressing import Address, Node
from xlii.panes import PREFILL, Action, Outcome, Rendered, RenderedRow, Selection

_CAPTION = "caption"
_TIER_RING = ("off", "auto", "fast", "expert", "heavy")
_RETRIEVAL_RING = ("hybrid", "semantic", "keyword")
_FABRIC_RING = (0, 300, 900, 1800, 3600)
# mode after commands: config value → label (2026-09-30)
_SNAP_LABELS = {"": "follow", "chat": "talk", "code": "lab"}
# on/off rows: row name → (config field, default)
_BOOL_ROWS = {
    "exitforget": ("face_forget_mojo_on_exit", False),
    "exitclear": ("face_clear_tape_on_exit", False),
    # the hub's icon strip (2026-09-30): the hub folds to it instead of
    # vanishing; off = the hub hides entirely when closed
    "hubstrip": ("face_hub_strip", True),
    # hired seats on the edge opposite the hub; off removes the rail
    "agentstrip": ("face_agent_strip", True),
    # a hub row folds the hub back to its strip once picked (off = stays open)
    "hubclose": ("face_hub_close_on_select", False),
}


# the buglog's report mark (proposals/buglog.md B1): row → (buglog key, label)
_REPORT_ROWS = (
    ("report", "report mark"),
    ("screenshot", "report: window picture"),
    ("box", "report: box sample"),
    ("box_argv", "report: box command lines"),
    ("keys", "report: typed seconds"),
    ("keys_seconds", "report: seconds kept"),
)


def _report_rows(cfg: Any) -> list[tuple[str, str, str, str]]:
    """The report's switches, machine-wide (config.json → buglog)."""
    from xlii.buglog_report import settings

    conf = settings(cfg)
    rows = [("hdr:report", "── report (buglog) ──", _CAPTION, "")]
    for key, label in _REPORT_ROWS:
        val = conf[key]
        shown = f"{val}s" if key == "keys_seconds" else ("on" if val else "off")
        rows.append((f"report_{key}", f"{label} · {shown}", "leaf", f"cycle:report:{key}"))
    return rows


def _report_choices(cfg: Any, name: str) -> tuple[tuple, str]:
    from xlii.buglog_report import KEYS_SECONDS_RING, settings

    key = name.split(":", 1)[1]
    conf = settings(cfg)
    if key == "keys_seconds":
        ring = tuple(sorted(set(KEYS_SECONDS_RING) | {int(conf[key])}))
        return tuple((str(s), f"{s}s") for s in ring), str(conf[key])
    return (("off", "off"), ("on", "on")), ("on" if conf.get(key) else "off")


def _set_report(cfg: Any, name: str, raw: str) -> bool:
    from xlii.buglog_report import set_setting

    key = name.split(":", 1)[1]
    if key == "keys_seconds":
        return set_setting(cfg, key, str(raw).strip().rstrip("s"))
    return set_setting(cfg, key, str(raw).strip().lower() in ("on", "1", "true"))


def _posture_cfg(fallback: Any) -> Any:
    """Fresh ``GlobalConfig`` from disk for reading/designating brain posture
    in Config so changes made in a terminal show up immediately even under
    multi-brain (speak-easy #32, C d). Falls back to *fallback* when no
    config file exists on disk or loading fails."""
    try:
        from xlii.config import GLOBAL_CONFIG_FILE, GlobalConfig

        if GLOBAL_CONFIG_FILE.exists():
            return GlobalConfig.load()
    except Exception:  # noqa: BLE001 — display never breaks on unreadable config
        pass
    return fallback


def _can_designate(cfg: Any, provider: str) -> bool:
    """True if *provider* can be designated right now (without mutating *cfg*)."""
    if not provider:
        return True
    from xlii.chat_backend import RESERVED_HOME, gig_providers

    if provider == RESERVED_HOME:
        try:
            return bool(cfg.key_pairs())
        except Exception:  # noqa: BLE001
            return False
    try:
        row = gig_providers(cfg).get(provider)
        return bool(row is not None and row.key_set)
    except Exception:  # noqa: BLE001
        return False


def _posture_rows(
    cfg: Any,
    notice: str = "",
    pending: Optional[dict[str, str]] = None,
) -> list[tuple[str, str, str, str]]:
    """Brain posture designations in Config (proposals/one-provider.md, F2;
    owner 2026-12-14: 'the one provider will be chosen in the config settings')."""
    pcfg = _posture_cfg(cfg)
    if pcfg is None:
        return []
    pend = pending or {}
    try:
        from xlii import brain_posture as bp

        pos = bp.brain_posture()
        label = bp.posture_label(pcfg) or "multi-brain"
        d_one = bp.designation(pcfg, bp.ONE)
        d_par = bp.designation(pcfg, bp.PARANOID)
    except Exception:  # noqa: BLE001 — never break Config open
        return []
    one_cur = d_one.provider if d_one else "not set"
    par_cur = d_par.provider if d_par else "not set"
    one_label = (
        f"one-brain provider · {one_cur} → {pend[bp.ONE] or 'not set'} (Enter on \"designate\" to set)"
        if bp.ONE in pend
        else f"one-brain provider · {one_cur}"
    )
    rows = [
        ("hdr:posture", "── brain posture ──", _CAPTION, ""),
        ("posture_now", f"brain posture · {label}", _CAPTION, ""),
        ("posture_one", one_label, "leaf", "cycle:posture:one"),
    ]
    if bp.ONE in pend:
        target_one = pend[bp.ONE]
        confirm_one = f"designate {target_one} as one-brain" if target_one else "clear one-brain designation"
        rows.append(("posture_one_confirm", confirm_one, "leaf", "confirm:posture:one"))
    if d_one is not None:
        rows.append((
            "posture_one_strict",
            f"one-brain mode · {'strict' if d_one.strict else 'lenient'}",
            "leaf",
            "cycle:posture:one_strict",
        ))
    par_label = (
        f"paranoid provider · {par_cur} → {pend[bp.PARANOID] or 'not set'} (Enter on \"designate\" to set)"
        if bp.PARANOID in pend
        else f"paranoid provider · {par_cur}"
    )
    rows.append((
        "posture_paranoid",
        par_label,
        "leaf",
        "cycle:posture:paranoid",
    ))
    if bp.PARANOID in pend:
        target_par = pend[bp.PARANOID]
        confirm_par = f"designate {target_par} as paranoid" if target_par else "clear paranoid designation"
        rows.append(("posture_paranoid_confirm", confirm_par, "leaf", "confirm:posture:paranoid"))
    note_text = notice
    if pos in (bp.ONE, bp.PARANOID) and "flip to multi-brain first" not in note_text:
        clear_hint = "flip to multi-brain first to clear it"
        note_text = f"{note_text} · {clear_hint}" if note_text else clear_hint
    if note_text:
        rows.append(("posture_note", f"posture note · {note_text}", _CAPTION, ""))
    return rows


def _posture_choices(cfg: Any, name: str) -> tuple[tuple, str]:
    from xlii import brain_posture as bp
    from xlii.chat_backend import RESERVED_HOME, gig_providers

    pcfg = _posture_cfg(cfg)
    key = name.split(":", 1)[1]
    if key == "one_strict":
        d_one = bp.designation(pcfg, bp.ONE) if pcfg is not None else None
        cur = "strict" if (d_one is None or d_one.strict) else "lenient"
        return (("strict", "strict"), ("lenient", "lenient")), cur
    if key not in (bp.ONE, bp.PARANOID):
        return (), ""
    d = bp.designation(pcfg, key) if pcfg is not None else None
    cur = d.provider if d is not None else ""
    opts: list[tuple[str, str]] = []
    # C(b): offer "not set" only for a position that is NOT in force
    if key != bp.brain_posture():
        opts.append(("", "not set"))
    opts.append((RESERVED_HOME, RESERVED_HOME))
    try:
        for pname, prov in sorted(gig_providers(pcfg).items()):
            tag = "" if prov.key_set else " (no key)"
            opts.append((pname, f"{pname}{tag}"))
    except Exception:  # noqa: BLE001 — malformed gigwork still shows xai + unset
        pass
    if cur and cur not in {v for v, _ in opts}:
        opts.append((cur, cur))
    return tuple(opts), cur


def _set_posture_knob(cfg: Any, name: str, raw: str) -> tuple[bool, str, str, str]:
    """Apply a posture knob change to *cfg* (caller saves first, then audits).
    Returns ``(changed, notice, tested_provider, audit_msg)``."""
    from xlii import brain_posture as bp

    if cfg is None:
        return False, "", "", ""
    key = name.split(":", 1)[1]
    val = str(raw or "").strip()
    if key == "one_strict":
        d_one = bp.designation(cfg, bp.ONE)
        if d_one is None:
            return False, "designate a one-brain provider first", "", ""
        lenient = val.lower() == "lenient"
        try:
            d = bp.designate(cfg, bp.ONE, d_one.provider, model=d_one.model, lenient=lenient)
        except bp.PostureError as e:
            return False, str(e), "", ""
        msg = (
            f"brain posture designate one {d.provider}"
            + (f" model {d.model}" if d.model else "")
            + (" lenient" if not d.strict else " strict")
        )
        return True, "", "", msg
    if key not in (bp.ONE, bp.PARANOID):
        return False, "", "", ""
    if not val:
        if key == bp.brain_posture():
            return False, "flip to multi-brain first to clear it", "", ""
        block = dict(bp._block(cfg))
        if key not in block:
            return False, "", "", ""
        block.pop(key, None)
        cfg.brain_posture = block
        return True, "", "", f"brain posture clear {key}"
    prev = bp.designation(cfg, key)
    keep_model = prev.model if (prev is not None and prev.provider == val) else ""
    keep_lenient = (not prev.strict) if (key == bp.ONE and prev is not None and prev.provider == val) else False
    try:
        d = bp.designate(cfg, key, val, model=keep_model, lenient=keep_lenient)
    except bp.PostureError as e:
        return False, str(e), "", ""
    msg = (
        f"brain posture designate {key} {d.provider}"
        + (f" model {d.model}" if d.model else "")
        + ("" if key == bp.PARANOID else (" lenient" if not d.strict else " strict"))
    )
    return True, "", d.provider, msg


def _rebind_posture_live(st: Any, cfg: Any) -> str:
    """When the owner changes a designated provider in Config while the house
    is forced and idle, the live session moves with it at once, as ``/brain``
    moves it. While a turn is running, leave the move to the turn-start check —
    except under paranoid, where designating another provider stops any running
    turn no longer on the paranoid provider (speak-easy #32, posture point 2).
    Returns "" when there was nothing to move or it moved, else the line that
    says the session did not: the designation stands either way."""
    if st is None or cfg is None:
        return ""
    from xlii import brain_posture as bp

    pos = bp.brain_posture()
    if pos == bp.MULTI:
        return ""
    busy_fn = getattr(st, "_turn_busy", None)
    if callable(busy_fn) and busy_fn():
        if pos == bp.PARANOID:
            agent = getattr(st, "agent", None)
            running_fn = getattr(st, "_running_turn_agents", None)
            active = list(running_fn() if callable(running_fn) else ()) or ([agent] if agent is not None else [])
            offenders = [a for a in active if bp.brake(a, cfg=cfg)]
            if offenders:
                bp._invoke_stopper(getattr(st, "_stop_running_turn", None), offenders)
        return ""
    agent = getattr(st, "agent", None)
    if agent is None:
        return ""
    from xlii import home_brain
    from xlii.repl_cmds.switch import reseat_after_rebind

    try:
        home_brain.rebind_session(agent, cfg, st)
        reseat_after_rebind(st, agent)
    except Exception as e:  # noqa: BLE001 — the designation stands; the pane says the session did not move
        return (
            f"this session has not moved ({type(e).__name__}: {e}); "
            "its next turn tries again, and is refused if it still cannot"
        )
    return ""


def _state() -> Any:
    from xlii.active_session import active_session

    return active_session()


def _admin_idle_minutes(cfg: Any) -> int:
    """Desk admin's idle auto-lock in minutes (xlii/admin_lock.py); 0 = never."""
    from xlii.admin_lock import DEFAULT_IDLE_MINUTES

    raw = getattr(cfg, "admin_idle_minutes", DEFAULT_IDLE_MINUTES) if cfg is not None else DEFAULT_IDLE_MINUTES
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return DEFAULT_IDLE_MINUTES


def _next(ring: tuple, cur) -> Any:
    try:
        i = list(ring).index(cur)
    except ValueError:
        return ring[0]
    return ring[(i + 1) % len(ring)]


def _tier_ring(cfg: Any) -> tuple:
    """off · auto · the built-ins · the owner's table rows (brains B2)."""
    try:
        from xlii.chat_tiers import effective_tiers

        return ("off", "auto", *effective_tiers(cfg))
    except Exception:
        return _TIER_RING


def _ladder_rows(cfg: Any) -> list[tuple[str, str, str, str]]:
    """jam-brains J1: each brain's ladder — what fast / expert / top mean on
    it; a rung the row does not declare says it is the row's model."""
    if cfg is None:
        return []
    try:
        from xlii.chat_backend import GigError, gig_providers, home_is_xai, home_provider_name
        from xlii.ladders import ladder_line, provider_ladder, xai_ladder
    except Exception:
        return []
    rows = [("hdr:ladders", "── ladders (rungs in gigwork.providers) ──", _CAPTION, "")]
    home = home_provider_name(cfg)
    if home_is_xai(cfg):
        rows.append(("ladder:xai", f"xai (home) · {ladder_line(xai_ladder(cfg))}", _CAPTION, ""))
    try:
        providers = gig_providers(cfg)
    except GigError as e:
        rows.append(("ladder:bad", f"refused · {e}", _CAPTION, ""))
        return rows
    order = sorted(providers, key=lambda n: (n != home, n))
    for name in order:
        tag = " (home)" if name == home else ""
        rows.append((f"ladder:{name}", f"{name}{tag} · {ladder_line(provider_ladder(providers[name]))}",
                     _CAPTION, ""))
    return rows


def _tier_rows(cfg: Any) -> list[tuple[str, str, str, str]]:
    """brains B2: every tier and what it runs on, plus refused table rows."""
    if cfg is None:
        return []
    try:
        from xlii.chat_tiers import effective_tiers, lint_tiers, tier_model_caption

        tiers = effective_tiers(cfg)
        problems = lint_tiers(cfg)
    except Exception:
        return []
    rows = [("hdr:tiers", "── tiers (brain_tiers in config.json) ──", _CAPTION, "")]
    for name in tiers:
        rows.append((f"tierrow:{name}", tier_model_caption(cfg, name), _CAPTION, ""))
    for i, p in enumerate(problems):
        rows.append((f"tierbad:{i}", f"refused · {p}", _CAPTION, ""))
    return rows


def _tier_caption(cfg: Any, tier: str) -> str:
    """The tier row: the tier and the model it puts in the chat slot."""
    if cfg is None or tier in ("", "off"):
        return tier or "off"
    try:
        from xlii.chat_tiers import tier_model_caption

        return tier_model_caption(cfg, tier)
    except Exception:
        return tier  # the bare name, when the profile table can't be read


def _chat_runs_on(cfg: Any, chat: str, tier: str) -> str:
    """The chat row: the configured id, then what a tier swaps in for it.

    brains B0 — Config named grok-4.7 while expert answered on
    grok-4.20-reasoning; both are shown now.
    """
    if cfg is None:
        return chat
    shown = chat
    try:
        from xlii.chat_backend import home_is_xai, home_model

        if not home_is_xai(cfg):
            # 2026-10-25: the xAI chat slot is not what a foreign home's turn
            # calls; a tier swaps in its rung of the home's ladder (J1)
            chat = home_model(cfg) or chat
            shown = f"{chat} (your home brain)"
    except Exception:  # noqa: BLE001 — the configured id stands
        pass
    if tier in ("", "off"):
        return shown
    if tier == "auto":
        return f"{shown} → per message (auto tier)"
    try:
        from xlii.chat_tiers import resolve_tier_model

        model = resolve_tier_model(cfg, tier)
    except Exception:
        model = None
    if not model or model == chat:
        return shown
    return f"{shown} → {model} ({tier} tier)"


def _system_agent_rows(cfg: Any) -> list[tuple[str, str, str, str]]:
    """brains B1: the standard brain every system agent runs on, then one row
    per seat — its brain and the model it resolves to, editable in place."""
    if cfg is None:
        return []
    try:
        from xlii.brains import brain_label, chip_label, system_brain
        from xlii.roster import load_roster

        std = system_brain(cfg)
        seats = load_roster().seats
    except Exception:
        return []
    rows = [
        ("hdr:agents", "── system agents ──", _CAPTION, ""),
        ("sysbrain", f"standard brain · {brain_label(std, cfg)}", "leaf", "cycle:sysbrain"),
    ]
    for name in sorted(seats):
        own = (getattr(seats[name], "brain", "") or "pool").strip()
        if own == "pool":
            label = f"standard · {chip_label(std, cfg)}"
        else:
            label = brain_label(own, cfg)
        rows.append((f"seat:{name}", f"{name} · {label}", "leaf", f"cycle:seatbrain:{name}"))
        # live (watch-engine E1): the radar door, and the engine may wake it
        live = bool(getattr(seats[name], "live", False))
        rows.append((f"seatlive:{name}", f"  live · {'on' if live else 'off'}",
                     "leaf", f"cycle:seatlive:{name}"))
    return rows


def _live_choices(name: str) -> tuple[tuple, str]:
    try:
        from xlii.roster import load_roster

        seat = load_roster().seats.get(name.split(":", 1)[1])
        cur = "on" if bool(getattr(seat, "live", False)) else "off"
    except Exception:
        return (), ""
    return (("off", "off"), ("on", "on")), cur


def _set_live(name: str, value: str) -> None:
    from xlii.roster import seat_edit

    try:
        seat_edit(name.split(":", 1)[1], {"live": value.strip().lower() in ("on", "1", "true")})
    except Exception:
        pass  # a seat removed since the panel rendered; the next render drops its row


def _brain_choices(cfg: Any, name: str) -> tuple[tuple, str]:
    """Face ``<select>`` options for the standard brain or one seat's brain."""
    try:
        from xlii.brains import brain_choices, chip_label, system_brain

        opts = list(brain_choices(cfg))
        if name == "sysbrain":
            cur = system_brain(cfg)
        else:
            from xlii.roster import load_roster

            seat = load_roster().seats.get(name.split(":", 1)[1])
            cur = (getattr(seat, "brain", "") or "pool").strip()
            opts.insert(0, ("pool", f"standard · {chip_label(system_brain(cfg), cfg)}"))
    except Exception:
        return (), ""
    if cur and cur not in {v for v, _ in opts}:
        opts.insert(0, (cur, cur))
    return tuple(opts), cur


def _set_brain(cfg: Any, name: str, spec: str) -> None:
    """Write a picked brain: the standard to config, a seat's to the roster."""
    from xlii.brains import is_brain

    if not is_brain(spec):
        return
    if name == "sysbrain":
        if cfg is not None and spec != "pool":
            cfg.system_brain = spec
        return
    from xlii.roster import seat_edit

    try:
        seat_edit(name.split(":", 1)[1], {"brain": spec})
    except Exception:
        pass  # a seat removed since the panel rendered; the next render drops its row


_SPEND_WINDOWS = ("today", "week", "month")
_SPEND_TOP = 6


def _tok(n: int) -> str:
    return f"{n / 1000:.1f}k tok" if n >= 1000 else f"{n} tok"


def _spend_cell(b: dict) -> str:
    notes = int(b.get("notes") or 0)
    if notes and not b["turns"] and not (b["in"] + b["out"]):
        # the desk-note line (social-watch S2): its tokens are inside Mojo's turns
        return f"{notes} desk notes · {_tok(int(b.get('note_tokens') or 0))} inside Mojo's turns"
    tok_s = _tok(b["in"] + b["out"])
    usd = f" · ${b['usd']:.2f}" if b["usd"] or not b["unpriced"] else ""
    # 2026-10-25: "5 turns · 15 unpriced" read as a contradiction — turns are
    # the top-level turns, the unpriced count is every call (workers, judges)
    unpriced = f" · {b['unpriced']} call{'s' if b['unpriced'] != 1 else ''} unpriced" if b["unpriced"] else ""
    desk = f" · {notes} desk notes ({_tok(int(b.get('note_tokens') or 0))} inside)" if notes else ""
    return f"{b['turns']} turns · {tok_s}{usd}{unpriced}{desk}"


def _spend_rows(window: str) -> list[tuple[str, str, str, str]]:
    """brains B4: the ledger summed per brain and per agent for one window.
    On the throne, pulled node lines are included and summed per node too.
    Dollars come only from the owner's pricing table; the rest is tokens."""
    try:
        from xlii.brain_ledger import read_lines, totals, window_start

        lines = read_lines(window_start(window))
    except Exception:
        return []
    rows: list[tuple[str, str, str, str]] = [
        ("hdr:spend", "── spend ──", _CAPTION, ""),
        ("spendwin", f"window · {window}", "leaf", "cycle:spendwin"),
    ]
    if not lines:
        rows.append(("spend:none", "no turns recorded in this window", _CAPTION, ""))
        return rows
    rows.append(("spend:all", f"all · {_spend_cell(_all(lines))}", _CAPTION, ""))
    groups = ["brain", "agent"]
    if any(r.get("node") for r in lines):
        groups.append("node")
    for by in groups:
        sums = totals(lines, by)
        top = sorted(sums.items(), key=lambda kv: (-kv[1]["usd"], -(kv[1]["in"] + kv[1]["out"])))
        for key, b in top[:_SPEND_TOP]:
            rows.append((f"spend:{by}:{key}", f"{by} {key} · {_spend_cell(b)}", _CAPTION, ""))
    rows.extend(_unpriced_rows(lines))
    return rows


def _unpriced_rows(lines: list[dict]) -> list[tuple[str, str, str, str]]:
    """2026-10-25: every model the ledger used with no price, and where its
    rate goes — the footer's "(+unknown)" was most of the night's spend. A
    dollar is never invented: the owner's table or the provider's own rates."""
    counts: dict[str, int] = {}
    for r in lines:
        if r.get("usd") is None and str(r.get("model") or "").strip():
            m = str(r["model"]).strip()
            counts[m] = counts.get(m, 0) + 1
    if not counts:
        return []
    rows = [("hdr:unpriced", "── unpriced (no rate, so no dollars) ──", _CAPTION, "")]
    for m, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        rows.append((f"unpriced:{m}", f"{m} · {n} call{'s' if n != 1 else ''}", _CAPTION, ""))
    rows.append(("unpriced:xai", "xAI models: /model --prices fills them from xAI's own list",
                 "leaf", "prefill:/model --prices"))
    rows.append(("unpriced:how", "others: config.json pricing.<model> (USD per million in/out) · a gig provider's "
                 "--price IN/OUT", _CAPTION, ""))
    return rows


def _zero() -> dict:
    return {"turns": 0, "in": 0, "cached": 0, "cache_write": 0, "out": 0, "usd": 0.0,
            "unpriced": 0}


def _all(lines: list) -> dict:
    """One bucket over every line (turns = orch lines)."""
    from xlii.brain_ledger import totals

    return next(iter(totals([{**r, "_": "all"} for r in lines], "_").values()), _zero())


def _backdrop_rows(cfg: Any) -> list[tuple[str, str, str, str]]:
    """The tape background: off · skin (the theme's own) · the owner's
    pairings from face_backdrops, each shown with what it points at."""
    if cfg is None:
        return []
    try:
        from xlii.serve_face.backdrops import backdrop_choice, parse_backdrops

        pairs, problems = parse_backdrops(cfg)
        cur = backdrop_choice(cfg)
    except Exception:
        return []
    rows = [("backdrop", f"tape background · {cur}", "leaf", "cycle:backdrop")]
    for name, b in pairs.items():
        same = b.talk == b.lab
        files = b.talk.name if same else f"talk {b.talk.name} · lab {b.lab.name}"
        tex = " · keeps skin texture" if b.keep_texture else ""
        rows.append((f"backdroprow:{name}",
                     f"  {name} · {files} · {b.fit} · {round(b.opacity * 100)}%{tex}",
                     _CAPTION, ""))
    for i, p in enumerate(problems):
        rows.append((f"backdropbad:{i}", f"  refused · {p}", _CAPTION, ""))
    if not pairs and not problems:
        rows.append(("backdrophint", "  on the face: Options → Tape background… (drop an image) · by hand: face_backdrops in config.json",
                     _CAPTION, ""))
    return rows


def _backdrop_choices(cfg: Any) -> tuple[tuple, str]:
    try:
        from xlii.serve_face.backdrops import backdrop_choice, parse_backdrops

        names = list(parse_backdrops(cfg)[0])
        cur = backdrop_choice(cfg)
    except Exception:
        return (), ""
    labels = {"off": "off", "skin": "skin (the theme's own)"}
    return tuple((v, labels.get(v, v)) for v in ("off", "skin", *names)), cur


def _set_backdrop(cfg: Any, choice: str) -> bool:
    """off → face_background false; skin or a pairing → on, and remembered."""
    if cfg is None:
        return False
    if choice == "off":
        cfg.face_background = False
        return True
    from xlii.serve_face.backdrops import parse_backdrops

    if choice != "skin" and choice not in parse_backdrops(cfg)[0]:
        return False
    cfg.face_background = True
    cfg.face_backdrop = choice
    return True


def _search_runs_on(cfg: Any) -> str:
    """The model xAI's server-side web / X search runs on."""
    if cfg is None:
        return "—"
    try:
        from xlii.server_tools import search_model

        model, fallback = search_model(cfg)
    except Exception:
        return "—"
    return f"{model} (fallback — orchestrator isn't a reasoning model)" if fallback else model


class FaceConfigPane:
    """Headless session-knobs list for the face side dock."""

    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="faceconfig")
        # (id, label, kind, verb)  kind=caption|leaf  verb=cycle:x|load|prefill:…
        self._rows: list[tuple[str, str, str, str]] = []
        self._sel: int = 0
        self._account: Optional[dict] = None
        self._spend_window: str = "today"
        self._wire_after: Optional[dict] = None
        self._posture_notice: str = ""
        self._posture_pending: dict[str, str] = {}
        self._posture_test_seq: int = 0
        self._posture_test_thread: Any = None
        self._on_async_update: Any = None
        if address is not None:
            self.mount(address)

    def pop_wire(self) -> Optional[dict]:
        ev = self._wire_after
        self._wire_after = None
        return ev

    def _ask_term_cwd_path(self) -> None:
        cfg = self._cfg()
        initial = str(getattr(cfg, "tui_terminal_cwd_path", "") or "") if cfg else ""
        self._wire_after = {
            "type": "claim_line",
            "prompt": "new terminal folder:",
            "initial": initial,
            "submit": "set_terminal_cwd_path",
        }

    @property
    def address(self) -> Address:
        return self._address

    def mount(self, address: "str | Address", *, select: Optional[str] = None) -> None:
        self._address = Address(scheme="faceconfig")
        self._reload()
        # a config card's button selects its own row (face-panels-modern F2)
        rid = str(select or "").removeprefix("faceconfig://").strip("/")
        if rid:
            for i, row in enumerate(self._rows):
                if row[0] == rid and row[2] != _CAPTION:
                    self._sel = i
                    break

    def _cfg(self):
        st = _state()
        if st is None:
            return None
        # Same object chrome_state reads — not agent.cfg if those ever diverge.
        return getattr(st, "cfg", None) or getattr(getattr(st, "agent", None), "cfg", None)

    def _session(self):
        st = _state()
        agent = getattr(st, "agent", None) if st else None
        return getattr(agent, "session", None) if agent else None

    def _reload(self) -> None:
        st = _state()
        agent = getattr(st, "agent", None) if st else None
        sess = getattr(agent, "session", None) if agent else None
        cfg = self._cfg()
        project = getattr(st, "project", None) if st else None

        tier = getattr(sess, "chat_tier", None) or "off"
        yolo = bool(getattr(sess, "yolo", False) or getattr(st, "yolo", False))
        retrieval = str(getattr(cfg, "retrieval_mode", None) or "hybrid")
        fabric = int(getattr(cfg, "fabric_pull_interval_s", 900) or 0)
        budget_on = bool(getattr(sess, "budget_note", None))
        persona = getattr(project, "bound_persona", None) or ""
        name = getattr(project, "name", "") or ""
        orch = chat = worker = "—"
        if cfg is not None:
            try:
                from xlii.brains import describe_model
                from xlii.config import DEFAULT_CHAT_MODEL

                # The configured value, and what an alias (latest) resolves to.
                base = getattr(cfg, "model", "") or ""
                orch_raw = getattr(cfg, "orchestrator_model", None) or base
                orch = describe_model(orch_raw) or "—"
                chat = describe_model(getattr(cfg, "chat_model", None) or DEFAULT_CHAT_MODEL) or "—"
                worker = describe_model(getattr(cfg, "worker_model", None) or orch_raw) or "—"
                from xlii.chat_backend import home_is_xai, home_model, home_workers_mode

                if not home_is_xai(cfg):
                    # 2026-10-25: a foreign home's turns answer on its own row's model —
                    # name it, and say which brain the workers take (home.workers)
                    home = home_model(cfg) or orch
                    orch = f"{home} (your home brain)"
                    worker = (f"{home} (home.workers = home)" if home_workers_mode(cfg) == "home"
                              else f"{worker} (the xAI pool — home.workers = pool)")
            except Exception:
                # The em-dash placeholders set above stand in for models that can't be read.
                pass
        profile = "custom"
        try:
            from xlii.model_profiles import effective_model_profiles, profile_matches_cfg

            if cfg is not None:
                for n in sorted(effective_model_profiles(cfg)):
                    if profile_matches_cfg(cfg, n):
                        profile = n
                        break
        except Exception:
            # profile stays "custom", which is the honest label when matching can't run.
            pass

        rows: list[tuple[str, str, str, str]] = []
        rows.append(("hdr:acct", "── account ──", _CAPTION, ""))
        snap = self._account
        if snap is None:
            rows.append(("acct", "xAI account · select to load", "leaf", "load"))
        elif snap.get("error"):
            rows.append(("acct", f"xAI account · {snap['error']}", "leaf", "load"))
        else:
            extra = f" · prepaid {snap['prepaid']}" if snap.get("prepaid") else ""
            rows.append((
                "acct",
                f"team · {snap.get('team', '—')} · tier {snap.get('tier', '—')}"
                f" · models {snap.get('models', '—')}",
                "leaf", "load",
            ))
            rows.append(("spend", f"credits · {snap.get('spend', '—')}{extra}",
                         "leaf", "prefill:/account"))
            rows.append(("akeys", f"keys · {snap.get('keys', '—')}",
                         "leaf", "prefill:/account keys"))

        rows.append(("hdr:models", "── models ──", _CAPTION, ""))
        rows.append(("orch", f"orchestrator · {orch}", "leaf", "prefill:/model --list"))
        rows.append(("chatm", f"chat · {_chat_runs_on(cfg, chat, tier)}",
                     "leaf", "prefill:/model --chat "))
        rows.append(("workerm", f"worker · {worker}", "leaf", "prefill:/model --worker "))
        rows.append(("profile", f"profile · {profile}", "leaf", "prefill:/model --profile "))
        rows.append(("searchm", f"web / X search · {_search_runs_on(cfg)}",
                     "leaf", "prefill:/model --list"))
        rows.extend(_posture_rows(cfg, getattr(self, "_posture_notice", ""), getattr(self, "_posture_pending", None)))
        rows.extend(_system_agent_rows(cfg))
        rows.extend(_ladder_rows(cfg))
        rows.extend(_tier_rows(cfg))
        rows.extend(_spend_rows(self._spend_window))

        rows.append(("hdr:session", "── session ──", _CAPTION, ""))
        rows.append(("tier", f"chat tier · {_tier_caption(cfg, tier)}", "leaf", "cycle:tier"))
        rows.append(("yolo", f"bash gate · {'yolo' if yolo else 'safe'}",
                     "leaf", "cycle:yolo"))
        rows.append(("retrieval", f"retrieval · {retrieval}", "leaf", "cycle:retrieval"))
        claim_confirm = bool(getattr(cfg, "claim_check_confirm", False)) if cfg is not None else False
        rows.append(("claimconfirm",
                     f"claim confirm · {'on' if claim_confirm else 'off'}"
                     f"{' (needs key)' if claim_confirm else ''}",
                     "leaf", "cycle:claimconfirm"))
        # proposals/mojo-operator-hand.md O1: Mojo's own bash + read tools at this desk
        hand_on = bool(getattr(cfg, "mojo_operator_hand", False)) if cfg is not None else False
        rows.append(("mojohand",
                     f"Mojo's hand · {'on — her own bash and read tools at this desk, every change asks' if hand_on else 'off'}",
                     "leaf", "cycle:mojohand"))
        # proposals/house-map.md M3: which judge leaves the routing hint
        try:
            from xlii.routing_check import choice_of, label_of

            judge = choice_of(cfg)
            rows.append(("routing", f"routing check · {label_of(judge) if judge else 'off'}",
                         "leaf", "cycle:routing"))
        except Exception:  # noqa: BLE001 — the row is a courtesy; the page stands
            pass
        fabric_s = "off" if fabric <= 0 else f"{fabric // 60}m"
        rows.append(("fabric", f"fabric pull · {fabric_s}", "leaf", "cycle:fabric"))
        rows.append(("budget", f"budget-awareness · {'on' if budget_on else 'off'}",
                     "leaf", "cycle:budget"))
        tool_iters = getattr(cfg, "max_tool_iterations", 20) if cfg is not None else 20
        chat_iters = getattr(cfg, "max_chat_tool_iterations", 8) if cfg is not None else 8
        worker_iters = getattr(cfg, "max_worker_iterations", 10) if cfg is not None else 10
        rows.append(("iters", f"tool iterations · {tool_iters}", "leaf", "cycle:iters"))
        rows.append(("chatiters", f"chat iterations · {chat_iters}",
                     "leaf", "cycle:chatiters"))
        rows.append(("workiters", f"worker iterations · {worker_iters}",
                     "leaf", "cycle:workiters"))

        from xlii.desk import pref_label

        editor = pref_label(str(getattr(cfg, "editor", "") or "") if cfg else "")
        image_ed = pref_label(str(getattr(cfg, "image_editor", "") or "") if cfg else "")
        browser = pref_label(str(getattr(cfg, "browser", "") or "") if cfg else "")
        term_pref = pref_label(str(getattr(cfg, "tui_terminal", "") or "") if cfg else "")
        skills_on = bool(getattr(cfg, "import_foreign_skills", True)) if cfg is not None else True
        rows.append(("hdr:desk", "── desk ──", _CAPTION, ""))
        rows.append(("editor", f"editor · {editor}", "leaf", "cycle:editor"))
        rows.append(("imged", f"image editor · {image_ed}", "leaf", "cycle:imged"))
        rows.append(("browser", f"os browser · {browser}", "leaf", "cycle:browser"))
        rows.append(("termpref", f"terminal · {term_pref}", "leaf", "cycle:termpref"))
        from xlii.desk import TERM_CWD_CUSTOM, term_cwd_label

        dest = term_cwd_label(cfg)
        rows.append(("termcwd", f"new terminal · {dest}", "leaf", "cycle:termcwd"))
        mode = ""
        if cfg is not None:
            from xlii.desk import normalize_term_cwd

            mode = normalize_term_cwd(getattr(cfg, "tui_terminal_cwd", ""))
        if mode == TERM_CWD_CUSTOM:
            raw_path = str(getattr(cfg, "tui_terminal_cwd_path", "") or "").strip()
            path_s = dest if raw_path else "click to set"
            rows.append(("termcwdpath", f"new terminal path · {path_s}",
                         "leaf", "termcwdpath"))
        rows.append(("skills", f"import foreign skills · {'on' if skills_on else 'off'}",
                     "leaf", "cycle:skills"))
        # on exit (2026-09-29): both off by default; forget DELETES Mojo's turns
        forget_on = bool(getattr(cfg, "face_forget_mojo_on_exit", False)) if cfg is not None else False
        clear_on = bool(getattr(cfg, "face_clear_tape_on_exit", False)) if cfg is not None else False
        # The face draws a <select> row with only the text BEFORE the first
        # " · " as its label — so each label is complete on its own.
        rows.append(("exitforget", f"forget mojo on exit · {'on' if forget_on else 'off'}",
                     "leaf", "cycle:exitforget"))
        rows.append(("exitclear", f"clear tape on exit · {'on' if clear_on else 'off'}",
                     "leaf", "cycle:exitclear"))
        snap = str(getattr(cfg, "face_snap_mode", "") or "") if cfg is not None else ""
        rows.append(("snapmode", f"mode after commands · {_SNAP_LABELS.get(snap, 'follow')}",
                     "leaf", "cycle:snapmode"))
        cc_min = int(getattr(cfg, "cc_followup_minutes", 15) or 0) if cfg is not None else 15
        rows.append(("ccfollow", f"cc follow-up after · {cc_min} min" if cc_min else "cc follow-up after · off",
                     "leaf", "cycle:ccfollow"))
        adm_min = _admin_idle_minutes(cfg)
        rows.append(("adminidle", f"admin auto-lock · {adm_min} min idle" if adm_min else "admin auto-lock · never",
                     "leaf", "cycle:adminidle"))
        side = str(getattr(cfg, "tui_panel_side", "") or "right").lower()
        if side not in ("left", "right"):
            side = "right"
        width_pct = int(getattr(cfg, "panel_width_pct", 0) or 0) if cfg is not None else 0
        width_s = "auto" if width_pct <= 0 else f"{width_pct}%"
        # ONE side on the face (owner, 2026-09-29: "we can't have both"): the
        # hub and any side-by-side pane go on the same edge. The TUI keeps its
        # own panel-side row (tui_panel_side) in its own Config pane.
        hub_side = str(getattr(cfg, "hub_side", "") or "left").lower()
        if hub_side not in ("left", "right"):
            hub_side = "left"
        rows.append(("hubside", f"hub + panel side · {hub_side}", "leaf", "cycle:hubside"))
        rows.extend(_backdrop_rows(cfg))
        strip_on = bool(getattr(cfg, "face_hub_strip", True)) if cfg is not None else True
        close_on = bool(getattr(cfg, "face_hub_close_on_select", False)) if cfg is not None else False
        rows.append(("hubstrip", f"hub icon strip · {'on' if strip_on else 'off'}", "leaf", "cycle:hubstrip"))
        agent_on = bool(getattr(cfg, "face_agent_strip", True)) if cfg is not None else True
        rows.append(("agentstrip", f"agent icon strip · {'on' if agent_on else 'off'}", "leaf", "cycle:agentstrip"))
        rows.append(("hubclose", f"hub close on select · {'on' if close_on else 'off'}", "leaf", "cycle:hubclose"))
        rows.append(("width", f"panel width · {width_s}", "leaf", "cycle:width"))
        from xlii.panes.home import hub_open_mode

        hub = hub_open_mode(st)
        where = "this panel" if hub == "this" else "other panel"
        rows.append(("hubopen", f"home hub opens · {where}", "leaf", "cycle:hubopen"))
        menubar_on = bool(getattr(cfg, "face_menubar", True)) if cfg is not None else True
        rows.append(("menubar", f"tui top menu · {'visible' if menubar_on else 'hidden'}",
                     "leaf", "cycle:menubar"))
        rows.extend(_report_rows(cfg))

        rows.append(("hdr:identity", "── identity ──", _CAPTION, ""))
        try:
            from xlii.persona import factory_persona_id

            mojo = factory_persona_id(cfg)
        except Exception:
            mojo = "mojo"
        rows.append(("mojo",
                     f"mojo · {mojo}  (mobile journal — /name to call it something else)",
                     "leaf", "prefill:/name "))
        # A leftover folder bind is NOT a persona. Code folders talk to mojo.
        if persona and persona != mojo:
            rows.append((
                "bind",
                f"folder bind · {persona} · click to drop (talk here is mojo)",
                "leaf", "cycle:unbind",
            ))
        rows.append(("project", f"project · {name or '—'}", "leaf", "prefill:/project "))
        from xlii.desk import resolve_terminal_cwd, compact_home_path

        here = compact_home_path(resolve_terminal_cwd(st, cfg)) or dest
        rows.append(("term", f"open terminal · {here}", "leaf", "term"))

        self._rows = rows
        if self._sel >= len(self._rows):
            self._sel = 0
        # Don't land on a caption
        while self._rows and self._rows[self._sel][2] == _CAPTION:
            self._sel = (self._sel + 1) % len(self._rows)
            if self._sel == 0:
                break

    def render(self) -> Rendered:
        self._reload()
        out = []
        for i, (rid, label, kind, verb) in enumerate(self._rows):
            choices, value = self._choices_for(verb)
            out.append(RenderedRow(
                text=label,
                address=f"faceconfig://{rid}",
                kind=kind,
                selected=(i == self._sel and kind != _CAPTION),
                tone="knob" if verb.startswith("cycle:") or verb == "termcwdpath" else "",
                choices=choices,
                value=value,
            ))
        return Rendered(
            title="config:// — account · models · knobs",
            rows=tuple(out),
            empty=not out,
            form=self._sections(),
        )

    def _sections(self) -> Optional[dict]:
        """The face's config page as sections (``config_form``,
        face-panels-modern F2). The TUI ignores ``Rendered.form`` and keeps
        the rows; a page that fails to build leaves the face on the rows."""
        try:
            from xlii.config_form import form_spec, rows_from_pane

            rows = rows_from_pane(self)
            return form_spec(rows) if rows else None
        except Exception:  # noqa: BLE001 — the rows still paint
            return None

    def selection(self) -> Selection:
        if not self._rows:
            return Selection(node=None)
        rid, label, kind, verb = self._rows[self._sel]
        return Selection(node=Node(
            address=f"faceconfig://{rid}",
            name=label,
            kind=kind,
            extra={"verb": verb},
        ))

    def actions(self) -> "list[Action]":
        if not self._rows:
            return []
        _rid, _label, kind, verb = self._rows[self._sel]
        if kind == _CAPTION or not verb:
            return []
        if verb.startswith("cycle:"):
            return [Action("apply", "Cycle", Outcome(PREFILL, "faceconfig://", text=""))]
        if verb.startswith("confirm:posture:"):
            return [Action("apply", "Designate", Outcome(PREFILL, "faceconfig://", text=""))]
        if verb == "load":
            return [Action("apply", "Load account", Outcome(PREFILL, "faceconfig://", text=""))]
        if verb == "term":
            return [Action("apply", "Open terminal", Outcome(PREFILL, "faceconfig://", text=""))]
        if verb == "termcwdpath":
            return [Action("apply", "Set folder", Outcome(PREFILL, "faceconfig://", text=""))]
        if verb.startswith("prefill:"):
            seed = verb.split(":", 1)[1]
            return [Action(
                "seed",
                "Seed into input",
                Outcome(PREFILL, f"faceconfig://{_rid}", text=seed),
            )]
        return []

    def apply_value(self, address: str, value: str) -> bool:
        """Face ``<select>``: set this knob to *value* (no cycle)."""
        rid = str(address or "").rstrip("/").rsplit("/", 1)[-1]
        for row in self._rows:
            if row[0] != rid:
                continue
            verb = row[3]
            if verb.startswith("cycle:"):
                self._set(verb.split(":", 1)[1], value)
                return True
            return False
        return False

    def apply_selection(self) -> bool:
        """Cycle / load / terminal — used by FaceDeck instead of a fake prefill."""
        if not self._rows:
            return False
        verb = self._rows[self._sel][3]
        if verb.startswith("cycle:"):
            self._cycle(verb.split(":", 1)[1])
            return True
        if verb.startswith("confirm:posture:"):
            key = verb.split(":", 2)[2]
            if key in self._posture_pending:
                val = self._posture_pending.pop(key)
                self._set(f"posture:{key}", val)
            return True
        if verb == "load":
            self._load_account()
            return True
        if verb == "term":
            from xlii.desk import resolve_terminal_cwd
            from xlii.interactive import launch_in_external_terminal

            st = _state()
            cfg = self._cfg()
            cwd = resolve_terminal_cwd(st, cfg)
            pref = str(getattr(cfg, "tui_terminal", "") or "") if cfg else ""
            launch_in_external_terminal(cwd, run="", preferred=pref)
            return True
        if verb == "termcwdpath":
            self._ask_term_cwd_path()
            return True
        return False

    def handle(self, key: str) -> bool:
        if not self._rows:
            return False
        if key == "enter":
            return self.apply_selection()
        if key == "down":
            self._sel = min(self._sel + 1, len(self._rows) - 1)
            while self._sel < len(self._rows) - 1 and self._rows[self._sel][2] == _CAPTION:
                self._sel += 1
            return True
        if key == "up":
            self._sel = max(self._sel - 1, 0)
            while self._sel > 0 and self._rows[self._sel][2] == _CAPTION:
                self._sel -= 1
            return True
        return False

    def select_index(self, index: int) -> bool:
        # index is among non-caption rows (FaceDeck maps that way)
        leaves = [i for i, r in enumerate(self._rows) if r[2] != _CAPTION]
        if 0 <= index < len(leaves):
            self._sel = leaves[index]
            return True
        return False

    def _load_account(self) -> None:
        try:
            from xlii.cmds.account import account_snapshot

            self._account = account_snapshot()
        except Exception as e:
            self._account = {"error": f"{type(e).__name__}"}

    def _start_posture_test(self, cfg: Any, provider: str, *, prefix: str = "") -> None:
        """Run ``brain_test.test_designation`` off the face's thread (C a):
        the designation is already saved, the note row shows ``testing …`` at
        once, and when the probe finishes the pane refreshes with the result
        line (never undoing the designation on failure). Under DARK or paranoid,
        no probe runs and the note row says so immediately."""
        import copy
        import threading

        from xlii import brain_posture as bp
        from xlii.power import house_is_dark

        self._posture_test_seq = getattr(self, "_posture_test_seq", 0) + 1
        seq = self._posture_test_seq
        if house_is_dark():
            line = "not tested: the house is DARK"
            self._posture_notice = f"{prefix} · {line}" if prefix else line
            self._posture_test_thread = None
            return
        if bp.brain_posture() == bp.PARANOID:
            line = "not tested: the house is paranoid; the daily brain test asks it once paranoid is off"
            self._posture_notice = f"{prefix} · {line}" if prefix else line
            self._posture_test_thread = None
            return
        waiting = f"testing {provider}…"
        self._posture_notice = f"{prefix} · {waiting}" if prefix else waiting
        cfg_copy = copy.deepcopy(cfg)

        def _probe() -> None:
            from xlii import brain_test as bt

            try:
                line = bt.test_designation(cfg_copy, provider)
            except Exception as e:  # noqa: BLE001 — never crash background thread
                line = f"tested: {bt.classify(e)[0]} ({type(e).__name__})"
            if getattr(self, "_posture_test_seq", 0) != seq:
                return
            self._posture_notice = f"{prefix} · {line}" if prefix else line
            cb = getattr(self, "_on_async_update", None)
            if callable(cb):
                try:
                    cb()
                except Exception:  # noqa: BLE001 — closed socket is fine
                    pass

        t = threading.Thread(target=_probe, name=f"posture-test-{provider}", daemon=True)
        self._posture_test_thread = t
        t.start()

    def _save_cfg(self) -> None:
        save = getattr(self._cfg(), "save", None)
        if callable(save):
            try:
                save()
            except Exception:
                # The change already applied to the live cfg; only persisting it is lost.
                pass

    def _choices_for(self, verb: str) -> tuple[tuple, str]:
        """``((value, label), …), current`` for Face ``<select>``. Empty = click."""
        if not verb.startswith("cycle:"):
            return (), ""
        name = verb.split(":", 1)[1]
        if name == "unbind":
            return (), ""
        if name == "sysbrain" or name.startswith("seatbrain:"):
            return _brain_choices(self._cfg(), name)
        if name.startswith("seatlive:"):
            return _live_choices(name)
        if name == "backdrop":
            return _backdrop_choices(self._cfg())
        if name.startswith("report:"):
            return _report_choices(self._cfg(), name)
        if name.startswith("posture:"):
            return _posture_choices(self._cfg(), name)
        if name == "spendwin":
            return tuple((w, w) for w in _SPEND_WINDOWS), self._spend_window
        if name == "routing":
            from xlii.routing_check import choice_of, options

            return tuple(options()), (choice_of(self._cfg()) or "off")
        sess = self._session()
        cfg = self._cfg()
        st = _state()

        def pairs(ring, cur, labels=None) -> tuple[tuple, str]:
            cur_s = "" if cur is None else str(cur)
            opts = []
            seen = set()
            for x in ring:
                v = str(x)
                if v in seen:
                    continue
                seen.add(v)
                lab = labels.get(x, v) if labels else v
                opts.append((v, lab))
            if cur_s and cur_s not in seen:
                opts.insert(0, (cur_s, cur_s))
            return tuple(opts), cur_s

        if name == "tier":
            cur = getattr(sess, "chat_tier", None) or "off"
            return pairs(_tier_ring(cfg), cur)
        if name == "yolo":
            on = bool(getattr(sess, "yolo", False) or getattr(st, "yolo", False))
            return (("safe", "safe"), ("yolo", "yolo")), ("yolo" if on else "safe")
        if name == "retrieval":
            cur = str(getattr(cfg, "retrieval_mode", None) or "hybrid") if cfg else "hybrid"
            return pairs(_RETRIEVAL_RING, cur)
        if name == "fabric":
            cur = int(getattr(cfg, "fabric_pull_interval_s", 900) or 0) if cfg else 900
            labels = {0: "off", 300: "5m", 900: "15m", 1800: "30m", 3600: "60m"}
            return pairs(_FABRIC_RING, cur, labels)
        if name == "budget":
            on = bool(getattr(sess, "budget_note", None))
            return (("off", "off"), ("on", "on")), ("on" if on else "off")
        if name == "iters":
            from xlii.desk import TOOL_ITER_RING

            cur = getattr(cfg, "max_tool_iterations", 20) if cfg is not None else 20
            return pairs(TOOL_ITER_RING, cur)
        if name == "chatiters":
            from xlii.desk import CHAT_ITER_RING

            cur = getattr(cfg, "max_chat_tool_iterations", 8) if cfg is not None else 8
            return pairs(CHAT_ITER_RING, cur)
        if name == "workiters":
            from xlii.desk import WORKER_ITER_RING

            cur = getattr(cfg, "max_worker_iterations", 10) if cfg is not None else 10
            return pairs(WORKER_ITER_RING, cur)
        if name in ("editor", "imged", "browser", "termpref"):
            from xlii.desk import (
                BROWSER_CANDIDATES,
                EDITOR_CANDIDATES,
                IMAGE_EDITOR_CANDIDATES,
                TERMINAL_CANDIDATES,
                installed,
            )

            field = {
                "editor": ("editor", EDITOR_CANDIDATES),
                "imged": ("image_editor", IMAGE_EDITOR_CANDIDATES),
                "browser": ("browser", BROWSER_CANDIDATES),
                "termpref": ("tui_terminal", TERMINAL_CANDIDATES),
            }[name]
            cur = str(getattr(cfg, field[0], "") or "") if cfg else ""
            ring = [""] + installed(field[1])
            labels = {"": "auto"}
            return pairs(ring, cur, labels)
        if name == "termcwd":
            from xlii.desk import TERM_CWD_LABELS, TERM_CWD_RING, normalize_term_cwd

            cur = normalize_term_cwd(getattr(cfg, "tui_terminal_cwd", "") if cfg else "")
            return pairs(TERM_CWD_RING, cur, TERM_CWD_LABELS)
        if name == "skills":
            on = bool(getattr(cfg, "import_foreign_skills", True)) if cfg is not None else True
            return (("on", "on"), ("off", "off")), ("on" if on else "off")
        if name in _BOOL_ROWS:
            field, default = _BOOL_ROWS[name]
            on = bool(getattr(cfg, field, default)) if cfg is not None else default
            return (("off", "off"), ("on", "on")), ("on" if on else "off")
        if name == "snapmode":
            cur = str(getattr(cfg, "face_snap_mode", "") or "") if cfg is not None else ""
            return tuple((k or "follow", v) for k, v in _SNAP_LABELS.items()), (cur or "follow")
        if name == "ccfollow":
            from xlii.cc_watch import FOLLOWUP_RING

            cur = int(getattr(cfg, "cc_followup_minutes", 15) or 0) if cfg is not None else 15
            ring = tuple(sorted(set(FOLLOWUP_RING) | {cur}))
            return tuple((str(m), f"{m} min" if m else "off") for m in ring), str(cur)
        if name == "adminidle":
            from xlii.admin_lock import IDLE_RING

            cur = _admin_idle_minutes(cfg)
            ring = tuple(sorted(set(IDLE_RING) | {cur}))
            return tuple((str(m), f"{m} min idle" if m else "never") for m in ring), str(cur)
        if name == "side":
            cur = str(getattr(cfg, "tui_panel_side", "") or "right").lower() if cfg else "right"
            if cur not in ("left", "right"):
                cur = "right"
            return (("right", "right"), ("left", "left")), cur
        if name == "hubside":
            cur = str(getattr(cfg, "hub_side", "") or "left").lower() if cfg else "left"
            if cur not in ("left", "right"):
                cur = "left"
            return (("left", "left"), ("right", "right")), cur
        if name == "width":
            from xlii.desk import PANEL_WIDTH_RING

            cur = int(getattr(cfg, "panel_width_pct", 0) or 0) if cfg is not None else 0
            labels = {0: "auto", 25: "25%", 33: "33%", 50: "50%", 60: "60%", 70: "70%"}
            return pairs(PANEL_WIDTH_RING, cur, labels)
        if name == "hubopen":
            from xlii.panes.home import HUB_OPEN_OTHER, HUB_OPEN_THIS, hub_open_mode

            cur = hub_open_mode(st)
            labels = {HUB_OPEN_THIS: "this panel", HUB_OPEN_OTHER: "other panel"}
            return pairs((HUB_OPEN_THIS, HUB_OPEN_OTHER), cur, labels)
        if name == "menubar":
            cfg = self._cfg()
            cur = "visible" if (cfg is None or getattr(cfg, "face_menubar", True)) else "hidden"
            return pairs(("visible", "hidden"), cur, {"visible": "visible", "hidden": "hidden"})
        return (), ""

    def _set(self, name: str, value: str) -> None:
        """Set a cycle knob to an explicit value (Face dropdown)."""
        st = _state()
        sess = self._session()
        cfg = self._cfg()
        raw = str(value or "")
        if name.startswith("report:"):
            if _set_report(cfg, name, raw):
                self._save_cfg()
        elif name.startswith("posture:"):
            import copy

            key = name.split(":", 1)[1]
            self._posture_pending.pop(key, None)
            pcfg = _posture_cfg(cfg)
            prev_block = copy.deepcopy(getattr(pcfg, "brain_posture", {}) or {}) if pcfg is not None else {}
            changed, notice, tested_provider, audit_msg = _set_posture_knob(pcfg, name, raw)
            self._posture_notice = notice
            if changed:
                save = getattr(pcfg, "save", None)
                if callable(save):
                    try:
                        save()
                    except Exception as e:  # noqa: BLE001 — failed save must not audit, rebind, or test
                        try:
                            pcfg.brain_posture = prev_block
                        except Exception:  # noqa: BLE001
                            pass
                        reason = str(e).strip() or type(e).__name__
                        self._posture_notice = f"not saved: {reason}"
                        return
                if audit_msg:
                    from xlii.power import audit

                    audit("face", audit_msg)
                if cfg is not None and cfg is not pcfg:
                    adopt = getattr(cfg, "adopt_from", None)
                    if callable(adopt):
                        adopt(pcfg, ("brain_posture",))
                    else:
                        cfg.brain_posture = copy.deepcopy(getattr(pcfg, "brain_posture", {}))
                rebind_err = _rebind_posture_live(st, cfg or pcfg)
                if tested_provider:
                    self._start_posture_test(pcfg, tested_provider, prefix=rebind_err)
                else:
                    self._posture_notice = rebind_err or notice
        elif name == "backdrop":
            if _set_backdrop(cfg, raw.strip().lower()):
                self._save_cfg()
        elif name == "spendwin":
            if raw in _SPEND_WINDOWS:
                self._spend_window = raw
        elif name == "sysbrain" or name.startswith("seatbrain:"):
            _set_brain(cfg, name, raw.strip())
            if name == "sysbrain":
                self._save_cfg()
        elif name.startswith("seatlive:"):
            _set_live(name, raw)
        elif name == "tier" and sess is not None:
            nxt = raw.strip().lower() or "off"
            if nxt not in _tier_ring(cfg):
                return
            sess.chat_tier = None if nxt == "off" else nxt
            from xlii.repl_cmds.code import _persist_chat_tier

            _persist_chat_tier(cfg, sess.chat_tier)
        elif name == "yolo" and st is not None:
            on = raw.strip().lower() in ("yolo", "on", "1", "true")
            if sess is not None and hasattr(sess, "yolo"):
                sess.yolo = on
            try:
                st.yolo = on
            except Exception:
                # The session flag above already carries the toggle; this state mirror is a convenience.
                pass
        elif name == "retrieval" and cfg is not None:
            if raw in _RETRIEVAL_RING:
                cfg.retrieval_mode = raw
                self._save_cfg()
        elif name == "routing" and cfg is not None:
            from xlii.routing_check import set_choice

            if set_choice(cfg, raw):
                self._save_cfg()
        elif name == "fabric" and cfg is not None:
            try:
                n = int(raw)
            except ValueError:
                return
            if n in _FABRIC_RING:
                cfg.fabric_pull_interval_s = n
                self._save_cfg()
        elif name == "budget":
            if sess is None:
                return
            want = raw.strip().lower() in ("on", "1", "true")
            have = bool(getattr(sess, "budget_note", None))
            if want == have:
                return
            self._cycle("budget")
        elif name in ("iters", "chatiters", "workiters") and cfg is not None:
            from xlii.desk import CHAT_ITER_RING, TOOL_ITER_RING, WORKER_ITER_RING

            field, ring = {
                "iters": ("max_tool_iterations", TOOL_ITER_RING),
                "chatiters": ("max_chat_tool_iterations", CHAT_ITER_RING),
                "workiters": ("max_worker_iterations", WORKER_ITER_RING),
            }[name]
            try:
                n = int(raw)
            except ValueError:
                return
            if n in ring:
                setattr(cfg, field, n)
                self._save_cfg()
        elif name in ("editor", "imged", "browser", "termpref") and cfg is not None:
            field = {
                "editor": "editor",
                "imged": "image_editor",
                "browser": "browser",
                "termpref": "tui_terminal",
            }[name]
            setattr(cfg, field, "" if raw in ("", "auto") else raw)
            self._save_cfg()
        elif name == "termcwd" and cfg is not None:
            from xlii.desk import TERM_CWD_CUSTOM, TERM_CWD_RING

            if raw not in TERM_CWD_RING:
                return
            cfg.tui_terminal_cwd = raw
            self._save_cfg()
            if raw == TERM_CWD_CUSTOM and not str(
                getattr(cfg, "tui_terminal_cwd_path", "") or ""
            ).strip():
                self._ask_term_cwd_path()
        elif name == "skills" and cfg is not None:
            cfg.import_foreign_skills = raw.strip().lower() not in ("off", "0", "false")
            self._save_cfg()
        elif name in _BOOL_ROWS and cfg is not None:
            setattr(cfg, _BOOL_ROWS[name][0], raw.strip().lower() in ("on", "1", "true"))
            self._save_cfg()
        elif name == "snapmode" and cfg is not None:
            v = str(raw).strip().lower()
            cfg.face_snap_mode = v if v in ("chat", "code") else ""
            self._save_cfg()
        elif name == "ccfollow" and cfg is not None:
            try:
                cfg.cc_followup_minutes = max(0, int(str(raw).strip() or "0"))
            except ValueError:
                return
            self._save_cfg()
        elif name == "adminidle" and cfg is not None:
            try:
                cfg.admin_idle_minutes = max(0, int(str(raw).strip() or "0"))
            except ValueError:
                return
            self._save_cfg()
        elif name == "side" and cfg is not None:
            if raw in ("left", "right"):
                cfg.tui_panel_side = raw
                self._save_cfg()
        elif name == "hubside" and cfg is not None:
            if raw in ("left", "right"):
                cfg.hub_side = raw
                self._save_cfg()
        elif name == "width" and cfg is not None:
            from xlii.desk import PANEL_WIDTH_RING

            try:
                n = int(raw)
            except ValueError:
                return
            if n in PANEL_WIDTH_RING:
                cfg.panel_width_pct = n
                self._save_cfg()
        elif name == "hubopen":
            from xlii.panes.home import HUB_OPEN_OTHER, HUB_OPEN_THIS, hub_open_mode

            if raw not in (HUB_OPEN_THIS, HUB_OPEN_OTHER):
                return
            if hub_open_mode(st) != raw:
                self._cycle("hubopen")
        elif name == "menubar":
            cfg = self._cfg()
            if raw not in ("visible", "hidden") or cfg is None:
                return
            if bool(getattr(cfg, "face_menubar", True)) != (raw == "visible"):
                self._cycle("menubar")
        elif name == "unbind":
            self._cycle("unbind")

    def _cycle_int(self, field: str, ring: tuple) -> None:
        cfg = self._cfg()
        if cfg is None:
            return
        cur = int(getattr(cfg, field, ring[0]) or ring[0])
        setattr(cfg, field, _next(ring, cur))
        self._save_cfg()

    def _cycle_desk(self, field: str, candidates: tuple) -> None:
        from xlii.desk import cycle_pref, installed

        cfg = self._cfg()
        if cfg is None:
            return
        cur = str(getattr(cfg, field, "") or "")
        setattr(cfg, field, cycle_pref(cur, installed(candidates)))
        self._save_cfg()

    def _cycle(self, name: str) -> None:
        st = _state()
        sess = self._session()
        cfg = self._cfg()
        if name.startswith("report:"):
            choices, cur = _report_choices(cfg, name)
            ring = tuple(v for v, _ in choices)
            if ring and _set_report(cfg, name, _next(ring, cur)):
                self._save_cfg()
        elif name.startswith("posture:"):
            key = name.split(":", 1)[1]
            pcfg = _posture_cfg(cfg)
            choices, cur = _posture_choices(pcfg, name)
            ring = tuple(v for v, _ in choices)
            if key == "one_strict":
                if ring:
                    self._set(name, _next(ring, cur))
            elif ring:
                # C(c): terminal Enter cycles a pending choice without writing
                # config or auditing; a "designate <p> as <pos>" confirm row
                # directly beneath does the work once when entered.
                step = self._posture_pending.get(key, cur)
                passed: list[str] = []
                chosen = None
                for _ in ring:
                    step = _next(ring, step)
                    if _can_designate(pcfg, step):
                        chosen = step
                        break
                    passed.append(step)
                if chosen is not None:
                    if chosen == cur:
                        self._posture_pending.pop(key, None)
                    else:
                        self._posture_pending[key] = chosen
                    if passed:
                        self._posture_notice = "passed over (cannot be designated): " + ", ".join(passed)
                    else:
                        self._posture_notice = ""
        elif name == "backdrop":
            choices, cur = _backdrop_choices(cfg)
            ring = tuple(v for v, _ in choices)
            if ring and _set_backdrop(cfg, _next(ring, cur)):
                self._save_cfg()
        elif name == "spendwin":
            self._spend_window = _next(_SPEND_WINDOWS, self._spend_window)
        elif name == "sysbrain" or name.startswith("seatbrain:"):
            choices, cur = _brain_choices(cfg, name)
            ring = tuple(v for v, _ in choices)
            if ring:
                self._set(name, _next(ring, cur))
        elif name.startswith("seatlive:"):
            _choices, cur = _live_choices(name)
            self._set(name, "off" if cur == "on" else "on")
        elif name == "tier" and sess is not None:
            cur = getattr(sess, "chat_tier", None) or "off"
            nxt = _next(_tier_ring(cfg), cur)
            sess.chat_tier = None if nxt == "off" else nxt
            from xlii.repl_cmds.code import _persist_chat_tier

            _persist_chat_tier(cfg, sess.chat_tier)
        elif name == "yolo" and st is not None:
            on = not bool(getattr(sess, "yolo", False) or getattr(st, "yolo", False))
            if sess is not None and hasattr(sess, "yolo"):
                sess.yolo = on
            try:
                st.yolo = on
            except Exception:
                # As in the toggle path: the session flag above already carries it.
                pass
        elif name == "retrieval" and cfg is not None:
            cur = str(getattr(cfg, "retrieval_mode", None) or "hybrid")
            cfg.retrieval_mode = _next(_RETRIEVAL_RING, cur)
            self._save_cfg()
        elif name == "claimconfirm" and cfg is not None:
            cfg.claim_check_confirm = not bool(
                getattr(cfg, "claim_check_confirm", False))
            self._save_cfg()
        elif name == "mojohand" and cfg is not None:
            cfg.mojo_operator_hand = not bool(getattr(cfg, "mojo_operator_hand", False))
            self._save_cfg()
        elif name == "routing" and cfg is not None:
            from xlii.routing_check import choice_of, options, set_choice

            ring = tuple(k for k, _ in options())
            if set_choice(cfg, _next(ring, choice_of(cfg) or "off")):
                self._save_cfg()
        elif name == "fabric" and cfg is not None:
            cur = int(getattr(cfg, "fabric_pull_interval_s", 900) or 0)
            cfg.fabric_pull_interval_s = _next(_FABRIC_RING, cur)
            self._save_cfg()
        elif name == "iters":
            from xlii.desk import TOOL_ITER_RING

            self._cycle_int("max_tool_iterations", TOOL_ITER_RING)
        elif name == "chatiters":
            from xlii.desk import CHAT_ITER_RING

            self._cycle_int("max_chat_tool_iterations", CHAT_ITER_RING)
        elif name == "workiters":
            from xlii.desk import WORKER_ITER_RING

            self._cycle_int("max_worker_iterations", WORKER_ITER_RING)
        elif name == "editor":
            from xlii.desk import EDITOR_CANDIDATES

            self._cycle_desk("editor", EDITOR_CANDIDATES)
        elif name == "imged":
            from xlii.desk import IMAGE_EDITOR_CANDIDATES

            self._cycle_desk("image_editor", IMAGE_EDITOR_CANDIDATES)
        elif name == "browser":
            from xlii.desk import BROWSER_CANDIDATES

            self._cycle_desk("browser", BROWSER_CANDIDATES)
        elif name == "termpref":
            from xlii.desk import TERMINAL_CANDIDATES

            self._cycle_desk("tui_terminal", TERMINAL_CANDIDATES)
        elif name == "termcwd" and cfg is not None:
            from xlii.desk import TERM_CWD_CUSTOM, cycle_term_cwd

            nxt = cycle_term_cwd(cfg)
            self._save_cfg()
            if nxt == TERM_CWD_CUSTOM and not str(
                getattr(cfg, "tui_terminal_cwd_path", "") or ""
            ).strip():
                self._ask_term_cwd_path()
        elif name == "skills" and cfg is not None:
            cfg.import_foreign_skills = not bool(getattr(cfg, "import_foreign_skills", True))
            self._save_cfg()
        elif name in _BOOL_ROWS and cfg is not None:
            field, default = _BOOL_ROWS[name]
            setattr(cfg, field, not bool(getattr(cfg, field, default)))
            self._save_cfg()
        elif name == "snapmode" and cfg is not None:
            ring = list(_SNAP_LABELS)
            cur = str(getattr(cfg, "face_snap_mode", "") or "")
            cfg.face_snap_mode = ring[(ring.index(cur) + 1) % len(ring)] if cur in ring else ""
            self._save_cfg()
        elif name == "ccfollow":
            from xlii.cc_watch import FOLLOWUP_RING

            self._cycle_int("cc_followup_minutes", FOLLOWUP_RING)
        elif name == "adminidle" and cfg is not None:
            from xlii.admin_lock import IDLE_RING

            cfg.admin_idle_minutes = _next(IDLE_RING, _admin_idle_minutes(cfg))
            self._save_cfg()
        elif name == "side" and cfg is not None:
            cur = str(getattr(cfg, "tui_panel_side", "") or "right").lower()
            cfg.tui_panel_side = "left" if cur != "left" else "right"
            self._save_cfg()
        elif name == "hubside" and cfg is not None:
            cur = str(getattr(cfg, "hub_side", "") or "left").lower()
            cfg.hub_side = "right" if cur != "right" else "left"
            self._save_cfg()
        elif name == "width":
            from xlii.desk import PANEL_WIDTH_RING

            self._cycle_int("panel_width_pct", PANEL_WIDTH_RING)
        elif name == "hubopen":
            from xlii.panes.home import cycle_hub_open

            cycle_hub_open(st)
        elif name == "menubar" and cfg is not None:
            # panel-hub H3: the way back once the top menu is hidden (the hub
            # lists this pane; the hub can't be hidden). The TUI applies it live
            # through the one-shot hook the app leaves on session state.
            cfg.face_menubar = not bool(getattr(cfg, "face_menubar", True))
            self._save_cfg()
            hook = getattr(st, "_apply_face_menubar", None) if st is not None else None
            if callable(hook):
                try:
                    hook(cfg.face_menubar)
                except Exception:
                    pass  # the live-bar hook belongs to the TUI app; a failed repaint leaves the saved pref in force
        elif name == "unbind":
            proj = getattr(st, "project", None) if st is not None else None
            if proj is not None and getattr(proj, "bound_persona", None):
                proj.bound_persona = None
                save = getattr(proj, "save", None)
                if callable(save):
                    try:
                        save()
                    except Exception:
                        # The project change already applied in memory; only persisting it is lost.
                        pass
        elif name == "budget":
            if sess is None:
                return
            if getattr(sess, "budget_note", None):
                sess.budget_note = None
                return
            try:
                from xlii.cmds.account import budget_note
                from xlii.config import GlobalConfig
                from xlii import xai_mgmt as mgmt

                g = GlobalConfig.load()
                if not g.management_api_key:
                    return
                tid = mgmt.resolve_active_team(g.management_api_key, getattr(g, "team_id", None))
                if tid:
                    sess.budget_note = budget_note(g.management_api_key, tid)
            except Exception:
                # The budget note is decorative: a missing management key, an
                # unreachable API, or a team-lookup miss leaves it unset.
                pass
