"""Seat capability denylist — copy of co-admin §4b until that module lands.

Rebase onto co-admin when it lands. ``xlii.co_admin`` does not exist — do
not import it.
"""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Any, Callable, Optional

from xlii.config import global_config_dir
from xlii.project_paths import xlii_user_root


# Literal copy of proposals/co-admin-trusted-agent.md §4b (its owner's-factor
# cap is named for the phone's `/admin` since 2026-10-28), plus house-team
# extras named in house-team.md §9 (keys.revoke; config-file edits are the
# path denylist, not cap names).
NUKE_CAPS = frozenset({
    "kill",                 # /kill — daemon down + systemd mask
    "webcode.full",         # full-mode mint = shell on the public spine
    "webcode.kill_all",     # revoke every grant (+ lingering face backend)
    "remote.open", "remote.unlock", "remote.drop",
    "admin",                # owner's factor — the phone's /admin <code>
    "grant", "revoke",      # only owners delegate
    "trust.edit",           # pair --invite, daemon trust, whitelist, /mute
    "destroy",              # every aim, every level
    "admin.key",            # /admin set-key | clear-key
    "jid.mint",             # xlii jid add | rm
    "dns.edit",
    "domain.teardown",
    "cert.ops",
    "keys.revoke",          # xlii keys revoke
})

_CAP_RANK = {"worker": 0, "operator": 1}


def min_cap(roster_cap: str, snap: str) -> str:
    """Seat cannot raise the ticket snapshot. Empty snap → roster cap."""
    a = roster_cap if roster_cap in _CAP_RANK else "worker"
    b = snap if snap in _CAP_RANK else a
    return a if _CAP_RANK[a] <= _CAP_RANK[b] else b


# Tools a document-reading turn never holds (review 2026-10-11): each reaches past
# the study — the network (provider_docs, evaluate) or a line for the owner to approve
# (draft_reply, propose_play) that a poisoned document could word.
COMPARTMENT_DROP = frozenset({"provider_docs", "evaluate", "draft_reply", "propose_play"})

# A traffic seat's turn (proposals/porter.md guard 7) drops the same set, plus
# ask_seat (a durable job, not porter, tells another seat a file is ready),
# lint (it would open a file by path and hand its words back unfenced) and
# share_ls (porter has no business on a share) — but keeps propose_play, which
# for a traffic card is narrowed to one step the ask named (review 2026-10-13).
TRAFFIC_DROP = (COMPARTMENT_DROP - frozenset({"propose_play"})) | frozenset({"ask_seat", "lint", "share_ls"})

# The category that marks a traffic card (guard 1): only a ``traffic`` seat holds one.
TRAFFIC_CATEGORY = "traffic"

# The category that marks a market connector card (speak-easy #63): only the market seat holds one.
MARKET_CATEGORY = "market"
MARKET_SEATS = frozenset({"market"})
BROKER_SEATS = MARKET_SEATS  # compatibility alias after broker -> market rename (#63)


def _card_categories(pid: str) -> Optional[tuple[list[str], Any]]:
    """A card's categories (lower-cased) and style; ``None`` when it cannot be read."""
    try:
        from xlii.instruments import _frontmatter
        from xlii.plugin import Plugin

        meta = _frontmatter(Plugin(id=str(pid)).read_raw())
    except Exception:  # noqa: BLE001 — an unreadable card has no categories to trust
        return None
    return [str(c).lower() for c in (meta.get("categories") or [])], meta.get("style")


def document_cards_only(plugin_ids: Any) -> bool:
    """Every card this turn may call is a document instrument (categories
    carry ``documents``): a compartment holds no card that reaches further."""
    for pid in [str(p) for p in (plugin_ids or [])]:
        got = _card_categories(pid)
        if got is None:
            return False
        cats, style = got
        if style != "instrument" or "documents" not in cats:
            return False
    return True


def is_traffic_card(pid: Any) -> bool:
    """Does this card carry ``categories: [traffic, …]`` (porter's cards)?"""
    got = _card_categories(str(pid or ""))
    return bool(got is not None and TRAFFIC_CATEGORY in got[0])


def is_market_card(pid: Any) -> bool:
    """Does this card carry ``categories: [market, …]`` (the market seat's connectors)?"""
    got = _card_categories(str(pid or ""))
    return bool(got is not None and MARKET_CATEGORY in got[0])


def is_market_seat_turn(session_or_ctx: Any) -> bool:
    """True only when this turn belongs to the ``market`` seat (house run or
    /chat room) — never Mojo and never another seat."""
    from xlii.project_paths import seat_slug

    for attr in ("seat_name", "seat_room"):
        raw = str(getattr(session_or_ctx, attr, "") or "").strip()
        if raw:
            return seat_slug(raw) in MARKET_SEATS
    return False


is_broker_turn = is_market_seat_turn


def traffic_cards_only(plugin_ids: Any) -> bool:
    """Every card this turn holds is a traffic card: a traffic compartment
    holds nothing else (the twin of :func:`document_cards_only`)."""
    return all(is_traffic_card(p) for p in (plugin_ids or []))


def porter_quarantine() -> tuple[Path, Path, Path]:
    """Porter's inbox, ledger and ledger lock under ``~/.xlii/agents/porter/``
    — the files no tool opens and no seat writes (guards 3 and 10)."""
    from xlii.project_paths import agent_home

    area = agent_home("porter")
    return area / "inbox", area / "ledger.jsonl", area / "ledger.lock"


