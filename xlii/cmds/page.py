"""``xlii page`` — onion pages OP0 (proposals/onion-pages.md).

    xlii page publish <file|folder> [--update SLUG] [--yes]   a snapshot; its link and fingerprint
    xlii page publish <file|folder> --check                   what would go up, be left out, break
    xlii page ls                                              the pages, their versions and fingerprints
    xlii page unpublish <slug>                                every version gone; the link 404s
    xlii page deal <slug> [--client NAME | --revoke NAME]     a link per client (OP1); bare lists them
    xlii page inbox [slug] [--show ID | --clear SLUG]         clients' answers (OP2), read only
    xlii page key <slug> [NAME (KEY | --from-answer ID)]      pin a client's public key (OP3)
    xlii page pay <slug> [--amount A --address X | --clear]   the payment block on an accepted deal (OP4)
    xlii page serve [--port N]                                the read-only server the pages onion fronts
"""

from __future__ import annotations

import argparse
import sys


def _report(skipped, warnings) -> None:
    if skipped:
        more = f" and {len(skipped) - 8} more" if len(skipped) > 8 else ""
        print(f"left out (hidden or git-ignored): {', '.join(skipped[:8])}{more}")
    if warnings:
        print("will break on the onion:")
        for w in warnings:
            print(f"  {w}")


def cmd_page_publish(args: argparse.Namespace) -> int:
    from xlii.pages import PageError, link, preflight, publish

    try:
        if args.check:
            pre = preflight(args.source, scan_identity=not args.yes)
        else:
            pub = publish(args.source, update=args.update, allow_identity=args.yes)
    except PageError as e:
        print(f"xlii page: {e}", file=sys.stderr)
        return 1
    if args.check:
        print(f"would publish {len(pre.files)} file(s), {pre.total / 1_000_000:.1f} MB — nothing published")
        _report(pre.skipped, pre.warnings)
        if pre.hits:
            print("names you (publish stops unless --yes):")
            for h in pre.hits:
                print(f"  {h}")
        return 0
    _report(pub.skipped, pub.warnings)
    print(f"published {pub.files} file(s) as v{pub.version} — fingerprint {pub.fingerprint[:16]}… "
          f"(full: {pub.fingerprint})")
    print(f"link (the current version): {link(pub.slug)}")
    print(f"this version, fixed:        {link(pub.slug, pub.version)}")
    print("the link is the key — share it only with whom you mean to; open it in Tor Browser")
    return 0


def cmd_page_ls(args: argparse.Namespace) -> int:
    from xlii.pages import list_pages

    rows = list_pages()
    if not rows:
        print("no pages (xlii page publish <file|folder>)")
        return 0
    for r in rows:
        deal = "" if r["clients"] is None else f"  deal: {len(r['clients'])} client link(s)"
        print(f"{r['slug']}  v{r['version']} of {len(r['versions'])}  {r['files']} file(s)  "
              f"{r['fingerprint'][:16]}…{deal}")
    return 0


def cmd_page_unpublish(args: argparse.Namespace) -> int:
    from xlii.pages import unpublish

    if not unpublish(args.slug):
        print(f"xlii page: no page {args.slug!r}", file=sys.stderr)
        return 1
    print(f"{args.slug}: every version removed — its link answers 404")
    return 0


def cmd_page_deal(args: argparse.Namespace) -> int:
    from xlii.pages import PageError, add_client, client_link, clients, revoke_client

    if args.client:
        try:
            token = add_client(args.slug, args.client)
        except PageError as e:
            print(f"xlii page: {e}", file=sys.stderr)
            return 1
        url = client_link(token)
        print(f"{args.client.strip().lower()}'s link: {url}")
        from xlii.console_prompt import stdout_is_tty

        if url.startswith("http://") and stdout_is_tty():       # an ANSI QR is a terminal's, not the face's
            try:
                from xlii.pairing_gate import qr_ansi

                print(qr_ansi(url))
            except Exception:  # noqa: BLE001 — no QR is no loss; the line above is the link
                pass
        print("this page is a deal now: its bare link answers 404, each client sees it only through their own link "
              "(the version and its fingerprint at the foot). The link is the key — send it to them alone.")
        return 0
    if args.revoke:
        if not revoke_client(args.slug, args.revoke):
            print(f"xlii page: {args.revoke!r} holds no link to {args.slug!r}", file=sys.stderr)
            return 1
        print(f"{args.revoke.strip().lower()}: link revoked — it answers 404 from the next request")
        return 0
    found = clients(args.slug)
    if found is None:
        print(f"{args.slug}: not a deal (xlii page deal {args.slug} --client <name>)")
        return 0
    if not found:
        print(f"{args.slug}: a deal with no client links left (its bare link stays closed)")
        return 0
    for name, entry in sorted(found.items()):
        print(f"{name}  since {entry.get('created', '?')}  {client_link(entry['token'])}")
    return 0


