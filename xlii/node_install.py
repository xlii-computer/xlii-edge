"""Node install N0 — put this throne's xlii on another machine
(proposals/node-install.md).

Owner, 2026-11-02: "ultimately thats what id need to install it on the
grokbot vm" — "ultimately wouldnt this be the doctors job?" Doctor checks the
machine and prefills the command; the command is this module, a fixed
sequence the owner starts at the desk. No seat ever holds an SSH shell.

1. **Probe** — :data:`PROBE` only, read-only, over the remote's SSH channel
   (``RemoteFsConnection.run``): OS and arch, Python, ``pipx``/``uv``, free
   space, the xlii already there, the receipt of the last install. The xlii
   there is looked for twice (proposals/mojo-knows-its-house.md K2): on PATH,
   and in the ``xlii-*`` systemd services — a box set up by hand runs xlii
   from a venv under systemd, and the PATH look alone called a live box "not
   installed" (2026-11-29). A service's ``ExecStart`` names its ``xlii``, and
   that one program is asked its version (:func:`service_version_command`,
   the only probe command built from an answer: an absolute path of plain
   characters ending in ``/xlii``, quoted).
2. **Plan** — said in words; ``--dry-run`` stops here.
3. **Build** a wheel from this checkout (``uv build --wheel``).
4. **Copy** it over SFTP to ``~/.cache/xlii-install/`` and check its sha256 on
   the box against this side's.
5. **Install** with ``pipx install --force`` (or ``uv tool install
   --force``): the user's own tools, never ``sudo``, never system pip. A
   receipt (the wheel's sha256) makes a rerun of the same wheel a no-op.
6. **Wire** — ``xlii node setup <name> --remote …`` when the node is not
   rostered yet.
7. **Hand off** — the one line the owner runs on the box (``xlii onboard``),
   where its own keys go into its own vault.

Every step that changes the box asks first, and the whole command refuses
unless the owner is at the desk (a terminal, a foreground console) — before
the probe. Nothing of the throne's crosses: every command sent is a fixed
template filled with the probe's own answers, the wheel's file name and its
hash, all quoted; no env var, key or vault value is ever part of one.
"""

from __future__ import annotations

import hashlib
import re
import shlex
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

INSTALL_DIR = ".cache/xlii-install"            # relative: SFTP and exec both start in the login home
RECEIPT = f"{INSTALL_DIR}/installed.sha256"
MIN_FREE_MB = 500

# The probe: read-only commands only (the N0 gate). Nothing here writes.
PROBE: dict[str, str] = {
    "os": "uname -sm",
    "python": "python3 -c 'import sys; print(\"%d.%d.%d\" % sys.version_info[:3])' 2>/dev/null || true",
    "pipx": "command -v pipx || true",
    "uv": "command -v uv || true",
    "disk": "df -Pk . | tail -n 1",
    "xlii": 'PATH="$HOME/.local/bin:$PATH" xlii --version 2>/dev/null || true',
    "receipt": f"cat {RECEIPT} 2>/dev/null || true",
    # every loaded xlii-* unit, the system's and this user's: its name, its
    # state and the program its service starts
    # the node's own kept brain test (xlii/brain_test.py, K4): the file its
    # daemon writes; reading it runs nothing with the node's key
    "brain": 'cat "${XLII_CONFIG_DIR:-$HOME/.config/xlii}/house/brain-test.json" 2>/dev/null || true',
    "units": ("systemctl show -p Id -p ActiveState -p ExecStart 'xlii-*' 2>/dev/null; "
              "systemctl --user show -p Id -p ActiveState -p ExecStart 'xlii-*' 2>/dev/null; true"),
}
_INSTALLER_PATH = re.compile(r"^/[A-Za-z0-9._/+-]{1,200}$")
_UNIT_ID = re.compile(r"^xlii-[A-Za-z0-9_.@-]{1,80}\.service$")
_UNIT_STATE = re.compile(r"^[a-z-]{1,20}$")
_EXEC_PATH = re.compile(r"\bpath=(/[A-Za-z0-9._/+-]{1,200}) ;")
_XLII_BIN = re.compile(r"^/[A-Za-z0-9._/+-]{1,200}/xlii$")
_VERSION = re.compile(r"^[0-9][0-9A-Za-z.+-]{0,39}$")


def service_version_command(path: str) -> str:
    """Ask the xlii a service starts for its version. *path* comes from the
    box's own unit file, so it is used only when it is an absolute path of
    plain characters that ends in ``/xlii``, and it is quoted."""
    if not _XLII_BIN.match(path or ""):
        raise InstallError("probe: a service's xlii path is not a plain absolute path")
    return f"{shlex.quote(path)} --version 2>/dev/null || true"


