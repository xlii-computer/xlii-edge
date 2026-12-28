"""Paid-media, delivery, PDF, and repo-map tool handlers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from xlii.tool_context import (
    ToolContext,
    ToolResult,
)

from ._common import (
    _cap_output,
    _files_mount,
    _iter_remote_files,
    _resolve_in_project,
)


# The owner's doors for a paid render, named whenever one is refused for want of
# the owner's yes (2026-10-18): a seat on a ticket hands these on, never retries.
PAID_DOORS = (
    "Hand the owner the line instead: the film task (`/tasks --durable film name=… "
    "length=… brief=…`, or `track=…` for a film cut to music) for a film, the card's "
    "own `/play grok-video start …` line for one scene, or `/imagine …` for one picture."
)


def paid_refusal(description: str, est_cost: str, why: str) -> ToolResult:
    """A paid action refused because no owner can answer — never "denied by user"."""
    from xlii.tools import no_owner_line

    return ToolResult(
        f"refused: a paid render needs the owner's yes, and {no_owner_line(why)} — "
        f"nothing was spent ({description}; est. {est_cost}). {PAID_DOORS}",
        is_error=True,
    )


def confirm_paid_action(ctx: ToolContext, description: str, est_cost: str) -> Optional[ToolResult]:
    """The paid-action gate (media-artifacts M2) — the bash gate's money twin.

    ``yolo`` skips it (trust ladder unchanged: background ≠ silent approval,
    but yolo IS the explicit approval tier). A turn no owner can answer — a
    background seat ticket, a background job, a body holding ``_confirm`` at
    ``auto_deny`` (``tools.owner_absent``) — REFUSES without asking, and says
    so: nothing was spent and no one said no (2026-10-18). Headless with no
    console refuses too (a paid call must never fire on a guess); otherwise a
    y/N prompt via the injectable ``tools._confirm``, where a closed input is
    no answer, not the owner's no. Returns a refusal ToolResult, or None to
    proceed. A spend under a seat's grant goes through :func:`paid_gate`."""
    refusal, _hold = paid_gate(ctx, description, est_cost)
    return refusal


def paid_gate(ctx: ToolContext, description: str, est_cost: str, *, key: str = "",
              amount: Optional[float] = None) -> tuple[Optional[ToolResult], Any]:
    """:func:`confirm_paid_action`, and on a turn no owner can answer, the
    owner's approve given in advance: a seat's ticket whose live spend grant
    (``spend_grants.turn_grant``) covers *key* and has *amount* (code-computed
    dollars) left proceeds with a reservation — ``(None, hold)``; the caller
    settles the hold when the call went through and releases it when it did
    not. A grant that does not allow it refuses by why (over the cap with
    what is left, expired, revoked, not in scope). ``(refusal, None)`` or
    ``(None, hold-or-None)``."""
    if ctx.yolo:
        return None, None
    from xlii.tools import OWNER_NO_ANSWER, owner_absent

    why = owner_absent(ctx)
    if why:
        if key and (getattr(ctx, "spend_grant", "") or getattr(ctx, "spend_away", "")):
            from xlii.spend_grants import grant_refusal, hold_for

            hold, refused = hold_for(ctx, key, amount, description)
            if hold is not None:
                return None, hold
            if refused:
                return ToolResult(grant_refusal(refused, description, est_cost), is_error=True), None
        return paid_refusal(description, est_cost, why), None
    if ctx.console is None:
        return ToolResult(
            f"{description} refused: a paid action requires confirmation but no "
            "console is attached (running headless). Use --yolo to pre-approve.",
            is_error=True,
        ), None
    from xlii.tools import _confirm

    prompt = (
        f"approve paid action?\n"
        f"  {description}\n"
        f"  estimated cost: {est_cost}\n"
        f"[y/N] "
    )
    try:
        answer = _confirm(prompt).strip().lower()
    except EOFError:
        return paid_refusal(description, est_cost, OWNER_NO_ANSWER), None
    except KeyboardInterrupt:
        answer = ""
    if answer != "y":
        return ToolResult(
            f"paid action denied by user ({description}). "
            "Ask the user before trying again.",
            is_error=True,
        ), None
    return None, None


