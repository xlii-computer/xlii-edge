"""Instruments — the ledger of local programs this box can play (P0).

proposals/instruments.md: a local program is a plugin of ``style: instrument``
(same card, lint, vault and palette as an API card; a probe and a local
transport instead of a URL). This module is Doctor's half: *find* them.

``scan()`` reads every instrument card (the stock pack + the owner's installed
cards), evaluates each card's probe — a binary on PATH, a desktop entry, or
(P4) a Python module importable by xlii's own interpreter — and lists the
network shares the box has (kernel mounts, systemd automounts, GVFS, and the
file manager's bookmarks). It never runs a program. The result
is cached under the config dir with a timestamp, so opening shop can put it in
a seat's brief without rescanning on every turn; ``xlii doctor --instruments``
and Doctor's ``instrument_scan`` tool refresh it on command.
"""

from __future__ import annotations

import difflib
import importlib.util
import json
import os
import re
import shutil
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "InstrumentRow",
    "RemoteProposal",
    "Scan",
    "ShareRow",
    "cache_path",
    "instrument_cards",
    "ledger_lines",
    "load_scan",
    "module_origin",
    "missing_actions",
    "network_shares",
    "probe",
    "probe_binaries",
    "EXTRAS",
    "ExtraRow",
    "ExtraProposal",
    "extras_scan",
    "extra_proposals",
    "extra_specs",
    "install_argv",
    "install_line",
    "remote_proposals",
    "render_scan",
    "save_scan",
    "scan",
]

# Kernel filesystems that are a share of some other machine.
SHARE_FSTYPES = frozenset({"cifs", "smb3", "nfs", "nfs4", "fuse.sshfs", "fuse.rclone"})
AUTOMOUNT_FSTYPE = "autofs"          # a systemd automount trigger: mounts on first use
GVFS_FSTYPE = "fuse.gvfsd-fuse"      # the file manager's live mounts live under it
BOOKMARK_SCHEMES = ("smb://", "sftp://", "ftp://", "ftps://", "nfs://", "afp://", "dav://", "davs://")
_MOUNT_ROOTS = ("/mnt/", "/media/", "/net/", "/srv/")


@dataclass
class InstrumentRow:
    id: str
    name: str
    present: bool
    where: str = ""            # the binary's path or the desktop entry
    transport: str = ""        # argv | ipc-socket | tcp | dbus | actions
    risk: str = ""             # observe | act | capture
    origin: str = "stock"      # stock | installed
    description: str = ""
    missing: str = ""          # P4.1: the actions whose own program is absent — "page-count (pdfinfo)"


@dataclass
class ExtraRow:
    """P4.2: one pip extra of xlii — present when the module that proves it
    imports in xlii's own interpreter (``find_spec``: nothing imported)."""
    name: str                  # the extra: pip install 'xlii[<name>]'
    module: str                # the top-level import that proves it
    present: bool
    where: str = ""            # the module's origin
    what: str = ""             # what the extra is for, one line


@dataclass
class ShareRow:
    name: str
    path: str                  # mount point, or the bookmark's URI
    fstype: str                # cifs | nfs | autofs | gvfs | smb (bookmark) …
    mounted: bool
    source: str = "mount"      # mount | automount | gvfs | bookmark


