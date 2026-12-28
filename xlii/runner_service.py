"""``xlii job runner install | uninstall | status`` — the reboot half of J2.

Opt-in and explicit (proposals/durable-jobs.md decision 6): nothing installs
itself. On Linux the verb writes a systemd **user** unit,
``$XDG_CONFIG_HOME/systemd/user/xlii-runner.service``, that starts
``<this python> -m xlii job runner`` with the config dir and PATH pinned, and
restarts it when it dies; on macOS a launchd agent,
``~/Library/LaunchAgents/work.xlii.runner.plist``. Elsewhere it refuses by name.

The unit is not the XMPP daemon's: ``xlii-runner.service`` is not one of
:data:`xlii.daemon_kill.UNIT_CANDIDATES`, so ``/kill`` (which masks the daemon's
unit) never touches the runner, and uninstalling the runner never touches the
daemon.

Every ``systemctl`` / ``launchctl`` / ``loginctl`` call goes through an
injectable ``run`` (the shape of ``daemon_kill.RunFn``), so tests never reach
the real service manager.
"""

from __future__ import annotations

import difflib
import os
import plistlib
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from xlii import job_runs

UNIT_NAME = "xlii-runner.service"
PATH_LINE = '"PATH='     # the unit's Environment="PATH=…" line, which status reads apart
LAUNCHD_LABEL = "work.xlii.runner"
STOP_SLACK_S = 30      # the service manager's stop timeout = the runner's grace + this
STOP_WAIT_S = job_runs.DEFAULT_GRACE_S + STOP_SLACK_S + 10   # how long uninstall waits for a stop

RunFn = Callable[..., subprocess.CompletedProcess]
WhichFn = Callable[[str], Optional[str]]


@dataclass
class Result:
    rc: int = 0
    lines: list[str] = field(default_factory=list)

    def say(self, text: str) -> None:
        self.lines.append(text)


def _kind(platform: str) -> str:
    if platform.startswith("linux"):
        return "systemd"
    if platform == "darwin":
        return "launchd"
    return ""


def _refuse_platform(platform: str) -> Result:
    return Result(1, [f"job runner: no user service for {platform} — "
                      "systemd user units (Linux) and launchd agents (macOS) only; "
                      "run `xlii job runner` under your own supervisor"])


# --------------------------------------------------------------------------- #
#  What gets written
# --------------------------------------------------------------------------- #

def _config_dir() -> str:
    """The config dir to pin, absolute (a relative ``XLII_CONFIG_DIR`` would
    resolve against the service manager's working directory)."""
    from xlii.config import global_config_dir

    return os.path.abspath(os.path.expanduser(str(global_config_dir())))


def _one_line(value: str, what: str) -> str:
    """A value that goes into a unit or plist line: a newline would start a new
    directive (``ExecStartPre=…``), so it is refused, never escaped."""
    if "\n" in value or "\r" in value:
        raise ValueError(f"{what} contains a line break: {value!r}")
    return value


def _sd_quote(value: str, *, dollars: bool = False) -> str:
    """One systemd word: double-quoted, backslash and quote escaped, ``%`` doubled
    (a lone ``%`` is a specifier) and, where systemd expands variables
    (``ExecStart=``), ``$`` doubled."""
    out = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    if dollars:
        out = out.replace("$", "$$")
    return '"' + out + '"'


def unit_text(
    *, python: str, config_dir: str, path_env: str,
    grace_s: float = job_runs.DEFAULT_GRACE_S,
) -> str:
    """The systemd user unit. ``KillMode=mixed``: on stop only the runner gets
    SIGTERM (it lets the step finish within its grace, then stops the step's
    process group and requeues the job); whatever is left gets SIGKILL after
    ``TimeoutStopSec``."""
    _one_line(python, "the python path")
    _one_line(config_dir, "the config dir")
    _one_line(path_env, "PATH")
    stop_s = int(grace_s) + STOP_SLACK_S
    return (
        "# Written by `xlii job runner install` (proposals/durable-jobs.md J2).\n"
        "# Install refuses to overwrite this file once it differs; --force rewrites it.\n"
        "[Unit]\n"
        "Description=xlii durable job runner\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={_sd_quote(python, dollars=True)} -m xlii job runner\n"
        f"Environment={_sd_quote('XLII_CONFIG_DIR=' + config_dir)}\n"
        f"Environment={_sd_quote('PATH=' + path_env)}\n"
        "Restart=always\n"
        "RestartSec=10\n"
        "KillMode=mixed\n"
        f"TimeoutStopSec={stop_s}\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def plist_text(
    *, python: str, config_dir: str, path_env: str,
    grace_s: float = job_runs.DEFAULT_GRACE_S,
) -> str:
    """The launchd agent: started at load, kept alive, its log in the runs dir."""
    _one_line(python, "the python path")
    _one_line(config_dir, "the config dir")
    _one_line(path_env, "PATH")
    log = str(Path(config_dir) / "jobs" / "runs" / "runner.log")
    body = {
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": [python, "-m", "xlii", "job", "runner"],
        "EnvironmentVariables": {"XLII_CONFIG_DIR": config_dir, "PATH": path_env},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "ExitTimeOut": int(grace_s) + STOP_SLACK_S,
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }
    return plistlib.dumps(body, sort_keys=False).decode("utf-8")


