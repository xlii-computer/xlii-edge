"""XMPP command daemon lifecycle — status, background start/stop from Face.

Separate from ``journal_daemon`` (bash journal tail). This module answers
"is ``xlii daemon`` running?" and can spawn/stop it without blocking the
Face REPL. The daemon process itself remains foreground-only when started
from a terminal; Face uses a detached subprocess + pidfile.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

_PID_NAME = "xmpp-daemon.pid"
_LOG_NAME = "xmpp-daemon.log"
_START_GRACE_S = 1.0
_TAIL_LOG_BYTES = 4000


def runtime_dir() -> Path:
    override = (os.environ.get("XLII_STATE_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    from xlii.project_paths import user_home

    return user_home() / ".local" / "share" / "xlii"


def pidfile_path() -> Path:
    return runtime_dir() / _PID_NAME


def log_path() -> Path:
    return runtime_dir() / _LOG_NAME


def read_pid() -> Optional[int]:
    path = pidfile_path()
    try:
        if not path.is_file():
            return None
        raw = path.read_text(encoding="utf-8").strip().splitlines()[0].strip()
        pid = int(raw)
        return pid if pid > 0 else None
    except (OSError, ValueError, IndexError):
        return None


def _is_zombie(pid: int) -> bool:
    """True when ``pid`` has exited but its parent has not reaped it yet. The
    face spawns the daemon, so a stopped daemon is the face's zombie until it
    is reaped, and ``kill(pid, 0)`` still succeeds on it. Reaps it when it is
    this process's own child; reads ``/proc`` otherwise (no ``/proc``: not a
    zombie as far as we can tell)."""
    try:
        done, _status = os.waitpid(pid, os.WNOHANG)
        if done == pid:
            return True
    except ChildProcessError:
        pass  # not our child: /proc answers below
    except OSError:
        pass  # waitpid unsupported here: /proc answers below
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    # "<pid> (<comm>) <state> …" — comm may hold spaces or parens; split after the last ")".
    rest = stat.rpartition(")")[2].split()
    return bool(rest) and rest[0] == "Z"


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return not _is_zombie(pid)


def clear_stale_pidfile() -> None:
    pid = read_pid()
    if pid is None:
        try:
            pidfile_path().unlink(missing_ok=True)
        except OSError:
            pass  # a stale pidfile we cannot remove is not worth failing status over
        return
    if not pid_alive(pid):
        try:
            pidfile_path().unlink(missing_ok=True)
        except OSError:
            pass  # same: the dead pid's file is advisory; the next start overwrites it


def is_running() -> bool:
    clear_stale_pidfile()
    pid = read_pid()
    return pid is not None and pid_alive(pid)


def _xlii_daemon_argv() -> list[str]:
    import shutil

    exe = shutil.which("xlii")
    if exe:
        return [exe, "daemon"]
    return [sys.executable, "-m", "xlii", "daemon"]


def _config_dir() -> Path:
    from xlii.config import GLOBAL_CONFIG_DIR

    return Path(GLOBAL_CONFIG_DIR).expanduser()


def env_file_candidates() -> tuple[Path, ...]:
    """Shell-style env files merged into daemon spawns (Face/Tauri rarely inherit shell)."""
    base = _config_dir()
    return (
        base / "fabric.env",
        base / "daemon.env",
    )


def parse_export_env_file(path: Path) -> dict[str, str]:
    """Parse ``export KEY='value'`` lines; later files do not override non-empty env."""
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
        if key:
            out[key] = val
    return out


def resolve_launch_key(
    *,
    explicit: str | None = None,
    session_key: str | None = None,
) -> str:
    """Find ``XLII_DAEMON_KEY`` from session unlock, process env, or env files."""
    from xlii.daemon_gate import KEY_ENV

    for candidate in (explicit, session_key, os.environ.get(KEY_ENV)):
        if candidate and str(candidate).strip():
            return str(candidate).strip()
    for path in env_file_candidates():
        found = parse_export_env_file(path).get(KEY_ENV, "")
        if found.strip():
            return found.strip()
    return ""


def build_spawn_env(
    *,
    launch_key: str | None = None,
    session_key: str | None = None,
) -> dict[str, str]:
    """Child environment: inherit, overlay fabric/daemon.env, inject launch key."""
    from xlii.daemon_gate import KEY_ENV

    env = dict(os.environ)
    for path in env_file_candidates():
        for key, val in parse_export_env_file(path).items():
            if not str(env.get(key) or "").strip():
                env[key] = val
    key = resolve_launch_key(explicit=launch_key, session_key=session_key)
    if key:
        env[KEY_ENV] = key
    return env


def launch_decision(
    *,
    launch_key: str | None = None,
    session_key: str | None = None,
):
    """Evaluate keyed launch policy with the resolved admin key."""
    from xlii.daemon_gate import (
        DEFAULT_CONFIG_PATH,
        DaemonConfig,
        evaluate_daemon_launch,
    )
    from xlii.vault import admin_secret_is_set, verify_admin_secret

    cfg_path = DEFAULT_CONFIG_PATH.expanduser()
    if not cfg_path.is_file():
        from xlii.daemon_gate import DaemonLaunchDecision

        return DaemonLaunchDecision(
            False,
            f"no daemon.toml at {cfg_path}",
        )
    cfg = DaemonConfig.load(cfg_path)
    try:
        key_is_set = admin_secret_is_set()
    except Exception:
        key_is_set = False
    key = resolve_launch_key(explicit=launch_key, session_key=session_key)
    return evaluate_daemon_launch(
        keyed=cfg.keyed,
        key_is_set=key_is_set,
        provided_key=key or None,
        verify_key=verify_admin_secret,
        blind_trust=cfg.blind_trust,
        autostart=cfg.autostart,
        always_on=cfg.always_on,
    )


def daemon_xmpp_status() -> str:
    """Best-effort XMPP posture from the daemon log tail.

    Returns one of: ``online``, ``auth_failed``, ``connecting``, ``unknown``.
    """
    tail = _tail_log(log_path())
    if not tail:
        return "unknown"
    if "xmpp online:" in tail:
        # Prefer the last explicit online marker over older auth errors.
        if tail.rfind("xmpp online:") > tail.rfind("Authentication failed"):
            return "online"
    if "Authentication failed" in tail or "not-authorized" in tail:
        return "auth_failed"
    if "disconnected unexpectedly" in tail:
        return "connecting"
    return "unknown"


def _tail_log(path: Path) -> str:
    try:
        if not path.is_file():
            return ""
        data = path.read_bytes()
        if len(data) > _TAIL_LOG_BYTES:
            data = data[-_TAIL_LOG_BYTES:]
        return data.decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


def start_daemon(
    *,
    launch_key: str | None = None,
    session_key: str | None = None,
) -> tuple[bool, str]:
    """Spawn ``xlii daemon`` detached. Returns ``(ok, message)``."""
    if is_running():
        pid = read_pid()
        # ok — it is running — but not restarted: a changed password or env
        # needs Restart (2026-11-23: a Start after a fix kept the stale daemon).
        return True, (f"daemon already running (pid {pid}) — not restarted; "
                      "Restart (xlii daemon restart) picks up a changed password")

    launch = launch_decision(launch_key=launch_key, session_key=session_key)
    if not launch.allowed:
        hint = launch.reason or "daemon launch refused"
        if "export" in hint.lower() and "XLII_DAEMON_KEY" in hint:
            hint += (
                " — or /admin unlock in this Face session, then Start again; "
                "or add export XLII_DAEMON_KEY='…' to ~/.config/xlii/daemon.env"
            )
        return False, hint

    runtime_dir().mkdir(parents=True, exist_ok=True)
    log = log_path()
    try:
        log_fd = open(log, "a", encoding="utf-8")  # noqa: SIM115
    except OSError as e:
        return False, f"cannot open log {log}: {e}"

    child_env = build_spawn_env(launch_key=launch_key, session_key=session_key)
    try:
        proc = subprocess.Popen(
            _xlii_daemon_argv(),
            stdin=subprocess.DEVNULL,
            stdout=log_fd,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=child_env,
        )
    except OSError as e:
        log_fd.close()
        return False, f"could not start daemon: {e}"

    time.sleep(_START_GRACE_S)
    code = proc.poll()
    if code is not None:
        try:
            log_fd.close()
        except OSError:
            pass  # closing the parent log handle is best-effort during fast-exit cleanup
        tail = _tail_log(log)
        msg = f"daemon exited immediately (code {code})"
        if tail:
            msg += f" — see log:\n{tail}"
        return False, msg

    pidfile_path().write_text(f"{proc.pid}\n", encoding="utf-8")
    try:
        os.chmod(pidfile_path(), 0o600)
    except OSError:
        pass  # 0600 is a courtesy on the pidfile; a filesystem without modes still gets the pid
    msg = f"daemon started (pid {proc.pid}) — log: {log}"
    if daemon_xmpp_status() == "auth_failed":
        msg += (
            " — XMPP login failed (not-authorized): the log names where the "
            "password came from; fix it there, then Restart"
        )
    return True, msg


def stop_daemon() -> tuple[bool, str]:
    """SIGTERM the tracked daemon pid."""
    clear_stale_pidfile()
    pid = read_pid()
    if pid is None:
        return False, "daemon is not running"
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        clear_stale_pidfile()
        return False, "daemon already exited (stale pidfile cleared)"
    except OSError as e:
        return False, f"could not signal daemon: {e}"
    try:
        pidfile_path().unlink(missing_ok=True)
    except OSError:
        pass  # stop was already signalled; pidfile cleanup is best-effort
    return True, f"daemon stop sent (pid {pid})"


_RESTART_WAIT_S = 15.0
_RESTART_POLL_S = 0.1


def restart_daemon(
    *,
    launch_key: str | None = None,
    session_key: str | None = None,
    wait_s: float = _RESTART_WAIT_S,
) -> tuple[bool, str]:
    """Stop the running daemon, wait for its process to be gone, start a new one.

    The launch is judged *before* the stop: a restart that could not start
    again leaves the running daemon alone instead of leaving none. The wait is
    on the process, not the pidfile (stop removes the pidfile at once): two
    daemons must never hold the same OMEMO state file. Not running → start."""
    pid = read_pid() if is_running() else None
    if pid is None:
        return start_daemon(launch_key=launch_key, session_key=session_key)
    launch = launch_decision(launch_key=launch_key, session_key=session_key)
    if not launch.allowed:
        return False, (f"not restarted — {launch.reason or 'daemon launch refused'}; "
                       f"the daemon (pid {pid}) is still running")
    ok, text = stop_daemon()
    if not ok:
        return False, f"not restarted — {text}"
    deadline = time.monotonic() + max(0.0, wait_s)
    while pid_alive(pid):
        if time.monotonic() >= deadline:
            return False, (f"not restarted — stop sent, but pid {pid} is still "
                           f"running after {int(wait_s)}s; start it once it exits")
        time.sleep(_RESTART_POLL_S)
    ok, text = start_daemon(launch_key=launch_key, session_key=session_key)
    return ok, (f"restarted — {text}" if ok else f"stopped, but the start failed — {text}")


def mint_pairing_qr(*, ttl_s: int = 600) -> tuple[Optional[dict[str, Any]], str]:
    """Open a daemon pairing window; return snapshot fields or ``(None, error)``."""
    from xlii.daemon_gate import DEFAULT_CONFIG_PATH, DaemonConfig
    from xlii.pairing_gate import (
        DEFAULT_TTL_S,
        PairingStore,
        mint_window,
        omemo_verify_uri,
        qr_png_b64,
    )
    from xlii.serve_gate import group_code

    path = DEFAULT_CONFIG_PATH.expanduser()
    if not path.is_file():
        return None, "no daemon.toml"
    try:
        cfg = DaemonConfig.load(path)
    except (OSError, ValueError, KeyError) as e:
        return None, f"daemon.toml: {e}"

    from xlii.cmds.pair import _identity

    ident = _identity(
        cfg,
        sid=0,
        fingerprint="",
        jid=cfg.jid,
    )
    if ident is None:
        return None, (
            "OMEMO identity missing — start the daemon once so this body "
            "publishes its device bundle, then retry Pair"
        )
    jid, device_id, fingerprint = ident
    now = time.time()
    ttl = ttl_s if ttl_s > 0 else DEFAULT_TTL_S
    window, grouped = mint_window(rail="daemon", ttl_s=ttl, now=now)
    PairingStore().put(window)
    uri = omemo_verify_uri(jid, device_id, fingerprint)
    grouped = group_code(grouped)
    b64 = qr_png_b64(uri)
    return {
        "jid": jid,
        "device_id": device_id,
        "fingerprint": fingerprint,
        "uri": uri,
        "code": grouped.replace("-", ""),
        "code_grouped": grouped,
        "qr_b64": b64 or "",
        "expires_s": int(ttl),
    }, ""


def status_snapshot(*, session_launch_key: str | None = None) -> dict[str, Any]:
    """Live remote/daemon posture for the Face setup panel."""
    from xlii.config import GlobalConfig
    from xlii.daemon_gate import DEFAULT_CONFIG_PATH, DaemonConfig
    from xlii.face_instance import discover_live
    from xlii.occupancy_store import load_live
    from xlii.repl_cmds.remote_lab import sitting_live

    launch = launch_decision(session_key=session_launch_key)
    key = resolve_launch_key(session_key=session_launch_key)

    running = is_running()
    xmpp = daemon_xmpp_status() if running else "stopped"
    snap: dict[str, Any] = {
        "daemon_running": running,
        "daemon_pid": read_pid(),
        "daemon_xmpp": xmpp,
        "daemon_configured": DEFAULT_CONFIG_PATH.expanduser().is_file(),
        "launch_ready": launch.allowed,
        "launch_hint": launch.reason if not launch.allowed else "",
        "has_launch_key": bool(key),
        "session_unlocked": bool((session_launch_key or "").strip()),
        "face_running": False,
        "face_port": 0,
        "totp_armed": bool(
            (os.environ.get("XLII_DAEMON_TOTP_SECRET") or "").strip()
        ),
        "jid": "",
        "whitelist": [],
        "tailnet_devices": [],
        "tailnet_dns": "",
        "serve_base_url": "",
        "sitting_open": False,
        "sitting_glass": False,
        "sitting_device": "",
        "glass_url": "",
        "log_path": str(log_path()),
    }

    cfg_path = DEFAULT_CONFIG_PATH.expanduser()
    if cfg_path.is_file():
        try:
            dcfg = DaemonConfig.load(cfg_path)
            snap["jid"] = dcfg.jid
            snap["whitelist"] = list(dcfg.allowed_jids or [])
        except Exception:
            pass  # an unreadable or half-written daemon.toml leaves jid/whitelist blank in the snapshot

    try:
        g = GlobalConfig.load()
        snap["serve_base_url"] = (g.serve_public_base_url or "") or ""
    except Exception:
        pass  # no readable global config → no serve_base_url; the snapshot stays partial, never fails

    try:
        import tomllib
        from xlii.occupancy import _face_toml_path

        ft = _face_toml_path()
        if ft.is_file():
            raw = tomllib.loads(ft.read_text(encoding="utf-8"))
            tail = raw.get("tailnet") if isinstance(raw.get("tailnet"), dict) else {}
            snap["tailnet_devices"] = list(tail.get("allowed_devices") or [])
    except Exception:
        pass  # face.toml missing, malformed, or without [tailnet] → no device list in the snapshot

    try:
        from xlii.tailnet import self_status

        st = self_status()
        if st and st.up:
            snap["tailnet_dns"] = (st.dns_name or st.node_name or st.ipv4 or "").strip()
    except Exception:
        pass  # tailscale absent or its CLI erroring → no tailnet_dns; the snapshot is best-effort

    rec = discover_live()
    if rec is not None:
        snap["face_running"] = True
        snap["face_port"] = int(rec.port)

    now = time.time()
    try:
        occ = load_live(now=now)
        snap["sitting_open"] = bool(occ.remote_lab.open)
        tier = (getattr(occ.remote_lab, "tier", "") or "door").strip().lower()
        snap["sitting_glass"] = snap["sitting_open"] and tier == "glass"
        snap["sitting_device"] = str(getattr(occ.remote_lab, "device", "") or "")
        snap["sitting_live"] = sitting_live(occ, now=now)
    except Exception:
        snap["sitting_live"] = False

    dns = snap.get("tailnet_dns") or ""
    port = int(snap.get("face_port") or 0)
    if dns and port > 0:
        snap["glass_url"] = f"http://{dns.rstrip('.')}:{port}/"

    return snap
