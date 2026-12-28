"""``instrument_scan`` — Doctor's second tool: what this box can play — and
``share_ls``, the one listing a player's seat gets.

Both read-only. ``instrument_scan`` evaluates every instrument card's probe
(a binary on PATH, a desktop entry), lists the network shares the box
reaches, saves the ledger under the config dir for opening shop, and returns
it; it never runs a program. ``share_ls`` lists ONE folder under a share that
ledger names — the desk-bound ``list_dir`` cannot reach a mount, and without
it the DJ walked a whole library or played a path that was not there
(2026-09-28). Anything outside the ledger's shares is refused by name.
"""

from __future__ import annotations

from typing import Any

from xlii.tool_context import ToolContext, ToolResult

from ._common import _cap_output


def t_instrument_scan(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    from xlii.instruments import extra_proposals, remote_proposals, render_scan, save_scan, scan

    try:
        sc = scan()
        save_scan(sc)
    except Exception as e:  # noqa: BLE001 — never raise into the turn
        return ToolResult(f"instrument_scan failed: {type(e).__name__}: {e}", is_error=True)
    text = render_scan(sc)
    if bool(args.get("propose_remotes")):
        # P1b (proposals/instruments.md): the remote a bookmarked share implies,
        # PROPOSED — the owner approves on the tape; nothing is added here.
        emit = getattr(ctx, "emit_door", None)
        lines = []
        for prop in remote_proposals(sc):
            loaded = False
            if callable(emit):
                try:
                    emit({"action": f"propose:{prop.line}", "seat": "doctor", "name": prop.name})
                    loaded = True
                except Exception:  # noqa: BLE001
                    loaded = False
            where = "proposed on the tape — approve or edit it" if loaded else "the owner runs this line to add it"
            lines.append(f"{prop.line}\n    {prop.why} · {where}")
        text += "\nremotes this box implies:\n" + ("\n".join(lines) if lines else "  none — no bookmarked shares")
    asked = args.get("propose_extras")
    if asked:
        # P4.2: an extra the venv lacks is PROPOSED as its install line — a shell
        # line into xlii's own interpreter; the owner approves on the tape (their
        # own shell door, at their tier). Doctor never runs pip. `true` proposes
        # every missing extra; a list of names narrows it to those.
        wanted = {str(x).strip() for x in asked} if isinstance(asked, list) else None
        emit = getattr(ctx, "emit_door", None)
        lines = []
        for prop in extra_proposals(sc):
            if wanted is not None and prop.name not in wanted:
                continue
            if not prop.line:
                lines.append(f"{prop.name}: no install line — {prop.why}")
                continue
            loaded = False
            if callable(emit):
                try:
                    emit({"action": f"propose:{prop.line}", "seat": "doctor", "name": prop.name})
                    loaded = True
                except Exception:  # noqa: BLE001 — a door that refuses the row (no surface behind it)
                    loaded = False
            where = "proposed on the tape — approve or edit it" if loaded else "the owner runs this line to install it"
            lines.append(f"{prop.line}\n    {prop.why} · {where}")
        text += "\nextras this venv lacks:\n" + ("\n".join(lines) if lines else "  none — every extra asked for is installed")
    return ToolResult(_cap_output(ctx, text))


def t_share_ls(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    from xlii.instruments import list_share_folder

    path = str(args.get("path") or "")
    from xlii.seat_caps import refuse_quarantine, seat_area_refusal, turn_seat

    quarantined = refuse_quarantine(path) if path.strip() else None
    if quarantined:
        return ToolResult(f"share_ls: {quarantined}", is_error=True)
    other = seat_area_refusal(path, turn_seat(ctx), desk_root=getattr(getattr(ctx, "project", None), "project_root", None)) if path.strip() else None
    if other:
        return ToolResult(f"share_ls: {other}", is_error=True)
    try:
        text = list_share_folder(path)
    except LookupError as e:
        return ToolResult(f"share_ls: {e}", is_error=True)
    except Exception as e:  # noqa: BLE001 — never raise into the turn
        return ToolResult(f"share_ls failed: {type(e).__name__}: {e}", is_error=True)
    return ToolResult(_cap_output(ctx, text))


def t_propose_play(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Instruments P2: a seat PROPOSES a plan of instrument steps as one
    ``/play`` line on the tape; the owner's approve runs it in their window.
    Validates the instrument, each action and its params the way /play will,
    and never plays anything itself."""
    from xlii.instrument_run import format_play_line, play_line, single_plan_refusal
    from xlii.plugin import Plugin

    instrument = str(args.get("instrument") or "").strip().lower()
    raw_steps = args.get("steps")
    why = " ".join(str(args.get("why") or "").split())
    if str(args.get("line") or "").strip():
        if instrument or raw_steps:
            return ToolResult("propose_play: a line OR an instrument with steps, not both", is_error=True)
        return _propose_save_line(ctx, str(args.get("line")), why)
    if not instrument or not isinstance(raw_steps, list) or not raw_steps:
        return ToolResult("propose_play: need instrument and a non-empty steps list", is_error=True)
    p = Plugin(id=instrument)
    manifest = p.manifest() if p.exists() else None
    if manifest is None or not manifest.is_instrument:
        return ToolResult(f"propose_play: {instrument!r} is not an instrument card", is_error=True)
    from xlii.seat_caps import is_traffic_card

    if is_traffic_card(instrument):
        if not getattr(ctx, "traffic", False):
            # porter guard 1: only the traffic seat words a line for a traffic card
            return ToolResult(f"propose_play: {instrument} is a traffic card — only the traffic seat "
                              "(porter) proposes it; route the ask to porter", is_error=True)
        return _propose_traffic(ctx, instrument, manifest, raw_steps)
    steps: list[tuple[str, dict[str, Any]]] = []
    for i, step in enumerate(raw_steps, 1):
        if not isinstance(step, dict):
            return ToolResult(f"propose_play: step {i} must be {{action, params}}", is_error=True)
        action_id = str(step.get("action") or "").strip()
        params = step.get("params") or {}
        if not isinstance(params, dict):
            return ToolResult(f"propose_play: step {i} params must be an object", is_error=True)
        action = manifest.get_action(action_id)
        if action is None:
            return ToolResult(f"propose_play: {instrument} has no action {action_id!r} — "
                              f"available: {', '.join(manifest.action_ids)}", is_error=True)
        _merged, errors = action.resolve_params(params)
        if errors:
            return ToolResult(f"propose_play: step {i} ({action_id}): {'; '.join(errors)}", is_error=True)
        # the card's own check of each step, as the owner's /play will read it
        # (grok-film G1 review H1: duration=99 is refused here, not at the approve)
        _line, refused = play_line(instrument, action, params)
        if not _line:
            return ToolResult(f"propose_play: step {i} ({action_id}) refused: {refused}", is_error=True)
        steps.append((action_id, {k: v for k, v in params.items() if v not in (None, "")}))
    alone = single_plan_refusal(instrument, manifest, steps)
    if alone:
        return ToolResult(f"propose_play: {alone}", is_error=True)
    if all(not manifest.needs_plan(manifest.get_action(a)) for a, _ in steps):
        names = ", ".join(a for a, _ in steps)
        return ToolResult(f"propose_play: {names} only looks — call it yourself with plugin_call "
                          f"({instrument}) and read the answer; a plan is for changes the owner approves",
                          is_error=True)
    line = format_play_line(instrument, steps)
    from xlii.seat_caps import turn_seat

    proposing_seat = (turn_seat(ctx) or str(getattr(ctx, "seat_name", "") or "")).strip().lower()
    if proposing_seat == "quentin":
        from xlii.config import GlobalConfig
        from xlii.quentin_spend import CapRefusal, check_line_cap, film_from_params, register_proposal

        try:
            check_line_cap(GlobalConfig.load(), line, seat="quentin")
        except CapRefusal as e:
            return ToolResult(f"propose_play: {e}", is_error=True)
        try:
            register_proposal(line, film=film_from_params(steps[0][1]) if len(steps) == 1 else "")
        except OSError as e:
            # unrecorded, its approve in another room would meet neither the cap nor the ledger
            return ToolResult(f"propose_play: the house could not record this paid line for quentin's cap "
                              f"and ledger ({e.strerror or type(e).__name__}) — nothing was proposed",
                              is_error=True)
    emit = getattr(ctx, "emit_door", None)
    loaded = False
    if callable(emit):
        try:
            emit({"action": f"propose:{line}", "seat": str(getattr(ctx, "seat_name", "") or ""),
                  "name": instrument})
            loaded = True
        except Exception:  # noqa: BLE001
            loaded = False
    where = ("proposed to the owner on the tape — their approve runs it, step by step"
             if loaded else "the owner runs this line to play it")
    out = [f"proposed {len(steps)} step(s) on {instrument} — {where}:", line]
    if why:
        out.append(f"why: {why}")
    return ToolResult("\n".join(out))


def _bound_result(ctx: ToolContext, instrument: str, action_id: str, rid: str, asked: str) -> "ToolResult | str":
    """The live search id an r-id proposal binds to, or the refusal (porter W2
    review M2/M3, and W3's get): the ask names *rid* as an intake, and the
    result comes from the search the owner saw — the live one when this turn
    began — unless the ask names its sN."""
    from xlii.instrument_scripts import prowlarr as pw

    if not pw.rid_named(asked, rid):
        return ToolResult(
            f"propose_play: {instrument}.{action_id} refused — the ask you were given does not name {rid} to fetch "
            f"(\"get {rid}\", or \"s7 {rid}\"). Porter proposes a search result only when the owner or the "
            "asking seat named its r-id, never one it picked from the results.", is_error=True)
    try:
        live = pw.load_results()["search"]
    except Exception as e:  # noqa: BLE001 — refused by name
        return ToolResult(f"propose_play: {instrument}.{action_id} refused — {e}", is_error=True)
    named = pw.named_searches(asked)
    seen = str(getattr(ctx, "turn_search", "") or "")
    if named and live not in named:
        return ToolResult(f"propose_play: {instrument}.{action_id} refused — the ask names {', '.join(named)}; the "
                          f"live search is {live}, so {rid} would be another result", is_error=True)
    if not named and live != seen:
        return ToolResult(
            f"propose_play: {instrument}.{action_id} refused — {rid} of search {live} is not what the ask saw: that "
            f"search ran during this turn (the live one when it began was {seen or 'none'}). Tell the owner "
            f"the new results and let them name one (\"get {rid}\" next turn, or \"{live} {rid}\").",
            is_error=True)
    return str(live)


def _propose_soulseek(ctx: ToolContext, action_id: str, params: dict, asked: str) -> "ToolResult | str":
    """porter W3: ``get`` binds to an r-id the ask named from the search the
    owner saw (the same rule as ``transmission add result=``) and the line
    always carries that search; ``handoff`` names one of porter's own gets."""
    from xlii.instrument_run import format_play_line
    from xlii.instrument_scripts import prowlarr as pw
    from xlii.instrument_scripts import sockseek as ss

    if action_id == "get":
        rid = str(params.get("result") or "").strip()
        bound = _bound_result(ctx, "sockseek", "get", rid, asked)
        if isinstance(bound, ToolResult):
            return bound
        try:
            pw.pick(rid, bound, source=ss.SOURCE)
        except Exception as e:  # noqa: BLE001 — refused by name
            return ToolResult(f"propose_play: sockseek.get refused — {e}", is_error=True)
        kept = {"result": rid, "search": bound}
        if str(params.get("for") or "").strip():
            kept["for"] = str(params["for"]).strip()
        return format_play_line("sockseek", [("get", kept)])
    try:
        s = ss.live_status(str(params.get("id") or "").strip())
    except Exception as e:  # noqa: BLE001 — a hand-off names a get of porter's, or is refused
        return ToolResult(f"propose_play: sockseek.{action_id} refused — {e}", is_error=True)
    return format_play_line("sockseek", [("handoff", {"id": str(s.get("id") or ""),
                                                       "to": str(params.get("to") or "").strip()})])


def _ask_tokens(asked: str) -> set:
    """The ask's words as whole tokens (review L4: ``sftp://nas/a.mp3`` is
    named only by that token, never by ``…/a.mp3.bak`` or a stray ``a``):
    split on white space and, for a quoted name with spaces, by the shell's
    rules; each stripped of the brackets and punctuation around it."""
    import shlex

    words = set(asked.split())
    try:
        words |= set(shlex.split(asked))
    except ValueError:
        pass
    return {w.strip("()[]<>{}\"'`«»").rstrip(".,;:!?") for w in words} - {""}


def _propose_transfer(ctx: ToolContext, action_id: str, params: dict, asked: str) -> "ToolResult | str":
    """porter W4: a pull names the remote file, a push the local file AND the
    remote name — each a whole token of the ask this run was given (the
    owner's or the asking seat's words, never a tool's output, never a name
    porter read in an ls); a push carries ``asker=`` — the seat that handed
    the ask on (``ToolContext.turn_asker``, from the ticket's code-set
    ``asked_by``), else ``house`` — and its file must pass that asker's rule
    (review M1); a hand-off names a finished pull of porter's."""
    import os

    from xlii.instrument_run import format_play_line
    from xlii.instrument_scripts import transfer as tr
    from xlii.seat_caps import is_seat

    tokens = _ask_tokens(asked)

    def named(value: str, what: str) -> "ToolResult | None":
        if value and value in tokens:
            return None
        return ToolResult(f"propose_play: transfer.{action_id} refused — {what} is not in the ask you were given. "
                          "Porter proposes only what the owner or an asking seat named, never something a tool's "
                          "output named.", is_error=True)

    if action_id == "pull":
        src = str(params.get("from") or "").strip()
        refused = named(src, "that remote address")
        if refused:
            return refused
        kept = {"from": tr.parse_address(src, file=True).address}
        if str(params.get("for") or "").strip():
            kept["for"] = str(params["for"]).strip()
        return format_play_line("transfer", [("pull", kept)])
    if action_id == "push":
        file, to = str(params.get("file") or "").strip(), str(params.get("to") or "").strip()
        refused = named(file, "that local file") or named(to, "that remote address")
        if refused:
            return refused
        from xlii.instruments import instrument_desk_root

        asker = str(getattr(ctx, "turn_asker", "") or "").strip()
        asker = asker if is_seat(asker) else tr.HOUSE
        p = os.path.expanduser(file)
        full = os.path.abspath(p if os.path.isabs(p) else
                               os.path.join(instrument_desk_root(getattr(ctx, "project", None)), p))
        try:
            fd, _path, _size = tr.push_source(full, 1 << 62, asker=asker)
            os.close(fd)
        except Exception as e:  # noqa: BLE001 — the asker's rule, one line
            return ToolResult(f"propose_play: transfer.push refused — {e}", is_error=True)
        return format_play_line("transfer", [("push", {"file": full, "to": tr.parse_address(to, file=True).address,
                                                        "asker": asker})])
    iid = str(params.get("id") or "").strip()
    try:
        tr.pull_done(iid)
    except Exception as e:  # noqa: BLE001 — a hand-off names a finished pull of porter's, or is refused
        return ToolResult(f"propose_play: transfer.handoff refused — {e}", is_error=True)
    return format_play_line("transfer", [("handoff", {"id": iid, "to": str(params.get("to") or "").strip()})])


def _propose_youtube(ctx: ToolContext, action_id: str, params: dict, asked: str) -> "ToolResult | str":
    """G2: an intake names the video's link — a whole token of the ask this
    run was given (the owner's or the asking seat's words, never a tool's
    output, never a link porter read in a feed); the line carries the link
    rebuilt from its id, so the owner reads exactly what runs. A hand-off
    names a finished intake of porter's."""
    from xlii.instrument_run import format_play_line
    from xlii.instrument_scripts import ytdlp as yt
    from xlii.instrument_scripts import ytdlp_intake as yi

    if action_id in ("audio", "download"):
        url = str(params.get("url") or "").strip()
        if not url or url not in _ask_tokens(asked):
            return ToolResult(f"propose_play: yt-dlp-intake.{action_id} refused — that link is not in the ask you "
                              "were given. Porter proposes only what the owner or an asking seat named, never "
                              "something a tool's output named.", is_error=True)
        kept: dict[str, Any] = {"url": yt.parse_url(url).url}
        if action_id == "download" and str(params.get("quality") or "").strip():
            kept["quality"] = str(params["quality"]).strip()
        if str(params.get("for") or "").strip():
            kept["for"] = str(params["for"]).strip()
        return format_play_line("yt-dlp-intake", [(action_id, kept)])
    iid = str(params.get("id") or "").strip()
    try:
        yi.yt_done(iid)
    except Exception as e:  # noqa: BLE001 — a hand-off names a finished intake of porter's, or is refused
        return ToolResult(f"propose_play: yt-dlp-intake.handoff refused — {e}", is_error=True)
    return format_play_line("yt-dlp-intake", [("handoff", {"id": iid, "to": str(params.get("to") or "").strip()})])


def _propose_hf(ctx: ToolContext, action_id: str, params: dict, asked: str) -> "ToolResult | str":
    """An hf-intake download names its repo — a whole token of the ask this
    run was given, never one a tool's output named; ``formats=all`` only when
    the ask says ``all``. The line carries the repo as parsed."""
    from xlii.instrument_run import format_play_line
    from xlii.instrument_scripts import hf_intake as hf

    repo = str(params.get("repo") or "").strip()
    tokens = _ask_tokens(asked)
    if not repo or repo not in tokens:
        return ToolResult("propose_play: hf-intake.download refused — that repo is not in the ask you were given. "
                          "Porter proposes only what the owner or an asking seat named, never something a tool's "
                          "output named.", is_error=True)
    org, name = hf.parse_repo(repo)
    kept: dict[str, Any] = {"repo": f"{org}/{name}"}
    for key in ("kind", "revision"):
        if str(params.get(key) or "").strip():
            kept[key] = str(params[key]).strip()
    if str(params.get("formats") or "").strip().lower() == "all":
        if not any(t.strip(".,;:!?\"'()").lower() in ("all", "formats=all") for t in tokens):
            return ToolResult("propose_play: hf-intake.download refused — formats=all takes pickle weights and "
                              "code; propose it only when the ask said all", is_error=True)
        kept["formats"] = "all"
    return format_play_line("hf-intake", [(action_id, kept)])


def _propose_traffic(ctx: ToolContext, instrument: str, manifest: Any, raw_steps: Any) -> ToolResult:
    """porter guard 7 (narrowed): ONE step, an intake, a remove or a hand-off — params
    read by ``resolve_params`` and the card's own check; an add's magnet info
    hash (or .torrent path) must be in the ask this run was given (the owner's
    or the asking seat's words, never a tool's output); a remove is named by
    the torrent's hash. The preview under the line is rendered by code, and
    no free-text why rides along."""
    import os
    from pathlib import Path

    from xlii.instrument_run import format_play_line, play_line, proposal_preview
    from xlii.seat_caps import fence_untrusted

    if not isinstance(raw_steps, list) or len(raw_steps) != 1 or not isinstance(raw_steps[0], dict):
        return ToolResult(f"propose_play: a {instrument} proposal is exactly one step", is_error=True)
    action_id = str(raw_steps[0].get("action") or "").strip()
    params = raw_steps[0].get("params") or {}
    action = manifest.get_action(action_id)
    if action is None or not manifest.needs_plan(action) or not isinstance(params, dict):
        plans = ", ".join(a.id for a in manifest.actions if manifest.needs_plan(a))
        if not plans:
            return ToolResult(f"propose_play: {instrument} only looks — call it yourself; an add of a search "
                              "result is transmission add result=<rN>, proposed when the ask named that r-id",
                              is_error=True)
        return ToolResult(f"propose_play: {instrument} proposals are {plans} — one step; the looks you call "
                          "yourself", is_error=True)
    line, why = play_line(instrument, action, params)
    if not line:
        return ToolResult(f"propose_play: {instrument}.{action_id} refused: {why}", is_error=True)
    asked = str(getattr(ctx, "turn_question", "") or "")
    if instrument == "sockseek":
        got = _propose_soulseek(ctx, action_id, params, asked)
        if isinstance(got, ToolResult):
            return got
        line = got
    elif instrument == "transfer":
        got = _propose_transfer(ctx, action_id, params, asked)
        if isinstance(got, ToolResult):
            return got
        line = got
    elif instrument == "yt-dlp-intake":
        got = _propose_youtube(ctx, action_id, params, asked)
        if isinstance(got, ToolResult):
            return got
        line = got
    elif instrument == "hf-intake":
        got = _propose_hf(ctx, action_id, params, asked)
        if isinstance(got, ToolResult):
            return got
        line = got
    elif action_id == "add" and str(params.get("result") or "").strip():
        # W2: a search result by its r-id. The ask must name the r-id as an
        # intake (review M3); the result must come from the search the owner
        # saw — the live one when this turn began — unless the ask names its
        # sN (M2); nothing is fetched from Prowlarr (M1: a grab is the add's).
        from xlii.instrument_scripts import prowlarr as pw
        from xlii.instrument_scripts import transmission as tx

        rid = str(params.get("result") or "").strip()
        bound = _bound_result(ctx, instrument, action_id, rid, asked)
        if isinstance(bound, ToolResult):
            return bound
        live = bound
        try:
            _kind, what, _data = tx.read_source(result=rid, search=live)
        except pw.Unresolved:
            what = {"result": {"search": live}}
        except Exception as e:  # noqa: BLE001 — refused by name
            return ToolResult(f"propose_play: {instrument}.add refused — {e}", is_error=True)
        kept = {"result": rid, "search": what["result"]["search"]}
        if str(params.get("for") or "").strip():
            kept["for"] = str(params["for"]).strip()
        line = format_play_line(instrument, [("add", kept)])
    elif action_id == "add":
        from xlii.instrument_scripts.transmission import check_magnet

        magnet, torrent = str(params.get("magnet") or "").strip(), str(params.get("torrent") or "").strip()
        named = check_magnet(magnet)["xt"] if magnet else torrent
        if not named or named.lower() not in asked.lower():
            return ToolResult(
                f"propose_play: {instrument}.add refused — "
                + ("the magnet's info hash" if magnet else "that .torrent path")
                + " is not in the ask you were given. Porter proposes only what the owner or an asking seat "
                "named, never something a tool's output named.", is_error=True)
        if torrent:
            from xlii.instruments import instrument_desk_root

            p = Path(os.path.expanduser(torrent))
            full = p if p.is_absolute() else Path(instrument_desk_root(getattr(ctx, "project", None))) / p
            kept = {"torrent": str(full.resolve())}
            if str(params.get("for") or "").strip():
                kept["for"] = str(params["for"]).strip()           # the seat the files are for rides in the line
            line = format_play_line(instrument, [("add", kept)])
    elif action_id == "handoff":
        # a hand-off names a torrent porter can see, by its hash, and the seat
        try:
            from xlii.instrument_scripts import transmission as tx

            rpc, _st = tx.client()
            t = tx._mine(rpc, str(params.get("hash") or "").strip().lower(), tx._LIST_FIELDS)
        except Exception as e:  # noqa: BLE001 — refused by name
            return ToolResult(f"propose_play: {instrument}.handoff refused — {e}", is_error=True)
        line = format_play_line(instrument, [("handoff", {"hash": str(t.get("hashString") or "").lower(),
                                                          "to": str(params.get("to") or "").strip()})])
    else:
        ref = str(params.get("hash") or "").strip().lower() or params.get("id")
        try:
            from xlii.instrument_scripts import transmission as tx

            rpc, _st = tx.client()
            t = tx._mine(rpc, ref if isinstance(ref, str) and len(ref) == 40 else tx.torrent_id(str(ref)),
                         tx._LIST_FIELDS)
        except Exception as e:  # noqa: BLE001 — a remove names a torrent porter can see, or is refused
            return ToolResult(f"propose_play: {instrument}.remove refused — {e}", is_error=True)
        line = format_play_line(instrument, [("remove", {"hash": str(t.get("hashString") or "").lower()})])
    preview = proposal_preview(line)
    emit = getattr(ctx, "emit_door", None)
    loaded = False
    if callable(emit):
        try:
            emit({"action": f"propose:{line}", "seat": str(getattr(ctx, "seat_name", "") or ""),
                  "name": instrument, "preview": preview})
            loaded = True
        except Exception:  # noqa: BLE001 — no surface behind the door: the line goes back in the result
            loaded = False
    where = ("proposed to the owner on the tape with the preview below — their approve runs it"
             if loaded else "the owner runs this line to play it")
    return ToolResult(f"proposed 1 step on {instrument} — {where}:\n{line}\n"
                      f"preview (read by code; strangers' words inside):\n{fence_untrusted(instrument, preview)}")


_SAVE_LINE_MAX = 4096


def _save_line(raw: str) -> "tuple[str, str]":
    """``(line, '')`` for a proposable ``/save <file> [place|folder]`` line,
    re-quoted so the owner reads exactly what runs, else ``('', why)``. Only
    ``/save``: any other command is refused by name."""
    import shlex
    import unicodedata

    text = raw.strip()
    if len(raw) > _SAVE_LINE_MAX:
        return "", f"a line is at most {_SAVE_LINE_MAX} characters"
    # controls (C0, C1), format characters (bidi overrides, zero-width) and the
    # line / paragraph separators: none may hide inside what the owner approves
    bad = next((c for c in raw if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp")), None)
    if bad is not None:
        return "", f"a line is plain text: U+{ord(bad):04X} is not allowed"
    try:
        words = shlex.split(text)
    except ValueError as e:
        return "", f"cannot read the line ({e})"
    if not words or words[0] != "/save":
        return "", f"a line may propose /save only, not {(words[0] if words else text)!r}"
    args = words[1:]
    if not 1 <= len(args) <= 2 or not all(a.strip() for a in args):
        return "", "the line is /save <file> [place|folder]"
    return " ".join(["/save"] + [shlex.quote(a) for a in args]), ""


def _propose_save_line(ctx: ToolContext, raw: str, why: str) -> ToolResult:
    """The one owner-approved line that is not a play: ``/save <file>
    [place|folder]`` — a copy of a file in the owner's places. The seat never
    copies; the owner's approve runs the line."""
    line, problem = _save_line(raw)
    if problem:
        return ToolResult(f"propose_play: {problem}", is_error=True)
    emit = getattr(ctx, "emit_door", None)
    loaded = False
    if callable(emit):
        try:
            emit({"action": f"propose:{line}", "seat": str(getattr(ctx, "seat_name", "") or ""),
                  "name": "save"})
            loaded = True
        except Exception:  # noqa: BLE001
            loaded = False
    where = ("proposed to the owner on the tape — their approve saves the copy"
             if loaded else "the owner runs this line to save the copy")
    out = [f"proposed a copy — {where}:", line]
    if why:
        out.append(f"why: {why}")
    return ToolResult("\n".join(out))