def parse_units(text: str) -> list[tuple[str, str, str]]:
    """``(unit, state, the program it starts)`` for each ``xlii-*`` service in
    a ``systemctl show`` answer (blocks of ``Id=`` / ``ActiveState=`` /
    ``ExecStart=`` lines). Anything not shaped like one is left out."""
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for block in re.split(r"\n\s*\n", text or ""):
        unit = state = path = ""
        for line in block.splitlines():
            key, _, value = line.partition("=")
            if key == "Id":
                unit = value.strip()
            elif key == "ActiveState":
                state = value.strip()
            elif key == "ExecStart":
                m = _EXEC_PATH.search(value)
                path = m.group(1) if m else ""
        if _UNIT_ID.match(unit) and unit not in seen:
            seen.add(unit)
            out.append((unit, state if _UNIT_STATE.match(state) else "unknown", path))
    return sorted(out)


class InstallError(Exception):
    """A refusal or a failed step, said in one line naming the step."""


@dataclass
class Probe:
    os: str = ""
    python: str = ""
    installer: str = ""                     # "pipx" or "uv"
    installer_path: str = ""
    free_mb: Optional[int] = None
    xlii: str = ""                          # the version on PATH, "" when none
    # the xlii-* services there: (unit, state, the program it starts)
    units: list[tuple[str, str, str]] = field(default_factory=list)
    service_path: str = ""                  # the xlii most of them start, "" when none does
    service_xlii: str = ""                  # that xlii's version, "" when it did not say
    brain: Any = None                       # the node's kept brain test (brain_test.BrainResult), None when it has none

    @property
    def units_active(self) -> int:
        return sum(1 for _u, state, _p in self.units if state == "active")

    def there(self) -> str:
        """The xlii on the box in words: the PATH install, the service
        install, both, or ``not installed`` when both looks found nothing."""
        bits = []
        if self.xlii:
            # the box's own word, cut to version characters before it is said
            bits.append(f"{re.sub(r'[^A-Za-z0-9._+-]', '', self.xlii)[:40]} on PATH")
        if self.service_path:
            n = len(self.units)
            bits.append(f"{self.service_xlii or 'version unread'} from {self.service_path} "
                        f"under systemd ({n} unit{'' if n == 1 else 's'}, {self.units_active} active)")
        elif self.units:
            bits.append(f"{len(self.units)} xlii-* unit(s) that start no xlii program")
        return " · ".join(bits) or "not installed"
    receipt: str = ""                       # sha256 of the last wheel installed, "" when none
    problems: list[str] = field(default_factory=list)


def python_floor() -> tuple[int, int]:
    """The Python the wheel needs (its own ``Requires-Python``), 3.11 if unread."""
    try:
        from importlib.metadata import metadata

        m = re.search(r">=\s*(\d+)\.(\d+)", metadata("xlii").get("Requires-Python") or "")
        if m:
            return int(m.group(1)), int(m.group(2))
    except Exception:  # noqa: BLE001 — not installed as a dist: the pyproject's floor
        pass
    return 3, 11


def probe(run: Callable[[str], bytes]) -> Probe:
    """Ask the box, read-only. *run* sends one command and returns its stdout."""
    def ask(key: str) -> str:
        try:
            return run(PROBE[key]).decode("utf-8", "replace").strip()
        except OSError as e:
            raise InstallError(f"probe: the box did not answer ({e})") from None

    p = Probe(os=ask("os"), python=ask("python"))
    for name in ("pipx", "uv"):
        found = ask(name)
        path = found.splitlines()[0] if found else ""
        if path and _INSTALLER_PATH.match(path):
            p.installer, p.installer_path = name, path
            break
    cols = ask("disk").split()
    p.free_mb = int(cols[3]) // 1024 if len(cols) >= 4 and cols[3].isdigit() else None
    seen = ask("xlii").split()
    p.xlii = seen[1] if len(seen) >= 2 and seen[0] == "xlii" else ""
    p.units = parse_units(ask("units"))
    try:
        from xlii.brain_test import parse_kept

        p.brain = parse_kept(ask("brain"))
        if p.brain is not None:
            p.brain.detail = ""                 # the node's own line is not relayed
    except InstallError:
        raise
    except Exception:  # noqa: BLE001 — an unreadable file is "never tested"
        p.brain = None
    programs = [path for _u, _s, path in p.units if _XLII_BIN.match(path)]
    if programs:
        # the xlii most services start (the first by name on a tie)
        p.service_path = max(sorted(set(programs)), key=programs.count)
        try:
            said = run(service_version_command(p.service_path)).decode("utf-8", "replace").split()
        except OSError as e:
            raise InstallError(f"probe: the box did not answer ({e})") from None
        if len(said) >= 2 and said[0] == "xlii" and _VERSION.match(said[1]):
            p.service_xlii = said[1]
    rec = ask("receipt")
    p.receipt = rec if re.fullmatch(r"[0-9a-f]{64}", rec) else ""
    floor = python_floor()
    m = re.match(r"(\d+)\.(\d+)", p.python)
    if not m:
        p.problems.append("no python3 on the box")
    elif (int(m.group(1)), int(m.group(2))) < floor:
        p.problems.append(f"python {p.python} is older than {floor[0]}.{floor[1]}")
    if not p.installer:
        p.problems.append("neither pipx nor uv on the box (install one as that user: apt install pipx)")
    if p.free_mb is not None and p.free_mb < MIN_FREE_MB:
        p.problems.append(f"{p.free_mb} MB free in the home — the install wants {MIN_FREE_MB} MB")
    return p


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def checkout() -> Path:
    """This xlii's source checkout, the one the wheel is built from."""
    root = Path(__file__).resolve().parents[1]
    if not (root / "pyproject.toml").is_file():
        raise InstallError("build: this xlii is not a source checkout — nothing to build a wheel from")
    return root


