"""FreeCAD, headless — the ``freecad`` stock card (proposals/freecad.md F0).

``version``, ``look file``, ``export``, ``import`` and ``box`` play through
``freecadcmd``. ``import`` reads a STEP, STL or BREP into a new ``.FCStd``
and does not open a document that already exists. ``files`` lists the
``.FCStd`` documents in one folder and does not start FreeCAD
(proposals/freecad.md F2). The script FreeCAD runs is :data:`RUNNER`,
shipped beside this file and never rewritten. The caller's values go in a
JSON sidecar that script loads. A length is a number of millimetres from
0.01 to 10000, an object name is a FreeCAD identifier, and a document is a
zip with ``Document.xml``. Anything else is refused by name before
``freecadcmd`` starts.

The document FreeCAD opens is a copy in a throwaway directory. The child is
started with ``HOME`` and the XDG directories inside that directory, and
without ``PYTHONPATH``, ``PYTHONSTARTUP`` or ``PYTHONHOME``. The source's
bytes and the owner's FreeCAD config stay as they were. A new file is
published with :func:`write_new`.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, dest_file, input_file, input_folder, play, write_new

RUNNER = Path(__file__).with_name("freecad_run.py")
PREFIX = "XLII\t"
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
FORMATS = {
    "step": (".step", ".stp"),
    "stl": (".stl",),
    "brep": (".brep",),
}
MM_MIN = 0.01
MM_MAX = 10000.0
FCSTD_MAX = 512 << 20
_FILES_MAX = 200
_UNPLAYABLE = re.compile(r"[\x00-\x1f;{}]")
TIMEOUTS = {"version": 25.0, "look": 55.0, "box": 85.0, "export": 170.0, "import": 170.0}
# What export writes, read back. The suffix on the copy is the one FreeCAD trusts.
_INCOMING = {".step": "step", ".stp": "step", ".stl": "stl", ".brep": "brep"}
_INCOMING_COPY = {"step": ".step", "stl": ".stl", "brep": ".brep"}
_DROPPED = ("PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME")


def _millimetres(raw: object, key: str) -> float:
    try:
        number = float(str(raw).strip())
    except (TypeError, ValueError):
        raise Refusal(f"refused: {key} is not a number") from None
    if math.isnan(number) or number < MM_MIN or number > MM_MAX:
        raise Refusal(f"refused: {key} must be from {MM_MIN:g} to {MM_MAX:g} millimetres, got {raw}")
    return number


def _object_name(raw: object) -> str:
    name = str(raw or "").strip()
    if name and IDENT.fullmatch(name) is None:
        raise Refusal(f"refused: {name!r} is not an object name")
    return name


def _suffix(dest: Path, allowed: tuple[str, ...]) -> None:
    if dest.suffix.lower() not in allowed:
        raise Refusal(f"refused: {dest.name} must end in {' or '.join(allowed)}")


def require_fcstd(path: Path) -> None:
    """A regular ``.FCStd``: a zip that holds ``Document.xml``. A link is refused."""
    if path.suffix.lower() != ".fcstd":
        raise Refusal(f"refused: {path.name} is not a .FCStd document")
    try:
        info = path.lstat()
    except OSError as exc:
        raise Refusal(f"no such file: {path}") from exc
    if stat.S_ISLNK(info.st_mode):
        raise Refusal(f"refused: {path.name} is a link")
    if not stat.S_ISREG(info.st_mode):
        raise Refusal(f"not a file: {path}")
    if info.st_size > FCSTD_MAX:
        raise Refusal(f"refused: {path.name} is over {FCSTD_MAX >> 20} MiB")
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
    except OSError as exc:
        raise Refusal(f"refused: {path.name} is not a FreeCAD document") from exc
    try:
        with os.fdopen(fd, "rb") as fh, zipfile.ZipFile(fh) as archive:
            names = archive.namelist()
    except (OSError, zipfile.BadZipFile):
        raise Refusal(f"refused: {path.name} is not a FreeCAD document") from None
    if "Document.xml" not in names:
        raise Refusal(f"refused: {path.name} is not a FreeCAD document")


def _copy_document(src: Path, dest: Path) -> None:
    """The bytes of *src* at *dest*. *src* is opened ``O_NOFOLLOW`` and only read."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(src, flags)
    try:
        with os.fdopen(fd, "rb") as fh, dest.open("wb") as out:
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
    except OSError as exc:
        raise Refusal(f"cannot read {src.name}: {exc}") from None


