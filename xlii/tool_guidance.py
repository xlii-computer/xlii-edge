"""Tool guidance: the owner's notes on how to drive the tools on this desk
(proposals/tool-guidance.md T0).

Three optional Markdown files, general to specific:

- desk    ``<config>/tool_guidance.md``           every tool-using turn here
- project ``<project>/.xlii/tool_guidance.md``    turns bound to that project
- seat    ``<config>/tool_guidance/<seat>.md``    that roster seat's own turn

They are read from disk and placed in the frozen system rail, so nothing in
the section depends on a clock, a counter or a turn. A missing or empty file
adds nothing.

Flow, never permission (rule 1): the walls stay in code. The files are the
owner's (rule 2): :func:`write_refusal` refuses every agent's file tools,
:func:`command_refusal` the shell lines that name one (best effort), and a
project's file, which a cloned repo or an outside harness can put there, is
mounted only after the owner accepted it through ``/guidance`` — its hash is
kept in ``<config>/tool_guidance/accepted.json``, behind the same wall.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

FILE_NAME = "tool_guidance.md"
SEAT_DIR = "tool_guidance"
ACCEPTED_NAME = "accepted.json"

PER_FILE_CAP = 4000     # characters of one layer that reach a prompt
COMBINED_CAP = 8000     # characters of all layers on one turn
WORKER_CAP = 1500       # a worker's share: paid in full on every pass
WARN_AT = 0.85          # doctor warns from this share of a cap

HEAD = "## Tool guidance"
INTRO = ("The owner's notes on driving the tools on this desk. They are habits for choosing and "
         "calling tools; they grant nothing and lift no refusal.")

STARTER = """\
<!-- Tool guidance: one short bullet per habit, each earned by a real fumble.
     How to drive the tools here, never what is allowed (the walls are code).
     Kept small on purpose: {cap} characters reach a prompt, the rest is cut.
     /guidance shows what is mounted; /guidance add "<line>" appends a bullet. -->
