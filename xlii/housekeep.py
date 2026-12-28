"""Housekeeping wizard — compose scan, registry prune, persona tapes, gc preview.

``xlii housekeep`` and ``xlii onboard --housekeep`` share this kernel. Nothing
here is nuclear — ``destroy-all`` stays on the deny ladder.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from xlii.persona import CHAT_STATE_DIR, list_personas
from xlii.project_scan import (
    adopt_discovered_projects,
    default_scan_roots,
    discover_unregistered_projects,
    format_discovered_line,
)
from xlii.registry import Registry
from xlii.transcript import clear_turns, count_turns


@dataclass
class PersonaTapeRow:
    name: str
    turns: int
    turns_dir: Path


@dataclass
class HousekeepReport:
    """What the wizard did or planned."""

    registered: int = 0
    scan_skipped: int = 0
    pruned_registry: int = 0
    forgot_personas: list[str] = field(default_factory=list)
    forgot_turns: int = 0
    messages: list[str] = field(default_factory=list)


def list_persona_tapes() -> list[PersonaTapeRow]:
    rows: list[PersonaTapeRow] = []
    seen: set[str] = set()
    for persona in list_personas():
        seen.add(persona.name)
        rows.append(
            PersonaTapeRow(
                name=persona.name,
                turns=count_turns(persona.turns_dir),
                turns_dir=persona.turns_dir,
            )
        )
    if CHAT_STATE_DIR.is_dir():
        for child in sorted(CHAT_STATE_DIR.iterdir()):
            if not child.is_dir() or child.name in seen:
                continue
            turns_dir = child / "turns"
            rows.append(
                PersonaTapeRow(
                    name=child.name,
                    turns=count_turns(turns_dir),
                    turns_dir=turns_dir,
                )
            )
    return sorted(rows, key=lambda r: (-r.turns, r.name.lower()))


def prune_dead_registry(*, dry_run: bool = False) -> list[Any]:
    reg = Registry.load()
    dead = reg.prune_dead()
    if dead and not dry_run:
        reg.save()
    return dead


def forget_persona_tapes(
    names: list[str],
    *,
    dry_run: bool = False,
) -> int:
    """Clear turn files for named personas. Returns total turns removed."""
    total = 0
    want = {n.strip().lower() for n in names if (n or "").strip()}
    for row in list_persona_tapes():
        if row.name.lower() not in want:
            continue
        if dry_run:
            total += row.turns
            continue
        total += clear_turns(row.turns_dir)
    return total


def run_project_scan(
    *,
    roots: Optional[list[Path]] = None,
    assume_yes: bool = False,
    dry_run: bool = False,
    prompt: Optional[Callable[[str], str]] = None,
    include_chat_islands: bool = False,
) -> tuple[list[Any], int, int]:
    """Discover and optionally adopt. Returns (found, registered, skipped)."""
    scan_roots = roots or default_scan_roots()
    found = discover_unregistered_projects(
        scan_roots,
        include_chat_islands=include_chat_islands,
    )
    if dry_run or not found:
        return found, 0, len(found) if dry_run else 0
    registered, skipped = adopt_discovered_projects(
        found,
        assume_yes=assume_yes,
        prompt=prompt,
    )
    return found, registered, skipped


def print_scan_preview(found: list[Any], console: Any) -> None:
    if not found:
        console.print("[dim]no unregistered .xlii projects found under scan roots[/dim]")
        return
    console.print(f"[bold]unregistered projects[/bold] ({len(found)})")
    for item in found:
        console.print(f"  · {format_discovered_line(item)}")


def print_persona_tape_table(rows: list[PersonaTapeRow], console: Any) -> None:
    if not rows:
        console.print("[dim]no persona chat islands found[/dim]")
        return
    console.print("[bold]persona mouth tapes[/bold] [dim](/forget clears one)[/dim]")
    for row in rows:
        console.print(
            f"  · {row.name:<12} {row.turns:>4} turn(s)  "
            f"[dim]{row.turns_dir}[/dim]"
        )


def run_housekeep_menu(
    *,
    console: Any,
    confirm_fn: Callable[[str], bool],
) -> HousekeepReport:
    """Interactive housekeeping wizard."""
    report = HousekeepReport()

    while True:
        from xlii.project_resolver import project_is_alive

        reg2 = Registry.load()
        ghosts = sum(1 for e in reg2.entries if not project_is_alive(e))
        tapes = list_persona_tapes()
        tape_total = sum(r.turns for r in tapes)

        console.print("\n[bold]xlii housekeep[/bold] [dim]— tidy this machine[/dim]")
        console.print(
            f"  registry {len(reg2.entries)} row(s)"
            + (f" · [yellow]{ghosts} ghost(s)[/yellow]" if ghosts else "")
        )
        console.print(f"  persona tapes {tape_total} turn(s) across {len(tapes)} mouth(s)")
        console.print()
        console.print("  [cyan]1[/cyan]  scan disk for .xlii projects · adopt into registry")
        console.print("  [cyan]2[/cyan]  prune dead registry rows (path gone)")
        console.print("  [cyan]3[/cyan]  forget persona chat tapes")
        console.print("  [cyan]4[/cyan]  preview orphan Collections [dim](xlii gc --dry-run)[/dim]")
        console.print("  [cyan]5[/cyan]  inventory teardown map [dim](onboard --leave)[/dim]")
        console.print("  [cyan]6[/cyan]  run doctor")
        console.print("  [cyan]0[/cyan]  done")
        choice = (console.input("\nchoice [0-6]: ") or "").strip()

        if choice in ("0", "q", "quit", ""):
            break
        if choice == "1":
            found, reg_n, skip_n = run_project_scan(
                prompt=lambda m: console.input(m),
            )
            print_scan_preview(found, console)
            report.registered += reg_n
            report.scan_skipped += skip_n
            if reg_n:
                console.print(f"[green]✓[/green] registered {reg_n} project(s)")
            continue
        if choice == "2":
            dead = prune_dead_registry()
            if not dead:
                console.print("[dim]no ghost registry rows[/dim]")
                continue
            for e in dead:
                console.print(f"  [dim]prune[/dim] {e.name}  {e.path}")
            if confirm_fn(f"prune {len(dead)} ghost row(s)? [y/N] "):
                prune_dead_registry(dry_run=False)
                report.pruned_registry += len(dead)
                console.print(f"[green]✓[/green] pruned {len(dead)} row(s)")
            continue
        if choice == "3":
            print_persona_tape_table(tapes, console)
            raw = (console.input(
                "\nforget which mouths? (name, comma-separated, or [bold]all[/bold]): "
            ) or "").strip()
            if not raw:
                continue
            names = (
                [r.name for r in tapes]
                if raw.lower() == "all"
                else [p.strip() for p in raw.replace(",", " ").split() if p.strip()]
            )
            n = sum(
                count_turns(r.turns_dir)
                for r in tapes
                if r.name.lower() in {x.lower() for x in names}
            )
            if not n:
                console.print("[dim]nothing to forget[/dim]")
                continue
            if confirm_fn(f"delete {n} turn file(s) for {', '.join(names)}? [y/N] "):
                removed = forget_persona_tapes(names)
                report.forgot_personas.extend(names)
                report.forgot_turns += removed
                console.print(f"[green]✓[/green] forgot {removed} turn(s)")
            continue
        if choice == "4":
            import argparse

            from xlii.cmds.project.gc import cmd_gc

            console.print("[dim]running xlii gc --dry-run…[/dim]")
            cmd_gc(argparse.Namespace(dry_run=True, yes=False))
            if confirm_fn("run [cyan]xlii gc --yes[/cyan] now? [y/N] "):
                cmd_gc(argparse.Namespace(dry_run=False, yes=True))
            continue
        if choice == "5":
            from xlii.onboard import build_leave_inventory

            from xlii.config import GlobalConfig

            inv = build_leave_inventory(GlobalConfig.load())
            console.print("\n[bold]teardown layers[/bold] [dim](plan only)[/dim]")
            for layer in inv.get("layers") or []:
                cmd = layer.get("command") or layer.get("path") or ""
                note = layer.get("note") or ""
                console.print(f"  [cyan]{cmd}[/cyan]  [dim]{note}[/dim]")
            continue
        if choice == "6":
            import argparse

            from xlii.cmds.diag import run_doctor

            run_doctor(argparse.Namespace(online=False, migrate_legacy=False, dry_run=False))
            continue
        console.print("[yellow]pick 0–6[/yellow]")

    return report