def find_freecadcmd() -> str:
    for name in ("freecadcmd", "FreeCADCmd"):
        found = shutil.which(name)
        if found:
            return found
    raise Refusal("freecadcmd is not on PATH")


def _homes() -> list[Path]:
    """The process home, and the real home a test redirected away from."""
    found: list[Path] = []
    for key in ("HOME", "XLII_TEST_REAL_HOME"):
        raw = os.environ.get(key) or ""
        if not raw:
            continue
        path = Path(raw)
        if path not in found:
            found.append(path)
    return found


def _user_signature() -> tuple:
    """``~/.config/FreeCAD`` and ``~/.local/share/FreeCAD`` as they are now."""
    rows: list[tuple] = []
    for home in _homes():
        for rel in (Path(".config") / "FreeCAD", Path(".local") / "share" / "FreeCAD"):
            root = home / rel
            if not root.exists():
                rows.append((str(root), "missing"))
                continue
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                dirnames.sort()
                base = Path(dirpath)
                for name in dirnames:
                    path = base / name
                    try:
                        info = path.lstat()
                    except OSError:
                        continue
                    rows.append((str(path), "d", info.st_mtime_ns))
                for name in sorted(filenames):
                    path = base / name
                    try:
                        info = path.lstat()
                    except OSError:
                        continue
                    rows.append((str(path), "f", info.st_mtime_ns, info.st_size))
    return tuple(rows)


def _file_stamp(path: Path) -> tuple:
    info = path.lstat()
    return (info.st_mtime_ns, info.st_size, info.st_ino)


def _dir_names(path: Path) -> tuple[str, ...]:
    return tuple(sorted(entry.name for entry in path.parent.iterdir()))


