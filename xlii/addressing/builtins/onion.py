"""``onion://`` — xlii's tor and its onion pages as a browseable list
(proposals/onion-pages.md, the face panel; owner 2026-11-05: "lets get some of
this now out of the cli only and as a panel in the tauri face").

``onion://`` is the overview: tor's state, the door and pages onions, the page
server, every published page. ``onion://<slug>`` is one page: its versions,
its client links (names only), its answers (who, which choice, which version)
and its payment block.

Read-only, and safe for a model to read through the VFS: a client link's token
is a key and an answer's text is a stranger's words, so neither is ever part
of what this provider returns. The owner sees them with the ``/page`` command
the pane prefills (the Commander Panel law: panes prefill, the command writes).
"""

from __future__ import annotations

from typing import Any, Optional

from xlii.addressing import Address, Node, Resolution, ShellExport


def onion_address(slug: str = "") -> str:
    return "onion://" + str(slug or "")


def _short(host: Optional[str]) -> str:
    return f"{host[:6]}…{host[-12:]}" if host else "none"


def overview() -> dict[str, Any]:
    """Tor, the two onions, the page server, the pages — no secrets."""
    from xlii.onion_setup import PAGES, SERVICE, _listening, hostname, torrc_path
    from xlii.pages import current_version, list_pages, payment_for
    from xlii.pages_inbox import records
    from xlii.pages_serve import DEFAULT_PORT

    try:
        from xlii.tor import daemon_status

        st = daemon_status()
    except Exception:  # noqa: BLE001 — no control socket answering is "not running"
        st = None
    pages = []
    for p in list_pages():
        answers = records(p["slug"])
        cur = current_version(p["slug"])
        pages.append({**p, "answers": len(answers),
                      "accepts": sum(1 for r in answers if r.get("choice") == "accept"),
                      "payment": bool(cur and payment_for(p["slug"], cur))})
    return {
        "set_up": torrc_path().exists(),
        "tor": None if st is None else int(getattr(st, "bootstrap", 0) or 0),
        "door": hostname(SERVICE),
        "pages_onion": hostname(PAGES),
        "server": _listening(DEFAULT_PORT),
        "port": DEFAULT_PORT,
        "pages": pages,
    }


def tor_line(ov: dict[str, Any]) -> str:
    if not ov["set_up"]:
        return "tor: not set up — xlii tor setup --door 8780 --pages 8790"
    state = "not running (xlii tor service install)" if ov["tor"] is None else f"running, {ov['tor']}%"
    server = (f"page server on :{ov['port']}" if ov["server"]
              else "page server off (xlii page serve, in a terminal)")
    return f"tor {state} · door {_short(ov['door'])} · pages {_short(ov['pages_onion'])} · {server}"


def page_line(p: dict[str, Any]) -> str:
    deal = "" if p.get("clients") is None else f" · deal: {len(p['clients'])} client(s)"
    answers = f" · {p['answers']} answer(s)" if p.get("answers") else ""
    accepts = f", {p['accepts']} accept(s)" if p.get("accepts") else ""
    pay = " · payment set" if p.get("payment") else ""
    return f"{p['slug'][:8]}…  v{p['version']} of {len(p['versions'])}{deal}{answers}{accepts}{pay}"


def detail(slug: str) -> Optional[dict[str, Any]]:
    """One page: versions, client names, answers (no text), keys, payment."""
    from xlii.pages import clients, current_version, is_slug, manifest, payment_for, store_dir
    from xlii.pages_inbox import records

    if not is_slug(slug) or not (store_dir() / slug).is_dir():
        return None
    from xlii.pages import _versions

    versions = [(v, (manifest(slug, v) or {}).get("fingerprint", "")) for v in _versions(store_dir() / slug)]
    try:
        from xlii.pages_sign import key_fingerprint, pinned

        keys = {}
        for name, line in pinned(slug).items():
            try:
                keys[name] = key_fingerprint(line)
            except Exception:  # noqa: BLE001 — a pin that no longer reads shows as unreadable
                keys[name] = "unreadable"
    except Exception:  # noqa: BLE001
        keys = {}
    found = clients(slug)
    cur = current_version(slug)
    answers = [{k: r.get(k) for k in ("id", "client", "choice", "version", "flags", "quarantined", "received")}
               | {"signed": bool(r.get("signature")), "offered_key": bool(r.get("key_offered"))}
               for r in records(slug)]
    return {"slug": slug, "current": cur, "versions": versions,
            "clients": None if found is None else {n: e.get("created", "") for n, e in sorted(found.items())},
            "keys": keys, "answers": answers, "payment": payment_for(slug, cur) if cur else None}


def answer_line(a: dict[str, Any]) -> str:
    from xlii.pages_inbox import CHOICES

    marks = "".join(f" · {f}" for f in a.get("flags") or [])
    if a.get("signed"):
        marks += " · signed (read it to check)"
    if a.get("quarantined"):
        marks += " · quarantined"
    choice = CHOICES.get(a.get("choice", ""), "?")
    return f"{a.get('received', '?')}  {a.get('client', '?')} — {choice} on v{a.get('version', '?')}{marks}"


def _render(slug: str) -> str:
    if not slug:
        ov = overview()
        lines = [tor_line(ov)] + [page_line(p) for p in ov["pages"]]
        return "\n".join(lines if ov["pages"] else lines + ["no pages (xlii page publish <folder>)"])
    d = detail(slug)
    if d is None:
        raise FileNotFoundError(f"onion://{slug}: no such page")
    lines = [f"page {slug} — current v{d['current']}"]
    lines += [f"v{v}  sha256 {fp}" for v, fp in d["versions"]]
    if d["clients"] is None:
        lines.append("not a deal (no client links)")
    for name, since in (d["clients"] or {}).items():
        lines.append(f"client {name} since {since} · key {d['keys'].get(name, 'not pinned')}")
    lines += [answer_line(a) for a in d["answers"]]
    if d["payment"]:
        lines.append(f"payment on v{d['payment']['version']}: {d['payment']['amount']} to {d['payment']['address']}")
    return "\n".join(lines)


class OnionProvider:
    scheme = "onion"

    def resolve(self, address: Address) -> Resolution:
        key = address.key.strip()
        if address.subpath:
            return Resolution(ok=False, address=address, kind="onion", reason=f"onion://{address.target}: no such page")
        if not key:
            return Resolution(ok=True, address=address, kind="onion")
        ok = detail(key) is not None
        return Resolution(ok=ok, address=address, kind="onion", reason="" if ok else f"{key}: no such page")

    def stat(self, address: Address) -> Node:
        key = address.key.strip()
        return Node(address=str(address), name=key or "onion", kind="leaf" if key else "container",
                    extra={"type": "onion"})

    def list(self, address: Address) -> list[Node]:
        if address.key.strip():
            return []
        return [Node(address=onion_address(p["slug"]), name=p["slug"], kind="leaf", extra={"type": "onion"})
                for p in overview()["pages"]]

    def read(self, address: Address) -> bytes:
        if address.subpath:
            raise FileNotFoundError(f"onion://{address.target}: no such page")
        return (_render(address.key.strip()) + "\n").encode()

    def exists(self, address: Address) -> bool:
        key = address.key.strip()
        return not address.subpath and (not key or detail(key) is not None)

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")
