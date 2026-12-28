"""``radar`` — a live seat's door onto the watch engine (proposals/watch-engine.md E1).

``add`` puts a subject on the radar (or renews one already there), ``drop``
takes it off, ``list`` shows what is watched. The engine then fetches quotes
and headlines for it on a timer; no model is spent on the watching. Only a
live seat is advertised this tool (seat_run / seat_room), and the handler
checks the same flag again: a seat that is not live gets a refusal, never a
silent write. Provenance is CODE's: the owner's ask this turn
(``ctx.turn_question``) is stamped on the entry, so the radar shows why a
name is there and the seat cannot invent a reason.
"""

from __future__ import annotations

import re
from typing import Any

from xlii.tool_context import ToolContext, ToolResult

_OPS = ("add", "drop", "list")
_MAX_PROVENANCE = 160
_DM_TO = re.compile(r"^(did:plc:[a-z0-9]+|[a-z0-9][a-z0-9.-]{0,252})$", re.IGNORECASE)
_DM_CONVO = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def t_radar(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    op = str(args.get("op") or "").strip().lower()
    if op not in _OPS:
        return ToolResult(f"op must be one of {', '.join(_OPS)}", is_error=True)
    seat = str(getattr(ctx, "live_seat", "") or "").strip()
    if not seat:
        return ToolResult("radar is a live seat's door; this seat is not live", is_error=True)
    try:
        from xlii.watch_engine import add_subject, allowed_kinds, load_radar, remove_subject, resolve_social
    except Exception as e:  # noqa: BLE001
        return ToolResult(f"radar unavailable: {type(e).__name__}: {e}", is_error=True)
    cfg = getattr(ctx, "cfg", None)
    kind = str(args.get("kind") or "market").strip().lower() or "market"

    if op == "list":
        entries = load_radar()
        if not entries:
            return ToolResult("radar: (empty)")
        lines = []
        for e in entries:
            tail = "pinned" if e.get("pinned") else "fades unless mentioned again"
            label = f" · {e['label']}" if e.get("label") else ""
            lines.append(f"{e['subject']}{label} · {e.get('kind')} · {e.get('owner')} · {tail}")
        return ToolResult("radar:\n" + "\n".join(lines))

    subject = str(args.get("subject") or "").strip()
    if not subject:
        return ToolResult("need a subject", is_error=True)
    if op == "drop":
        ok = remove_subject(subject, kind=kind)
        return ToolResult(f"radar: {subject.upper() if kind == 'market' else subject} dropped" if ok
                          else f"radar: {subject} was not on it")
    if kind not in allowed_kinds(cfg):
        return ToolResult(
            f"watch kind {kind!r} is not enabled on this box (config watch.kinds)", is_error=True)
    if kind == "social":
        if subject.lower().startswith("dm:"):
            from xlii.watch_engine import holds_dm_card

            if not holds_dm_card(seat):
                return ToolResult("the inbox is the courier's: only the seat holding the bluesky_chat card puts "
                                  "dm:bsky on the radar", is_error=True)
        if subject.lower().startswith("mail:"):
            from xlii.watch_engine import holds_mail_card

            if not holds_mail_card(seat):
                return ToolResult("mail is the courier's: only the seat holding the gmail card puts "
                                  "mail:gmail on the radar", is_error=True)
    provenance = " ".join(str(getattr(ctx, "turn_question", "") or "").split())
    if len(provenance) > _MAX_PROVENANCE:
        provenance = provenance[:_MAX_PROVENANCE - 1] + "…"
    try:
        ttl = max(1, int(args.get("ttl_days") or 14))
    except (TypeError, ValueError):
        ttl = 14
    try:
        e = add_subject(subject, kind=kind, owner=seat, label=str(args.get("label") or "").strip(),
                        provenance=f"{seat}: {provenance}" if provenance else seat,
                        ttl_days=ttl, pinned=bool(args.get("pin")))
    except ValueError as err:
        return ToolResult(f"radar: {err}", is_error=True)
    tail = "pinned" if e.get("pinned") else f"for {ttl} days unless mentioned again"
    if kind == "social":
        ok, note = resolve_social(e["subject"], cfg)
        follow = note or "posts follow on the engine's timer"
        if not ok:
            follow = f"on the radar, waiting: {note}"      # the add succeeded; the paper waits for the token
        return ToolResult(f"radar: watching {e['subject']} (social) — {tail}; {follow}")
    return ToolResult(f"radar: watching {e['subject']} ({e['kind']}) — {tail}; "
                      "quotes and headlines follow on the engine's timer")


def _turn_provenance(ctx: ToolContext, seat: str) -> str:
    q = " ".join(str(getattr(ctx, "turn_question", "") or "").split())
    if len(q) > _MAX_PROVENANCE:
        q = q[:_MAX_PROVENANCE - 1] + "…"
    return f"{seat}: {q}" if q else seat


def t_trigger(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """A live seat's trigger on a radar entry (watch-engine E2): a price
    crossing a level, or a daily move. Code checks it against the store and
    wakes the seat for one brief when it trips. A seat sets ``brief``
    triggers only — a trip that runs a task is the owner's to set, from
    ``xlii watch trigger add``, because the task's writes are the owner's.
    ``drop`` takes off this seat's own triggers only (owned triggers)."""
    op = str(args.get("op") or "").strip().lower()
    if op not in _OPS:
        return ToolResult(f"op must be one of {', '.join(_OPS)}", is_error=True)
    seat = str(getattr(ctx, "live_seat", "") or "").strip()
    if not seat:
        return ToolResult("trigger is a live seat's door; this seat is not live", is_error=True)
    try:
        from xlii.watch_engine import allowed_kinds
        from xlii.watch_triggers import add_trigger, describe, load_triggers, remove_trigger
    except Exception as e:  # noqa: BLE001
        return ToolResult(f"triggers unavailable: {type(e).__name__}: {e}", is_error=True)
    cfg = getattr(ctx, "cfg", None)

    if op == "list":
        rows = load_triggers()
        if not rows:
            return ToolResult("triggers: (none)")
        lines = [f"{t['id']} · {describe(t)} · {'armed' if t.get('armed', True) else 'tripped'}"
                 f" · {t.get('owner')}" for t in rows]
        return ToolResult("triggers:\n" + "\n".join(lines))

    if op == "drop":
        tid = str(args.get("id") or "").strip()
        if not tid:
            return ToolResult("need the trigger id (trigger op=list shows them)", is_error=True)
        ok, why = remove_trigger(tid, owner=seat)
        return ToolResult(f"trigger {tid} dropped" if ok else f"trigger {tid}: {why}", is_error=not ok)

    subject = str(args.get("subject") or "").strip()
    if not subject:
        return ToolResult("need a subject", is_error=True)
    kind = "market"
    try:
        from xlii.watch_engine import social_channel

        social_channel(subject)
        kind = "social"
    except ValueError:
        pass
    if kind not in allowed_kinds(cfg):
        return ToolResult(f"watch kind {kind!r} is not enabled on this box (config watch.kinds)",
                          is_error=True)
    if subject.lower().startswith("dm:"):
        from xlii.watch_engine import holds_dm_card

        if not holds_dm_card(seat):
            # social-watch S3: the owner's inbox reaches the seat that holds the card, no other
            return ToolResult("the inbox is the courier's: only the seat holding the bluesky_chat card sets a "
                              "trigger on dm:bsky", is_error=True)
    if subject.lower().startswith("mail:"):
        from xlii.watch_engine import holds_mail_card

        if not holds_mail_card(seat):
            return ToolResult("mail is the courier's: only the seat holding the gmail card sets a "
                              "trigger on mail:gmail", is_error=True)
    if args.get("cross") is not None:
        cond = {"type": "cross", "level": args.get("cross"),
                "direction": str(args.get("direction") or "either")}
    elif args.get("move") is not None:
        cond = {"type": "move", "pct": args.get("move")}
    elif args.get("filing"):
        cond = {"type": "filing", "forms": args.get("filing")}
    elif args.get("post") is not None:
        cond = {"type": "post", "match": str(args.get("post") or "any")}
    elif args.get("material") is not None:
        cond = {"type": "material", "min": args.get("material")}
    else:
        return ToolResult("need cross=<price level>, move=<percent in a day>, filing=<forms, or any>, "
                          "or material=<0–1>", is_error=True)
    try:
        rec = add_trigger(subject, cond=cond, owner=seat, action="brief",
                          repeat=bool(args.get("repeat")), set_by=seat,
                          provenance=_turn_provenance(ctx, seat),
                          label=str(args.get("label") or "").strip())
    except ValueError as e:
        return ToolResult(str(e), is_error=True)
    tail = "stays armed after a trip" if rec.get("repeat") else "trips once"
    return ToolResult(f"trigger {rec['id']}: {describe(rec)} — armed, {tail}; code checks it "
                      "against the store and wakes you to brief when it trips")


def t_draft_reply(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """social-watch S3: a seat drafts a reply to a message in the owner's
    inbox and PROPOSES the send line — ``/plugin call bluesky_chat.compose
    to=<handle> text=…`` — on the tape (approve / edit) or on the job's
    result. Nothing is sent here; the owner's word sends, and a seat's own
    ``plugin_call`` refuses a send outright."""
    import json
    import shlex

    from xlii.watch_triggers import DM_DRAFT_MAX

    to = " ".join(str(args.get("to") or "").split()).lstrip("@")
    convo = " ".join(str(args.get("convo") or "").split())
    text = " ".join(str(args.get("text") or "").split())
    if not text:
        return ToolResult("draft_reply: `text` is the reply, in the owner's voice", is_error=True)
    if len(text) > DM_DRAFT_MAX:
        return ToolResult(f"draft_reply: the draft is {len(text)} characters; a DM is at most {DM_DRAFT_MAX}",
                          is_error=True)
    if convo:
        # into the conversation itself (a group's too): the text rides as JSON, so every
        # character the seat wrote reaches the wire as written
        if not _DM_CONVO.match(convo):
            return ToolResult("draft_reply: `convo` is the conversation id from the message's row", is_error=True)
        payload = json.dumps({"text": text}, ensure_ascii=False)
        line = f"/plugin call bluesky_chat.send_message convoId={convo} message={shlex.quote(payload)}"
        who = convo if not to else f"{to} (conversation {convo})"
    else:
        if not to or not _DM_TO.match(to):
            return ToolResult("draft_reply: `to` is the sender's Bluesky handle (name.bsky.social) or did:plc:…, "
                              "or give `convo` (the conversation id from the message's row)", is_error=True)
        if text[0] in "\"'{[":
            return ToolResult("draft_reply: a draft that opens with a quote, { or [ needs `convo` (the conversation "
                              "id from the message's row) so it reaches the wire exactly as written", is_error=True)
        line = f"/plugin call bluesky_chat.compose to={to} text={shlex.quote(text)}"
        who = to
    seat = str(getattr(ctx, "seat_name", "") or getattr(ctx, "live_seat", "") or getattr(ctx, "seat_room", "") or "")
    # the courier pad lists what was drafted (speak-easy #47): filed by code on the
    # seat's own desk; a desk that will not take it costs the pad its row, never the draft
    from xlii import courier_desk

    if seat in courier_desk.SEATS:
        try:
            courier_desk.file_draft(seat, to=to, convo=convo, text=text)
        except (OSError, ValueError):       # ValueError: text the desk's file cannot hold (half an emoji)
            pass
    emit = getattr(ctx, "emit_door", None)
    loaded = False
    if callable(emit):
        try:
            emit({"action": f"propose:{line}", "seat": seat, "name": who})
            loaded = True
        except Exception:  # noqa: BLE001
            loaded = False
    where = ("proposed to the owner — their approve sends it, their edit changes it first"
             if loaded else "the owner runs this line to send it")
    return ToolResult(f"drafted a reply to {who} — {where}:\n{line}")

