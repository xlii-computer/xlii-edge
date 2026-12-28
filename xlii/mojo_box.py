"""``xlii mojo-box`` — the launcher half of the Mojo box
(proposals/mojo-at-hand.md Q1).

The box itself (``xlii/mojo_box_app.py``) needs GTK 3, which xlii's own venv
usually lacks and the desktop's system Python usually has. So the launcher
finds a Python that can import ``gi`` (this one first, then the system's),
and runs the box's file on it with what xlii knows: the face's door
(:func:`xlii.face_door.door_path`), the ``xlii`` executable, the home desk.

``install`` puts the box where a key and a click reach it: a desktop entry, a
hotkey (MATE and GNOME custom keybindings; on other desktops the line to set),
and with ``autostart`` the tray icon at login.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

DESKTOP_ID = "xlii-mojo-box"
DEFAULT_HOTKEY = "<Super>space"
BINDING_NAME = "xlii mojo-box"
_GI_PROBE = "import gi; gi.require_version('Gtk', '3.0'); from gi.repository import Gtk"
_SYSTEM_PYTHONS = ("/usr/bin/python3", "/usr/local/bin/python3")

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class BoxError(RuntimeError):
    """The box cannot start or install here; the message says what to do."""


def _app_file() -> Path:
    return Path(__file__).resolve().with_name("mojo_box_app.py")


def gtk_python(*, run: Runner = subprocess.run) -> str:
    """A Python that can import GTK 3: this one, else the system's."""
    try:
        import gi  # noqa: F401 — the probe itself

        gi.require_version("Gtk", "3.0")
        return sys.executable
    except (ImportError, ValueError):
        pass
    seen = set()
    for cand in (*_SYSTEM_PYTHONS, shutil.which("python3") or ""):
        if not cand or cand in seen or not os.access(cand, os.X_OK):
            continue
        seen.add(cand)
        try:
            if run([cand, "-c", _GI_PROBE], capture_output=True, text=True, timeout=15).returncode == 0:
                return cand
        except (OSError, subprocess.SubprocessError):
            continue
    raise BoxError("the Mojo box needs GTK 3 for Python (PyGObject) — on Debian/Ubuntu/Pop: "
                   "sudo apt install python3-gi gir1.2-gtk-3.0")


def xlii_executable() -> str:
    return shutil.which("xlii") or str(Path(sys.argv[0]).resolve())


def home_desk() -> Path:
    from xlii.project_paths import scratch_store_root

    return scratch_store_root() / "home"


def cache_dir() -> Path:
    from xlii.project_paths import user_home

    base = os.environ.get("XDG_CACHE_HOME") or str(user_home() / ".cache")
    return Path(base) / "xlii"


def box_argv(*, tray: bool = False, python: Optional[str] = None) -> list[str]:
    """The command that runs the box (or its tray icon)."""
    from xlii.face_door import door_path

    door = door_path()
    argv = [python or gtk_python(), str(_app_file()),
            "--door", str(door) if door is not None else "",
            "--xlii", xlii_executable(),
            "--desk", str(home_desk()),
            "--cache", str(cache_dir())]
    from xlii.daemon_lifecycle import log_path, pidfile_path

    argv += ["--daemon-pid", str(pidfile_path()), "--daemon-log", str(log_path())]
    return argv + (["--tray"] if tray else [])


def installed() -> bool:
    """The box's launcher is on this desktop (``install`` wrote it)."""
    return (_data_home() / "applications" / f"{DESKTOP_ID}.desktop").is_file()


def hotkey_words(hotkey: str = "") -> str:
    """A hotkey as the owner reads it: ``<Super>space`` → ``Super+Space``."""
    parts = [p for p in (hotkey or DEFAULT_HOTKEY).replace(">", "> ").replace("<", "").replace(">", "").split() if p]
    return "+".join(p[:1].upper() + p[1:] for p in parts)


def start_tray_detached(*, popen: Callable[..., object] = subprocess.Popen) -> None:
    """Start the tray icon now, as nobody's child. A shell starts it in the
    background and exits, so the box is adopted by the session: a box left as
    a child of the face that started it would be refused at the face's door
    (``face_door.is_descendant`` — the door is for the owner's own programs,
    not for what an open xlii itself started)."""
    popen(["sh", "-c", '"$@" >/dev/null 2>&1 &', "sh", *box_argv(tray=True)],
          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
          start_new_session=True)


def launch(*, tray: bool = False) -> int:
    """Replace this process with the box (a hotkey's process has nothing else to do)."""
    from xlii.login_path import adopt

    # The hotkey and the panel hand us the desktop's bare PATH; the box's
    # one-off `xlii ask` and the face Show xlii starts inherit the login one.
    adopt()
    argv = box_argv(tray=tray)
    os.execv(argv[0], argv)
    return 0  # pragma: no cover — execv does not return


# --------------------------------------------------------------------------- #
#  install
# --------------------------------------------------------------------------- #

def _data_home() -> Path:
    from xlii.project_paths import user_home

    return Path(os.environ.get("XDG_DATA_HOME") or str(user_home() / ".local" / "share"))


def _config_home() -> Path:
    from xlii.project_paths import user_home

    return Path(os.environ.get("XDG_CONFIG_HOME") or str(user_home() / ".config"))


def _entry(name: str, exec_line: str, comment: str, *, autostart: bool = False) -> str:
    lines = ["[Desktop Entry]", "Type=Application", f"Name={name}", f"Comment={comment}",
             f"Exec={exec_line}", "Icon=mail-message-new", "Terminal=false", "Categories=Utility;"]
    if autostart:
        lines.append("X-GNOME-Autostart-enabled=true")
    return "\n".join(lines) + "\n"