"""

_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n", re.S)
# a guidance file named in a shell line: `tool_guidance.md`, or the seat folder
_SHELL_NAME = re.compile(r"(?<![\w-])tool_guidance(?:\.md(?![\w-])|/)")


@dataclass
class Layer:
    """One guidance file as a turn sees it."""

    name: str                 # desk | project | seat
    label: str                # Desk | Project | Seat: <name>
    path: Path
    state: str = "missing"    # missing | empty | active | unaccepted | changed
    text: str = ""            # what reaches the prompt (cleaned, cut to its cap)
    chars: int = 0            # the cleaned text before any cut
    cut: bool = False         # the cap dropped lines

    @property
    def mounted(self) -> bool:
        return self.state == "active" and bool(self.text)


@dataclass
class GuidanceBundle:
    layers: list[Layer] = field(default_factory=list)
    text: str = ""            # the whole section, '' when no layer has a line

    def layer(self, name: str) -> Optional[Layer]:
        for one in self.layers:
            if one.name == name:
                return one
        return None

    @property
    def notes(self) -> list[str]:
        """What a reader of ``/guidance`` or ``xlii doctor`` should be told."""
        out: list[str] = []
        for one in self.layers:
            if one.state == "unaccepted":
                out.append(f"{one.path} is not accepted — it is in no prompt until you accept it: "
                           "/guidance accept")
            elif one.state == "changed":
                out.append(f"{one.path} changed since you accepted it — it is in no prompt until you "
                           "accept it again: /guidance accept")
            elif one.cut:
                out.append(f"{one.path} is {one.chars} characters; the first {len(one.text)} are mounted "
                           "and the rest is cut — prune it")
        return out


def _config_dir(config_dir: Optional[Path]) -> Path:
    if config_dir is not None:
        return Path(config_dir)
    from xlii.config import global_config_dir

    return global_config_dir()


def desk_path(config_dir: Optional[Path] = None) -> Path:
    return _config_dir(config_dir) / FILE_NAME


def seat_dir(config_dir: Optional[Path] = None) -> Path:
    return _config_dir(config_dir) / SEAT_DIR


def seat_path(seat: str, config_dir: Optional[Path] = None) -> Path:
    from xlii.project_paths import seat_slug

    return seat_dir(config_dir) / f"{seat_slug(seat) or 'seat'}.md"


def project_path(desk_root: Path | str) -> Path:
    from xlii.config import PROJECT_DIR_NAME

    return Path(desk_root) / PROJECT_DIR_NAME / FILE_NAME


def accepted_path(config_dir: Optional[Path] = None) -> Path:
    return seat_dir(config_dir) / ACCEPTED_NAME


def clean(raw: str) -> str:
    """The file's text as a prompt gets it: front matter and HTML comments
    gone, trailing spaces gone, runs of blank lines folded to one."""
    text = _FRONT_MATTER.sub("", (raw or "").replace("\r\n", "\n"), count=1)
    text = _HTML_COMMENT.sub("", text)
    out: list[str] = []
    for line in text.split("\n"):
        line = line.rstrip()
        if not line and (not out or not out[-1]):
            continue
        out.append(line)
    return "\n".join(out).strip()


def cut_to(text: str, cap: int) -> str:
    """Whole lines of *text* up to *cap* characters."""
    if cap <= 0:
        return ""
    if len(text) <= cap:
        return text
    kept: list[str] = []
    used = 0
    for line in text.split("\n"):
        need = len(line) + (1 if kept else 0)
        if used + need > cap:
            break
        kept.append(line)
        used += need
    return "\n".join(kept).rstrip()


def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return None


def file_hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _accepted(config_dir: Optional[Path] = None) -> dict[str, str]:
    try:
        data = json.loads(accepted_path(config_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def _key(path: Path) -> str:
    return os.path.realpath(str(path))


def project_state(path: Path, config_dir: Optional[Path] = None) -> str:
    """``missing`` | ``empty`` | ``active`` | ``unaccepted`` | ``changed`` for
    a project's file. Empty is judged on the cleaned text: a file of comments
    asks nothing of the owner."""
    raw = _read(path)
    if raw is None:
        return "missing"
    if not clean(raw):
        return "empty"
    held = _accepted(config_dir).get(_key(path))
    if not held:
        return "unaccepted"
    return "active" if held == file_hash(path) else "changed"


def accept(path: Path, config_dir: Optional[Path] = None) -> None:
    """Record the file as it is now as the one the owner read. Called by
    ``/guidance`` on the owner's yes, and by nothing else."""
    from xlii.atomicio import write_text_atomic

    held = _accepted(config_dir)
    held[_key(path)] = file_hash(path)
    target = accepted_path(config_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(target, json.dumps(held, indent=2, sort_keys=True) + "\n")


def _layer(name: str, label: str, path: Path, *, config_dir: Optional[Path]) -> Layer:
    one = Layer(name=name, label=label, path=path)
    raw = _read(path)
    if raw is None:
        return one
    body = clean(raw)
    if not body:
        one.state = "empty"
        return one
    one.chars = len(body)
    if name == "project":
        one.state = project_state(path, config_dir)
        if one.state != "active":
            return one
    else:
        one.state = "active"
    one.text = cut_to(body, PER_FILE_CAP)
    one.cut = len(one.text) < len(body)
    return one


def _section(layers: list[Layer]) -> str:
    parts = [f"### {one.label}\n{one.text}" for one in layers if one.mounted]
    if not parts:
        return ""
    return f"{HEAD}\n{INTRO}\n\n" + "\n\n".join(parts)


def load_guidance(*, desk_root: Optional[Path | str] = None, seat: str = "",
                  config_dir: Optional[Path] = None) -> GuidanceBundle:
    """The guidance a turn gets: desk, then the bound project's (accepted)
    file, then the seat's. When the layers together pass the combined cap the
    general ones give way first: the seat's lines are kept, then the
    project's, and the desk file is cut to what is left."""
    layers = [_layer("desk", "Desk", desk_path(config_dir), config_dir=config_dir)]
    if desk_root:
        layers.append(_layer("project", "Project", project_path(desk_root), config_dir=config_dir))
    if (seat or "").strip():
        layers.append(_layer("seat", f"Seat: {seat.strip()}", seat_path(seat, config_dir),
                             config_dir=config_dir))
    left = COMBINED_CAP
    for one in reversed(layers):
        if not one.mounted:
            continue
        kept = cut_to(one.text, left)
        if len(kept) < len(one.text):
            one.cut = True
        one.text = kept
        left -= len(kept)
    return GuidanceBundle(layers=layers, text=_section(layers))


def worker_guidance(*, desk_root: Optional[Path | str] = None,
                    config_dir: Optional[Path] = None, cap: int = WORKER_CAP) -> str:
    """A worker's share: the accepted project file first, the desk file in
    what is left of *cap*. No seat layer — that stays with the seat's own turn."""
    bundle = load_guidance(desk_root=desk_root, config_dir=config_dir)
    left = cap
    for name in ("project", "desk"):
        one = bundle.layer(name)
        if one is None or not one.mounted:
            continue
        one.text = cut_to(one.text, left)
        left -= len(one.text)
    return _section(bundle.layers)


def turn_guidance(session: Any, project: Any, *, config_dir: Optional[Path] = None) -> str:
    """The section for an agent turn, '' when there is none: a narrow (lean)
    run carries no guidance, and a folder opened as a preview mounts no file
    of its own."""
    if getattr(session, "lean", False):
        return ""
    from xlii.seat_caps import turn_seat

    desk = getattr(session, "lab_project", None) or project
    root = getattr(desk, "project_root", None)
    if getattr(desk, "state_dir_override", None) is not None:
        root = None
    return load_guidance(desk_root=root, seat=turn_seat(session), config_dir=config_dir).text


# --------------------------------------------------------------------------- #
# The write wall (rule 2)
# --------------------------------------------------------------------------- #

_REFUSAL = ("refused: {path} is tool guidance, the owner's to write — no agent turn edits it. "
            "Say the line you would add and why; the owner adds it with /guidance add")


def is_guidance_path(path: Path | str, config_dir: Optional[Path] = None) -> bool:
    """Whether *path* (as spelled, or its real target) is a guidance file in
    any layer, the seat folder, or the accepted record."""
    try:
        spelled = os.path.abspath(os.path.expanduser(str(path)))
        real = os.path.realpath(spelled)
        cfg = _config_dir(config_dir)
        desks = {os.path.abspath(str(cfg / FILE_NAME)), os.path.realpath(str(cfg / FILE_NAME))}
        folders = {os.path.abspath(str(cfg / SEAT_DIR)), os.path.realpath(str(cfg / SEAT_DIR))}
    except (OSError, ValueError, TypeError):
        return False
    from xlii.config import PROJECT_DIR_NAME

    for p in (spelled, real):
        if p in desks:
            return True
        for folder in folders:
            if p == folder or p.startswith(folder.rstrip(os.sep) + os.sep):
                return True
        head, tail = os.path.split(p)
        if tail == FILE_NAME and os.path.basename(head) == PROJECT_DIR_NAME:
            return True
    return False


def write_refusal(path: Path | str, config_dir: Optional[Path] = None) -> Optional[str]:
    """The wall's line for a file tool's write target, None when it is not a
    guidance file. Every caller: a code turn, a seat, a writer worker."""
    if is_guidance_path(path, config_dir):
        return _REFUSAL.format(path=path)
    return None


def command_refusal(cmd: str, cwd: Optional[Path | str] = None,
                    config_dir: Optional[Path] = None) -> str:
    """Why an agent's shell line may not run ('' when it may): it names a
    guidance file and is not graded read-only. Best effort — a line that
    builds the name some other way is not seen."""
    text = str(cmd or "")
    if not _names_guidance(text, config_dir):
        return ""
    from xlii.shellgate import classify_command

    try:
        tier = classify_command(text, Path(cwd) if cwd else None)
    except Exception:  # noqa: BLE001 — a line the grader cannot read is not read-only
        tier = ""
    if tier == "read-only":
        return ""
    return ("refused: tool guidance is the owner's to write — no agent's shell edits it. "
            "Say the line you would add; the owner adds it with /guidance add")


def _names_guidance(text: str, config_dir: Optional[Path]) -> bool:
    if _SHELL_NAME.search(text):
        return True
    cfg = _config_dir(config_dir)
    for spelling in ("${XLII_CONFIG_DIR}", "$XLII_CONFIG_DIR"):
        text = text.replace(spelling, str(cfg))
    return bool(_SHELL_NAME.search(os.path.expandvars(os.path.expanduser(text))))


# --------------------------------------------------------------------------- #
# The owner's verbs (/guidance)
# --------------------------------------------------------------------------- #

def layer_path(layer: str, *, desk_root: Optional[Path | str] = None, seat: str = "",
               config_dir: Optional[Path] = None) -> Path:
    if layer == "project":
        if not desk_root:
            raise ValueError("no project is bound here")
        return project_path(desk_root)
    if layer == "seat":
        if not (seat or "").strip():
            raise ValueError("name the seat")
        return seat_path(seat, config_dir)
    return desk_path(config_dir)


def ensure_starter(path: Path) -> bool:
    """Make the file with the commented starter when it is not there yet.
    True when it was made."""
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(STARTER.format(cap=PER_FILE_CAP), encoding="utf-8")
    return True


def _norm(line: str) -> str:
    return " ".join(line.lstrip("-* \t").split()).lower()


def add_line(line: str, layer: str = "desk", *, desk_root: Optional[Path | str] = None,
             seat: str = "", config_dir: Optional[Path] = None) -> tuple[bool, str]:
    """Append one bullet to a layer for the owner: secrets redacted, a line
    already there left alone, the cap held. Returns (written, plain text)."""
    from xlii.buglog import redact_secrets

    try:
        path = layer_path(layer, desk_root=desk_root, seat=seat, config_dir=config_dir)
    except ValueError as e:
        return False, f"guidance: {e}"
    text = redact_secrets(" ".join(str(line or "").split())).lstrip("-* \t").strip()
    if not text:
        return False, "guidance: nothing to add — /guidance add \"<one line>\""
    if layer == "project" and project_state(path, config_dir) in ("unaccepted", "changed"):
        return False, (f"guidance: {path} has lines you have not accepted — read and accept it first: "
                       "/guidance accept")
    raw = _read(path) or ""
    body = clean(raw)
    if any(_norm(have) == _norm(text) for have in body.split("\n") if have.strip()):
        return False, f"guidance: that line is already in {path}"
    bullet = f"- {text}"
    if len(body) + len(bullet) + 1 > PER_FILE_CAP:
        return False, (f"guidance: {path} is at its cap ({len(body)} of {PER_FILE_CAP} characters) — "
                       "prune a line first: /guidance edit")
    if not raw:
        ensure_starter(path)
        raw = _read(path) or ""
    path.write_text(raw.rstrip("\n") + ("\n" if raw.strip() else "") + bullet + "\n", encoding="utf-8")
    if layer == "project":
        accept(path, config_dir)     # the owner's own line, through the owner's own command
    return True, f"guidance: added to {path}\n  {bullet}"


def doctor_notes(*, desk_root: Optional[Path | str] = None,
                 config_dir: Optional[Path] = None) -> tuple[list[str], list[str]]:
    """``(ok lines, warnings)`` for ``xlii doctor``: every guidance file on
    this box — the desk file, each seat's, the bound project's — against its
    cap, and a project file waiting on the owner."""
    oks: list[str] = []
    warns: list[str] = []
    paths = [("desk", desk_path(config_dir))]
    try:
        seats = sorted(p for p in seat_dir(config_dir).glob("*.md") if p.is_file())
    except OSError:
        seats = []
    paths += [("seat", p) for p in seats]
    if desk_root:
        paths.append(("project", project_path(desk_root)))
    for name, path in paths:
        one = _layer(name, name, path, config_dir=config_dir)
        if one.state in ("missing", "empty"):
            continue
        if one.state == "unaccepted":
            warns.append(f"tool guidance {path} is not accepted — it is in no prompt until you accept it "
                         "(/guidance accept)")
        elif one.state == "changed":
            warns.append(f"tool guidance {path} changed since you accepted it — it is in no prompt until "
                         "you accept it again (/guidance accept)")
        elif one.chars > PER_FILE_CAP:
            warns.append(f"tool guidance {path} is {one.chars} characters, over its cap of {PER_FILE_CAP} — "
                         "the rest is cut from every prompt; prune it (/guidance edit)")
        elif one.chars >= PER_FILE_CAP * WARN_AT:
            warns.append(f"tool guidance {path} is {one.chars} of {PER_FILE_CAP} characters — near its cap; "
                         "prune before adding (/guidance edit)")
        else:
            oks.append(f"tool guidance {path} · {one.chars} of {PER_FILE_CAP} characters")
    return oks, warns