@dataclass
class Scan:
    at: str
    instruments: list[InstrumentRow] = field(default_factory=list)
    shares: list[ShareRow] = field(default_factory=list)
    extras: list[ExtraRow] = field(default_factory=list)      # P4.2: the importable extras
    python: str = ""                                            # … of THIS interpreter (the ledger is shared)

    @property
    def present(self) -> list[InstrumentRow]:
        return [r for r in self.instruments if r.present]

    @property
    def absent(self) -> list[InstrumentRow]:
        return [r for r in self.instruments if not r.present]

    def to_dict(self) -> dict[str, Any]:
        return {"v": 1, "at": self.at,
                "instruments": [asdict(r) for r in self.instruments],
                "shares": [asdict(r) for r in self.shares],
                "extras": [asdict(r) for r in self.extras], "python": self.python}

    @classmethod
    def from_dict(cls, raw: Any) -> "Scan":
        if not isinstance(raw, dict):
            raise ValueError("scan must be a JSON object")
        ins = [InstrumentRow(**{k: r.get(k, "") for k in InstrumentRow.__dataclass_fields__})
               for r in (raw.get("instruments") or []) if isinstance(r, dict)]
        sh = [ShareRow(**{k: r.get(k, "") for k in ShareRow.__dataclass_fields__})
              for r in (raw.get("shares") or []) if isinstance(r, dict)]
        ex = [ExtraRow(**{k: r.get(k, "") for k in ExtraRow.__dataclass_fields__})
              for r in (raw.get("extras") or []) if isinstance(r, dict)]      # an older ledger has none
        for r in ins:
            r.present = bool(r.present)
        for r in sh:
            r.mounted = bool(r.mounted)
        for r in ex:
            r.present = bool(r.present)
        return cls(at=str(raw.get("at") or ""), instruments=ins, shares=sh, extras=ex, python=str(raw.get("python") or ""))


# --------------------------------------------------------------------------- #
#  cards
# --------------------------------------------------------------------------- #

def _frontmatter(raw: str) -> dict:
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        import yaml

        meta = yaml.safe_load("\n".join(lines[1:end]))
        return meta if isinstance(meta, dict) else {}
    except Exception:  # noqa: BLE001 — an unparsable card is simply not an instrument
        return {}


def instrument_cards() -> list[tuple[str, dict, Any, str]]:
    """``(id, frontmatter, manifest, origin)`` for every instrument card: the
    stock pack first, then the owner's installed cards (an installed id that
    shadows a stock id is skipped — stock is the source of truth)."""
    from xlii.plugin import list_plugins, list_stock_plugins
    from xlii.plugin_manifest import parse_manifest

    out: list[tuple[str, dict, Any, str]] = []
    seen: set[str] = set()
    for pid, raw in list_stock_plugins():
        m = parse_manifest(raw)
        if m is not None and m.is_instrument:
            out.append((pid, _frontmatter(raw), m, "stock"))
            seen.add(pid)
    for p in list_plugins():
        if p.id in seen:
            continue
        try:
            raw = p.read_raw()
        except OSError:
            continue
        m = parse_manifest(raw)
        if m is not None and m.is_instrument:
            out.append((p.id, _frontmatter(raw), m, "installed"))
            seen.add(p.id)
    return out


# --------------------------------------------------------------------------- #
#  probes — never run the program
# --------------------------------------------------------------------------- #

def desktop_dirs() -> list[Path]:
    from xlii.project_paths import xdg_data_home

    dirs = [Path("/usr/share/applications"), Path("/usr/local/share/applications")]
    for raw in os.environ.get("XDG_DATA_DIRS", "").split(":"):
        if raw.strip():
            dirs.append(Path(raw.strip()) / "applications")
    dirs.append(xdg_data_home() / "applications")
    return dirs


_MODULE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def module_origin(name: str) -> str:
    """Where a top-level Python module would import from in THIS interpreter
    (``importlib.util.find_spec``: the finders look, nothing is imported or
    run), or ``""`` when it is not installed. Only a top-level name is
    probed — answering for a dotted name would import its parent."""
    name = str(name or "").strip()
    if not _MODULE_NAME.match(name):
        return ""
    try:
        spec = importlib.util.find_spec(name)
        if spec is not None and (spec.loader is None or not spec.origin):
            spec = None                           # a bare folder (namespace package) is not the library
    except (ImportError, ValueError):
        return ""
    if spec is None:
        return ""
    return str(spec.origin or name)


