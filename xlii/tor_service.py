"""``xlii tor service install | uninstall | status`` — xlii's own tor as a
systemd user unit (proposals/onion-rung.md, follow-up 4).

On 2026-11-03 xlii's tor ran as a detached process: it did not survive a
reboot, so the onion door went dark until the owner started it by hand.
Install writes ``$XDG_CONFIG_HOME/systemd/user/xlii-tor.service`` — the same
``tor -f <xlii's torrc>``, in the foreground for systemd, restarted when it
dies — then enables and starts it. Opt-in and explicit; Linux only; it never
touches Parrot's system tor or anonsurf.

It refuses to start a second tor on the same data folder: while a tor xlii can
reach is already running outside the unit, install writes nothing and names
the line that stops it. Every ``systemctl`` call goes through an injectable
``run``, as in :mod:`xlii.runner_service`, so tests never reach the real
service manager.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from xlii.runner_service import Result, _call, _systemctl, _why

UNIT_NAME = "xlii-tor.service"

RunFn = Callable[..., subprocess.CompletedProcess]
WhichFn = Callable[[str], Optional[str]]


def service_path() -> Path:
    from xlii.project_paths import xdg_config_home

    return xdg_config_home() / "systemd" / "user" / UNIT_NAME


def unit_text(tor_bin: str, torrc: Path) -> str:
    for value, what in ((tor_bin, "the tor path"), (str(torrc), "the torrc path")):
        if "\n" in value or '"' in value:
            raise ValueError(f"{what} holds a newline or a quote")
    return (
        "# Written by `xlii tor service install` (proposals/onion-rung.md).\n"
        "# xlii's own tor: one onion in front of the face's door, nothing else.\n"
        "[Unit]\n"
        "Description=xlii's own tor (the onion door)\n"
        "After=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f'ExecStart="{tor_bin}" -f "{torrc}" --RunAsDaemon 0\n'
        "Restart=on-failure\n"
        "RestartSec=10\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _active(run: RunFn) -> bool:
    return _call(run, _systemctl("is-active", "--quiet", UNIT_NAME)).returncode == 0


def install(*, platform: str = sys.platform, run: Optional[RunFn] = None,
            which: Optional[WhichFn] = None) -> Result:
    from xlii.onion_setup import torrc_path
    from xlii.tor import daemon_status

    if not platform.startswith("linux"):
        return Result(1, [f"tor service install: Linux only (systemd); this is {platform}"])
    run = run or subprocess.run
    which = which or shutil.which
    if which("systemctl") is None:
        return Result(1, ["tor service install: systemctl not found on PATH"])
    tor_bin = which("tor")
    if tor_bin is None:
        return Result(1, ["tor service install: tor is not installed (apt install tor)"])
    torrc = torrc_path()
    if not torrc.exists():
        return Result(1, [f"tor service install: no {torrc} yet — run `xlii tor setup --door <port>` first"])
    probe = _call(run, _systemctl("show-environment"))
    if probe.returncode != 0:
        return Result(1, [f"tor service install: no systemd user manager to talk to ({_why(probe)}); "
                          "nothing written"])
    if not _active(run) and daemon_status() is not None:
        return Result(1, ["tor service install: xlii's tor is already running outside the unit — "
                          f"stop it first (pkill -f '{torrc}'), then install; nothing written"])
    try:
        text = unit_text(tor_bin, torrc)
    except ValueError as e:
        return Result(1, [f"tor service install: {e}; nothing written"])
    res = Result()
    path = service_path()
    before = path.read_text(encoding="utf-8") if path.exists() else None
    if before != text:
        path.parent.mkdir(parents=True, exist_ok=True)
        from xlii.atomicio import write_text_atomic

        write_text_atomic(path, text, mode=0o644)
        res.say(f"wrote {path}")
    else:
        res.say(f"unchanged {path}")
    for argv in (_systemctl("daemon-reload"), _systemctl("enable", "--now", UNIT_NAME)):
        proc = _call(run, argv)
        if proc.returncode != 0:
            res.rc = 1
            res.say(f"tor service install: `{' '.join(argv)}` failed: {_why(proc)}")
            if before is None:
                path.unlink(missing_ok=True)
                res.say(f"removed {path}")
                _call(run, _systemctl("daemon-reload"))
            return res
        res.say(f"ran {' '.join(argv)}")
    user = os.environ.get("USER") or "$USER"
    res.say("xlii's tor now starts with your user session. To start it at boot before you log in, "
            f"run once: loginctl enable-linger {user}")
    return res


def uninstall(*, run: Optional[RunFn] = None) -> Result:
    run = run or subprocess.run
    path = service_path()
    if not path.exists():
        return Result(0, [f"tor service: no {path} — nothing to remove"])
    res = Result()
    proc = _call(run, _systemctl("disable", "--now", UNIT_NAME))
    if proc.returncode != 0:
        res.say(f"note: `systemctl --user disable --now {UNIT_NAME}` said: {_why(proc)}")
    path.unlink(missing_ok=True)
    res.say(f"removed {path}")
    _call(run, _systemctl("daemon-reload"))
    res.say("xlii's tor is stopped; the onion keeps its address (its keys stay in the data folder)")
    return res


def status(*, run: Optional[RunFn] = None) -> Result:
    run = run or subprocess.run
    path = service_path()
    if not path.exists():
        return Result(0, ["tor service: not installed (xlii tor service install)"])
    return Result(0, [f"tor service: {'active' if _active(run) else 'not running'} ({path})"])