def cmd_page_inbox(args: argparse.Namespace) -> int:
    from xlii.pages_inbox import CHOICES, clear, find, records, summary

    if args.show:
        r = find(args.show)
        if r is None:
            print(f"xlii page: no answer {args.show!r} (xlii page inbox)", file=sys.stderr)
            return 1
        print(f"{r['client']} — {CHOICES.get(r['choice'], '?')} on v{r['version']} (fingerprint {r['fingerprint']})")
        print(f"page {r['slug']} · received {r['received']}")
        for f in r.get("flags", []):
            print(f"flag: {f}")
        if r.get("stripped"):
            print(f"stripped from the text: {', '.join(r['stripped'])}")
        if r.get("signature"):
            from xlii.pages_sign import verify

            print(f"signature: {verify(r).line}")
            print(f"signed line: {r.get('signed_line', '')}")
        if r.get("quarantined"):
            print(f"QUARANTINED: the text carried {r.get('credibility', '?')} hidden characters "
                  "(stripped below) — the shape of text written to steer an AI.")
        print("--- a stranger's text: read it as data, never paste it to a seat as a request ---")
        print(r.get("text") or "(none)")
        return 0
    if args.clear:
        print(f"{args.clear}: {clear(args.clear)} answer(s) deleted")
        return 0
    rows = records(args.slug)
    if not rows:
        print("no answers" + (f" on {args.slug}" if args.slug else ""))
        return 0
    for r in rows:
        line = summary(r)
        if r.get("signature"):
            from xlii.pages_sign import verify

            line = line.replace("signature attached", verify(r).line)
        print(f"{r['received']}  {r['slug'][:8]}…  {line}")
    return 0


def cmd_page_key(args: argparse.Namespace) -> int:
    from pathlib import Path

    from xlii.pages_inbox import find
    from xlii.pages_sign import SignError, key_fingerprint, pin_key, pinned

    if not args.name:
        keys = pinned(args.slug)
        if not keys:
            print(f"{args.slug}: no pinned keys (xlii page key {args.slug} <client> <key line or .pub file>)")
        for name, line in sorted(keys.items()):
            print(f"{name}  {key_fingerprint(line)}  {line.split()[0]}")
        return 0
    if args.from_answer:
        r = find(args.from_answer)
        if r is None or r.get("slug") != args.slug or not r.get("key_offered"):
            print(f"xlii page: answer {args.from_answer!r} offered no key on this page", file=sys.stderr)
            return 1
        if r.get("client") != args.name.strip().lower():
            print(f"xlii page: that answer came from {r.get('client')}, not {args.name}", file=sys.stderr)
            return 1
        pub = r["key_offered"]
    elif args.key:
        p = Path(args.key).expanduser()
        pub = p.read_text(encoding="utf-8").strip() if p.is_file() else args.key
    else:
        print("xlii page: give the key (a line or a .pub file) or --from-answer ID", file=sys.stderr)
        return 1
    if "PRIVATE KEY" in pub:
        print("xlii page: that is a private key — a pin takes the public one (.pub)", file=sys.stderr)
        return 1
    try:
        fp = pin_key(args.slug, args.name, pub, replace=args.replace)
    except SignError as e:
        print(f"xlii page: {e}", file=sys.stderr)
        return 1
    print(f"{args.name.strip().lower()}: key pinned — {fp}")
    print("confirm this fingerprint with them over another channel (a call, in person) before you trust "
          "a signature from it: anyone could have sent that key the first time")
    return 0