# P4.2 — the extras: what `pip install 'xlii[<name>]'` adds, each proved by one
# top-level import that only that extra brings (a library imports in xlii's own
# interpreter, which no PATH scan sees, so the reader is the module probe), and
# the requirement strings the extra pins — carried here because the installed
# dist's metadata is stale on an editable install and a `pip install 'xlii[x]'`
# against it installs nothing; a test pins this table to pyproject.toml.
EXTRAS: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    ("pdf-render", "pymupdf", ("pymupdf>=1.24",),
     "pymupdf: the renderer a later card draws PDF pages with where poppler is absent (no card yet; the pypdf card reads text)"),
    ("tui", "textual", ("textual>=0.60", "textual-image>=0.7"), "the full-screen TUI (xlii code --tui) with its image preview"),
    ("web", "textual_serve", ("textual-serve>=1.1", "textual>=0.60", "textual-image>=0.7"), "the TUI in a browser tab (xlii serve)"),
    ("daemon", "slixmpp_omemo", ("slixmpp>=1.9", "slixmpp-omemo>=2", "qrcode>=7"), "the XMPP/OMEMO fabric (xlii daemon)"),
    ("remote", "paramiko", ("paramiko>=3",), "the sftp:// branch of the remote filesystem"),
    ("mcp", "mcp", ("mcp>=1.30,<2",), "the MCP server (xlii mcp)"),
    ("files", "tkinterdnd2", ("pypdf>=4", "tkinterdnd2>=0.4"), "drag-and-drop in the upload popup (pypdf rides along; it is a dependency since P4.0)"),
    ("pdf", "weasyprint", ("markdown>=3.5", "weasyprint>=62", "fpdf2>=2.8.8"), "document-pdf: markdown to PDF (weasyprint, fpdf2)"),
    ("pinecone", "pinecone", ("pinecone>=5",), "the Pinecone storage backend"),
    ("webdav", "requests", ("requests>=2.31",), "the dav:// branch of the remote filesystem"),
    ("smb", "smbprotocol", ("smbprotocol>=1.10",), "the smb:// branch of the remote filesystem"),
    ("audio", "mutagen", ("mutagen>=1.47",),
     "the tags card's set, batch-set and undo — frame-level tag writing in place (mutagen is GPL, so optional)"),
)


def extras_scan() -> list[ExtraRow]:
    """Every extra, present or not, by ``find_spec`` on its module — nothing
    is imported or run (``module_origin``), the same answer a module probe
    gives a shipped card."""
    out = []
    for name, module, _specs, what in EXTRAS:
        origin = module_origin(module)
        out.append(ExtraRow(name=name, module=module, present=bool(origin), where=origin, what=what))
    return out


def extra_specs(extra: str) -> tuple[str, ...]:
    return next((specs for name, _m, specs, _w in EXTRAS if name == extra), ())


def install_argv(*extras: str, python: str = "") -> tuple[list[str], str]:
    """The command that installs extras' own requirements (several extras:
    one line, each requirement once) into xlii's OWN
    interpreter, as argv — never a bare ``pip`` on PATH, never ``xlii[<name>]``
    (an editable or older install's metadata lacks the extra and pip installs
    nothing). ``python -m pip`` when that interpreter has pip; ``uv pip install
    --python <exe>`` when it has none (a uv-made venv) and uv is on PATH; else
    no line and the reason. Returns ``(argv, why)`` — one of them empty."""
    specs: list[str] = []
    for extra in extras:
        found = extra_specs(extra)
        if not found:
            return [], f"no extra named {extra!r}"
        specs += [s for s in found if s not in specs]
    if not specs:
        return [], "no extra named"
    exe = python or sys.executable
    if module_origin("pip"):
        return [exe, "-m", "pip", "install", *specs], ""
    uv = shutil.which("uv")
    if uv:
        return [uv, "pip", "install", "--python", exe, *specs], ""
    return [], f"{exe} has no pip and uv is not on PATH — `{exe} -m ensurepip` first"