def desktop_name() -> str:
    return (os.environ.get("XDG_CURRENT_DESKTOP") or "").split(":")[0].strip().upper()


def _mate_hotkey(hotkey: str, action: str, run: Runner) -> str:
    base = "/org/mate/desktop/keybindings/"
    dump = run(["dconf", "dump", base], capture_output=True, text=True, timeout=10).stdout or ""
    slots: dict[str, dict] = {}
    cur = ""
    for line in dump.splitlines():
        if line.startswith("[") and line.endswith("]"):
            cur = line[1:-1]
            slots[cur] = {}
        elif "=" in line and cur:
            k, v = line.split("=", 1)
            slots[cur][k.strip()] = v.strip().strip("'")
    slot = next((k for k, v in slots.items() if v.get("name") == BINDING_NAME or "mojo-box" in v.get("action", "")), "")
    if not slot:
        n = 0
        while f"custom{n}" in slots:
            n += 1
        slot = f"custom{n}"
    mate_key = hotkey.replace("<Super>", "<Mod4>")
    for key, val in (("name", BINDING_NAME), ("action", action), ("binding", mate_key)):
        run(["dconf", "write", f"{base}{slot}/{key}", f"'{val}'"], capture_output=True, text=True, timeout=10)
    return f"hotkey {hotkey} → the box (MATE keybinding {slot})"


def _gnome_hotkey(hotkey: str, action: str, run: Runner) -> str:
    schema = "org.gnome.settings-daemon.plugins.media-keys"
    path = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/xlii-mojo-box/"
    cur = run(["gsettings", "get", schema, "custom-keybindings"], capture_output=True, text=True, timeout=10).stdout.strip()
    items = [x.strip().strip("'") for x in cur.strip("@as ").strip("[]").split(",") if x.strip().strip("'")]
    if path not in items:
        items.append(path)
        run(["gsettings", "set", schema, "custom-keybindings", str(items)], capture_output=True, text=True, timeout=10)
    rel = f"{schema}.custom-keybinding:{path}"
    for key, val in (("name", BINDING_NAME), ("command", action), ("binding", hotkey)):
        run(["gsettings", "set", rel, key, val], capture_output=True, text=True, timeout=10)
    return f"hotkey {hotkey} → the box (GNOME custom keybinding)"


FACE_AUTOSTART = "xlii-face-hidden"


def face_autostart_exec(xlii: str) -> str:
    """The hidden face at login (Q2): the home desk, window in the tray."""
    return f"{xlii} code {home_desk()} --tauri --hidden"


def install(*, autostart: bool = False, autostart_face: bool = False,
            hotkey: str = DEFAULT_HOTKEY, run: Runner = subprocess.run) -> list[str]:
    """Desktop entry, hotkey, (``autostart``) the tray icon at login and
    (``autostart_face``) xlii itself at login, hidden in the tray.
    Returns one line per thing done or left to the owner."""
    xlii = xlii_executable()
    out: list[str] = []
    apps = _data_home() / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    entry = apps / f"{DESKTOP_ID}.desktop"
    entry.write_text(_entry("Mojo", f"{xlii} mojo-box", "Ask Mojo one line — your open xlii, or a one-off"))
    out.append(f"launcher: {entry}")
    if autostart:
        auto = _config_home() / "autostart"
        auto.mkdir(parents=True, exist_ok=True)
        tray = auto / f"{DESKTOP_ID}-tray.desktop"
        tray.write_text(_entry("Mojo (tray)", f"{xlii} mojo-box --tray", "Mojo's tray icon: green = an open xlii, blue = one-off", autostart=True))
        out.append(f"tray at login: {tray}")
    if autostart_face:
        auto = _config_home() / "autostart"
        auto.mkdir(parents=True, exist_ok=True)
        face = auto / f"{FACE_AUTOSTART}.desktop"
        face.write_text(_entry("xlii (hidden)", face_autostart_exec(xlii),
                               "xlii on your home desk, window hidden in the tray — the Mojo box goes green",
                               autostart=True))
        out.append(f"xlii hidden at login: {face}")
    action = f"{xlii} mojo-box"
    de = desktop_name()
    try:
        if de == "MATE" and shutil.which("dconf"):
            out.append(_mate_hotkey(hotkey, action, run))
        elif de in ("GNOME", "UBUNTU", "POP") and shutil.which("gsettings"):
            out.append(_gnome_hotkey(hotkey, action, run))
        else:
            out.append(f"hotkey: set {hotkey} to run `{action}` in your desktop's keyboard settings "
                       f"({de.title() or 'this desktop'} has no hotkey xlii sets for you)")
    except (OSError, subprocess.SubprocessError) as e:
        out.append(f"hotkey not set ({e}) — set {hotkey} to run `{action}` in your keyboard settings")
    return out


def uninstall(*, run: Runner = subprocess.run) -> list[str]:
    """The launcher and the autostart entry removed (the hotkey is named, not
    hunted: the owner's keyboard settings are theirs)."""
    out = []
    for p in (_data_home() / "applications" / f"{DESKTOP_ID}.desktop",
              _config_home() / "autostart" / f"{DESKTOP_ID}-tray.desktop",
              _config_home() / "autostart" / f"{FACE_AUTOSTART}.desktop"):
        if p.exists():
            p.unlink()
            out.append(f"removed {p}")
    out.append(f"the hotkey named “{BINDING_NAME}” stays in your keyboard settings — remove it there")
    return out