def _finish_hold(ctx: ToolContext, hold: Any, result: ToolResult, sent: str) -> ToolResult:
    """Finish a grant's hold by what became of the request (*sent*): ``no``
    (it provably never left — a check before sending, no key, an HTTP error
    status the provider answered) releases it; ``yes`` settles it; anything
    else settles it marked uncertain, since the provider may have charged.
    The spend line rides the result and the seat's tape."""
    if hold is None:
        return result
    if sent == SENT_NO:
        hold.release(result.content[:160])
        return result
    line = hold.settle(uncertain=sent != SENT_YES)
    if not line:
        return result
    console = getattr(ctx, "console", None)
    if console is not None:
        try:
            from rich.markup import escape

            console.print(f"[dim]{escape(line)}[/dim]")
        except Exception:  # noqa: BLE001 — a tape miss never undoes a spend's record
            pass
    import dataclasses

    return dataclasses.replace(result, content=f"{result.content}\n{line}")


# What became of a paid request, for a grant's hold (_finish_hold).
SENT_NO, SENT_YES, SENT_UNKNOWN = "no", "yes", "unknown"


def _sent_after(exc: BaseException) -> str:
    """``no`` when *exc* proves the request never left (media_client.not_sent),
    else ``unknown``."""
    from xlii.media_client import not_sent

    return SENT_NO if not_sent(exc) else SENT_UNKNOWN