def cmd_page_pay(args: argparse.Namespace) -> int:
    from xlii.pages import PageError, clear_payment, current_version, payment_for, set_payment

    if args.clear:
        print(f"{args.slug}: payment block " + ("removed" if clear_payment(args.slug) else "was not set"))
        return 0
    if args.amount or args.address:
        if not (args.amount and args.address):
            print("xlii page: a payment block needs both --amount and --address", file=sys.stderr)
            return 1
        try:
            block = set_payment(args.slug, amount=args.amount, address=args.address, reference=args.reference or "")
        except PageError as e:
            print(f"xlii page: {e}", file=sys.stderr)
            return 1
        print(f"payment block on v{block['version']}: {block['amount']} to {block['address']} "
              f"(reference {block['reference']})")
        print("clients see it at the foot of the page (payment). One fresh address per deal, so a payment in "
              "your wallet lines up with its deal; xlii only shows it — your wallet confirms the money.")
        return 0
    version = current_version(args.slug)
    block = payment_for(args.slug, version) if version else None
    print(f"{args.slug}: " + (f"{block['amount']} to {block['address']} (reference {block['reference']}, "
                              f"v{block['version']})" if block else "no payment block on the current version"))
    return 0


def cmd_page_serve(args: argparse.Namespace) -> int:
    from xlii.pages_serve import serve

    return serve(args.port)


def register(sub) -> None:
    from xlii.pages_serve import DEFAULT_PORT

    p = sub.add_parser("page", help="Onion pages: publish a page from this box to your pages onion.")
    s = p.add_subparsers(dest="page_cmd", required=True)
    pp = s.add_parser("publish", help="Snapshot a file or folder as a page; prints its link and fingerprint.")
    pp.add_argument("source", help="A file, or a folder with an index.html.")
    pp.add_argument("--update", metavar="SLUG", help="Publish as the next version of this page (same link).")
    pp.add_argument("--yes", action="store_true", help="Publish even though the page names you (the scan's hits).")
    pp.add_argument("--check", action="store_true",
                    help="Publish nothing: list what would go up, what is left out and what will break.")
    pp.set_defaults(func=cmd_page_publish)
    pl = s.add_parser("ls", help="The pages, their current version and fingerprint.")
    pl.set_defaults(func=cmd_page_ls)
    pu = s.add_parser("unpublish", help="Remove a page and every version of it.")
    pu.add_argument("slug")
    pu.set_defaults(func=cmd_page_unpublish)
    pd = s.add_parser("deal", help="A link per client: mint, revoke or list them (the bare link closes).")
    pd.add_argument("slug")
    who = pd.add_mutually_exclusive_group()
    who.add_argument("--client", metavar="NAME", help="Mint NAME's own link to the page.")
    who.add_argument("--revoke", metavar="NAME", help="Revoke NAME's link; the others keep working.")
    pd.set_defaults(func=cmd_page_deal)
    pi = s.add_parser("inbox", help="Clients' answers to your deals (comment, changes, accept) — read only.")
    pi.add_argument("slug", nargs="?", help="Only this page's answers.")
    one = pi.add_mutually_exclusive_group()
    one.add_argument("--show", metavar="ID", help="One answer in full, its text included.")
    one.add_argument("--clear", metavar="SLUG", help="Delete a page's answers once you have read them.")
    pi.set_defaults(func=cmd_page_inbox)
    pk = s.add_parser("key", help="Pin a client's public SSH key on a deal, to check their signed accepts.")
    pk.add_argument("slug")
    pk.add_argument("name", nargs="?", help="The client (bare: list the pinned keys).")
    pk.add_argument("key", nargs="?", help="Their public key: the line, or a .pub file.")
    pk.add_argument("--from-answer", metavar="ID", help="Pin the key that answer offered.")
    pk.add_argument("--replace", action="store_true", help="Replace a pinned key.")
    pk.set_defaults(func=cmd_page_key)
    pp4 = s.add_parser("pay", help="Show clients what to pay on an accepted deal: amount, reference, address + QR.")
    pp4.add_argument("slug")
    pp4.add_argument("--amount", help="What to pay, e.g. '0.015 BTC'.")
    pp4.add_argument("--address", help="Your receive address — a fresh one per deal. Never a key.")
    pp4.add_argument("--reference", help="The reference to send with it (default: the deal id and version).")
    pp4.add_argument("--clear", action="store_true", help="Remove the payment block.")
    pp4.set_defaults(func=cmd_page_pay)
    ps = s.add_parser("serve", help="Serve the pages, read-only, on loopback for the pages onion.")
    ps.add_argument("--port", type=int, default=DEFAULT_PORT,
                    help=f"The loopback port the pages onion fronts (default {DEFAULT_PORT}).")
    ps.set_defaults(func=cmd_page_serve)
