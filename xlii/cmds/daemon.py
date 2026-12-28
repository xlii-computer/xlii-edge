"""The XMPP/OMEMO command daemon subcommand (ROADMAP 6.2 / proposals/xmpp-fabric.md).

EXPERIMENTAL. The daemon receives OMEMO-encrypted messages and runs verbs / agent
turns, so it is an inbound remote-execution channel: run it only on a trusted
tailnet, never a public interface. With the secure default `blind_trust = false`,
pair a sender's device with `xlii pair` (or pin a fingerprint with
`xlii daemon trust <jid> <fingerprint>`).
The reliability work (reconnect loop, atomic OMEMO state) shipped (F3); the live
OMEMO crypto path is verified against your own server.
"""

from __future__ import annotations

import argparse


def _print_extra_hint(err) -> None:
    """Friendly install hint when the optional [daemon] extra is absent.
    Mirrors `xlii mcp`; brackets are escaped so rich renders `[daemon]` literally."""
    err.print("[red]✗[/red] The XMPP daemon requires the optional [bold]daemon[/bold] extra.")
    err.print()
    err.print("Install with:")
    err.print("  [cyan]pip install \"xlii\\[daemon]\"[/cyan]")
    err.print("  (editable source tree: [cyan]pip install -e \".\\[daemon]\"[/cyan])")
    err.print()
    err.print("[dim]This pulls in slixmpp + OMEMO so the daemon can receive\n"
              "encrypted messages from your phone over the tailnet.[/dim]")


def cmd_daemon(args: argparse.Namespace) -> int:
    from pathlib import Path

    from rich.console import Console

    err = Console(stderr=True, highlight=False)

    # Lazy import: the daemon module imports slixmpp/OMEMO at top level, so it
    # only loads when the [daemon] extra is installed. Mirrors `xlii mcp`.
    try:
        from xlii import daemon as _daemon
    except ImportError:
        _print_extra_hint(err)
        return 1

    err.print(
        "[yellow]⚠ EXPERIMENTAL:[/yellow] the XMPP daemon is an inbound "
        "remote-execution channel — run it only on a trusted tailnet, never a "
        "public interface. Pair devices with [cyan]xlii pair[/cyan] "
        "(never required to flip [bold]blind_trust[/bold]). "
        "[cyan]xlii daemon trust <jid> <fp>[/cyan] remains the manual fallback. "
        "The live OMEMO path is yours to verify (proposals/xmpp-fabric.md)."
    )
    err.print(
        "[dim]Keyed launch (the secure default): export [cyan]$XLII_DAEMON_KEY[/cyan] "
        "with the admin secret (set it via [cyan]/admin set-key[/cyan] in a REPL). "
        "Opt out with [bold]\\[policy] keyed = false[/bold] — loudly insecure.[/dim]"
    )

    config_path = (
        Path(args.config).expanduser() if getattr(args, "config", None)
        else _daemon.DEFAULT_CONFIG_PATH
    )
    return _daemon.run(config_path)


def cmd_daemon_trust(args: argparse.Namespace) -> int:
    """`xlii daemon trust <jid> <fingerprint>` — pin a device's OMEMO key."""
    from pathlib import Path

    from rich.console import Console

    err = Console(stderr=True, highlight=False)

    # Validate operator input BEFORE importing the heavy extra: a typo'd JID or
    # fingerprint should fail instantly with a clear message, extra installed or not.
    from xlii.daemon_gate import normalize_fingerprint, valid_bare_jid

    if not valid_bare_jid(args.jid):
        err.print(f"[red]✗[/red] not a bare JID: [bold]{args.jid}[/bold] "
                  "[dim](expected local@domain, no /resource)[/dim]")
        return 1
    try:
        fingerprint = normalize_fingerprint(args.fingerprint)
    except ValueError as e:
        err.print(f"[red]✗[/red] {e}")
        return 1

    try:
        from xlii import daemon as _daemon
    except ImportError:
        _print_extra_hint(err)
        return 1

    config_path = (
        Path(args.config).expanduser() if getattr(args, "config", None)
        else _daemon.DEFAULT_CONFIG_PATH
    )
    from rich.markup import escape

    from xlii.daemon_gate import OmemoStoreLockError

    try:
        return _daemon.set_manual_trust(
            config_path, args.jid.strip(), fingerprint, distrust=args.distrust
        )
    except OmemoStoreLockError as e:
        # one writer on an encryption store (speak-easy #51): the pin is written
        # with that program stopped, never beside it
        err.print(f"[red]✗[/red] {escape(str(e))}")
        err.print("  only one program may have this store open: stop it, pin the device, then start it again")
        return 3


def _cmd_daemon_pair(args: argparse.Namespace) -> int:
    from xlii.cmds.pair import cmd_pair

    args.rail = "daemon"
    return cmd_pair(args)