def porter_private() -> tuple[Path, Path, Path]:
    """Porter's search results and the .torrents Prowlarr served for them
    (W2) — written by porter's code only, read by it only against the
    ledger's sha256 — and its Soulseek runs (W3: each get's status, the
    run-only 0600 config holding the Soulseek login, sockseek's own HOME):
    no tool opens them and no seat writes them."""
    from xlii.project_paths import agent_home

    area = agent_home("porter")
    return area / "results.json", area / "fetched", area / "soulseek"


def refuse_quarantine(path: Path | str) -> Optional[str]:
    """A refusal when *path* is in porter's inbox or is its ledger, for every
    caller: a file a stranger sent is never opened, listed or searched by a
    tool (the hand-off check, W1, is the only way out), and the ledger is
    porter's code's alone."""
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    inbox, ledger, lock = (q.resolve() for q in porter_quarantine())
    if resolved == inbox or resolved.is_relative_to(inbox):
        return f"refused: {inbox} is porter's quarantine — nothing there is opened, listed or searched"
    if resolved in (ledger, lock):
        return f"refused: {ledger} is porter's ledger — written by its code only"
    results, fetched, soulseek = (q.resolve() for q in porter_private())
    if resolved == results or resolved == fetched or resolved.is_relative_to(fetched):
        return f"refused: {resolved} is porter's search state — written by its code only"
    if resolved == soulseek or resolved.is_relative_to(soulseek):
        return f"refused: {resolved} is porter's Soulseek state — written by its code only"
    return None

def _house_compartment(session: Any) -> bool:
    """The shape every compartment shares: a house run (never a /chat room,
    which carries the owner's desk and fans out workers) of a seat that writes
    nowhere but its own agent desk (whose ``.xlii/`` it cannot write), with
    read hire (no shell, no network), not live (no ``ask_seat`` to set another
    seat moving), and neither paid images nor a conductor's harness."""
    if session is None or not getattr(session, "seat_star", False):
        return False
    if getattr(session, "seat_room", ""):
        return False
    return (bool(getattr(session, "seat_agent_desk", False))
            and str(getattr(session, "hire", "read") or "read") == "read"
            and not getattr(session, "seat_live", False)
            and not getattr(session, "seat_images", False)
            and not getattr(session, "conductor", False))


def document_compartment(session: Any) -> bool:
    """May a document's words reach this turn's seat (owner, 2026-10-11)?

    Only a house run of a ``reads_documents`` seat that is still a
    compartment (:func:`_house_compartment`). Anything else gets the
    receipt, as before."""
    return _house_compartment(session) and bool(getattr(session, "seat_reads_documents", False))


def traffic_seat(session: Any) -> bool:
    """Is this turn a ``traffic`` seat's (porter's): a house run, or its /chat room?"""
    return bool(session is not None and (getattr(session, "seat_traffic", False) is True
                                         or getattr(session, "seat_room_traffic", False) is True))


def traffic_compartment(session: Any) -> bool:
    """May this turn hold a traffic card (proposals/porter.md guard 1)? Only a
    house run of a ``traffic`` seat that is still a compartment — the same
    shape as a document reader's. Mojo, a /chat room and every other seat
    never do; the owner's own ``/play`` is not a turn and stays the owner's."""
    return _house_compartment(session) and getattr(session, "seat_traffic", False) is True


def compartment_drop(session: Any) -> frozenset:
    """The tools this turn's palette loses: a traffic seat's ``TRAFFIC_DROP``
    (whether or not it is still a compartment), a document compartment's
    ``COMPARTMENT_DROP``, else nothing."""
    if traffic_seat(session):
        return TRAFFIC_DROP
    if document_compartment(session):
        return COMPARTMENT_DROP
    return frozenset()


def quarantine_filter(root: Path | str) -> Callable[[Path], bool]:
    """For a walk under *root*: a predicate, True for a file in porter's
    quarantine. Computed once per walk — when the walk's tree and porter's
    area are apart, only a symlink can lead in, so only links are resolved."""
    try:
        top = Path(root).resolve()
        area = porter_quarantine()[0].parent.resolve()
    except (OSError, RuntimeError, ValueError):
        return lambda _p: False
    overlaps = top == area or top.is_relative_to(area) or area.is_relative_to(top)

    def refused(path: Path) -> bool:
        try:
            if not overlaps and not Path(path).is_symlink():
                return False
        except OSError:
            return False
        return refuse_quarantine(path) is not None

    return refused


# --------------------------------------------------------------------------- #
#  a seat opens only its own area (porter W1 review L5, extended 2026-10-16)
# --------------------------------------------------------------------------- #

# The callers the rule does not bind: the owner, and the house — the job runner
# playing the durable jobs the owner posted (proposals/durable-jobs.md decision 8:
# the paths in the owner's templates; a value a seat supplied is checked as
# that seat's, job_steps). '' is a turn with no seat: the tools read it as the
# owner's own (Mojo's); the door never sees it (UNNAMED_SEAT).
SEAT_AREA_EXEMPT = frozenset({"", "owner", "house"})
# A door caller that names no seat: sealed like a seat that owns no area.
UNNAMED_SEAT = "unnamed"
SEAT_AREA_HINT = "~/.xlii/agents/<seat>/ or <desk>/.xlii/agents/<seat>/"


def is_seat(seat: Any) -> bool:
    """Does *seat* name a seat the area rule binds (not the owner, not the house)?"""
    from xlii.project_paths import seat_slug

    return seat_slug(str(seat or "")) not in SEAT_AREA_EXEMPT


def turn_seat(ctx: Any) -> str:
    """The seat whose hands a tool call is — a house run's or a /chat room's
    (``seat_name``, else ``seat_room``) — '' for the owner's own turn."""
    for attr in ("seat_name", "seat_room"):
        name = str(getattr(ctx, attr, "") or "").strip()
        if name:
            return name
    return ""