def install_line(extra: str, *, shell: bool = True, python: str = "") -> str:
    """The exact line for ``install_argv``, quoted for a POSIX shell. With
    *shell* it carries the ``!`` prefix — the face's and the REPL's shell
    door, the owner's own, at their tier; without it, a line for a terminal
    (``xlii doctor --instruments`` prints that form, where ``!`` would be a
    history expansion). '' when there is no line (``install_argv`` says why).
    Doctor proposes it and never runs it; the owner's approve or paste does."""
    import shlex

    argv, _why = install_argv(extra, python=python)
    if not argv:
        return ""
    line = " ".join(shlex.quote(a) for a in argv)
    return ("!" + line) if shell else line


@dataclass
class ExtraProposal:
    name: str          # the extra
    line: str          # the exact install line ('' when the interpreter cannot take one)
    why: str           # what the extra is for — and, with no line, why there is none


def extra_proposals(sc: Scan, *, shell: bool = True) -> list[ExtraProposal]:
    """One install line per extra the venv lacks. Nothing is installed here."""
    out = []
    for r in sc.extras:
        if r.present:
            continue
        line = install_line(r.name, shell=shell, python=sc.python or "")
        why = r.what if line else f"{r.what} · {install_argv(r.name, python=sc.python or '')[1]}"
        out.append(ExtraProposal(name=r.name, line=line, why=why))
    return out


def probe_binaries(spec: Any) -> list[str]:
    """``probe.binary`` as a list: one name or several, in binding order."""
    raw = spec.get("binary") if isinstance(spec, dict) else None
    names = [raw] if isinstance(raw, str) else (raw if isinstance(raw, list) else [])
    return [str(n).strip() for n in names if isinstance(n, str) and str(n).strip()]


def probe_desktops(spec: Any) -> list[str]:
    """``probe.desktop`` as a list: one id or several, in binding order."""
    raw = spec.get("desktop") if isinstance(spec, dict) else None
    names = [raw] if isinstance(raw, str) else (raw if isinstance(raw, list) else [])
    return [str(n).strip() for n in names if isinstance(n, str) and str(n).strip()]


def missing_actions(m: Any) -> list[str]:
    """P4.1: the argv actions of a present card whose own program is not on
    PATH — ``page-count (pdfinfo)`` on a box with poppler's renderer but not
    its info tool. Nothing runs to answer. A card whose transport names a
    ``via`` (ImageMagick's ``magick``) is whole when that is present."""
    transport = getattr(m, "transport", None) or {}
    if str(transport.get("kind") or "").lower() != "argv":
        return []
    via = str(transport.get("via") or "").strip()
    via_ok = bool(via) and shutil.which(via) is not None
    out = []
    for a in getattr(m, "actions", None) or []:
        argv = [str(x) for x in (getattr(a, "argv", None) or [])]
        if not argv or argv[0].startswith("${"):
            continue
        if shutil.which(argv[0]) is None and not via_ok:
            out.append(f"{a.id} ({argv[0]})")
    return out


def probe(meta: dict) -> tuple[bool, str]:
    """``(present, where)`` for a card's ``probe:``. A binary probe answers
    with ``shutil.which``; a desktop probe with the entry's path; a module
    probe (P4, the shipped Python libraries) with ``find_spec`` — the
    module's origin. Nothing is executed — presence, not health."""
    spec = meta.get("probe") if isinstance(meta.get("probe"), dict) else {}
    for binary in probe_binaries(spec):
        # P4.1: a card may name several programs (ImageMagick's v7 `magick`, the v6
        # `convert`); the first on PATH binds it and its actions run under that name
        found = shutil.which(binary)
        if found:
            return True, found
    for desktop in probe_desktops(spec):
        # an id, never a path: the entry is only ever joined under an applications dir
        if "/" in desktop or desktop.startswith("."):
            continue
        name = desktop if desktop.endswith(".desktop") else desktop + ".desktop"
        for d in desktop_dirs():
            candidate = d / name
            try:
                if candidate.is_file():
                    return True, str(candidate)
            except OSError:
                continue
    module = str(spec.get("module") or "").strip()
    if module:
        origin = module_origin(module)
        if origin:
            return True, origin
    return False, ""


