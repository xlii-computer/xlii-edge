"""Grab pixels of the face window (Options → Save screenshot).

A DOM snapshot (SVG + foreignObject) opens as a blank sheet in viewers,
and WebKit taints a canvas after drawing one. The face shot is an OS
window grab — X11 ``import``/``xwd``, then GNOME's focused-window call.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Iterable, Optional

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

# WM_CLASS / title tokens that mean the face, not a terminal sitting in this repo.
_FACE_CLASS = ("xlii-desktop", "xlii.xlii", "computer.xlii.desktop")
_SKIP_CLASS = ("kitty", "gnome-terminal", "xfce4-terminal", "alacritty",
               "wezterm", "konsole", "xterm", "mate-terminal")


def is_png(path: Path) -> bool:
    try:
        data = path.read_bytes()[:8]
    except OSError:
        return False
    return data == PNG_MAGIC and path.stat().st_size > 32


def pick_face_id(rows: Iterable[tuple[str, str, str]]) -> Optional[str]:
    """Pick a wmctrl/xdotool row ``(id, wm_class, title)`` that is the face."""
    scored: list[tuple[int, str]] = []
    for wid, cls, title in rows:
        cl = (cls or "").lower()
        tl = (title or "").strip().lower()
        if any(s in cl for s in _SKIP_CLASS):
            continue
        score = 0
        if any(tok in cl for tok in _FACE_CLASS) or cl.startswith("xlii"):
            score += 10
        if tl == "xlii":
            score += 6
        elif tl.startswith("xlii"):
            score += 3
        if score:
            scored.append((score, str(wid)))
    scored.sort(key=lambda t: t[0], reverse=True)
    return scored[0][1] if scored else None


def _run(cmd: list[str], timeout: float = 6) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout, check=False,
    )


def _wmctrl_rows() -> list[tuple[str, str, str]]:
    if not shutil.which("wmctrl"):
        return []
    try:
        out = _run(["wmctrl", "-lx"]).stdout or ""
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows: list[tuple[str, str, str]] = []
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 3:
            continue
        wid, _desk, cls = parts[0], parts[1], parts[2]
        title = parts[4] if len(parts) > 4 else ""
        rows.append((wid, cls, title))
    return rows


def _xdotool_ids(kind: str, value: str) -> list[str]:
    if not shutil.which("xdotool"):
        return []
    try:
        out = _run(["xdotool", "search", f"--{kind}", value]).stdout or ""
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def _active_id() -> str:
    if not shutil.which("xdotool"):
        return ""
    try:
        return (_run(["xdotool", "getactivewindow"]).stdout or "").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _candidate_ids() -> list[str]:
    found: list[str] = []
    picked = pick_face_id(_wmctrl_rows())
    if picked:
        found.append(picked)
    for kind, value in (
        ("class", "xlii-desktop"),
        ("class", "xlii"),
    ):
        found.extend(_xdotool_ids(kind, value))
    active = _active_id()
    if active:
        found.append(active)
    seen: set[str] = set()
    out: list[str] = []
    for wid in found:
        if wid not in seen:
            seen.add(wid)
            out.append(wid)
    return out


def _import_window(wid: str, dest: Path) -> bool:
    if not shutil.which("import"):
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    for extra in (["-frame"], []):
        try:
            r = _run(["import", "-silent", *extra, "-window", wid, str(dest)], timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode == 0 and is_png(dest):
            return True
    return False


def _xwd_window(wid: str, dest: Path) -> bool:
    if not shutil.which("xwd") or not shutil.which("convert"):
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    xwd = dest.with_suffix(".xwd")
    try:
        r = _run(["xwd", "-silent", "-id", wid, "-out", str(xwd)], timeout=8)
        if r.returncode != 0 or not xwd.is_file():
            return False
        r2 = _run(["convert", str(xwd), str(dest)], timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return False
    finally:
        try:
            xwd.unlink(missing_ok=True)
        except OSError:
            # Temp capture cleanup in a finally: the return value above is already decided.
            pass
    return r2.returncode == 0 and is_png(dest)


def _gnome_focused(dest: Path) -> bool:
    if not shutil.which("gdbus"):
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        r = _run([
            "gdbus", "call", "--session",
            "--dest", "org.gnome.Shell.Screenshot",
            "--object-path", "/org/gnome/Shell/Screenshot",
            "--method", "org.gnome.Shell.Screenshot.ScreenshotWindow",
            "true", "false", "false", str(dest.resolve()),
        ], timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and is_png(dest)


def grab_face_window(dest: Path) -> bool:
    """Write a PNG of the face window to *dest*. False if nothing usable."""
    dest = Path(dest)
    for wid in _candidate_ids():
        if _import_window(wid, dest) or _xwd_window(wid, dest):
            return True
    return _gnome_focused(dest)


# ----------------------------------------------------------------- the report's picture
# buglog B1: a report's window layer is the xlii window ONLY. The Save
# screenshot path above may fall back to a title match, the active window or
# GNOME's focused window; a report never does. The window is found by its
# WM_CLASS alone (the desktop face), and the grab is the client area (no
# frame), so what lands on the row is the webview and nothing beside it.

WINDOW_NOT_HERE = "not on this face yet"
WINDOW_AMBIGUOUS = "more than one xlii window; not guessing which"
GRAB_BUDGET_S = 8.0          # the whole capture: probe + grab, not chained timeouts


def _left(deadline: float) -> float:
    import time

    return deadline - time.monotonic()


def _run_until(cmd: list[str], deadline: float) -> Optional[subprocess.CompletedProcess[str]]:
    left = _left(deadline)
    if left <= 0.2:
        return None
    try:
        return _run(cmd, timeout=left)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _class_ids(deadline: float) -> list[str]:
    """Every window whose WM_CLASS is the desktop face's — never a title."""
    ids: list[str] = []
    if shutil.which("wmctrl"):
        r = _run_until(["wmctrl", "-lx"], deadline)
        for line in ((r.stdout if r else "") or "").splitlines():
            parts = line.split(None, 4)
            if len(parts) < 3:
                continue
            cl = parts[2].lower()
            if any(t in cl for t in _SKIP_CLASS) or not any(t in cl for t in _FACE_CLASS):
                continue
            ids.append(parts[0])
    if not ids and shutil.which("xdotool"):
        r = _run_until(["xdotool", "search", "--class", "xlii-desktop"], deadline)
        ids = [ln.strip() for ln in ((r.stdout if r else "") or "").splitlines() if ln.strip()]
    seen: set[int] = set()
    out: list[str] = []
    for wid in ids:
        try:
            key = int(wid, 0)
        except ValueError:
            continue
        if key not in seen:
            seen.add(key)
            out.append(wid)
    return out


