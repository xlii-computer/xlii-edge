"""Quentin's free desk helpers & read-only spend ledger view (``quentin`` card, #65).

``python -m xlii.instrument_scripts.quentin <verb> …``:
- ``init``: create ``~/.xlii/agents/quentin/desk/films/<name>/`` and write ``brief.md``
- ``brief``: save scribe's script (stdin, ``DATA_PARAMS``) to ``script.md``
- ``stage``: verify ``keyframe.png`` and ``score.mp3`` inside the folder and
  write ``production.json`` with zero SLOPCANNON gate keys
- ``deliver``: print the finished piece summary on quentin's desk + read-only
  per-film spend summary from ``<config>/quentin/ledger/<name>.jsonl``
- ``ledger``: read-only status of quentin's daily caps and spend

Spends nothing and never writes the house spend ledger.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, play, whole, write_new
from xlii.quentin_spend import format_cap_status, normalize_film_slug

DATA_PARAMS = {"brief": ("reply",)}


def _film_dir(name: str, *, must_exist: bool) -> Path:
    from xlii.agent_desk import agent_desk_root

    try:
        slug = normalize_film_slug(name)
    except ValueError as e:
        raise Refusal(str(e)) from None
    if not slug:
        raise Refusal("film name is required")
    root = (agent_desk_root("quentin") / "films").resolve()
    folder = (root / slug).resolve()
    if folder.parent != root:
        raise Refusal(f"invalid film folder: {name!r}")
    if must_exist and not folder.is_dir():
        raise Refusal(f"no film folder {slug!r} on quentin's desk ({folder})")
    if not must_exist and folder.exists():
        raise Refusal(f"film {slug!r} already exists on quentin's desk ({folder}) — pick a new name")
    return folder


def _check_regular_inside(folder: Path, rel: str) -> Path:
    p = folder / rel
    if p.is_symlink() or not p.is_file():
        raise Refusal(f"missing {rel} inside {folder} (must be a regular file, not a symlink)")
    resolved = p.resolve()
    if resolved.parent != folder.resolve():
        raise Refusal(f"{rel} escapes {folder}")
    if p.stat().st_size <= 0:
        raise Refusal(f"{rel} is empty")
    return p


def v_init(a: argparse.Namespace) -> str:
    brief = " ".join(str(a.brief or "").split())
    if not brief:
        raise Refusal("brief is required")
    folder = _film_dir(a.name, must_exist=False)
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    doc = (
        f"# {a.name}\n\n"
        f"- brief: {brief}\n"
        f"- max_credits: {a.max_credits}\n"
    )
    write_new(folder / "brief.md", lambda fh: fh.write(doc.encode("utf-8")))
    return f"initialized {folder} (max_credits={a.max_credits})"


def v_brief(a: argparse.Namespace) -> str:
    folder = _film_dir(a.name, must_exist=True)
    text = sys.stdin.read(64_000).strip()
    if not text:
        raise Refusal("scribe's script reply was empty")
    target = folder / "script.md"
    if target.is_symlink():
        raise Refusal("script.md is a symlink")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    return f"saved script ({len(text)} chars) -> {target}"


def v_stage(a: argparse.Namespace) -> str:
    folder = _film_dir(a.name, must_exist=True)
    _check_regular_inside(folder, "keyframe.png")
    _check_regular_inside(folder, "score.mp3")
    script_path = folder / "script.md"
    script_rel = "script.md" if script_path.is_file() and not script_path.is_symlink() else ""
    brief = " ".join(str(a.brief or "").split())
    # Never write SLOPCANNON gate keys (rightsAccepted, approve) into production.json:
    # those ride only on the owner's approved /play slopcannon run line.
    prod: dict[str, Any] = {
        "title": a.name,
        "brief": brief,
        "song": "score.mp3",
        "references": ["keyframe.png"],
    }
    if script_rel:
        prod["bible"] = script_rel
    target = folder / "production.json"
    if target.is_symlink():
        raise Refusal("production.json is a symlink")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(prod, indent=2) + "\n")
    return f"staged {target} (song=score.mp3, references=[keyframe.png])"


def v_deliver(a: argparse.Namespace) -> str:
    from xlii.config import GlobalConfig

    folder = _film_dir(a.name, must_exist=True)
    files = sorted(p.name for p in folder.iterdir() if p.is_file() and not p.is_symlink())
    cfg = GlobalConfig.load()
    summary = format_cap_status(cfg, seat="quentin", film=a.name)
    return (
        f"quentin delivered {a.name} -> {folder}\n"
        f"files: {', '.join(files) if files else '(none)'}\n"
        f"{summary}"
    )


def v_ledger(a: argparse.Namespace) -> str:
    from xlii.config import GlobalConfig

    film = str(a.film or "").strip()
    if film:
        try:
            film = normalize_film_slug(film)
        except ValueError as e:
            raise Refusal(str(e)) from None
    cfg = GlobalConfig.load()
    return format_cap_status(cfg, seat="quentin", film=film)


def check_params(action_id: str, params: dict[str, Any]) -> str:
    if action_id in ("init", "brief", "stage", "deliver"):
        name = str(params.get("name") or "").strip()
        if not name:
            return "name is required"
        try:
            normalize_film_slug(name)
        except ValueError as e:
            return str(e)
    if action_id == "ledger":
        film = str(params.get("film") or "").strip()
        if film:
            try:
                normalize_film_slug(film)
            except ValueError as e:
                return str(e)
    return ""


def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.quentin", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)

    s = sub.add_parser("init")
    s.add_argument("--name", required=True)
    s.add_argument("--brief", required=True)
    s.add_argument("--max-credits", dest="max_credits", type=whole, default=100)
    s.set_defaults(verb_fn=v_init)

    s = sub.add_parser("brief")
    s.add_argument("--name", required=True)
    s.set_defaults(verb_fn=v_brief)

    s = sub.add_parser("stage")
    s.add_argument("--name", required=True)
    s.add_argument("--brief", default="")
    s.set_defaults(verb_fn=v_stage)

    s = sub.add_parser("deliver")
    s.add_argument("--name", required=True)
    s.set_defaults(verb_fn=v_deliver)

    s = sub.add_parser("ledger")
    s.add_argument("--film", default="")
    s.set_defaults(verb_fn=v_ledger)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


__all__ = ["DATA_PARAMS", "build_parser", "check_params", "main"]

if __name__ == "__main__":
    sys.exit(main())