# --------------------------------------------------------------------------- #
#  shares — what the box can reach
# --------------------------------------------------------------------------- #

def _read_mounts() -> str:
    try:
        return Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _bookmark_files() -> list[Path]:
    from xlii.project_paths import xdg_config_home

    return [xdg_config_home() / "gtk-3.0" / "bookmarks", xdg_config_home() / "gtk-4.0" / "bookmarks"]


def _decode_mount(field_: str) -> str:
    # /proc/mounts escapes spaces as \040
    return field_.replace("\\040", " ").replace("\\011", "\t")


def _gvfs_label(raw: str) -> str:
    """A gvfs mount's folder name → something a person reads:
    ``smb-share:server=192.0.2.10,share=audio,user=sample_user`` → ``audio on 192.0.2.10``."""
    kind, sep, rest = (raw or "").partition(":")
    if not sep:
        return raw
    kv = dict(part.split("=", 1) for part in rest.split(",") if "=" in part)
    share = kv.get("share", "")
    host = kv.get("host") or kv.get("server", "")
    if share and host:
        return f"{share} on {host}"
    return host or raw


def network_shares() -> list[ShareRow]:
    rows: list[ShareRow] = []
    seen: set[str] = set()
    for line in _read_mounts().splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        target, fstype = _decode_mount(parts[1]), parts[2]
        # One path, one row: a systemd automount's trigger (autofs) and the
        # real mount it spawns (cifs, nfs, …) sit on the SAME path once used —
        # listing both showed the drive twice ("Audio", "Audio-2", 2026-09-29).
        if target in seen:
            continue
        if fstype in SHARE_FSTYPES:
            rows.append(ShareRow(name=Path(target).name or target, path=target, fstype=fstype,
                                 mounted=True, source="mount"))
            seen.add(target)
        elif fstype == AUTOMOUNT_FSTYPE and target.startswith(_MOUNT_ROOTS):
            rows.append(ShareRow(name=Path(target).name or target, path=target, fstype=fstype,
                                 mounted=True, source="automount"))
            seen.add(target)
        elif fstype == GVFS_FSTYPE:
            try:
                for child in sorted(Path(target).iterdir()):
                    rows.append(ShareRow(name=_gvfs_label(child.name), path=str(child), fstype="gvfs",
                                         mounted=True, source="gvfs"))
            except OSError:
                pass  # an empty or unreadable gvfs root simply lists nothing
    for f in _bookmark_files():
        try:
            text = f.read_text(encoding="utf-8")
        except OSError:
            continue
        for raw in text.splitlines():
            raw = raw.strip()
            if not raw or not raw.startswith(BOOKMARK_SCHEMES):
                continue
            uri, _, label = raw.partition(" ")
            scheme = uri.split("://", 1)[0]
            rows.append(ShareRow(name=label.strip() or uri, path=uri, fstype=scheme,
                                 mounted=False, source="bookmark"))
    return rows


# --------------------------------------------------------------------------- #
#  the scan + its cache
# --------------------------------------------------------------------------- #

def scan() -> Scan:
    at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    rows: list[InstrumentRow] = []
    for pid, meta, m, origin in instrument_cards():
        present, where = probe(meta)
        rows.append(InstrumentRow(
            id=pid, name=str(meta.get("name") or pid), present=present, where=where,
            transport=str((m.transport or {}).get("kind") or ""), risk=m.risk,
            origin=origin, description=str(meta.get("description") or ""),
            missing=", ".join(missing_actions(m)) if present else "",
        ))
    rows.sort(key=lambda r: (not r.present, r.id))
    try:
        shares = network_shares()
    except Exception:  # noqa: BLE001 — shares are a courtesy beside the instruments
        shares = []
    try:
        extras = extras_scan()
    except Exception:  # noqa: BLE001 — the extras are a courtesy beside the instruments
        extras = []
    return Scan(at=at, instruments=rows, shares=shares, extras=extras, python=sys.executable)