def t_generate_image(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """media-artifacts M2 — the agent's gated door to image generation.

    Rides the same client + artifact store as /imagine (client-#1 doctrine).
    Returns concise metadata + the project-relative path(s) — NEVER the
    base64 payload (a blob in the tool result would flood the context)."""
    from xlii.media_client import DEFAULT_IMAGE_MODEL, estimate_image_cost

    prompt = (args.get("prompt") or "").strip()
    if not prompt:
        return ToolResult("generate_image: prompt is required", is_error=True)
    try:
        n = max(1, min(int(args.get("n", 1) or 1), 4))
    except (TypeError, ValueError):
        n = 1
    model = str(args.get("model") or DEFAULT_IMAGE_MODEL)

    est = estimate_image_cost(model, n)
    from xlii.media_client import image_usd

    refusal, hold = paid_gate(
        ctx, f'generate {n} image(s) with {model}: "{prompt[:80]}"', est,
        key="generate_image", amount=image_usd(model, n),
    )
    if refusal is not None:
        return refusal
    sent = [SENT_NO]
    try:
        result = _generate_after_gate(ctx, prompt, model, n, est, sent)
    except BaseException as e:
        if hold is not None:
            if sent[0] == SENT_NO:
                hold.release(f"{type(e).__name__} before the request left")
            else:
                hold.settle(uncertain=True)          # e.g. the artifact write failed after the paid call
        raise
    return _finish_hold(ctx, hold, result, sent[0])


def _generate_after_gate(ctx: ToolContext, prompt: str, model: str, n: int, est: str,
                         sent: list) -> ToolResult:
    from xlii.artifacts import write_artifact
    from xlii.media_client import _ext_for_mime, generate_image

    api_key = ""
    try:
        api_key = ctx.clients.chat.api_key
    except Exception:
        # api_key stays empty; the caller reports the missing key rather than crashing here.
        pass
    if not api_key:
        return ToolResult("generate_image: no API key available", is_error=True)

    sent[0] = SENT_UNKNOWN
    try:
        images = generate_image(prompt, api_key=api_key, model=model, n=n)
    except Exception as e:
        sent[0] = _sent_after(e)
        return ToolResult(f"generate_image failed: {type(e).__name__}: {e}", is_error=True)
    if not images:
        return ToolResult("generate_image: the API returned no images", is_error=True)
    sent[0] = SENT_YES

    lines = []
    for img in images:
        rel = write_artifact(ctx.project.project_root, img.data,
                             ext=_ext_for_mime(img.mime_type))
        lines.append(rel)

    # A made image is NEVER invisible (tui-media-delivery P0): render at the
    # point of creation through the same maybe_preview seam /imagine uses —
    # renderable sink in the TUI, chafa/sixel/path-line inline. Guarded by
    # has_local_preview so a headless `xlii ask` (the daemon's subprocess —
    # its stdout IS the parsed reply) emits nothing.
    shown = False
    try:
        from xlii.terminal_image import has_local_preview, maybe_preview
        if has_local_preview():
            for rel in lines:
                maybe_preview(ctx.project.project_root / rel, enabled=True,
                              backend="auto", console=ctx.console, force=True)
            shown = True
    except Exception:
        # shown stays False, so the caller falls back to printing the paths.
        pass

    paths = "\n".join(f"  {p}" for p in lines)
    # The tail must be HONEST per surface: on a headless mouth (the phone's
    # `xlii ask`) nothing rendered — claiming "already shown" would talk the
    # model out of calling send_file, and the image would never arrive.
    return ToolResult(
        f"generated {len(lines)} image(s) with {model} (est. {est}):\n{paths}\n{_made_tail(shown)}"
    )


def _made_tail(shown: bool) -> str:
    """What the model is told about a picture it just made. On a face the
    tape gets a file card at the end of the turn (image-preview K0), so a
    second copy through send_file would be a second card."""
    try:
        from xlii.active_session import active_session

        on_tape = bool(getattr(active_session(), "made_files_to_tape", False))
    except Exception:  # noqa: BLE001
        on_tape = False
    if on_tape:
        return ("The image lands on the user's tape as a card at the end of this turn "
                "(Preview / Focus / On canvas) — do not send_file it.")
    if shown:
        return ("The image is already shown to the user; use send_file to "
                "deliver a copy when a delivery channel exists.")
    return ("The user has NOT seen it yet — use send_file to deliver it "
            "when a delivery channel exists, else tell them the path(s).")


_EDIT_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def _edit_reference_paths(ctx: ToolContext, raw: Any) -> list[Path]:
    """The pictures an edit may see. A relative path is inside the project.
    An absolute path is a file the owner already has (a GIMP export beside
    the sitting). Image suffixes only, under the delivery size cap."""
    from xlii.media_client import MAX_REFERENCE_IMAGES
    from xlii.media_in import MAX_MEDIA_BYTES

    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, list):
        items = list(raw)
    else:
        raise ValueError("edit_image: refs is required — 1 to 3 image paths")
    if not items:
        raise ValueError("edit_image: refs is required — 1 to 3 image paths")
    if len(items) > MAX_REFERENCE_IMAGES:
        raise ValueError(
            f"edit_image: too many reference images ({len(items)}); "
            f"max {MAX_REFERENCE_IMAGES}"
        )
    root = ctx.project.project_root.resolve()
    out: list[Path] = []
    for item in items:
        text = str(item or "").strip()
        if not text:
            raise ValueError("edit_image: refs contains an empty path")
        path = Path(text).expanduser()
        spelled = path if path.is_absolute() else root / path
        path = spelled.resolve()
        from xlii.seat_caps import seat_area_refusal, turn_seat

        # a reference is uploaded: never porter's quarantine (a stranger's file,
        # spelled or resolved — seal review M4), and a seat sends only its own area's
        from xlii.seat_caps import refuse_quarantine

        other = (refuse_quarantine(spelled) or refuse_quarantine(path)
                 or seat_area_refusal(spelled, turn_seat(ctx), desk_root=root))
        if other:
            raise ValueError(f"edit_image: {other}")
        if not path.is_file():
            raise ValueError(f"edit_image: reference image not found: {path}")
        if path.suffix.lower() not in _EDIT_SUFFIXES:
            raise ValueError(f"edit_image: {path.name} is not a png, jpeg, webp or gif")
        size = path.stat().st_size
        if size > MAX_MEDIA_BYTES:
            raise ValueError(
                f"edit_image: {path.name} is {size} bytes — over the "
                f"{MAX_MEDIA_BYTES // (1024 * 1024)}MB cap."
            )
        out.append(path)
    return out


