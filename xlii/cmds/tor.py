"""``xlii tor`` — xlii's own tor and its onion door (proposals/onion-rung.md).

    xlii tor status                  the tor this box reaches: version, bootstrap, onions
    xlii tor setup --door <port>     write xlii's own torrc (one onion, nothing else)
    xlii tor auth new <name>         a client-auth key: the line (and QR) for the phone
    xlii tor auth ls                 the clients that hold a key
    xlii tor auth revoke <name>      take a client's key away
    xlii tor service install         run xlii's tor as a user unit (survives a reboot)

Nothing here starts tor or proxies anything: the owner starts xlii's tor with
the line ``setup`` prints, and provider traffic never rides it.
"""

from __future__ import annotations

import argparse
import sys


def cmd_tor_status(args: argparse.Namespace) -> int:
    from xlii.tor import main

    return main()


def cmd_tor_setup(args: argparse.Namespace) -> int:
    from xlii.onion_setup import OnionError, hostname, write_torrc

    pages = getattr(args, "pages", None)
    try:
        path = write_torrc(args.door, force=args.force, pages_port=pages)
    except OnionError as e:
        print(f"xlii tor: {e}", file=sys.stderr)
        return 1
    print(f"wrote {path} — the door onion in front of 127.0.0.1:{args.door}"
          + (f", the pages onion in front of 127.0.0.1:{pages}" if pages else "")
          + "; no SOCKS, no transparent proxy")
    print(f"start it (your own user, no root):  tor -f {path}   (or: xlii tor service install)")
    print("a running tor reads the new config on restart (systemctl --user restart xlii-tor)")
    host = hostname()
    print(f"the onion: {host}" if host else "the onion appears after its first start: xlii tor status")
    return 0


def cmd_tor_auth_new(args: argparse.Namespace) -> int:
    from xlii.onion_setup import OnionError, new_client
    from xlii.tor import reload

    try:
        key = new_client(args.name)
    except OnionError as e:
        print(f"xlii tor: {e}", file=sys.stderr)
        return 1
    print(f"{key.name} holds a key ({key.auth_file}). Shown once, not kept on this box.")
    print("\nFor Orbot (⋮ → v3 Onion Client Authentication → +), two fields:")
    print(f"  onion: {key.onion}")
    print(f"  key:   {key.key}")
    if not args.no_qr:
        from xlii.pairing_gate import qr_ansi

        # one QR per field: the phone's camera (or Google Lens) reads one, copy, paste, then the next
        for label, value in (("onion", key.onion), ("key", key.key)):
            qr = qr_ansi(value)
            if not qr:
                print("(no QR: the qrcode library is not installed — type or paste the two lines instead)")
                break
            print(f"\n{label}:\n{qr}")
    print(f"\nFor a desktop tor (a file in its ClientOnionAuthDir, e.g. {key.name}.auth_private):")
    print(key.private_line)
    print("\ntor reloaded" if reload() else "\ntor reads the key on its next start")
    return 0


def cmd_tor_auth_ls(args: argparse.Namespace) -> int:
    from xlii.onion_setup import list_clients

    names = list_clients()
    print("\n".join(names) if names else "no client holds a key (the door serves anyone with its address)")
    return 0


def cmd_tor_auth_revoke(args: argparse.Namespace) -> int:
    from xlii.onion_setup import revoke

    removed, reloaded = revoke(args.name)
    if not removed:
        print(f"xlii tor: no client {args.name}", file=sys.stderr)
        return 1
    print(f"{args.name}'s key removed — " + ("tor reloaded" if reloaded else "tor drops it on its next start"))
    return 0


def cmd_tor_service(args: argparse.Namespace) -> int:
    from xlii import tor_service

    fn = {"install": tor_service.install, "uninstall": tor_service.uninstall,
          "status": tor_service.status}[args.tor_service_cmd]
    res = fn()
    for line in res.lines:
        print(line, file=sys.stderr if res.rc else sys.stdout)
    return res.rc


def register(sub) -> None:
    p = sub.add_parser("tor", help="xlii's own tor and its onion door: status, setup, client keys.")
    s = p.add_subparsers(dest="tor_cmd", required=True)
    st = s.add_parser("status", help="The tor this box reaches: version, bootstrap, published onions.")
    st.set_defaults(func=cmd_tor_status)
    su = s.add_parser("setup", help="Write xlii's own torrc: one onion in front of a loopback port.")
    su.add_argument("--door", type=int, required=True, help="The loopback port the onion fronts (the face's door).")
    su.add_argument("--pages", type=int, default=None,
                    help="Also a second onion for pages, in front of this loopback port (xlii page serve).")
    su.add_argument("--force", action="store_true", help="Replace an existing torrc.")
    su.set_defaults(func=cmd_tor_setup)
    au = s.add_parser("auth", help="Client-auth keys for the onion door.")
    a = au.add_subparsers(dest="tor_auth_cmd", required=True)
    an = a.add_parser("new", help="Mint a client's key: the line (and a QR) for the phone, shown once.")
    an.add_argument("name", help="The client's name (a-z 0-9 _ -).")
    an.add_argument("--no-qr", action="store_true", help="Print the line only.")
    an.set_defaults(func=cmd_tor_auth_new)
    al = a.add_parser("ls", help="The clients that hold a key.")
    al.set_defaults(func=cmd_tor_auth_ls)
    ar = a.add_parser("revoke", help="Take a client's key away (tor reloads when it runs).")
    ar.add_argument("name")
    ar.set_defaults(func=cmd_tor_auth_revoke)
    sv = s.add_parser("service", help="Run xlii's tor as a systemd user unit, so the onion survives a reboot.")
    v = sv.add_subparsers(dest="tor_service_cmd", required=True)
    for verb, text in (("install", "Write xlii-tor.service, enable it and start it."),
                       ("uninstall", "Stop and remove the unit (the onion keeps its address)."),
                       ("status", "Whether the unit is installed and running.")):
        vp = v.add_parser(verb, help=text)
        vp.set_defaults(func=cmd_tor_service)