def cache_path() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "instruments.json"


def save_scan(sc: Scan) -> Path:
    from xlii.atomicio import write_text_atomic

    path = cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(sc.to_dict(), indent=2) + "\n")
    return path


def load_scan() -> Optional[Scan]:
    try:
        return Scan.from_dict(json.loads(cache_path().read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


# --------------------------------------------------------------------------- #
#  paths on this box — a miss names its nearest neighbour
# --------------------------------------------------------------------------- #

def nearest_path_hint(path: str) -> str:
    """For a path that does not exist: the deepest ancestor that does, the
    first component that is missing there, and the closest names beside it.
    ``/mnt/sample_share/Audio/Muzic -- A-Z/...`` → "under /mnt/sample_share/Audio there
    is no 'Muzic -- A-Z'; closest: 'Music -- A-Z'". Empty when the path exists."""
    p = Path(os.path.expanduser(str(path or "")))
    parts = p.parts
    if not parts:
        return ""
    if p.is_absolute():
        cur, idx = Path(parts[0]), 1
    else:
        cur, idx = Path("."), 0
    while idx < len(parts) and (cur / parts[idx]).exists():
        cur = cur / parts[idx]
        idx += 1
    if idx >= len(parts):
        return ""
    missing = parts[idx]
    try:
        names = [e.name for e in cur.iterdir() if not e.name.startswith(".")]
    except OSError:
        names = []
    close = difflib.get_close_matches(missing, names, n=3, cutoff=0.6)
    hint = f"under {cur} there is no {missing!r}"
    if close:
        hint += "; closest: " + ", ".join(repr(c) for c in close)
    return hint


def instrument_desk_root(project: Any) -> str:
    """Where an instrument's persistent files live for THIS run.

    A house seat dispatched by Mojo on the Home desk runs in a throwaway brief
    workplace (``xlii-job-brief-*``, ``name == "job-brief"``, deleted when the
    job ends): a setlist saved there vanishes and ``list_dir`` finds nothing,
    while the slash command — running on the live Home desk — persists
    (2026-09-28). A brief/home workplace resolves to the durable Home desk
    (``~/.xlii/scratch/home``), so both roads write the same folder. Any real
    project desk is used as given."""
    root = getattr(project, "project_root", None)
    if root is not None:
        name = str(getattr(project, "name", "") or "")
        try:
            is_brief = name in ("job-brief", "scratch/home") or "xlii-job-brief-" in Path(root).name
        except (OSError, TypeError):
            is_brief = name in ("job-brief", "scratch/home")
        if not is_brief:
            return str(root)
    from xlii.project_paths import scratch_store_root

    return str((scratch_store_root() / "home").resolve())


def share_roots(sc: Optional[Scan]) -> list[str]:
    """The mounted, local share roots Doctor found — the ground ``share_ls``
    may list. Bookmarks (URIs) are not on this box until mounted."""
    if sc is None:
        return []
    out: list[str] = []
    for r in sc.shares:
        if r.source in ("mount", "automount", "gvfs") and str(r.path).startswith("/"):
            out.append(os.path.normpath(str(r.path)))
    return out


def under_share(path: str, roots: list[str]) -> bool:
    p = os.path.normpath(os.path.expanduser(str(path or "")))
    return any(p == root or p.startswith(root.rstrip("/") + "/") for root in roots)


SHARE_LS_LIMIT = 200


def list_share_folder(path: str, sc: Optional[Scan] = None, *, limit: int = SHARE_LS_LIMIT) -> str:
    """List ONE folder under a share Doctor found. Read-only; folders first
    with a trailing slash; hidden entries skipped; capped at *limit* names.
    Raises ``LookupError`` with the reason when the path is outside every
    share or does not exist (the message carries the nearest name)."""
    sc = load_scan() if sc is None else sc
    roots = share_roots(sc)
    if not roots:
        raise LookupError("no shares in the ledger — Doctor's instrument_scan has not found any mounted share")
    raw = str(path or "").strip()
    if not raw:
        raise LookupError("share_ls needs a path — one of: " + ", ".join(roots))
    if not under_share(raw, roots):
        raise LookupError(f"{raw} is outside the shares Doctor found: " + ", ".join(roots))
    p = Path(os.path.normpath(os.path.expanduser(raw)))
    if not p.is_dir():
        hint = nearest_path_hint(str(p))
        raise LookupError(f"no such folder: {p}" + (f" — {hint}" if hint else ""))
    try:
        entries = sorted((e for e in p.iterdir() if not e.name.startswith(".")),
                         key=lambda e: (not e.is_dir(), e.name.lower()))
    except OSError as e:
        raise LookupError(f"cannot list {p}: {e}") from e
    dirs = [e for e in entries if e.is_dir()]
    files = [e for e in entries if not e.is_dir()]
    lines = [f"{p} — {len(dirs)} folder{'s' if len(dirs) != 1 else ''}, {len(files)} file{'s' if len(files) != 1 else ''}"]
    for e in entries[:limit]:
        lines.append(f"  {e.name}/" if e.is_dir() else f"  {e.name}")
    if len(entries) > limit:
        lines.append(f"  … and {len(entries) - limit} more — name a sub-folder")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  rendering
# --------------------------------------------------------------------------- #

def render_scan(sc: Scan) -> str:
    lines = [f"instruments (scanned {sc.at}): {len(sc.present)} of {len(sc.instruments)} present"]
    for r in sc.instruments:
        if r.present:
            lines.append(f"  {r.id} · {r.name} · {r.transport or '?'} · {r.risk or '?'} · {r.where}"
                         + (f" · without: {r.missing}" if r.missing else ""))
        else:
            lines.append(f"  {r.id} · {r.name} · absent")
    mounted = [s for s in sc.shares if s.mounted]
    marks = [s for s in sc.shares if not s.mounted]
    if mounted:
        lines.append("shares:")
        for s in mounted:
            tag = "mounts on first use" if s.source == "automount" else s.fstype
            lines.append(f"  {s.name} · {s.path} · {tag}")
    if marks:
        lines.append(f"bookmarked, not mounted: {len(marks)} — " + ", ".join(
            f"{s.name} ({s.fstype})" for s in marks[:6]) + (" …" if len(marks) > 6 else ""))
    if not sc.shares:
        lines.append("shares: none seen (kernel mounts, automounts, gvfs, file-manager bookmarks)")
    if sc.extras:
        lines.append(f"extras of xlii in {sc.python or 'its own interpreter'} (the face and the REPL take the line with its `!`; a terminal without):")
        for r in sc.extras:
            if r.present:
                lines.append(f"  {r.name} extra: installed · {r.where}")
            else:
                line = install_line(r.name, shell=False, python=sc.python or "")
                tail = line if line else f"no install line: {install_argv(r.name, python=sc.python or '')[1]}"
                lines.append(f"  {r.name} extra: not installed · {tail}  — {r.what}")
    return "\n".join(lines)


def ledger_lines(sc: Optional[Scan]) -> list[str]:
    """The opening-shop lines: what the seat may assume is on this box."""
    if sc is None:
        return ["instruments: not scanned — `xlii doctor --instruments`, or ask doctor (instrument_scan)"]
    present = ", ".join(f"{r.id} ({r.transport}, {r.risk}{'; without ' + r.missing if r.missing else ''})"
                        for r in sc.present) or "none present"
    absent = ", ".join(r.id for r in sc.absent)
    out = [f"instruments (scanned {sc.at}): {present}" + (f" · absent: {absent}" if absent else "")]
    mounted = [s for s in sc.shares if s.mounted]
    marks = [s for s in sc.shares if not s.mounted]
    if mounted:
        out.append("shares: " + ", ".join(f"{s.name} ({s.path}{', automount' if s.source == 'automount' else ''})" for s in mounted[:10])
                   + (" …" if len(mounted) > 10 else ""))
    if marks:
        out.append(f"bookmarked shares (not mounted): {len(marks)}")
    if sc.extras:
        have = ", ".join(r.name for r in sc.extras if r.present) or "none"
        lack = "; ".join(f"{r.name} ({r.what})" for r in sc.extras if not r.present)
        other = (f" (scanned by another interpreter, {sc.python}; this one is {sys.executable})"
                 if sc.python and sc.python != sys.executable else "")
        out.append(f"extras installed: {have}{other}" + (f" · not installed: {lack} — doctor proposes the install line "
                                                           "(instrument_scan propose_extras); the owner's approve installs" if lack else ""))
    # P1 shipped 2026-09-27: the door is plugin_call on a subscribed card. This
    # line used to say "not wired yet" and every seat obeyed it — the DJ named
    # the set and refused to play it (2026-09-28). Only the framed protocols
    # (GIMP's Script-Fu server, OBS's websocket) are still P2.
    out.append("play: plugin_call <card> <action> on a card subscribed to this desk; share_ls lists a "
               "folder under a share above; gimp plays in the owner's window (Script-Fu, one plan "
               "on the tape); obs (websocket) is not playable yet")
    return out


# --------------------------------------------------------------------------- #
#  P1b — the remote a share implies (proposed, never added)
# --------------------------------------------------------------------------- #

_BOOKMARK_PROTOCOL = {"sftp": "sftp", "ftp": "ftp", "ftps": "ftps", "smb": "ftp"}


@dataclass
class RemoteProposal:
    name: str          # the remote's name in xlii
    host: str
    protocol: str
    user: str
    line: str          # the exact /remote add line
    why: str           # which share row implied it, and any assumption


def _slug(text: str) -> str:
    out = "".join(ch if ch.isalnum() else "-" for ch in text.lower()).strip("-")
    while "--" in out:
        out = out.replace("--", "-")
    return out or "nas"


def remote_proposals(sc: Scan) -> list[RemoteProposal]:
    """One ``/remote add`` line per host the file manager's bookmarks name.
    xlii remotes speak ftp / ftps / sftp; an smb bookmark proposes ftp with
    the bookmark's user and says so — the owner edits the protocol on the
    proposal row if the NAS runs SSH instead. Nothing is added here."""
    out: list[RemoteProposal] = []
    seen: set[str] = set()
    for s in sc.shares:
        if s.source != "bookmark":
            continue
        proto = _BOOKMARK_PROTOCOL.get(s.fstype.lower())
        if not proto:
            continue
        rest = s.path.split("://", 1)[1] if "://" in s.path else s.path
        authority = rest.split("/", 1)[0]
        user = ""
        host = authority
        if "@" in authority:
            user, host = authority.rsplit("@", 1)
            user = user.split(";", 1)[1] if ";" in user else user     # WORKGROUP;sample_user → sample_user
        host = host.split(":", 1)[0]
        if not host or host in seen:
            continue
        seen.add(host)
        # the remote is the HOST (several bookmarks share it), so it is named
        # after the host: an address becomes nas-<a-b-c-d>, a hostname its slug
        name = _slug("nas-" + host.replace(".", "-")) if host.replace(".", "").isdigit() else _slug(host)
        line = f"/remote add {name} --host {host} --protocol {proto}" + (f" --user {user}" if user else "")
        why = f"from the {s.fstype} bookmark {s.name!r}"
        if s.fstype.lower() == "smb":
            why += " — smb is not an xlii remote; ftp assumed, use --protocol sftp if the NAS runs SSH"
        out.append(RemoteProposal(name=name, host=host, protocol=proto, user=user, line=line, why=why))
    return out