def _area_names(path: str) -> list[str]:
    """The seat of every ``.xlii/agents/<seat>`` on *path*, in its folder's
    spelling normalized (``project_paths.seat_slug``)."""
    from xlii.project_paths import seat_slug

    parts = Path(path).parts
    return [seat_slug(parts[i + 2]) for i in range(len(parts) - 2)
            if parts[i].lower() == ".xlii" and parts[i + 1].lower() == "agents"]


def _agents_roots(desk_root: Optional[Path | str]) -> list[str]:
    """The real ``agents`` folders the rule knows by place — ``~/.xlii/agents``
    and ``<desk>/.xlii/agents`` — resolved: a symlinked ``.xlii`` leaves no
    ``.xlii`` in the real path, so the name rule alone would miss it."""
    roots = [os.path.realpath(xlii_user_root() / "agents")]
    if desk_root:
        roots.append(os.path.realpath(os.path.join(str(desk_root), ".xlii", "agents")))
    return list(dict.fromkeys(roots))


def _placed_names(real: str, roots: list[str]) -> list[str]:
    """The seat folder *real* lies in under each known agents root."""
    from xlii.project_paths import seat_slug

    out = []
    for root in roots:
        if real.startswith(root.rstrip(os.sep) + os.sep):
            name = real[len(root.rstrip(os.sep)) + 1:].split(os.sep, 1)[0]
            if name:
                out.append(seat_slug(name))
    return out


def area_owner(path: Path | str, desk_root: Optional[Path | str] = None) -> str:
    """The seat whose own area *path* lies in (the innermost, by name or by
    place, as spelled or resolved) — '' when it is in none."""
    try:
        spelled = os.path.abspath(os.path.expanduser(str(path)))
        real = os.path.realpath(spelled)
    except (OSError, ValueError):
        return ""
    names = _area_names(spelled) or _area_names(real) or _placed_names(real, _agents_roots(desk_root))
    return names[-1] if names else ""


def _other_area(path: str, own: str, roots: Optional[list[str]] = None) -> str:
    """By name, or — given *roots* — by place only (the walker's split)."""
    names = _placed_names(path, roots) if roots is not None else _area_names(path)
    return next((name for name in names if name != own), "")


def _held_area(real: str, own: str, desk_root: Optional[str], *, near: bool = False) -> str:
    """A seat other than *own* whose area lies inside the folder *real*: under
    ``~/.xlii/agents/`` or ``<desk>/.xlii/agents/`` (by place, resolved) when
    *real* is one of their ancestors, or in a ``.xlii/agents/`` *real* holds
    or is. *near* checks only the folder itself being an ``agents`` or a
    ``.xlii`` folder (the shell's form: a seat's bash still lists its desk)."""
    from xlii.project_paths import seat_slug

    tail = [p.lower() for p in Path(real).parts[-2:]]
    roots = []
    if tail == [".xlii", "agents"]:
        roots.append(real)
    if tail[-1:] == [".xlii"]:
        roots.append(os.path.join(real, "agents"))
    for known in _agents_roots(desk_root):
        if not near or real in (known, os.path.dirname(known)):
            roots.append(known)
    if not near:
        roots.append(os.path.join(real, ".xlii", "agents"))
    top = Path(real)
    for root in dict.fromkeys(os.path.realpath(r) for r in roots):
        try:
            if not (Path(root) == top or Path(root).is_relative_to(top)) or not os.path.isdir(root):
                continue
            with os.scandir(root) as entries:
                names = sorted(e.name for e in entries if e.is_dir())
        except (OSError, ValueError):
            continue
        other = next((n for n in names if seat_slug(n) != own), "")
        if other:
            return other
    return ""


def seat_area_refusal(path: Path | str, seat: Any, *, holds: bool | str = False,
                      desk_root: Optional[Path | str] = None) -> Optional[str]:
    """A refusal when *seat* would open another seat's own area through *path*,
    else None. The one rule (porter W1 review L5, 2026-10-16) the door's seal,
    the agent's file tools and a seat's bash denylist all call: a seat opens
    ``~/.xlii/agents/<self>/…`` and ``<any desk>/.xlii/agents/<self>/…``, never
    another's. An area is found two ways: by name (``.xlii/agents/<seat>`` on
    the path as spelled, ``..`` folded, or on its real target) and by place
    (the real path under the resolved ``~/.xlii/agents`` or, with *desk_root*,
    ``<desk>/.xlii/agents`` — a symlinked ``.xlii`` included). Names compare as
    the area folders spell them (``project_paths.seat_slug``). A link in the
    seat's own area that points into another's is refused. *holds* also
    refuses a folder that contains another seat's area (a player or a batch
    walks it); ``"near"`` only an ``agents`` or ``.xlii`` folder itself. The
    owner and the house (:data:`SEAT_AREA_EXEMPT`) are never refused here."""
    from xlii.project_paths import seat_slug

    if not is_seat(seat):
        return None
    own = seat_slug(str(seat))
    try:
        spelled = os.path.abspath(os.path.expanduser(str(path)))
        real = os.path.realpath(spelled)
    except (OSError, ValueError):
        return None                                   # a NUL in the name: nothing opens it
    other = _other_area(spelled, own) or _other_area(real, own) or _other_area(real, own, _agents_roots(desk_root))
    if other:
        return (f"refused: {path} is in {other}'s own area — a seat opens only its own "
                f"({SEAT_AREA_HINT}), a share or what the owner names")
    if holds and os.path.isdir(real):
        other = _held_area(real, own, str(desk_root) if desk_root else None, near=(holds == "near"))
        if other:
            return (f"refused: {path} holds {other}'s own area — a seat opens only its own "
                    f"({SEAT_AREA_HINT}); name a folder inside it, or beside the other")
    return None