def _say(args: argparse.Namespace, out: dict) -> int:
    import json

    from rich.markup import escape

    from xlii.ui import console

    if getattr(args, "json", False):
        print(json.dumps(out))
    else:
        text = escape(str(out.get("text") or ""))
        console.print(f"[green]✓[/green] {text}" if out.get("ok") else f"[red]✗[/red] {text}")
    return 0 if out.get("ok") else 1


def needs_key(session_key: str | None = None, launch_key: str | None = None) -> bool:
    """True when the keyed launch has no valid key to start with — the box
    then asks for the admin secret (mojo-at-hand Q3)."""
    from xlii.daemon_lifecycle import launch_decision

    try:
        d = launch_decision(launch_key=launch_key, session_key=session_key)
    except Exception:  # noqa: BLE001 — a launch that cannot be judged is not a key problem
        return False
    from xlii.daemon_gate import KEY_ENV

    # "export $XLII_DAEMON_KEY" (none given) or "does not match" (try again);
    # never "no admin key is set" — no secret typed into a box can fix that.
    return (not d.allowed) and f"${KEY_ENV}" in (d.reason or "")


def cmd_daemon_start(args: argparse.Namespace) -> int:
    """`xlii daemon start [--key-stdin] [--json]` — start it detached, as the
    face's Start does. ``--key-stdin`` reads the admin secret from one stdin
    line (never argv, never stored): the Mojo box's password box."""
    import sys

    from xlii.daemon_lifecycle import start_daemon

    key = None
    if getattr(args, "key_stdin", False):
        key = (sys.stdin.readline() or "").strip() or None
    ok, text = start_daemon(launch_key=key)
    return _say(args, {"ok": ok, "text": text, "needs_key": (not ok) and needs_key(launch_key=key)})


def cmd_daemon_restart(args: argparse.Namespace) -> int:
    """`xlii daemon restart [--key-stdin] [--json]` — stop, wait for the old
    process to exit, start again; the launch key is checked before the stop,
    so a restart that could not start leaves the running daemon up."""
    import sys

    from xlii.daemon_lifecycle import restart_daemon

    key = None
    if getattr(args, "key_stdin", False):
        key = (sys.stdin.readline() or "").strip() or None
    ok, text = restart_daemon(launch_key=key)
    return _say(args, {"ok": ok, "text": text, "needs_key": (not ok) and needs_key(launch_key=key)})


def cmd_daemon_stop(args: argparse.Namespace) -> int:
    from xlii.daemon_lifecycle import stop_daemon

    ok, text = stop_daemon()
    return _say(args, {"ok": ok, "text": text})


def cmd_daemon_status(args: argparse.Namespace) -> int:
    from xlii.daemon_lifecycle import daemon_xmpp_status, is_running, read_pid

    running = is_running()
    xmpp = daemon_xmpp_status() if running else "stopped"
    text = f"daemon on (pid {read_pid()}) · xmpp {xmpp}" if running else "daemon off"
    out = {"ok": True, "running": running, "pid": read_pid() if running else None,
           "xmpp": xmpp, "text": text}
    if getattr(args, "json", False):
        import json

        print(json.dumps(out))
        return 0 if running else 1
    from xlii.ui import console

    console.print(text)
    return 0 if running else 1


