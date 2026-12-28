"""The request line's four hands (proposals/radio.md R4, decision 7).

A request from the radio's phone page runs dj with these and nothing else.
Each is one of the radio card's own verbs, run here in the process:
``find`` searches the library, ``play`` switches the music now, ``queue``
adds something after, ``next`` skips, ``now`` says what is on. The desk is the station's own (its state
file names it), so dj's setlists are the ones the station sees.

With the radio off, ``play`` turns it on with what was asked for (owner
2026-12-08: an ask from the phone's dj widget is the only request that can
arrive then — the page's own line is served by the station). A hand the card
refused says that nothing changed, so dj's line cannot be "playing".
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from xlii.tool_context import ToolContext, ToolResult


def _desk(ctx: ToolContext) -> str:
    from xlii import radio

    st = radio.read_state()
    if st is not None and st.get("desk"):
        return str(st["desk"])
    from xlii.instruments import instrument_desk_root

    return instrument_desk_root(getattr(ctx, "project", None))


def _run(verb: str, ctx: ToolContext, **args: Any) -> ToolResult:
    from xlii.instrument_scripts import Refusal
    from xlii.instrument_scripts import radio as card

    fn = {"find": card.v_find, "play": card.v_play, "queue": card.v_queue, "next": card.v_next,
          "now": card.v_now}[verb]
    try:
        return ToolResult(str(fn(SimpleNamespace(desk=_desk(ctx), **args))))
    except card.NoAnswer as e:
        return _no_answer(verb, e)
    except Refusal as e:
        return _refused(verb, e)


def _refused(verb: str, why: Any) -> ToolResult:
    """The card said no. dj answered "Playing …" after two of these (live
    2026-12-08), so the result says what that means for its line."""
    return ToolResult(f"radio {verb} REFUSED: {why}. Nothing changed and nothing new is playing — "
                      "your line says the radio could not do it and why, never that it is playing.", is_error=True)


def _no_answer(verb: str, why: Any) -> ToolResult:
    """The station was asked and has not answered yet: it may still do it
    (Pearl Jam came on 28 s after such a play, live 2026-12-09), so this is
    neither "playing" nor "nothing changed"."""
    return ToolResult(f"radio {verb}: {why}. Call radio_now once: your line says what radio_now shows is on — "
                      "not that the request is playing unless it shows that, and not that nothing changed.",
                      is_error=True)


def _start(ctx: ToolContext, item: str, shuffle: bool) -> ToolResult:
    """The radio is off and the request is to play *item*: the station comes
    on with it. A setlist or a folder starts as ``start`` takes it; a track
    starts the station on its folder and is switched to at once, so what
    plays is what ``play`` would have put on."""
    from xlii.instrument_scripts import Refusal
    from xlii.instrument_scripts import radio as card

    from xlii import radio

    desk = _desk(ctx)
    p = radio.item_path(item, desk)      # as play reads it: the desk's own, else below a music root find knows
    track = p.is_file() and p.suffix.lower() not in (".m3u", ".m3u8")
    if track:
        ok_air, air_why = radio.path_on_air(p)
        if not ok_air:
            return _refused("play", air_why)
    ns = SimpleNamespace(desk=desk, list="", folder="", shuffle="yes" if shuffle and not track else "",
                         port="", talk="")
    if track:
        ns.folder = str(p.parent)
    elif p.is_dir():
        ns.folder = str(p)
    else:
        ns.list = item
    try:
        said = str(card.v_start(ns))
        if track:
            said = str(card.v_play(SimpleNamespace(desk=desk, item=str(p), shuffle="")))
    except card.NoAnswer as e:
        return _no_answer("play", e)
    except Refusal as e:
        return _refused("play", e)
    return ToolResult(f"the radio was off — it is on the air now, started for this request. {said}")


def t_radio_find(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    query = str(args.get("query") or "").strip()
    if not query:
        return ToolResult("radio_find: query is the words to look for", is_error=True)
    return _run("find", ctx, query=query)


def t_radio_play(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    item = str(args.get("item") or "").strip()
    if not item:
        return ToolResult("radio_play: item is a path radio_find answered, or a setlist name", is_error=True)
    from xlii import radio

    if radio.read_state() is None:
        return _start(ctx, item, args.get("shuffle") is True)
    return _run("play", ctx, item=item, shuffle="yes" if args.get("shuffle") is True else "")


def t_radio_queue(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    item = str(args.get("item") or "").strip()
    if not item:
        return ToolResult("radio_queue: item is a path radio_find answered, or a setlist name", is_error=True)
    from xlii import radio

    if radio.read_state() is None:
        return _refused("queue", "the radio is off, so there is nothing to add after — radio_play with this "
                                 "item turns it on")
    return _run("queue", ctx, item=item)


def t_radio_next(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    del args
    return _run("next", ctx)


def t_radio_now(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    del args
    return _run("now", ctx)


def t_interlude_lookup(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Read-only music-trivia lookup for the narrow ``interlude`` palette.

    Strictly limited to :data:`xlii.radio_interlude.INTERLUDE_CARDS` and GET
    actions — never touches disk, shell, or station controls. Output is fenced
    as untrusted data."""
    del ctx
    from xlii import plugin as plugin_mod
    from xlii.plugin_call import invoke_action
    from xlii.plugin_manifest import EFFECT_READ_ONLY, parse_manifest
    from xlii.radio_interlude import INTERLUDE_CARDS
    from xlii.seat_caps import fence_untrusted

    card = str(args.get("card") or "").strip().lower()
    action = str(args.get("action") or "").strip()
    params = args.get("params") if isinstance(args.get("params"), dict) else {}
    if card not in INTERLUDE_CARDS:
        return ToolResult(
            f"interlude_lookup REFUSED: card {card!r} not allowed (allowed: {', '.join(sorted(INTERLUDE_CARDS))})",
            is_error=True,
        )
    raw = plugin_mod.stock_markdown(card)
    if not raw:
        return ToolResult(f"interlude_lookup: stock card {card!r} not found", is_error=True)
    manifest = parse_manifest(raw)
    if manifest is None or manifest.effect != EFFECT_READ_ONLY:
        return ToolResult(f"interlude_lookup REFUSED: {card!r} is not a read-only card", is_error=True)
    spec = manifest.get_action(action)
    if spec is None or spec.method != "GET":
        valid = ", ".join(a.id for a in manifest.actions if a.method == "GET")
        return ToolResult(f"interlude_lookup: unknown read action {action!r} for {card} (valid: {valid})",
                          is_error=True)
    try:
        res = invoke_action(card, raw, action, params, timeout=15)
    except Exception as e:  # noqa: BLE001 — lookup misses never crash an interlude
        return ToolResult(f"interlude_lookup failed: {e}", is_error=True)
    if res.error:
        return ToolResult(f"interlude_lookup error: {res.error}", is_error=True)
    text = (res.user_text or res.raw_body or "").strip()[:3000]
    return ToolResult(fence_untrusted(f"{card}.{action}", text or "(empty)"))