def seat_area_filter(root: Path | str, seat: Any) -> Callable[[Path], bool]:
    """For a walk under *root* on *seat*'s turn: a predicate, True for a file
    in another seat's area — skipped silently, as the quarantine is. A file's
    path is checked as text against the walk's real root (by name, and by
    place under the resolved agents folders); only a link is resolved (a walk
    does not descend into a linked folder). The owner's walk skips nothing."""
    from xlii.project_paths import seat_slug

    if not is_seat(seat):
        return lambda _p: False
    own = seat_slug(str(seat))
    try:
        top = os.path.realpath(str(root))
        roots = _agents_roots(top)
    except (OSError, ValueError):
        return lambda _p: True
    base = os.path.abspath(str(root))

    def refused(path: Path) -> bool:
        spelled = os.path.abspath(str(path))
        if spelled == base or spelled.startswith(base.rstrip(os.sep) + os.sep):
            spelled = top + spelled[len(base):]
        # by name only when the text holds a ".xlii" (cheap on a big walk); by place always
        if (".xlii" in spelled.lower() and _other_area(spelled, own)) or _other_area(spelled, own, roots):
            return True
        try:
            if not os.path.islink(path):
                return False
        except OSError:
            return True
        return seat_area_refusal(path, seat, desk_root=top) is not None

    return refused


_AREA_WORD = re.compile(r"\.xlii[/\\]+agents(?:[/\\]+([^/\\\s'\"`;|&<>()]*))?", re.I)
_BRACE = re.compile(r"\{([^{}]*,[^{}]*)\}")
_GLOB_CHARS = frozenset("*?[")
_EXPAND_MAX = 256


def _brace_forms(word: str) -> list[str]:
    """``a{b,c}d`` → ``abd``, ``acd`` (simple, nested by repetition), capped."""
    forms, done = [word], []
    while forms and len(done) + len(forms) <= _EXPAND_MAX:
        w = forms.pop()
        m = _BRACE.search(w)
        if not m:
            done.append(w)
            continue
        forms.extend(w[:m.start()] + alt + w[m.end():] for alt in m.group(1).split(","))
    return done + forms


def _word_forms(word: str, base: str) -> list[str]:
    """A bash word as the shell may open it: its brace forms, and each glob
    form's matches against *base* (hidden names included)."""
    import glob

    out: list[str] = []
    for form in _brace_forms(word):
        out.append(form)
        if _GLOB_CHARS & set(form):
            try:
                hits = glob.glob(form, root_dir=None if os.path.isabs(form) else base,
                                 recursive=True, include_hidden=True)
            except (OSError, ValueError, re.error):
                hits = []
            out.extend(hits[:_EXPAND_MAX])
    return out


def command_seat_area_refusal(cmd: str, seat: Any, *, cwd: Optional[Path | str] = None) -> Optional[str]:
    """The seat-area rule for a seat's bash, best-effort: refused when a word
    names ``.xlii/agents/<other>`` (or ``.xlii/agents`` itself) — relative,
    absolute, ``~``, ``$VAR`` — or when a word, brace-expanded, glob-expanded
    against *cwd* and resolved there, is or links into another seat's area
    (by name or by place), or is an ``agents`` / ``.xlii`` folder holding one.
    The shell is not a sandbox and this is not one: a word built at run time
    (``$(…)``, a variable set in the line, a program's own open) or a
    recursive walk of the desk passes. The boundary is the hire — a read-hire
    seat has no shell."""
    from xlii.project_paths import seat_slug

    if not is_seat(seat):
        return None
    own = seat_slug(str(seat))
    try:
        tokens = shlex.split(cmd or "")
    except ValueError:
        tokens = (cmd or "").split()
    base = str(cwd) if cwd else os.getcwd()
    text = os.path.expandvars(cmd or "")
    words = [text] + [f for tok in tokens for f in _word_forms(os.path.expanduser(os.path.expandvars(tok)), base)]
    for word in words:
        for m in _AREA_WORD.finditer(word):
            name = (m.group(1) or "").strip()
            if seat_slug(name) != own or any(ch in name for ch in "*?[{$"):
                shown = name or "every seat"
                return (f"refused: {m.group(0)} is {shown}'s own area — a seat opens only its own "
                        f"({SEAT_AREA_HINT})")
    for word in words[1:]:
        if "=" in word and not os.path.exists(os.path.join(base, word)):
            word = word.split("=", 1)[1] or word              # --input=<path>
        if not word or word.startswith("-"):
            continue
        hit = seat_area_refusal(os.path.join(base, word), seat, holds="near", desk_root=base)
        if hit:
            return hit
    return None


_SEPARATORS = frozenset({"&&", "||", ";", "|", "&", ";;", "|&"})


def _porter_spots() -> list[str]:
    inbox, ledger, lock = porter_quarantine()
    return [str(p) for p in (inbox, ledger, lock, *porter_private())]