def service_path(platform: str = sys.platform) -> Path:
    from xlii.project_paths import launch_agents_dir, systemd_user_unit_dir

    if _kind(platform) == "launchd":
        return launch_agents_dir() / f"{LAUNCHD_LABEL}.plist"
    return systemd_user_unit_dir() / UNIT_NAME


def _wanted_text(platform: str) -> str:
    kw = dict(python=sys.executable, config_dir=_config_dir(), path_env=os.environ.get("PATH", ""))
    return plist_text(**kw) if _kind(platform) == "launchd" else unit_text(**kw)


# --------------------------------------------------------------------------- #
#  Service-manager calls
# --------------------------------------------------------------------------- #

def _call(run: RunFn, argv: list[str], *, timeout: float = 30) -> subprocess.CompletedProcess:
    try:
        return run(argv, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(argv, 1, "", f"{type(e).__name__}: {e}")


def _why(proc: subprocess.CompletedProcess) -> str:
    text = " ".join(((proc.stderr or "") + " " + (proc.stdout or "")).split())
    return text[:300] or f"exit {proc.returncode}"


def _systemctl(*args: str) -> list[str]:
    return ["systemctl", "--user", *args]


def _gui_domain(uid: Optional[int] = None) -> str:
    return f"gui/{os.getuid() if uid is None else uid}"


def _vault_note(res: Result) -> None:
    from xlii.vault import KEY_FILE

    if KEY_FILE.exists():
        res.say(f"keys: the vault's key file {KEY_FILE} is there, so the runner can open the vault "
                "with no login session")
    else:
        res.say("keys: the runner sees no login shell. Keys in config.json are read as usual; a "
                "vault-backed key needs the vault's master key, and with no login the OS keyring "
                f"is usually locked — then only XLII_VAULT_KEY or the key file {KEY_FILE} opens it")


# --------------------------------------------------------------------------- #
#  install / uninstall / status
# --------------------------------------------------------------------------- #

def _write(path: Path, text: str) -> None:
    from xlii.atomicio import write_text_atomic

    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, text)


def install(
    *, force: bool = False, platform: str = sys.platform,
    run: Optional[RunFn] = None, which: Optional[WhichFn] = None,
) -> Result:
    kind = _kind(platform)
    if not kind:
        return _refuse_platform(platform)
    run = run or subprocess.run
    which = which or shutil.which
    tool = "systemctl" if kind == "systemd" else "launchctl"
    if which(tool) is None:
        return Result(1, [f"job runner install: {tool} not found on PATH"])
    if kind == "systemd":
        # A user manager to talk to, before anything is written.
        probe = _call(run, _systemctl("show-environment"))
        if probe.returncode != 0:
            return Result(1, [f"job runner install: no systemd user manager to talk to "
                              f"({_why(probe)}); nothing written"])
    try:
        text = _wanted_text(platform)
    except ValueError as e:
        return Result(1, [f"job runner install: {e}; nothing written"])
    res = Result()
    path = service_path(platform)
    before: Optional[str] = None
    if path.exists():
        try:
            before = path.read_text(encoding="utf-8")
        except OSError as e:
            return Result(1, [f"job runner install: cannot read {path}: {e}"])
        if before != text and not force:
            res.rc = 1
            res.say(f"job runner install: {path} differs from what install would write — "
                    "kept as it is; --force rewrites it")
            res.lines += [ln.rstrip("\n") for ln in difflib.unified_diff(
                before.splitlines(True), text.splitlines(True),
                fromfile=f"{path} (on disk)", tofile="install would write")]
            return res
    if before == text:
        res.say(f"unchanged {path}")
    else:
        _write(path, text)
        res.say(f"wrote {path}")
    if kind == "launchd":
        (Path(_config_dir()) / "jobs" / "runs").mkdir(parents=True, exist_ok=True)   # the agent's log

    if kind == "systemd":
        steps = [_systemctl("daemon-reload"), _systemctl("enable", "--now", UNIT_NAME)]
        if before is not None and before != text:
            steps.append(_systemctl("try-restart", UNIT_NAME))   # a running runner picks up the new unit
    else:
        # bootstrap fails when the agent is already loaded: unload first, quietly.
        _call(run, ["launchctl", "bootout", f"{_gui_domain()}/{LAUNCHD_LABEL}"])
        steps = [["launchctl", "bootstrap", _gui_domain(), str(path)]]
    for argv in steps:
        proc = _call(run, argv)
        if proc.returncode != 0:
            res.rc = 1
            res.say(f"job runner install: `{' '.join(argv)}` failed: {_why(proc)}")
            # Leave nothing behind: the unit as it was before, or no unit.
            try:
                if before is None:
                    path.unlink(missing_ok=True)
                    res.say(f"removed {path}")
                elif before != text:
                    _write(path, before)
                    res.say(f"restored {path}")
            except OSError as e:
                res.say(f"could not roll back {path}: {e}")
            if kind == "systemd":
                _call(run, _systemctl("daemon-reload"))
            return res
        res.say(f"ran {' '.join(argv)}")
    if kind == "systemd":
        user = os.environ.get("USER") or "$USER"
        res.say("note: a user unit runs while you are logged in. To keep it running with no "
                f"login session (after a reboot, before you log in), run once: loginctl enable-linger {user}")
    _vault_note(res)
    return res