def build_wheel(out_dir: Path, root: Optional[Path] = None) -> Path:
    """``uv build --wheel`` of the checkout into *out_dir*; the wheel."""
    src = root or checkout()
    try:
        r = subprocess.run(["uv", "build", "--wheel", "--out-dir", str(out_dir), str(src)],
                           capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as e:
        raise InstallError(f"build: uv did not run ({e})") from None
    wheels = sorted(out_dir.glob("xlii-*.whl"))
    if r.returncode != 0 or not wheels:
        raise InstallError(f"build: uv build failed: {(r.stderr or r.stdout).strip()[-300:]}")
    return wheels[-1]


def install_command(p: Probe, remote_wheel: str) -> str:
    """The one command that installs: the user's own pipx or uv, never sudo."""
    tool = shlex.quote(p.installer_path)
    wheel = shlex.quote(remote_wheel)
    if p.installer == "pipx":
        return f"{tool} install --force {wheel}"
    return f"{tool} tool install --force {wheel}"


def plan_lines(name: str, remote: str, p: Probe, wheel: str, sha: str, rostered: bool) -> list[str]:
    same = p.receipt == sha
    return [
        f"node {name} over {remote}: {p.os or '?'} · python {p.python or '?'} · "
        f"{p.installer or 'no installer'} · {p.free_mb if p.free_mb is not None else '?'} MB free · "
        f"xlii {p.there()}",
        *([f"note: this box already runs xlii as a service from {p.service_path}; this install puts a "
           "second xlii beside it (pipx/uv, on PATH) and does not touch the services"]
          if p.service_path else []),
        f"wheel: {wheel} (sha256 {sha[:16]}…)",
        "nothing to install: the box already runs this wheel" if same else
        f"1. copy it to ~/{INSTALL_DIR}/ and check its sha256 there",
        *([] if same else [f"2. install: {install_command(p, f'{INSTALL_DIR}/{wheel}')}"]),
        "3. roster it: xlii node setup" if not rostered else "already rostered on this throne",
        "then, on the box: xlii onboard (its own keys, into its own vault — none cross from here)",
    ]


def install(name: str, remote: str, *, conn: Any, confirm: Callable[[str], bool],
            out: Callable[[str], None], wheel: Path, rostered: bool, dry_run: bool = False,
            wire: Optional[Callable[[], bool]] = None) -> str:
    """Steps 1–6 against an open connection (``run``/``write``). Returns
    ``"dry-run"``, ``"unchanged"``, ``"installed"`` or ``"declined"``;
    raises :class:`InstallError` naming the failed step."""
    p = probe(conn.run)
    sha = sha256_file(wheel)
    for line in plan_lines(name, remote, p, wheel.name, sha, rostered):
        out(line)
    if p.problems:
        raise InstallError("probe: " + "; ".join(p.problems))
    if dry_run:
        return "dry-run"
    if p.receipt == sha:
        status = "unchanged"
    else:
        target = f"{INSTALL_DIR}/{wheel.name}"
        if not confirm(f"copy {wheel.name} to {remote}:~/{INSTALL_DIR}/"):
            return "declined"
        try:
            conn.run(f"mkdir -p {shlex.quote(INSTALL_DIR)}")
            conn.write(target, wheel.read_bytes())
            there = conn.run(f"sha256sum {shlex.quote(target)}").decode("ascii", "replace").split()
        except OSError as e:
            raise InstallError(f"copy: {e}") from None
        if not there or there[0] != sha:
            raise InstallError(f"copy: the box holds sha256 {there[0][:16] if there else '?'}…, "
                               f"not {sha[:16]}… — nothing installed")
        out(f"copied, sha256 checked on the box ({sha[:16]}…)")
        if not confirm(f"install it on {remote} with {p.installer}"):
            return "declined"
        try:
            conn.run(install_command(p, target), timeout=900)
            conn.run(f"printf %s {sha} > {shlex.quote(RECEIPT)}")
        except OSError as e:
            raise InstallError(f"install: {e}") from None
        out(f"installed with {p.installer}")
        status = "installed"
    if not rostered and wire is not None and confirm(f"roster {name} on this throne (xlii node setup)"):
        wire()
    return status


def owner_present(console: Any) -> bool:
    """A person at this desk: a terminal and a foreground console."""
    from xlii.console_prompt import stdio_is_tty
    from xlii.human_gate import is_foreground_console

    return stdio_is_tty() and is_foreground_console(console)


def build_into_temp() -> tuple[Path, "tempfile.TemporaryDirectory[str]"]:
    tmp = tempfile.TemporaryDirectory(prefix="xlii-wheel-")
    return build_wheel(Path(tmp.name)), tmp