def command_quarantine_refusal(cmd: str, *, cwd: Optional[Path | str] = None) -> Optional[str]:
    """Porter's inbox, ledger and search state for a seat's bash, best
    effort (W2 review M4): the line is split at ``&&`` / ``;`` / ``|``, a
    plain ``cd <dir>`` moves the working folder for the words after it, and
    every word — ``~`` and ``$VAR`` expanded, brace- and glob-expanded
    against that folder, ``//`` and ``./`` folded — is refused when it lands
    in the quarantine; a glob is refused when it could match one of porter's
    files even if none exists yet. The shell is not a sandbox and this is not
    one (a word built at run time passes); the hire is the boundary."""
    import fnmatch

    try:
        lex = shlex.shlex(cmd or "", posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        tokens = (cmd or "").split()
    here = str(cwd) if cwd else os.getcwd()
    spots = _porter_spots()
    segment: list[str] = []

    def landed(word: str) -> Optional[str]:
        for form in _word_forms(os.path.expanduser(os.path.expandvars(word)), here):
            if not form or form.startswith("-"):
                continue
            if "=" in form and not os.path.exists(os.path.join(here, form)):
                form = form.split("=", 1)[1] or form
            full = os.path.normpath(os.path.join(here, form))
            if _GLOB_CHARS & set(form):
                # the glob names a spot, else a name inside a spot folder
                for pattern in (full, os.path.dirname(full)):
                    spot = next((x for x in spots if fnmatch.fnmatchcase(x, pattern)), "")
                    if spot:
                        return refuse_quarantine(spot) or f"refused: {spot} is porter's"
                continue
            hit = refuse_quarantine(full)
            if hit:
                return hit
        return None

    for tok in tokens + [";"]:
        if tok in _SEPARATORS:
            if segment and segment[0] == "cd" and len(segment) == 2:
                target = os.path.expanduser(os.path.expandvars(segment[1]))
                here = os.path.normpath(os.path.join(here, target))
            segment = []
            continue
        segment.append(tok)
        hit = landed(tok)
        if hit:
            return hit
    return None


# porter W4: writing to a remote is porter's (the transfer card, on the
# owner's approve). A seat's shell never runs a program that writes to or runs
# a command on another box, the xlii commands that write a remote or re-point a
# connection (porter's trust root), a one-liner whose code names a remote
# library, or porter's traffic scripts by hand (their --by owner is the caller's
# own word — the W3 review's L4). A best-effort tripwire; the hire is the wall.
_REMOTE_PROGRAMS = frozenset({
    "ssh", "scp", "sftp", "ftp", "lftp", "ncftp", "ncftpput", "ncftpget", "tftp", "tnftp", "ftpput", "ftpget",
    "smbclient", "smbget", "cadaver", "rclone", "sshpass", "sshfs", "mosh", "autossh", "dbclient", "ssh-copy-id",
    "putty", "plink", "pscp", "psftp", "dropbearmulti", "curlftpfs", "duck", "kermit", "gvfs-copy", "gvfs-move",
    "gvfs-mount", "nc", "ncat", "netcat", "socat", "telnet"})
# programs that run the next word as a program (their own flags skipped)
_PREFIXES = frozenset({"sudo", "doas", "env", "nice", "nohup", "timeout", "exec", "command", "builtin", "time",
                       "stdbuf", "ionice", "xargs", "busybox", "setsid", "strace", "ltrace", "unbuffer", "watch",
                       "chroot", "chrt", "taskset", "flock", "caffeinate", "firejail", "proxychains", "torsocks"})
# a prefix's flags that take a value (``sudo -u sample_user``, ``timeout -s KILL``, ``nice -n 5``)
_PREFIX_ARGS = frozenset({"-u", "-g", "-s", "-n", "-k", "-C", "-I", "--signal", "--kill-after", "--user", "--group",
                          "--adjustment", "--interval"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "busybox", "script"})
_REMOTE_SCHEME = re.compile(r"(?i)\b(s?ftp|ftps|scp|smb|dav|davs|webdav|remote|via|rsync|tftp|ssh)://")
_GVFS_REMOTE = re.compile(r"(?i)/gvfs/(s?ftp|smb[a-z-]*|dav|davs|ssh)[a-z-]*:host=")
_REMOTE_LIBS = re.compile(r"\b(ftplib|paramiko|pysftp|smbclient|smbprotocol|webdav3|asyncssh|fabric\.connection|"
                          r"Net::FTP|Net::SFTP|Net::SSH|net/ftp|net/sftp|net/ssh|ssh2|ftp-client)\b")
# a traffic script by its dotted name, or imported from the package
# (``from xlii.instrument_scripts import (ytdlp as y, ytdlp_intake)`` — G2 review L4)
_TRAFFIC_SCRIPT = re.compile(r"xlii\.instrument_scripts(?:\.|\s+import\s+(?:\(?[\w\s,]*?[\s,(])?)"
                             r"(transmission|prowlarr|sockseek|transfer|ytdlp_intake|hf_intake)\b")
_CURL_UPLOAD = ("-T", "--upload-file", "--ftp-create-dirs", "-F", "--form", "--data-binary", "--post-file",
                "--body-file", "--method=PUT", "-Q", "--quote")
# xlii subcommands: verb → the sub-verbs that only READ (everything else writes a
# remote or a connection); a verb with "*remote" writes when an argument is remote
_XLII_READ_ONLY = {"remote": {"list", "test"}, "fabric": {"nodes"}, "cron": {"list", "show"}}
_XLII_REMOTE_ARG = frozenset({"cp", "mv", "rm", "mkdir"})
_XLII_ALWAYS = frozenset({"make", "runs", "appster"})
_XLII_TASK_VERBS = frozenset({"task", "tasks", "run", "job"})
_REMOTE_TASKS = frozenset({"publish", "redeploy", "unpublish"})   # the stock tasks that write a remote


def _program(word: str) -> str:
    return os.path.basename(word or "").lower()


def _joined_strings(code: str) -> str:
    """``'ftp' + 'lib'`` → ``ftplib``: adjacent string literals and ``+``
    joins folded, so a name built from pieces is still read (cheap; a name
    built any other way at run time is a known gap)."""
    return re.sub(r"""['"]\s*\+?\s*['"]""", "", code)


def _segments(text: str) -> list[list[str]]:
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        tokens = text.split()
    out, seg = [], []
    for tok in tokens:
        if tok in _SEPARATORS or tok in ("(", ")", "`", "{", "}"):
            if seg:
                out.append(seg)
            seg = []
        else:
            seg.append(tok)
    if seg:
        out.append(seg)
    return out


def _strip_prefixes(words: list[str]) -> list[str]:
    """The words from the program that actually runs: assignments
    (``A=1``) and prefix programs with their flags (and a flag's value)
    skipped; ``find … -exec <prog>`` reads the program after ``-exec``."""
    words = [w for w in words if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", w)]
    for _ in range(8):
        if not words:
            return words
        prog = _program(words[0])
        if prog == "find":
            for i, w in enumerate(words):
                if w in ("-exec", "-execdir", "-ok", "-okdir") and i + 1 < len(words):
                    return _strip_prefixes(words[i + 1:])
            return words
        if prog not in _PREFIXES or (prog == "busybox" and len(words) > 1 and _program(words[1]) in _SHELLS):
            return words
        rest = words[1:]
        while rest:
            w = rest[0]
            if w in _PREFIX_ARGS and len(rest) > 1:
                rest = rest[2:]
            elif w.startswith("-") or re.fullmatch(r"[0-9.]+[smhd]?", w) or re.fullmatch(r"[A-Za-z_]\w*=.*", w):
                rest = rest[1:]
            elif prog == "chroot" and w.startswith("/"):
                rest = rest[1:]
            else:
                break
        words = rest
    return words


def command_remote_write_refusal(cmd: str, *, _depth: int = 0) -> Optional[str]:
    """A refusal when a seat's shell line would write to (or run a command on)
    another box — porter W4: "Writing to a remote … becomes something a seat
    can do only through porter." A best-effort tripwire, per ``&&`` / ``;`` /
    ``|`` segment. The program word is read after assignments and prefix
    programs (``sudo``, ``env``, ``timeout``, ``nice``, ``xargs``, ``watch``,
    ``setsid``, ``strace`` …, their flags and a flag's value skipped), and
    after ``find -exec``; ``sh|bash -c '<line>'``, ``script -c`` and ``eval``
    are read as lines of their own. Refused: a remote program (ssh, scp, sftp,
    ftp, lftp, smbclient, rclone, nc, socat …; ``ssh -V`` alone passes),
    ``rsync`` to ``host:`` / ``rsync://``, curl or wget uploading (``-T``,
    ``-F``, ``--data-binary``, ``--post-file`` …) or speaking a remote scheme,
    a gvfs remote mount path, a mutating ``xlii remote`` (all but ``list``,
    ``test``) or ``xlii fabric`` (all but ``nodes``), ``xlii cp|mv|rm|mkdir``
    with a remote address, ``xlii make`` (``--help`` passes), a run of the
    stock publish / redeploy / unpublish tasks, the code of a
    ``python -c`` / ``-m`` (and perl ``-M``/``-e``, ruby ``-r``/``-e``,
    node ``-e``) naming a remote library — string pieces joined first — and
    porter's traffic scripts run by hand. Known gaps: a program or command
    named through a variable (``$S host``), a script file the seat wrote and
    runs, ``git push``, a library imported some other way. The hire is the
    wall."""
    text = cmd or ""
    hint = ("refused: writing to a remote is porter's — ask porter (transfer push, on the owner's approve); "
            "a seat's shell never reaches another box")
    traffic = ("refused: porter's traffic scripts run from their cards on the owner's approve, never from a "
               "seat's shell")
    if _depth > 4:
        return hint
    for segment in _segments(text):
        words = _strip_prefixes(segment)
        if not words:
            continue
        prog = _program(words[0])
        args = words[1:]
        if prog in ("eval",):
            hit = command_remote_write_refusal(" ".join(args), _depth=_depth + 1)
            if hit:
                return hit
            continue
        if prog in _SHELLS:
            for i, w in enumerate(args):
                if w == "-c" and i + 1 < len(args):
                    hit = command_remote_write_refusal(args[i + 1], _depth=_depth + 1)
                    if hit:
                        return hit
            continue
        if any(_GVFS_REMOTE.search(w) for w in args):
            return hint
        if prog in _REMOTE_PROGRAMS or re.fullmatch(r"ssh\d*", prog) or prog.removesuffix(".exe") in _REMOTE_PROGRAMS:
            if prog.startswith("ssh") and args == ["-V"]:
                continue
            return hint
        if prog == "rsync" and (any(re.match(r"^[^/\s]*[^/\s:]:", w) or "::" in w or w.lower().startswith("rsync://")
                                    for w in args if not w.startswith("-"))
                                or any(w in ("-e", "--rsh") or w.startswith("--rsh=") for w in args)):
            return hint
        if prog in ("curl", "wget", "aria2c"):
            if any(w == u or w.startswith(u + "=") or (u in ("-T", "-F") and w.startswith(u) and len(w) > 2)
                   for w in args for u in _CURL_UPLOAD) or any(_REMOTE_SCHEME.search(w) for w in args) \
                    or any(w in ("-X", "--request") and i + 1 < len(args) and args[i + 1].upper() in ("PUT", "POST")
                           for i, w in enumerate(args)):
                return hint
            continue
        if prog in ("gio", "mount") and (any(_REMOTE_SCHEME.search(w) for w in args)
                                         or any(w.startswith("//") or re.match(r"^[^/\s]+:/", w) for w in args)
                                         or any(t in args for t in ("cifs", "nfs", "nfs4", "smb3", "fuse.sshfs"))):
            return hint
        code = ""
        if prog.startswith(("python", "pypy")) or prog in ("py", "perl", "ruby", "node", "deno", "bun", "php"):
            for i, w in enumerate(args):
                if w in ("-c", "-e", "-m", "-M", "-r", "-E", "--eval", "-x") and i + 1 < len(args):
                    code += " " + args[i + 1]
                elif re.match(r"^-(M|r)\S", w):                    # perl -MNet::FTP, ruby -rnet/ftp
                    code += " " + w[2:]
            code = _joined_strings(code)
            if _TRAFFIC_SCRIPT.search(code) or _TRAFFIC_SCRIPT.search(_joined_strings(" ".join(args[:3]))):
                return traffic
            if _REMOTE_LIBS.search(code):
                return hint
            if "-m" in args[:2] and args[args.index("-m") + 1:args.index("-m") + 2] == ["xlii"]:
                rest = [w for w in args[args.index("-m") + 2:]]
                why = _xlii_refusal(rest)
                if why:
                    return hint
            continue
        if prog in ("xlii", "xli"):
            if _xlii_refusal(args):
                return hint
    return None


def _xlii_refusal(args: list[str]) -> bool:
    """Do these ``xlii`` arguments write a remote or re-point a connection?"""
    words = [w for w in args if not w.startswith("-")]
    if not words or "--help" in args or "-h" in args:
        return False
    verb = words[0]
    if verb in _XLII_READ_ONLY:
        return len(words) > 1 and words[1] not in _XLII_READ_ONLY[verb]
    if verb in _XLII_ALWAYS:
        return True
    if verb in _XLII_REMOTE_ARG:
        return any(_REMOTE_SCHEME.search(w) for w in words[1:])
    if verb in _XLII_TASK_VERBS:
        return bool(_REMOTE_TASKS & set(words[1:]))
    return False


def gate_traffic(plugin_ids: Any, session: Any) -> list[str]:
    """This turn's cards with every traffic card dropped unless the turn is a
    traffic compartment holding traffic cards only (guard 1: refused at turn
    build — a traffic card in dj's loadout, a desk's plugins.txt, Mojo's
    subscriptions, or beside another card in porter's own loadout)."""
    ids = [str(p) for p in (plugin_ids or [])]
    if traffic_compartment(session) and traffic_cards_only(ids):
        return ids
    return [p for p in ids if not is_traffic_card(p)]


def gate_market(plugin_ids: Any, session: Any) -> list[str]:
    """Drop every market connector card from every turn except the ``market``
    seat's (speak-easy #63: Mojo and every other seat never hold a market card)."""
    ids = [str(p) for p in (plugin_ids or [])]
    if is_market_seat_turn(session):
        return ids
    return [p for p in ids if not is_market_card(p)]


def fence_untrusted(card: str, text: str, *, nonce: str = "") -> str:
    """A stranger's words (a torrent's name, its file list, a tracker's
    message) as they reach a brain (guard 6): inside
    ``<<<UNTRUSTED <card> <nonce>`` … ``UNTRUSTED <nonce>>>>``. The nonce is
    fresh per call, so no look-alike in the text (``Untrusted>>>``, a
    fullwidth ``＞``, a stray marker) can close the fence — the text cannot
    know it; a literal marker is broken as well."""
    import secrets

    tag = nonce or secrets.token_hex(6)
    body = (text or "").replace("UNTRUSTED>>>", "UNTRUSTED> > >").replace("<<<UNTRUSTED", "< < <UNTRUSTED")
    while tag in body:
        tag = secrets.token_hex(6)
    return f"<<<UNTRUSTED {card} {tag}\n{body}\nUNTRUSTED {tag}>>>"


def lint_traffic_loadouts() -> list[tuple[str, str]]:
    """``(seat, problem)`` for every traffic card in a non-traffic seat's hands:
    the stock cast's loadouts, and each roster seat's persona loadout and agent
    desk ``plugins.txt`` (guard 1: refused by the lint as at turn build)."""
    out: list[tuple[str, str]] = []

    def check(seat: str, traffic: bool, ids: list[str], where: str) -> None:
        for pid in ids:
            if traffic and not is_traffic_card(pid):
                out.append((seat, f"{pid} is not a traffic card, in {where} — a traffic seat holds traffic "
                                  "cards only, or none of them reach its turn"))
            elif not traffic and is_traffic_card(pid):
                out.append((seat, f"{pid} is a traffic card in {where} — only a traffic seat "
                                  "(porter) holds one; route the ask to porter"))

    from xlii.plugin import load_subscriptions, parse_frontmatter
    from xlii.seat_room import parse_loadout_plugins
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS

    for name, spec in {**STOCK_SEATS, **CORE_SEATS}.items():
        meta, _body = parse_frontmatter(spec.persona_md)
        check(name, spec.traffic, parse_loadout_plugins(meta), "its stock loadout")
    try:
        from xlii.roster import load_roster

        seats = load_roster().seats
    except Exception:  # noqa: BLE001 — a bad roster is Doctor's to report
        seats = {}
    from xlii.agent_desk import agent_desk_root
    from xlii.persona import Persona

    for name, seat in sorted(seats.items()):
        traffic = bool(getattr(seat, "traffic", False))
        try:
            ids = parse_loadout_plugins(Persona(seat.persona or name).loadout())
        except Exception:  # noqa: BLE001 — an unreadable persona has no loadout
            ids = []
        check(name, traffic, ids, f"persona {seat.persona or name}'s loadout")
        desk_xli = agent_desk_root(name) / ".xlii"
        if desk_xli.is_dir():
            check(name, traffic, load_subscriptions(desk_xli), "its desk's plugins.txt")
    for xli in _desk_xli_dirs():
        check(f"desk {xli.parent}", False, load_subscriptions(xli), "its plugins.txt (every turn on that desk)")
    return out


def _desk_xli_dirs() -> list[Path]:
    """The project ``.xlii/`` dirs the lint can find without writing anything:
    the active desk, and every root in the project registry (read as a file —
    ``Registry.load`` would move a corrupt one aside)."""
    import json

    found: list[Path] = []
    try:
        from xlii.active_session import active_xli_dir

        cur = active_xli_dir()
        if cur:
            found.append(Path(cur))
    except Exception:  # noqa: BLE001 — no session: no current desk
        pass
    try:
        data = json.loads((global_config_dir() / "projects.json").read_text(encoding="utf-8"))
        for e in data.get("entries", []) if isinstance(data, dict) else []:
            if isinstance(e, dict) and isinstance(e.get("path"), str):
                found.append(Path(e["path"]) / ".xlii")
    except (OSError, ValueError):
        pass  # no registry: the active desk only
    seen: set[str] = set()
    out: list[Path] = []
    for x in found:
        key = str(x)
        if key not in seen and (x / "plugins.txt").is_file():
            seen.add(key)
            out.append(x)
    return out


def refuse_path(
    path: Path | str,
    *,
    borrowed: bool = False,
    seat: str = "",
) -> Optional[str]:
    """Prefix refuse against the config dir, and for borrowed runs the
    private chat island except ``<seat>__lend``. Not ``scope_paths``."""
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, RuntimeError):
        # `~nosuchuser` / `~;` cannot be expanded: not a path the seat can reach
        return None
    cfg = global_config_dir().resolve()
    try:
        if resolved == cfg or resolved.is_relative_to(cfg):
            return f"refused: seat cannot touch {cfg}"
    except (OSError, ValueError):
        pass  # if equality/relative checks fail on this path shape, treat it as outside the config dir
    quarantined = refuse_quarantine(resolved)
    if quarantined:
        return quarantined
    if borrowed:
        chat = (xlii_user_root() / "chat").resolve()
        lend = (chat / f"{seat}__lend").resolve()
        try:
            if resolved == chat or resolved.is_relative_to(chat):
                if resolved == lend or resolved.is_relative_to(lend):
                    return None
                return f"refused: borrowed seat cannot touch {chat} except {lend}"
        except (OSError, ValueError):
            pass  # if equality/relative checks fail on this path shape, treat it as outside the chat root
    return None


def command_hits_denylist(
    cmd: str,
    *,
    borrowed: bool = False,
    seat: str = "",
    cwd: Optional[Path | str] = None,
) -> Optional[str]:
    """Prefix refuse for bash: expanduser/expandvars then token-resolve. Also
    refuses answering for the owner and the durable-jobs records (J3),
    another seat's own area (:func:`command_seat_area_refusal`, words resolved
    against *cwd*, the turn's desk), and writing to a remote
    (:func:`command_remote_write_refusal`, porter W4)."""
    from xlii.job_asks import agent_command_refusal

    answer = agent_command_refusal(cmd or "")
    if answer:
        return answer
    other = command_seat_area_refusal(cmd or "", seat, cwd=cwd)
    if other:
        return other
    porters = command_quarantine_refusal(cmd or "", cwd=cwd)
    if porters:
        return porters
    remote = command_remote_write_refusal(cmd or "")
    if remote:
        return remote
    expanded = os.path.expandvars(_expand_tildes(cmd or ""))
    cfg = str(global_config_dir().resolve())
    if cfg and cfg in expanded:
        return f"refused: seat cannot touch {cfg}"
    inbox, ledger, _lock = porter_quarantine()
    for spot in (inbox, ledger, *porter_private()):
        if str(spot) in expanded or str(spot.resolve()) in expanded:
            return refuse_quarantine(spot) or f"refused: {spot} is porter's"
    if borrowed:
        chat = str((xlii_user_root() / "chat").resolve())
        lend = str((xlii_user_root() / "chat" / f"{seat}__lend").resolve())
        if chat and chat in expanded and lend not in expanded:
            return f"refused: borrowed seat cannot touch {chat} except {lend}"
    try:
        tokens = shlex.split(cmd or "")
    except ValueError:
        tokens = (cmd or "").split()
    for tok in tokens:
        # a redirect glued to its target (`2>~/.config/…`) is the target
        tok = _REDIRECT_PREFIX_RE.sub("", tok)
        hit = refuse_path(os.path.expandvars(tok), borrowed=borrowed, seat=seat)
        if hit:
            return hit
    return None


# A shell redirection operator at the front of a word: `>`, `2>>`, `&>`, `>|`, `<`.
_REDIRECT_PREFIX_RE = re.compile(r"^(?:\d*|&)(?:>>|>\||>&|<>|>|<)")
_TILDE_WORD_RE = re.compile(r"(^|[\s>=:])~(?=/|\s|$)")


def _expand_tildes(cmd: str) -> str:
    """``~`` expanded wherever the shell expands it at the start of a word,
    including straight after a redirection (`2>~/x`) or an assignment's `=` —
    ``os.path.expanduser`` only expands a leading one (security-audit-2026-11 S1)."""
    home = os.path.expanduser("~")
    return _TILDE_WORD_RE.sub(lambda m: m.group(1) + home, cmd)