def uninstall(
    *, platform: str = sys.platform,
    run: Optional[RunFn] = None, which: Optional[WhichFn] = None,
) -> Result:
    kind = _kind(platform)
    if not kind:
        return _refuse_platform(platform)
    run = run or subprocess.run
    which = which or shutil.which
    path = service_path(platform)
    if not path.exists():
        return Result(0, [f"job runner: not installed ({path} is not there)"])
    res = Result()
    tool = "systemctl" if kind == "systemd" else "launchctl"
    if which(tool) is not None:
        argv = (_systemctl("disable", "--now", UNIT_NAME) if kind == "systemd"
                else ["launchctl", "bootout", f"{_gui_domain()}/{LAUNCHD_LABEL}"])
        proc = _call(run, argv, timeout=STOP_WAIT_S)   # the runner's grace, then the slack
        res.say(f"ran {' '.join(argv)}" if proc.returncode == 0
                else f"`{' '.join(argv)}`: {_why(proc)} (removing the file anyway)")
    try:
        path.unlink()
    except OSError as e:
        return Result(1, res.lines + [f"job runner uninstall: cannot remove {path}: {e}"])
    res.say(f"removed {path}")
    if kind == "systemd" and which(tool) is not None:
        proc = _call(run, _systemctl("daemon-reload"))
        res.say("ran systemctl --user daemon-reload" if proc.returncode == 0
                else f"`systemctl --user daemon-reload`: {_why(proc)}")
    return res


def _without_path(text: str, kind: str) -> object:
    if kind == "launchd":
        try:
            body = plistlib.loads(text.encode("utf-8"))
        except Exception:  # noqa: BLE001 — unreadable: compared as text
            return text
        (body.get("EnvironmentVariables") or {}).pop("PATH", None)
        return body
    return [ln for ln in text.splitlines() if not ln.startswith("Environment=" + PATH_LINE)]


def _drift(have: str, want: str, kind: str) -> str:
    """How the installed unit differs from what install would write now: not at
    all, only by PATH (the shell's PATH moved since install), or otherwise."""
    if have == want:
        return ""
    if _without_path(have, kind) == _without_path(want, kind):
        return "; PATH changed since install, `xlii job runner install --force` re-pins it"
    return ", differs from what install would write"


def status(
    *, platform: str = sys.platform,
    run: Optional[RunFn] = None, which: Optional[WhichFn] = None,
) -> Result:
    """Installed or not (and whether the file still matches), active or not,
    and the last pass any runner made on this config dir."""
    from xlii.job_runner import last_pass

    kind = _kind(platform)
    run = run or subprocess.run
    which = which or shutil.which
    res = Result()
    if not kind:
        res.say(f"service: none for {platform}")
    else:
        path = service_path(platform)
        if not path.exists():
            res.say(f"installed: no ({path})")
        else:
            try:
                note = _drift(path.read_text(encoding="utf-8"), _wanted_text(platform), kind)
            except (OSError, ValueError):
                note = ", differs from what install would write"
            res.say(f"installed: yes ({path}{note})")
        tool = "systemctl" if kind == "systemd" else "launchctl"
        if which(tool) is None:
            res.say(f"active: unknown ({tool} not found)")
        elif kind == "systemd":
            proc = _call(run, _systemctl("is-active", UNIT_NAME))
            res.say(f"active: {(proc.stdout or '').strip() or 'unknown'}")
            user = os.environ.get("USER") or ""
            if user and which("loginctl") is not None:
                proc = _call(run, ["loginctl", "show-user", user, "--property=Linger", "--value"])
                linger = (proc.stdout or "").strip()
                if proc.returncode == 0 and linger in ("yes", "no"):
                    res.say(f"linger: {linger}" + ("" if linger == "yes"
                                                   else " (the runner stops when you log out)"))
        else:
            proc = _call(run, ["launchctl", "print", f"{_gui_domain()}/{LAUNCHD_LABEL}"])
            res.say(f"active: {'loaded' if proc.returncode == 0 else 'not loaded'}")
    last = last_pass()
    if last:
        did = ", ".join(f"{r.get('id')} {r.get('state')}" for r in last.get("ran") or []) or "nothing ran"
        res.say(f"last pass: {last.get('last_pass_at')} by {last.get('runner')} (pid {last.get('pid')}) — {did}")
    else:
        res.say("last pass: none recorded")
    _vault_note(res)                  # a job waiting on `auth` (porter's fetch-for) points here
    return res
