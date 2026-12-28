"""File, directory, and project-search tool handlers."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any, Optional

from xlii.tool_context import (
    ToolContext,
    ToolResult,
)
from xlii.tool_gating import _debug_marker_violation, _test_path_locked, write_path_refusal

from ._common import (
    _cap_output,
    _files_mount,
    _iter_remote_files,
    _join_mount,
    _mark_dirty,
    _hand_ctx,
    _resolve_in_project,
)


def _should_write_mount(ctx: ToolContext, relpath: str) -> bool:
    """App writes follow the Files mount; ``.xlii/`` and plan domains stay local."""
    if ctx.write_allow:
        return False
    from xlii.desk_files import is_xlii_relpath, writes_follow_files_mount

    if is_xlii_relpath(relpath or ""):
        return False
    return writes_follow_files_mount(ctx.project)


def _seat_mount_refusal(ctx: ToolContext) -> Optional[ToolResult]:
    """porter W4: a seat never writes to a remote — a desk whose files live on
    one (the Files mount) is written by the owner's own turn only; a seat asks
    porter (``transfer push``, on the owner's approve)."""
    from xlii.seat_caps import is_seat, turn_seat

    seat = turn_seat(ctx)
    if not is_seat(seat):
        return None
    return ToolResult(f"refused: this desk's files live on a remote ({_files_mount(ctx)}) — a seat never writes "
                      "to a remote; writing there is porter's (transfer push, on the owner's approve)",
                      is_error=True)


def _vfs_write_text(mount: str, rel: str, text: str) -> None:
    from xlii.addressing import vfs_mkdir, vfs_write

    addr = _join_mount(mount, rel)
    try:
        vfs_write(addr, text.encode("utf-8"))
        return
    except Exception:
        parts = Path(rel).parts
        acc: list[str] = []
        for part in parts[:-1]:
            acc.append(part)
            try:
                vfs_mkdir(_join_mount(mount, "/".join(acc)))
            except Exception:
                # Parent may already exist or the hop may create it on write.
                # vfs_write below is authoritative and raises if the write fails.
                pass
        vfs_write(addr, text.encode("utf-8"))


def _resolve_write_target(ctx: ToolContext, relpath: str) -> Path:
    """Resolve a WRITE target: inside project_root as usual, or — only when the
    profile carries an allow domain (plan-write-domain P0) — strictly inside one
    of the ``write_allow`` roots.

    The escape exists because the plans domain follows ``xli_dir``, which
    ``state_dir_override`` (preview mode) or a symlinked ``.xlii`` can place
    OUTSIDE project_root; without it every plan write would be refused as a
    project escape. It is safe: ``write_allow`` comes from the mode controller,
    never the model, and the read tools / ``_resolve_in_project`` itself stay
    project-confined."""
    try:
        return _resolve_in_project(ctx, relpath)
    except ValueError:
        if not ctx.write_allow:
            raise
        p = Path(relpath)
        if not p.is_absolute():
            p = ctx.project.project_root / relpath
        resolved = p.resolve()
        for root in ctx.write_allow:
            if resolved != Path(root) and resolved.is_relative_to(root):
                return resolved
        raise


def _notify_if_plan(ctx: ToolContext, path: Path) -> None:
    """Fire the plan listener when a file write landed in the plans domain —
    the planner rewriting current.md must repaint the strip/pane exactly like
    a plan_check does (plan-surface T1). Never fails the write."""
    try:
        plans_dir = (Path(ctx.project.xli_dir) / "plans").resolve()
        if path.resolve().parent == plans_dir:
            from xlii.plan_ops import notify_plan_changed

            notify_plan_changed()
    except Exception:
        # Plan-change notification is best-effort and must not block file writes.
        pass


# The node network's addresses a seat may READ through read_file / list_dir —
# the same remote:// places the owner browses (node-network N4). Writes stay on
# project files; nothing here writes.
REMOTE_READ_SCHEMES = ("remote", "sftp", "ftp", "dav", "smb", "gdrive")
REMOTE_READ_MAX_BYTES = 5_000_000


def _remote_address(path: Any) -> str:
    text = str(path or "").strip()
    scheme, sep, _ = text.partition("://")
    return text if sep and scheme.lower() in REMOTE_READ_SCHEMES else ""


def _remote_refusal(ctx: ToolContext, address: str, verb: str) -> Optional[str]:
    """The quarantine and the seat-area walls apply to a mounted drive's real
    path exactly as to a local one."""
    from xlii.addressing import vfs_stat
    from xlii.seat_caps import refuse_quarantine, seat_area_refusal, turn_seat

    try:
        node = vfs_stat(address)
    except Exception as e:  # noqa: BLE001 — a host that will not answer is the error
        return f"{verb}: {address}: {e}"
    real = str((getattr(node, "extra", None) or {}).get("path") or "")
    if real:
        why = refuse_quarantine(real) or seat_area_refusal(
            real, turn_seat(ctx),
            desk_root=getattr(getattr(ctx, "project", None), "project_root", None))
        if why:
            return f"{verb}: {why}"
    if verb == "read_file" and getattr(node, "size", None) and node.size > REMOTE_READ_MAX_BYTES:
        return (f"read_file: {address} is {node.size:,} bytes — over the "
                f"{REMOTE_READ_MAX_BYTES:,}-byte remote read cap")
    return None


def t_read_file(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    ctx = _hand_ctx(ctx)
    remote = _remote_address(args.get("path"))
    if remote and getattr(ctx, "operator_hand", False):
        return ToolResult("refused: Mojo's hand reads this machine's own files — an address is a seat's "
                          "to read; hand the ask to one", is_error=True)
    if remote:
        from xlii.addressing import vfs_read

        why = _remote_refusal(ctx, remote, "read_file")
        if why:
            return ToolResult(why, is_error=True)
        try:
            raw = vfs_read(remote)
        except Exception as e:  # noqa: BLE001
            return ToolResult(f"read_file: {remote}: {e}", is_error=True)
        if b"\x00" in raw[:4096]:
            return ToolResult(f"read_file: {remote} is a binary file ({len(raw):,} bytes) — "
                              "not shown as text", is_error=True)
        lines = raw.decode("utf-8", errors="replace").splitlines()
        offset = int(args.get("offset", 0))
        limit = int(args.get("limit", 0)) or None
        if offset or limit:
            lines = lines[offset:(offset + limit) if limit else len(lines)]
        numbered = "\n".join(f"{i+offset+1:6}\t{ln}" for i, ln in enumerate(lines))
        return ToolResult(_cap_output(ctx, numbered))
    mount = _files_mount(ctx)
    if mount:
        from xlii.addressing import vfs_read

        rel = args.get("path") or ""
        try:
            raw = vfs_read(_join_mount(mount, rel))
        except Exception as e:
            return ToolResult(f"file not found: {rel} ({e})", is_error=True)
        text = raw.decode("utf-8", errors="replace")
        offset = int(args.get("offset", 0))
        limit = int(args.get("limit", 0)) or None
        lines = text.splitlines()
        if offset or limit:
            end = offset + limit if limit else len(lines)
            lines = lines[offset:end]
        numbered = "\n".join(f"{i+offset+1:6}\t{ln}" for i, ln in enumerate(lines))
        return ToolResult(_cap_output(ctx, numbered))
    path = _resolve_in_project(ctx, args["path"])
    if not path.exists():
        return ToolResult(f"file not found: {args['path']}", is_error=True)
    if not path.is_file():
        return ToolResult(f"not a file: {args['path']}", is_error=True)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return ToolResult(f"read error: {e}", is_error=True)
    offset = int(args.get("offset", 0))
    limit = int(args.get("limit", 0)) or None
    lines = text.splitlines()
    if offset or limit:
        end = offset + limit if limit else len(lines)
        lines = lines[offset:end]
    numbered = "\n".join(f"{i+offset+1:6}\t{ln}" for i, ln in enumerate(lines))
    return ToolResult(_cap_output(ctx, numbered))


def t_write_file(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    if _test_path_locked(ctx, args["path"]):
        return ToolResult(
            "refused: test files are locked during autonomous loop (cross-vendor judges)",
            is_error=True,
        )
    if ctx.debug_instrument:
        return ToolResult(
            "refused: debug Instrument phase adds marked log lines to existing files "
            "via edit_file — no new files. /debug next to reach the Fix phase.",
            is_error=True,
        )
    if _should_write_mount(ctx, args["path"]):
        refused = _seat_mount_refusal(ctx)
        if refused is not None:
            return refused
        mount = _files_mount(ctx)
        try:
            _vfs_write_text(mount, args["path"], args["content"])
        except Exception as e:
            return ToolResult(f"write error: {args['path']} ({e})", is_error=True)
        return ToolResult(f"wrote {args['path']} ({len(args['content'])} bytes)")
    path = _resolve_write_target(ctx, args["path"])
    refusal = write_path_refusal(ctx, path)
    if refusal is not None:
        return ToolResult(refusal, is_error=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(args["content"], encoding="utf-8")
    _mark_dirty(ctx, path)
    _notify_if_plan(ctx, path)
    return ToolResult(f"wrote {args['path']} ({len(args['content'])} bytes)")


def t_edit_file(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    if _test_path_locked(ctx, args["path"]):
        return ToolResult(
            "refused: test files are locked during autonomous loop (cross-vendor judges)",
            is_error=True,
        )
    old = args["old_string"]
    new = args["new_string"]
    replace_all = bool(args.get("replace_all", False))
    if _should_write_mount(ctx, args["path"]):
        from xlii.addressing import vfs_read

        refused = _seat_mount_refusal(ctx)
        if refused is not None:
            return refused
        mount = _files_mount(ctx)
        rel = args["path"]
        try:
            text = vfs_read(_join_mount(mount, rel)).decode("utf-8")
        except Exception as e:
            return ToolResult(f"file not found: {rel} ({e})", is_error=True)
        if old not in text:
            return ToolResult("old_string not found in file", is_error=True)
        if not replace_all and text.count(old) > 1:
            return ToolResult(
                f"old_string is not unique ({text.count(old)} occurrences); "
                "use replace_all=true or include more context",
                is_error=True,
            )
        viol = _debug_marker_violation(ctx, old, new)
        if viol:
            return ToolResult(viol, is_error=True)
        new_text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
        try:
            _vfs_write_text(mount, rel, new_text)
        except Exception as e:
            return ToolResult(f"write error: {rel} ({e})", is_error=True)
        return ToolResult(f"edited {rel}")
    path = _resolve_write_target(ctx, args["path"])
    refusal = write_path_refusal(ctx, path)
    if refusal is not None:
        return ToolResult(refusal, is_error=True)
    if not path.exists():
        return ToolResult(f"file not found: {args['path']}", is_error=True)
    text = path.read_text(encoding="utf-8")
    if old not in text:
        return ToolResult("old_string not found in file", is_error=True)
    if not replace_all and text.count(old) > 1:
        return ToolResult(
            f"old_string is not unique ({text.count(old)} occurrences); "
            "use replace_all=true or include more context",
            is_error=True,
        )
    viol = _debug_marker_violation(ctx, old, new)
    if viol:
        return ToolResult(viol, is_error=True)
    new_text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    path.write_text(new_text, encoding="utf-8")
    _mark_dirty(ctx, path)
    _notify_if_plan(ctx, path)
    return ToolResult(f"edited {args['path']}")

def t_list_dir(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    remote = _remote_address(args.get("path"))
    if remote:
        from xlii.addressing import vfs_list

        why = _remote_refusal(ctx, remote, "list_dir")
        if why:
            return ToolResult(why, is_error=True)
        try:
            nodes = vfs_list(remote)
        except Exception as e:  # noqa: BLE001
            return ToolResult(f"list_dir: {remote}: {e}", is_error=True)
        entries = [f"{n.name}{'/' if n.kind == 'container' else ''}  {n.address}"
                   for n in sorted(nodes, key=lambda n: (n.kind != "container", (n.name or "").lower()))]
        return ToolResult(_cap_output(ctx, "\n".join(entries) or "(empty)"))
    mount = _files_mount(ctx)
    if mount:
        from xlii.addressing import vfs_list

        rel = args.get("path", ".")
        try:
            nodes = vfs_list(_join_mount(mount, rel))
        except Exception as e:
            return ToolResult(f"not a directory: {rel} ({e})", is_error=True)
        entries = []
        for node in sorted(nodes, key=lambda n: n.name or ""):
            marker = "/" if node.kind == "container" else ""
            entries.append(f"{node.name}{marker}")
        return ToolResult("\n".join(entries) or "(empty)")
    path = _resolve_in_project(ctx, args.get("path", "."))
    if not path.is_dir():
        return ToolResult(f"not a directory: {args.get('path', '.')}", is_error=True)
    from xlii.seat_caps import seat_area_refusal, turn_seat

    seat = turn_seat(ctx)
    entries = []
    for child in sorted(path.iterdir()):
        if seat and seat_area_refusal(child, seat, desk_root=ctx.project.project_root):
            continue                          # another seat's area, or a link into one: not listed
        marker = "/" if child.is_dir() else ""
        entries.append(f"{child.name}{marker}")
    return ToolResult("\n".join(entries) or "(empty)")


def _iter_searchable_files(ctx: ToolContext):
    """Walk project files, skipping everything the sync ignore rules skip
    (.git, venvs, node_modules, secrets, …). Stops glob/grep from burning the
    30k output budget on noise the model should never see."""
    from xlii.ignore import containment_filter, load_ignore_spec
    from xlii.seat_caps import quarantine_filter, seat_area_filter, turn_seat

    root = ctx.project.project_root
    spec = load_ignore_spec(root, ctx.project.extra_ignores)
    quarantined = quarantine_filter(root)     # porter's inbox and ledger (a link to them too): never searched
    others = seat_area_filter(root, turn_seat(ctx))   # on a seat's turn: another seat's area, skipped
    outside = containment_filter(root)        # a link out of the project, or the grant journals: never searched
    secret = None
    if getattr(ctx, "operator_hand", False):
        # Mojo's hand: a desk that holds a secret place never has it searched
        from xlii.operator_hand import read_refusal

        def secret(p: Path) -> bool:
            return read_refusal(p, desk_root=root) is not None
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if spec.match_file(rel) or spec.match_file(rel + "/"):
            continue
        if quarantined(path) or others(path) or outside(path):
            continue
        if secret is not None and secret(path):
            continue
        yield path, rel


def t_glob(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    ctx = _hand_ctx(ctx)
    pattern = args["pattern"]
    mount = _files_mount(ctx)
    if mount:
        matches = sorted(
            rel for _addr, rel in _iter_remote_files(mount)
            if fnmatch.fnmatch(rel, pattern)
        )
    else:
        matches = sorted(
            rel for _p, rel in _iter_searchable_files(ctx)
            if fnmatch.fnmatch(rel, pattern)
        )
    if not matches:
        return ToolResult("(no matches)")
    return ToolResult(_cap_output(ctx, "\n".join(matches)))


def t_grep(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    ctx = _hand_ctx(ctx)
    pattern = args["pattern"]
    glob_pat = args.get("glob")
    case_insensitive = bool(args.get("case_insensitive", False))
    flags = re.IGNORECASE if case_insensitive else 0
    try:
        rx = re.compile(pattern, flags)
    except re.error as e:
        return ToolResult(f"invalid regex: {e}", is_error=True)
    out_lines: list[str] = []
    mount = _files_mount(ctx)
    if mount:
        from xlii.addressing import vfs_read

        for addr, rel in _iter_remote_files(mount):
            if glob_pat and not fnmatch.fnmatch(rel, glob_pat):
                continue
            try:
                text = vfs_read(addr).decode("utf-8", errors="replace")
            except Exception:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    out_lines.append(f"{rel}:{i}: {line.rstrip()}")
    else:
        for path, rel in _iter_searchable_files(ctx):
            if glob_pat and not fnmatch.fnmatch(rel, glob_pat):
                continue
            try:
                with path.open("r", encoding="utf-8", errors="replace") as f:
                    for i, line in enumerate(f, 1):
                        if rx.search(line):
                            out_lines.append(f"{rel}:{i}: {line.rstrip()}")
            except OSError:
                continue
    if not out_lines:
        return ToolResult("(no matches)")
    return ToolResult(_cap_output(ctx, "\n".join(out_lines)))


def _extract_snippet(text: str, terms: list[str], *, width: int = 240) -> str:
    """Return a short, single-line snippet around the first query-term hit."""
    lower = text.lower()
    pos = len(text)
    for term in terms:
        i = lower.find(term)
        if i >= 0:
            pos = min(pos, i)
    if pos >= len(text):
        clean = " ".join(text.split())
        return clean[: width - 1] + "…" if len(clean) > width else clean
    start = max(0, pos - width // 4)
    end = min(len(text), start + width)
    clean = " ".join(text[start:end].split())
    return clean[: width - 1] + "…" if len(clean) > width else clean


def _mount_search_hits(mount: str, query: str, limit: int) -> list[tuple[str, str, float]]:
    """Term-ranked search over a remote Files mount — the pointer-desk floor."""
    from xlii.addressing import vfs_read

    terms = [t.lower() for t in re.findall(r"[A-Za-z0-9_]+", query)]
    if not terms:
        return []

    hits: list[tuple[str, str, float]] = []
    for addr, rel in _iter_remote_files(mount):
        try:
            text = vfs_read(addr).decode("utf-8", errors="replace")
        except Exception:
            continue
        lower = text.lower()
        score = float(sum(lower.count(t) for t in terms))
        if score <= 0:
            continue
        hits.append((rel, _extract_snippet(text, terms), score))

    hits.sort(key=lambda h: h[2], reverse=True)
    return hits[:limit]


def _mount_search_text(mount: str, query: str, limit: int) -> str:
    """Format a Files-mount search like the local-index result block."""
    hits = _mount_search_hits(mount, query, limit)
    if not hits:
        return (
            "(no results — searched the Files mount directly; "
            "use grep for exact matches or list_dir to browse)"
        )
    out = []
    for i, (rel, snippet, score) in enumerate(hits, 1):
        out.append(f"[{i}] {rel}  (mount score={score:.0f})\n{snippet}")
    return (
        "\n\n---\n\n".join(out)
        + f"\n\n[searched the Files mount ({mount}) — no local index on this desk]"
    )


def _wiki_search_block(ctx: ToolContext, query: str, limit: int) -> Optional[str]:
    """A trust-tagged result block for the project's wiki pages, or None when there are no hits.

    The wiki is *always local* (never in Collections yet), so this runs regardless of the backend
    and is merged into every path below — the project's distilled semantic memory is retrievable in
    every mode. ✓ pages are trusted; **? UNVERIFIED** pages are recorded-but-unchecked and flagged
    loudly (same posture as attaching one)."""
    xli_dir = getattr(ctx.project, "xli_dir", None)
    if xli_dir is None:
        return None
    from xlii.wiki import search_pages

    hits = search_pages(xli_dir, query, limit)
    if not hits:
        return None
    lines = []
    for i, (name, snippet, score, verified) in enumerate(hits, 1):
        mark = "✓ verified" if verified else "? UNVERIFIED"
        clean = " ".join(snippet.split())
        lines.append(f"[W{i}] wiki://{name}  ({mark}, bm25={score:.2f})\n{clean}")
    return ("=== wiki — project semantic memory (✓ trusted · ? UNVERIFIED = recorded but "
            "unchecked) ===\n\n" + "\n\n".join(lines))


def t_search_project(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    from xlii.child_env import guest_turn

    if guest_turn():
        return ToolResult(
            "Project and conversation memory search is not available on a guest's turn.",
            is_error=True,
        )
    query = args["query"]
    limit = int(args.get("limit", 10))
    mode = args.get("retrieval_mode", ctx.cfg.retrieval_mode)

    # Wiki pages are always local — search them once and merge into whatever the file/Collections
    # backend returns, so distilled semantic memory surfaces in every mode.
    wiki_block = _wiki_search_block(ctx, query, limit)

    def _finish(text: str, *, is_error: bool = False) -> ToolResult:
        if not wiki_block:
            return ToolResult(_cap_output(ctx, text), is_error=is_error)
        # The wiki has hits: on a primary error, serve the wiki alone (not an error); otherwise
        # append it below the primary results.
        body = wiki_block if is_error else (text + "\n\n---\n\n" + wiki_block)
        return ToolResult(_cap_output(ctx, body))

    # Two programs (open-home P1a): local kind keeps today's empty-id branch;
    # remote kinds route through get_backend + ComposedBackend degrade floor.
    from xlii.storage_backend import (
        LocalBackend,
        compose_with_local_floor,
        get_backend,
        project_storage_kind,
    )

    # The index is the desk's, built for every reader: on a seat's turn a hit in
    # another seat's area (a link the sync followed, a tracked .xlii/) is dropped.
    from xlii.seat_caps import seat_area_filter, turn_seat

    others = seat_area_filter(ctx.project.project_root, turn_seat(ctx))

    def _mine(source: str) -> bool:
        return not others(Path(ctx.project.project_root) / str(source or ""))

    if project_storage_kind(ctx.project) == "local":
        # Local-only project: serve from LocalBackend (protocol) first; fall
        # back to the LocalIndex floor text when the backend store is empty.
        from xlii.storage import local_search_text

        backend = LocalBackend(ctx.project, cfg=getattr(ctx, "cfg", None))
        hits = [h for h in backend.search(query, limit=limit) if _mine(h.source)]
        if hits:
            from xlii.fabric import recall_label

            out = []
            for i, h in enumerate(hits, 1):
                header = f"[{i}] {recall_label(h.source)}" + (
                    f"  (score={h.score:.3f})" if isinstance(h.score, float) else ""
                )
                # LocalBackend returns full content; keep snippets lean.
                body = " ".join(h.text.split())
                if len(body) > 240:
                    body = body[:239] + "…"
                out.append(header + "\n" + body)
            return _finish(
                "\n\n---\n\n".join(out)
                + "\n\n[searched the LOCAL backend — offline/local mode]"
            )
        text = local_search_text(ctx.project, query, limit, keep=_mine)
        mount = _files_mount(ctx)
        if text is None:
            if mount:
                return _finish(_mount_search_text(mount, query, limit))
            return _finish("(no local index yet — run /sync once to build it)", is_error=True)
        if mount and text.startswith("(no results — local index)"):
            return _finish(_mount_search_text(mount, query, limit))
        return _finish(text)
    # Remote kinds: primary backend + LocalIndex floor (OQ 5). Banner text preserved.
    from xlii.storage import local_search_text

    composed = compose_with_local_floor(
        get_backend(ctx.clients, ctx.project, cfg=getattr(ctx, "cfg", None)),
        ctx.project,
    )
    hits = [h for h in composed.search(query, limit=limit, retrieval_mode=mode) if _mine(h.source)]
    if composed.degraded_from is not None:
        e = composed.degraded_from
        text = local_search_text(ctx.project, query, limit, keep=_mine)
        if text is not None:
            return _finish(
                f"[remote search failed: {type(e).__name__} — degraded to local index]\n\n" + text
            )
        return _finish(f"search failed: {e}", is_error=True)
    if not hits:
        return _finish("(no results)")
    from xlii.fabric import recall_label

    out = []
    for i, h in enumerate(hits, 1):
        header = f"[{i}] {recall_label(h.source)}" + (
            f"  (score={h.score:.3f})" if isinstance(h.score, float) else ""
        )
        out.append(header + "\n" + h.text.strip())
    return _finish("\n\n---\n\n".join(out))