def t_edit_image(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Paid edit of pictures that already exist (Imagine's edits endpoint).

    Same gate and artifact store as generate_image. Always writes a new
    file. The reference paths are read and left alone — a GIMP export can
    be a reference, and the XCF is not one."""
    from xlii.media_client import DEFAULT_IMAGE_MODEL

    prompt = (args.get("prompt") or "").strip()
    if not prompt:
        return ToolResult("edit_image: prompt is required", is_error=True)
    try:
        refs = _edit_reference_paths(ctx, args.get("refs"))
    except ValueError as e:
        return ToolResult(str(e), is_error=True)
    try:
        n = max(1, min(int(args.get("n", 1) or 1), 4))
    except (TypeError, ValueError):
        n = 1
    model = str(args.get("model") or DEFAULT_IMAGE_MODEL)
    names = ", ".join(p.name for p in refs)
    from xlii.media_client import edit_cost_line, image_usd

    est = edit_cost_line(model, n)
    refusal, hold = paid_gate(
        ctx, f'edit {n} image(s) with {model} from {names}: "{prompt[:80]}"', est,
        key="edit_image", amount=image_usd(model, n),
    )
    if refusal is not None:
        return refusal
    sent = [SENT_NO]
    try:
        result = _edit_after_gate(ctx, prompt, refs, model, n, names, sent)
    except BaseException as e:
        if hold is not None:
            if sent[0] == SENT_NO:
                hold.release(f"{type(e).__name__} before the request left")
            else:
                hold.settle(uncertain=True)
        raise
    return _finish_hold(ctx, hold, result, sent[0])


def _edit_after_gate(ctx: ToolContext, prompt: str, refs: list[Path], model: str, n: int,
                     names: str, sent: list) -> ToolResult:
    from xlii.artifacts import edit_and_store

    api_key = ""
    try:
        api_key = ctx.clients.chat.api_key
    except (AttributeError, KeyError, TypeError):
        api_key = ""  # no chat client or key wired — same as missing key below
    if not api_key:
        return ToolResult("edit_image: no API key available", is_error=True)

    sent[0] = SENT_UNKNOWN
    try:
        metas, cost_line, _session = edit_and_store(
            ctx.project.project_root, prompt, refs, api_key=api_key, model=model, n=n,
        )
    except Exception as e:
        sent[0] = _sent_after(e)
        return ToolResult(f"edit_image failed: {type(e).__name__}: {e}", is_error=True)
    if not metas:
        return ToolResult("edit_image: the API returned no images", is_error=True)
    sent[0] = SENT_YES

    lines = [m.rel_path for m in metas]
    shown = False
    try:
        from xlii.terminal_image import has_local_preview, maybe_preview
        if has_local_preview():
            for rel in lines:
                maybe_preview(ctx.project.project_root / rel, enabled=True,
                              backend="auto", console=ctx.console, force=True)
            shown = True
    except Exception:
        shown = False  # best-effort preview; edit result still returns

    paths = "\n".join(f"  {p}" for p in lines)
    return ToolResult(
        f"edited {len(lines)} image(s) with {model} from {names} (est. {cost_line}). "
        f"A new file — the references were not changed:\n{paths}\n{_made_tail(shown)}"
    )


def t_propose_look(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """seat-look L4: an images seat PROPOSES a picture it made (or one the
    owner named) as a seat's icon, talk or lab image. The exact ``/seat look``
    line lands on the tape (approve sets it, edit changes it) or on the job's
    result; nothing is written here — the owner's word sets a look."""
    from xlii.seat_look import LOOK_ROLES, roster_seat

    seat = str(args.get("seat") or "").strip()
    role = str(args.get("role") or "").strip().lower()
    raw = str(args.get("path") or "").strip()
    if not seat or not roster_seat(seat):
        return ToolResult(f"propose_look: no seat named {seat!r} on the roster (the roster names the seats)", is_error=True)
    if role not in LOOK_ROLES:
        return ToolResult("propose_look: role is icon, talk or lab", is_error=True)
    if not raw:
        return ToolResult("propose_look: path is the image file — a generate_image or edit_image result, or a file the owner named",
                          is_error=True)
    try:
        path = _edit_reference_paths(ctx, raw)[0]
    except ValueError as e:
        return ToolResult(str(e).replace("edit_image", "propose_look"), is_error=True)
    # the writer's own rules, run here without writing: a line the owner approves is
    # one the look folder will take (8 MB, the type by header, 25 MP, an icon that draws)
    from xlii.seat_look import check_look_bytes

    try:
        data = path.read_bytes()
    except OSError as e:
        return ToolResult(f"propose_look: {path.name}: {type(e).__name__}", is_error=True)
    _ext, _sizes, why = check_look_bytes(role, data)
    if why:
        return ToolResult(f"propose_look: {path.name} would be refused as {seat}'s {role}: {why}", is_error=True)
    import shlex

    line = f"/seat look {seat} {role} {shlex.quote(str(path))}"
    emit = getattr(ctx, "emit_door", None)
    loaded = False
    if callable(emit):
        try:
            emit({"action": f"propose:{line}", "seat": str(getattr(ctx, "seat_name", "") or getattr(ctx, "seat_room", "") or ""),
                  "name": f"{seat} {role}"})
            loaded = True
        except Exception:  # noqa: BLE001 — a door with no surface behind it refuses the row
            loaded = False
    where = ("proposed to the owner — their approve sets it, their edit changes it first"
             if loaded else "the owner runs this line to set it")
    hint = " (an icon is shown square at 32 px; a talk or lab image is a wallpaper at a quarter strength)"
    return ToolResult(f"proposed {path.name} as {seat}'s {role}{hint} — {where}:\n{line}")


def t_send_file(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """media-out — queue a file for delivery to the person in this conversation.

    Copies the named file into the caller-granted outbox (``xlii ask
    --outbox``); the caller — the XMPP daemon — encrypts and uploads it after
    the turn and it lands in the peer's chat as an inline image/audio/file.
    Pure local copy: no network here, and no outbox ⇒ no delivery channel ⇒
    refuse (the schema is only advertised when one is set, this is the
    belt-and-suspenders)."""
    import shutil

    from xlii.media_in import MAX_MEDIA_BYTES

    outbox = getattr(ctx, "outbox_dir", None)
    if outbox is None:
        return ToolResult(
            "send_file: no delivery channel this turn (only available when the "
            "conversation has a mouth that can deliver files, e.g. the XMPP chat).",
            is_error=True,
        )
    raw = (args.get("path") or "").strip()
    if not raw:
        return ToolResult("send_file: path is required", is_error=True)
    try:
        src = _resolve_in_project(ctx, str(Path(raw).expanduser()))
    except ValueError as e:
        return ToolResult(f"send_file: {e}", is_error=True)
    if src.suffix.lower() == ".xdc":
        return ToolResult(
            "send_file: .xdc widget files cannot be sent from a turn — "
            "stage and approve coded apps through appster (xlii appster pack / approve).",
            is_error=True,
        )
    if not src.is_file():
        return ToolResult(f"send_file: no such file: {src}", is_error=True)
    size = src.stat().st_size
    if size > MAX_MEDIA_BYTES:
        return ToolResult(
            f"send_file: {src.name} is {size} bytes — over the "
            f"{MAX_MEDIA_BYTES // (1024 * 1024)}MB delivery cap.",
            is_error=True,
        )
    from xlii.outbox import free_name, note_source

    dest_dir = Path(outbox)
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        # same-name sends both survive; the outbox's own names are never taken
        dest = free_name(dest_dir, src.name)
        shutil.copy2(src, dest)
    except OSError as e:
        return ToolResult(f"send_file: could not queue {src.name}: {e}", is_error=True)
    note_source(dest, src)                        # a local outbox: the card names where the file lasts
    return ToolResult(
        f"queued {dest.name} ({size} bytes) — it will be delivered to the user's "
        "chat right after this turn. Don't paste the file's path or contents; "
        "just tell them what you're sending."
    )


def t_create_pdf(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """document-pdf P3 — local PDF render; ungated (no network spend)."""
    from xlii.pdf_render import PdfRenderError
    from xlii.pdf_run import context_from_project, run_pdf_from_content, run_pdf_from_source

    content = (args.get("content") or "").strip()
    source = (args.get("source") or "").strip()
    title = (args.get("title") or "").strip() or None
    out = (args.get("out") or "").strip() or None

    if content and source:
        return ToolResult("create_pdf: provide content OR source, not both", is_error=True)
    if not content and not source:
        return ToolResult("create_pdf: content or source is required", is_error=True)

    try:
        if source:
            import dataclasses

            from xlii.seat_caps import turn_seat

            rel, eng = run_pdf_from_source(
                source,
                ctx=dataclasses.replace(context_from_project(ctx.project), seat=turn_seat(ctx)),
                out_name=out,
            )
        else:
            rel, eng = run_pdf_from_content(
                content,
                project_root=ctx.project.project_root,
                source_label="create_pdf",
                title=title,
                out_name=out,
            )
    except PdfRenderError as e:
        return ToolResult(f"create_pdf: {e.message}", is_error=True)

    return ToolResult(
        f"PDF saved with {eng}: {rel}\n"
        "Tell the user the path; they can open it from the file browser or /render --open."
    )


def t_map(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Repo map (proposals/map.md): the project's shape via xlii.repo_map.build_map —
    a thin client of the one engine (client-#1 doctrine), rooted at the project."""
    from xlii.repo_map import build_map

    scope = (args.get("path") or "").strip() or None
    detail = (args.get("detail") or "symbols").strip()
    depth = args.get("depth")
    if depth is not None:
        try:
            depth = int(depth)
        except (TypeError, ValueError):
            return ToolResult("map: depth must be an integer", is_error=True)
        if depth <= 0:
            return ToolResult("map: depth must be a positive integer", is_error=True)
    if scope:
        from xlii.seat_caps import seat_area_refusal, turn_seat

        other = seat_area_refusal(Path(ctx.project.project_root).resolve() / scope, turn_seat(ctx),
                                  desk_root=ctx.project.project_root)
        if other:
            return ToolResult(f"map: {other}", is_error=True)
    mount = _files_mount(ctx)
    if mount:
        try:
            lines = [rel for _addr, rel in _iter_remote_files(mount)]
        except Exception as e:
            return ToolResult(f"map: {e}", is_error=True)
        if scope:
            lines = [
                rel for rel in lines
                if rel == scope or rel.startswith(scope.rstrip("/") + "/")
            ]
        if depth is not None:
            lines = [rel for rel in lines if rel.count("/") < depth]
        text = "\n".join(f"- {rel}" for rel in lines) or "(empty mount)"
        return ToolResult(_cap_output(ctx, f"# map: {mount}\n\n{text}"))
    try:
        from xlii.seat_caps import turn_seat

        text = build_map(
            ctx.project.project_root, scope=scope, depth=depth, detail=detail,
            seat=turn_seat(ctx),
        )
    except ValueError as e:
        return ToolResult(f"map: {e}", is_error=True)
    return ToolResult(_cap_output(ctx, text))