def _window_pid(wid: str, deadline: float) -> int:
    """``_NET_WM_PID`` of a window, 0 when it cannot be read."""
    if shutil.which("xprop"):
        r = _run_until(["xprop", "-id", wid, "_NET_WM_PID"], deadline)
        out = (r.stdout if r else "") or ""
        if "=" in out:
            try:
                return int(out.split("=", 1)[1].strip())
            except ValueError:
                return 0
    if shutil.which("xdotool"):
        r = _run_until(["xdotool", "getwindowpid", wid], deadline)
        try:
            return int(((r.stdout if r else "") or "").strip() or 0)
        except ValueError:
            return 0
    return 0


def pick_face_window(deadline: Optional[float] = None) -> tuple[Optional[str], str]:
    """``(id, "")`` for the desktop face's window, else ``(None, reason)``.
    One class match is it; several are told apart by ``_NET_WM_PID`` (this
    process or its parent, the Tauri shell that spawned the sidecar); still
    ambiguous is a refusal, not a guess."""
    import os
    import time

    deadline = time.monotonic() + GRAB_BUDGET_S if deadline is None else deadline
    ids = _class_ids(deadline)
    if not ids:
        return None, WINDOW_NOT_HERE
    if len(ids) == 1:
        return ids[0], ""
    mine = {os.getpid(), os.getppid()}
    hits = [wid for wid in ids if _window_pid(wid, deadline) in mine]
    return (hits[0], "") if len(hits) == 1 else (None, WINDOW_AMBIGUOUS)


def face_window_id_strict() -> Optional[str]:
    """The desktop face's window id, or None (a browser tab, Wayland, no
    wmctrl / xdotool, or more than one candidate it cannot tell apart)."""
    wid, _why = pick_face_window()
    return wid


def grab_face_window_only(dest: Path) -> tuple[bool, str]:
    """``(True, "")`` with a PNG (0600) of the xlii window's client area at
    *dest*, else ``(False, reason)``. Never the desktop, never another
    window; the whole capture is held to :data:`GRAB_BUDGET_S`. Without a
    compositor a window lying on top of xlii's can show in the picture."""
    import os
    import time

    deadline = time.monotonic() + GRAB_BUDGET_S
    wid, why = pick_face_window(deadline)
    if not wid:
        return False, why
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    ok = False
    if shutil.which("import"):
        r = _run_until(["import", "-silent", "-window", wid, str(dest)], deadline)
        ok = bool(r is not None and r.returncode == 0 and is_png(dest))
    if not ok and shutil.which("xwd") and shutil.which("convert"):
        xwd = dest.with_suffix(".xwd")
        r = _run_until(["xwd", "-silent", "-id", wid, "-out", str(xwd)], deadline)
        if r is not None and r.returncode == 0 and xwd.is_file():
            r2 = _run_until(["convert", str(xwd), str(dest)], deadline)
            ok = bool(r2 is not None and r2.returncode == 0 and is_png(dest))
        try:
            xwd.unlink(missing_ok=True)
        except OSError:
            pass  # a stray temp beside the shot; the result is already decided
    if not ok:
        return False, "the window grab failed or ran out of time (import / xwd)"
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass  # the caller sets it again
    return True, ""