def register(sub) -> None:
    p = sub.add_parser(
        "daemon",
        help="Run the XMPP/OMEMO command daemon (experimental; requires the [daemon] extra).",
    )
    p.add_argument(
        "--config", metavar="PATH",
        help="Path to daemon.toml (default: ~/.config/xlii/daemon.toml).",
    )
    p.set_defaults(func=cmd_daemon)  # bare `xlii daemon` runs the daemon

    # `xlii daemon trust <jid> <fingerprint>` — device-trust pinning.
    actions = p.add_subparsers(dest="daemon_action")
    t = actions.add_parser(
        "trust",
        help="Pin a sender device's OMEMO fingerprint as trusted (for blind_trust=false).",
    )
    t.add_argument("jid", help="Bare JID of the sender to pin (e.g. you@your.tailnet).")
    t.add_argument("fingerprint",
                   help="The device's OMEMO fingerprint (64 hex chars; spaces/colons ok).")
    t.add_argument(
        "--config", metavar="PATH",
        help="Path to daemon.toml (default: ~/.config/xlii/daemon.toml).",
    )
    t.add_argument("--distrust", action="store_true",
                   help="Distrust (un-pin) the device instead of trusting it.")
    t.set_defaults(func=cmd_daemon_trust)

    # `xlii daemon pair` — same ceremony as `xlii pair --rail daemon`.
    pr = actions.add_parser(
        "pair",
        help="Mint a one-time QR pairing window (pins a device; never flips blind_trust).",
    )
    pr.add_argument(
        "--invite", metavar="JID",
        help="Also append this JID to allowed_jids on grant.",
    )
    pr.add_argument("--ttl", type=int, default=600, metavar="SECS")
    pr.add_argument("--no-wait", action="store_true")
    pr.add_argument("--config", metavar="PATH")
    pr.set_defaults(func=_cmd_daemon_pair)

    # `xlii daemon totp` — provision the elevation secret (the phone's /admin gate).
    tp = actions.add_parser(
        "totp",
        help="Generate a TOTP secret for the daemon's elevation gate "
             "(add to your authenticator, export XLII_DAEMON_TOTP_SECRET).",
    )
    tp.set_defaults(func=cmd_daemon_totp)

    pp = actions.add_parser(
        "panic-phrases",
        help="Set the three panic-mail subject phrases (vault; not git).",
    )
    pp.add_argument(
        "--set",
        nargs=3,
        metavar=("P1", "P2", "P3"),
        help="Three owner-invented subject phrases.",
    )
    pp.set_defaults(func=cmd_daemon_panic_phrases)

    pc = actions.add_parser(
        "panic-check",
        help="Fetch unseen panic mail now (same as daemon/Face wake).",
    )
    pc.set_defaults(func=cmd_daemon_panic_check)

    # mojo-at-hand Q3: start/stop/status without a REPL (the Mojo box's tray menu).
    st = actions.add_parser("start", help="Start the daemon in the background, as the face's Start does.")
    st.add_argument("--key-stdin", action="store_true", dest="key_stdin",
                    help="Read the admin secret (the keyed launch's key) from one stdin line")
    st.add_argument("--json", action="store_true", help="The answer as JSON")
    st.set_defaults(func=cmd_daemon_start)
    rs = actions.add_parser("restart", help="Stop the daemon, wait for it to exit, start it again (a changed password or env).")
    rs.add_argument("--key-stdin", action="store_true", dest="key_stdin",
                    help="Read the admin secret (the keyed launch's key) from one stdin line")
    rs.add_argument("--json", action="store_true", help="The answer as JSON")
    rs.set_defaults(func=cmd_daemon_restart)
    sp = actions.add_parser("stop", help="Stop the background daemon.")
    sp.add_argument("--json", action="store_true", help="The answer as JSON")
    sp.set_defaults(func=cmd_daemon_stop)
    ss = actions.add_parser("status", help="Is the daemon running — its pid and XMPP posture (exit 1 when off).")
    ss.add_argument("--json", action="store_true", help="The answer as JSON")
    ss.set_defaults(func=cmd_daemon_status)


def cmd_daemon_totp(_args: argparse.Namespace) -> int:
    """Mint a fresh TOTP secret + provisioning URI for the elevation gate.

    Prints the secret and an ``otpauth://`` URI to import into an authenticator
    app. The secret is env-only — never written to a file by xlii; the operator
    exports ``XLII_DAEMON_TOTP_SECRET`` (e.g. in the daemon's 0600 env file)."""
    from xlii import totp
    from xlii.pairing_gate import qr_ansi

    secret = totp.generate_secret()
    uri = totp.provisioning_uri(secret, label="daemon", issuer="xlii")
    # Terminal only: this QR is the secret, so no PNG is written to disk.
    qr = qr_ansi(uri)
    if qr:
        print("Scan with your authenticator app:\n")
        print(qr)
        print()
    print("TOTP secret (base32):")
    print(f"  {secret}")
    print("\nAuthenticator import URI (paste if the QR won't scan):")
    print(f"  {uri}")
    print("\nThen make it live for the daemon (env-only — never a config file):")
    print("  export XLII_DAEMON_TOTP_SECRET=" + secret)
    print("  # e.g. add to ~/.config/xlii/daemon.env (0600) and restart the daemon")
    return 0


def cmd_daemon_panic_phrases(args: argparse.Namespace) -> int:
    from xlii.panic_mail import PHRASE_IDEAS, save_phrases

    if args.set:
        save_phrases(list(args.set))
        print("saved three panic phrases in the vault")
        return 0
    print("Invent three subject lines. Absurd is fine. Ideas (do not copy):")
    for i, idea in enumerate(PHRASE_IDEAS, 1):
        print(f"  {i:2}. {idea}")
    print()
    try:
        p1 = input("phrase 1: ").strip()
        p2 = input("phrase 2: ").strip()
        p3 = input("phrase 3: ").strip()
    except (EOFError, KeyboardInterrupt):
        print("cancelled")
        return 1
    save_phrases([p1, p2, p3])
    print("saved. Allow From: in daemon.toml [panic] from = [\"you@mail\"]")
    print("Daemon/Face check unseen mail on wake. Silent drop if a gate misses.")
    return 0


def cmd_daemon_panic_check(_args: argparse.Namespace) -> int:
    from xlii.panic_mail import check_on_wake

    r = check_on_wake()
    print(f"panic-check: {r.status}" + (f" ({r.reason})" if r.reason else ""))
    return 0 if r.status != "error" else 1
