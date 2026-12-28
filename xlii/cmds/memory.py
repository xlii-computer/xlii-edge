"""``xlii memory`` — Pinecone namespace housekeeping (open-home P1e), and
moving a project's memory to the drive store or restoring one from Drive
(proposals/drive-memory.md D2)."""

from __future__ import annotations

import argparse
from pathlib import Path

from xlii.config import GlobalConfig, ProjectConfig
from xlii.storage_backend import project_storage_kind
from xlii.storage_pinecone import (
    LEDGER_DB,
    PineconeBackend,
    delete_namespace,
    ensure_install_id,
    namespaces_for_install,
    pinecone_block,
)
from xlii.ui import console


def cmd_memory_gc(args: argparse.Namespace) -> int:
    cfg = GlobalConfig.load()
    install_id = ensure_install_id(cfg)
    index = (pinecone_block(cfg).get("index") or "xlii").strip()
    own, foreign = namespaces_for_install(cfg, index, install_id)
    if args.drop_index:
        if foreign:
            console.print(
                "[red]refusing --drop-index: foreign-install namespace(s) remain[/red]"
            )
            for ns in foreign:
                console.print(f"  [yellow]{ns}[/yellow]")
            return 1
        from xlii.storage_pinecone import delete_index

        delete_index(cfg, index)
        console.print(f"[green]✓[/green] dropped index {index}")
        return 0
    if not own:
        console.print("[dim]no namespaces for this install_id[/dim]")
        return 0
    for ns in own:
        delete_namespace(cfg, index, ns)
        console.print(f"[green]✓[/green] deleted namespace {ns}")
    return 0


def cmd_memory_reindex(args: argparse.Namespace) -> int:
    project = ProjectConfig.load(Path("."))
    if project is None or project_storage_kind(project) != "pinecone":
        console.print("[red]memory reindex requires a pinecone project in cwd[/red]")
        return 1
    storage_ref = (project.storage_ref or "").strip()
    if "/" not in storage_ref:
        console.print(f"[red]invalid storage_ref: {storage_ref!r}[/red]")
        return 1
    cfg = GlobalConfig.load()
    if getattr(args, "repair_ledger", False):
        backend = PineconeBackend(project, cfg)
        backend.rebuild_ledger_from_namespace()
        console.print("[green]✓[/green] rebuilt ledger from namespace scan")
        return 0
    index, namespace = storage_ref.split("/", 1)
    delete_namespace(cfg, index, namespace)
    ledger = project.xli_dir / LEDGER_DB
    if ledger.exists():
        ledger.unlink()
    console.print(
        "[green]✓[/green] wiped namespace "
        f"[dim]{namespace}[/dim] — run [cyan]xlii sync[/cyan] to rebuild vectors"
    )
    return 0


def _say(line: str) -> None:
    from rich.markup import escape

    console.print(escape(line))


def cmd_memory_move(args: argparse.Namespace) -> int:
    """Move one project's memory from its xAI Collection to the drive store."""
    from rich.prompt import Confirm

    from xlii.client import Clients, MissingCredentials
    from xlii.memory_move import MoveError, move_to_drive, plan_move

    cfg = GlobalConfig.load()
    project = ProjectConfig.load(Path(args.path).resolve())
    if project is None:
        console.print(f"[red]no xlii project at {args.path}[/red]")
        return 1
    if project_storage_kind(project) == "drive":
        console.print(f"[dim]{project.name} already keeps its memory on Drive ({project.storage_ref})[/dim]")
        return 0
    clients = None
    if not args.from_files:
        try:
            clients = Clients.from_config(cfg)
        except MissingCredentials as e:
            console.print(f"[red]the move reads the Collection first, with an xAI key: {e} — "
                          "`--from-files` moves from the project's files alone[/red]")
            return 1
    try:
        if args.from_files:
            if not args.yes and not Confirm.ask(
                    f"move {project.name}'s memory to Google Drive from its files alone?", default=False):
                console.print("[yellow]nothing changed.[/yellow]")
                return 1
        elif not args.yes:
            plan = plan_move(clients, project, cfg)
            for line in plan.lines():
                _say(line)
            if not Confirm.ask(f"move {project.name}'s memory to Google Drive?", default=False):
                console.print("[yellow]nothing changed.[/yellow]")
                return 1
        stats = move_to_drive(clients, project, cfg, fetch=args.fetch, from_files=args.from_files, say=_say)
    except MoveError as e:
        console.print(f"[red]{e}[/red]")
        return 1
    _say(f"sync: {stats.summary()}")
    prev = (project.storage_meta or {}).get("previous_collection_id", "")
    if prev:
        _say(f"the Collection {prev} is kept; no project claims it now, so `xlii gc` lists it "
             "for you to delete once you are sure")
    return 0 if not stats.failed else 1


def cmd_memory_restore(args: argparse.Namespace) -> int:
    """Restore a project from Drive, or list the projects there."""
    from xlii.google_oauth import GoogleAuthError
    from xlii.memory_move import MoveError, drive_projects, restore

    cfg = GlobalConfig.load()
    try:
        if not args.ref:
            refs = drive_projects()
            if not refs:
                console.print("[dim]no xlii projects on Drive yet[/dim]")
            for ref in refs:
                _say(ref)
            return 0
        into = Path(args.into or args.ref.rstrip("/").rsplit("/", 1)[-1])
        stats = restore(args.ref, into, cfg, say=_say)
    except (MoveError, GoogleAuthError) as e:
        console.print(f"[red]{e}[/red]")
        return 1
    _say(f"sync: {stats.summary()}")
    return 0


def register(sub) -> None:
    p = sub.add_parser("memory", help="Project memory: move to Drive, restore from Drive, Pinecone housekeeping.")
    mem = p.add_subparsers(dest="memory_cmd", required=True)

    p_mv = mem.add_parser("move", help="Move a project's memory from its xAI Collection to Google Drive.")
    p_mv.add_argument("path", nargs="?", default=".", help="The project (default: here).")
    p_mv.add_argument("--to", choices=("drive",), default="drive", help="Where to (drive).")
    p_mv.add_argument("--fetch", action="store_true",
                      help="Save documents found only in the Collection into collection-only/ first.")
    p_mv.add_argument("--from-files", action="store_true",
                      help="Move from the project's files alone, without reading the Collection "
                           "(when it cannot be read; anything only in it stays there).")
    p_mv.add_argument("--yes", action="store_true", help="Skip the plan's question.")
    p_mv.set_defaults(func=cmd_memory_move)

    p_rs = mem.add_parser("restore", help="Restore a project from Google Drive (no ref: list them).")
    p_rs.add_argument("ref", nargs="?", default="", help="The project's folder, e.g. xlii/notes-0123456789ab.")
    p_rs.add_argument("--into", default="", help="The folder to restore into (default: the folder's name, here).")
    p_rs.set_defaults(func=cmd_memory_restore)

    p_gc = mem.add_parser("gc", help="Delete namespaces owned by this install_id.")
    p_gc.add_argument(
        "--drop-index",
        action="store_true",
        help="Drop the shared index (refused if foreign namespaces remain).",
    )
    p_gc.set_defaults(func=cmd_memory_gc)

    p_re = mem.add_parser("reindex", help="Fail-closed re-embed this project's namespace.")
    p_re.add_argument("--repair-ledger", action="store_true", help="Rebuild sidecar from namespace.")
    p_re.set_defaults(func=cmd_memory_reindex)