def child_env(work: Path) -> dict[str, str]:
    """The environment ``freecadcmd`` gets: a throwaway home, no Python injection."""
    home = work / "home"
    for name in ("home", "data", "config", "cache"):
        (work / name).mkdir()
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(home),
        "TMPDIR": str(home),
        "XDG_DATA_HOME": str(work / "data"),
        "XDG_CONFIG_HOME": str(work / "config"),
        "XDG_CACHE_HOME": str(work / "cache"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    for key in _DROPPED:
        env.pop(key, None)
    return env


def write_sidecar(work: Path, job: dict) -> str:
    """The sidecar, and its text — the only place a caller's value is written."""
    text = json.dumps(job, ensure_ascii=True)
    (work / "job.json").write_text(text, encoding="utf-8")
    return text


def _child_setup() -> Optional[Any]:
    """SIGKILL this child when the parent dies, so a timed-out door takes FreeCAD with it."""
    if not hasattr(os, "fork") or os.uname().sysname != "Linux":
        return None
    try:
        import ctypes

        prctl = ctypes.CDLL(None, use_errno=True).prctl
    except (OSError, AttributeError):
        return None
    parent = os.getpid()

    def setup() -> None:
        prctl(1, int(signal.SIGKILL))
        if os.getppid() != parent:
            os._exit(1)

    return setup


def run_freecad(exe: str, runner: Path, work: Path, env: dict[str, str], timeout: float) -> subprocess.CompletedProcess:
    """Run the shipped script. One process group, killed whole on a timeout."""
    try:
        proc = subprocess.Popen(  # noqa: S603 — a list, no shell; the script path is the shipped file
            [exe, str(runner)],
            cwd=str(work),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
            preexec_fn=_child_setup(),
        )
    except OSError as exc:
        raise Refusal(f"cannot run freecadcmd: {exc}") from None
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        proc.communicate()
        raise Refusal(f"refused: FreeCAD timed out after {timeout:.0f}s") from None
    return subprocess.CompletedProcess([exe, str(runner)], proc.returncode, out, err)


def _answer(proc: subprocess.CompletedProcess) -> list[str]:
    if proc.returncode != 0:
        err = (proc.stderr or "").strip().splitlines()
        reason = next((line.strip() for line in err if line.strip()), "")
        raise Refusal(reason[:400] or f"refused: FreeCAD exited {proc.returncode}")
    lines = [line[len(PREFIX):] for line in (proc.stdout or "").splitlines() if line.startswith(PREFIX)]
    if not lines:
        raise Refusal("refused: FreeCAD returned no answer")
    return lines


def _recorded(work: Path) -> Optional[list[str]]:
    """The sidecar answer. FreeCAD prints its own banner, and a ``SystemExit``
    raised while it loads the script is not a result; this file is."""
    path = work / "result.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise Refusal("refused: FreeCAD returned no answer") from None
    if not isinstance(data, dict) or not isinstance(data.get("ok"), bool):
        raise Refusal("refused: FreeCAD returned no answer")
    if not data["ok"]:
        reason = data.get("reason")
        text = reason.strip() if isinstance(reason, str) else ""
        raise Refusal((text or "refused: FreeCAD returned no answer")[:400])
    lines = data.get("lines")
    if not isinstance(lines, list) or not lines or not all(isinstance(line, str) and line for line in lines):
        raise Refusal("refused: FreeCAD returned no answer")
    return lines


def _guard(before_user: tuple, src: Optional[Path], src_stamp: Optional[tuple], src_dir: Optional[tuple]) -> None:
    if _user_signature() != before_user:
        raise Refusal("refused: FreeCAD wrote in the user config — nothing was saved")
    if src is None or src_stamp is None or src_dir is None:
        return
    if _file_stamp(src) != src_stamp:
        raise Refusal("refused: the source document changed while FreeCAD ran")
    if _dir_names(src) != src_dir:
        gained = set(_dir_names(src)) - set(src_dir)
        name = sorted(gained)[0] if gained else "a file"
        raise Refusal(f"refused: the source folder gained {name} while FreeCAD ran")


def _run(verb: str, job: dict, *, src: Optional[Path] = None, dest: Optional[Path] = None,
         work_name: str = "", src_name: str = "source.FCStd") -> str:
    exe = find_freecadcmd()
    if not RUNNER.is_file():
        raise Refusal(f"refused: the shipped script is missing ({RUNNER.name})")
    before_user = _user_signature()
    src_stamp = _file_stamp(src) if src is not None else None
    src_dir = _dir_names(src) if src is not None else None
    with tempfile.TemporaryDirectory(prefix="xlii-freecad-") as raw:
        work = Path(raw)
        env = child_env(work)
        if src is not None:
            copy_at = work / src_name
            if copy_at.parent != work:
                raise Refusal("refused: the source copy leaves the work folder")
            _copy_document(src, copy_at)
            job["source"] = str(copy_at)
            job["asked_file"] = str(src)
        out_at: Optional[Path] = None
        if dest is not None:
            out_at = work / work_name
            job["dest"] = str(out_at)
        write_sidecar(work, job)
        proc = run_freecad(exe, RUNNER, work, env, TIMEOUTS[verb])
        _guard(before_user, src, src_stamp, src_dir)
        lines = _recorded(work)
        if lines is None:
            lines = _answer(proc)
        if verb == "box" and not any(line.startswith("Block\tPart::Feature") for line in lines):
            raise Refusal("refused: FreeCAD did not report a Part::Feature named Block")
        if verb == "import":
            expect = "Mesh\tMesh::Feature" if job.get("format") == "stl" else "Solid\tPart::Feature"
            if expect not in lines:
                raise Refusal("refused: FreeCAD did not report the shape it read")
        if out_at is not None and dest is not None:
            if not out_at.is_file() or out_at.stat().st_size == 0:
                raise Refusal("refused: FreeCAD wrote no file")
            if work_name.endswith(".FCStd"):
                require_fcstd(out_at)
            blob = out_at.read_bytes()
            write_new(dest, lambda fh, blob=blob: fh.write(blob))
    return "\n".join(lines)


def _plain_folder(raw: str) -> Path:
    path = input_folder(str(raw))
    if path.is_symlink():
        raise Refusal(f"refused: {path.name} is a link")
    return path


def v_files(args: Any) -> str:
    """Every ``.FCStd`` in one folder, as JSON. FreeCAD is not started."""
    folder = _plain_folder(args.folder)
    dest_dir = _plain_folder(args.into)
    rows: list[dict[str, str]] = []
    taken: dict[str, str] = {}
    for entry in sorted(folder.iterdir(), key=lambda path: path.name):
        if entry.name.startswith(".") or entry.suffix.lower() != ".fcstd":
            continue
        if entry.is_symlink():
            raise Refusal(f"refused: {entry.name} is a link")
        if not entry.is_file():
            raise Refusal(f"refused: {entry.name} is not a file")
        if _UNPLAYABLE.search(entry.name) or "␊" in entry.name or "⟪" in entry.name:
            raise Refusal(f"refused: {entry.name} is not a file name a task line can carry")
        require_fcstd(entry)
        stem = entry.stem
        dest = dest_dir / f"{stem}.step"
        if stem in taken:
            raise Refusal(f"refused: {entry.name} and {taken[stem]} would both write {dest.name}")
        if dest.is_symlink() or dest.exists():
            raise Refusal(f"dest already exists, pick a new name: {dest}")
        taken[stem] = entry.name
        rows.append({"file": str(entry.resolve()), "dest": str(dest.resolve()), "name": stem})
        if len(rows) > _FILES_MAX:
            raise Refusal(f"refused: the folder has more than {_FILES_MAX} documents")
    if not rows:
        raise Refusal("refused: the folder has no .FCStd document")
    return json.dumps(rows, ensure_ascii=True) + "\n"


def v_version(_args: Any) -> str:
    return _run("version", {"verb": "version"})


def v_look(args: Any) -> str:
    src = args.file
    require_fcstd(src)
    return _run("look", {"verb": "look"}, src=src)


def v_export(args: Any) -> str:
    src = args.file
    require_fcstd(src)
    name = _object_name(args.object)
    dest = dest_file(args.dest, src)
    _suffix(dest, FORMATS[args.format])
    lines = _run("export", {"verb": "export", "format": args.format, "object": name},
                 src=src, dest=dest, work_name=f"out{FORMATS[args.format][0]}")
    return f"{dest}\n{lines}"


def _incoming(path: Path) -> str:
    """A STEP, STL or BREP, and which of those it is. A link is refused."""
    suffix = path.suffix.lower()
    kind = _INCOMING.get(suffix)
    if kind is None:
        raise Refusal(f"refused: {path.name} must end in .step, .stp, .stl or .brep")
    try:
        info = path.lstat()
    except OSError as exc:
        raise Refusal(f"no such file: {path}") from exc
    if stat.S_ISLNK(info.st_mode):
        raise Refusal(f"refused: {path.name} is a link")
    if not stat.S_ISREG(info.st_mode):
        raise Refusal(f"not a file: {path}")
    if info.st_size == 0:
        raise Refusal(f"refused: {path.name} is empty")
    if info.st_size > FCSTD_MAX:
        raise Refusal(f"refused: {path.name} is over {FCSTD_MAX >> 20} MiB")
    return kind


def v_import(args: Any) -> str:
    """A STEP, STL or BREP read into a new ``.FCStd``. No document is opened."""
    src = args.file
    kind = _incoming(src)
    dest = dest_file(args.dest, src)
    _suffix(dest, (".fcstd",))
    lines = _run("import", {"verb": "import", "format": kind},
                 src=src, dest=dest, work_name="out.FCStd", src_name=f"in{_INCOMING_COPY[kind]}")
    return f"{dest}\n{lines}"


def v_box(args: Any) -> str:
    length = _millimetres(args.length, "length")
    width = _millimetres(args.width, "width")
    height = _millimetres(args.height, "height")
    dest = dest_file(args.dest)
    _suffix(dest, (".fcstd",))
    lines = _run("box", {"verb": "box", "length": length, "width": width, "height": height},
                 dest=dest, work_name="out.FCStd")
    return f"{dest}\n{lines}"


def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's early refusal for a ``/play`` line, before FreeCAD starts."""
    try:
        if action_id == "export":
            _object_name(params.get("object"))
        elif action_id == "box":
            for key in ("length", "width", "height"):
                if str(params.get(key) or "").strip():
                    _millimetres(params.get(key), key)
    except Refusal as exc:
        return str(exc)
    return ""


def _parser() -> Parser:
    parser = Parser(prog="freecad")
    sub = parser.add_subparsers(dest="verb", required=True)

    version = sub.add_parser("version")
    version.set_defaults(verb_fn=v_version)

    files = sub.add_parser("files")
    files.add_argument("--folder", required=True)
    files.add_argument("--into", required=True)
    files.set_defaults(verb_fn=v_files)

    look = sub.add_parser("look")
    look.add_argument("file", type=input_file)
    look.set_defaults(verb_fn=v_look)

    export = sub.add_parser("export")
    export.add_argument("--file", required=True, type=input_file)
    export.add_argument("--format", required=True, choices=sorted(FORMATS))
    export.add_argument("--dest", required=True)
    export.add_argument("--object", default="")
    export.set_defaults(verb_fn=v_export)

    incoming = sub.add_parser("import")
    incoming.add_argument("--file", required=True, type=input_file)
    incoming.add_argument("--dest", required=True)
    incoming.set_defaults(verb_fn=v_import)

    box = sub.add_parser("box")
    box.add_argument("--length", required=True)
    box.add_argument("--width", required=True)
    box.add_argument("--height", required=True)
    box.add_argument("--dest", required=True)
    box.set_defaults(verb_fn=v_box)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    return play(_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
