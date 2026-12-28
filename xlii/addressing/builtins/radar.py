"""``radar://`` — the watch engine's radar as a browseable list (watch-engine E1/E2).

``radar://`` lists every subject on the radar; ``radar://<SUBJECT>`` reads
one: the entry (owner, why it is there, when it fades), its triggers, and
the newest observations the watchers fetched for it. Read-only through the
VFS — pin, drop and the triggers go through ``/watch`` (the Commander Panel
law: panes prefill, the command writes).
"""

from __future__ import annotations

import time
from urllib.parse import quote, unquote

from xlii.addressing import Address, Node, Resolution, ShellExport


def radar_address(subject: str) -> str:
    """``radar://<subject>`` with the characters an address cannot carry
    encoded (a feed URL's slashes); the provider decodes the key."""
    return "radar://" + quote(str(subject or ""), safe=":.-_@~")


def _entries() -> list[dict]:
    from xlii.watch_engine import load_radar

    return sorted(load_radar(), key=lambda e: str(e.get("subject") or ""))


def _entry(subject: str) -> dict | None:
    from xlii.watch_engine import subject_key

    key = subject_key(unquote(subject.strip()))
    for e in _entries():
        if subject_key(e.get("subject")) == key:
            return e
    return None


def fades(entry: dict, now: float | None = None) -> str:
    """``pinned`` · ``fades in Nd`` · ``fades today``."""
    if entry.get("pinned") or entry.get("expires") is None:
        return "pinned"
    t = time.time() if now is None else now
    days = int((float(entry.get("expires") or 0) - t) // 86400)
    return f"fades in {days}d" if days > 0 else "fades today"


def render_entry(entry: dict, *, now: float | None = None) -> str:
    """One subject's page: the entry, its triggers, its newest rows."""
    from xlii.watch_engine import read_observations
    from xlii.watch_triggers import describe, load_triggers

    t = time.time() if now is None else now
    subj = str(entry.get("subject") or "")
    lines = [f"{subj}" + (f" · {entry['label']}" if entry.get("label") else ""),
             f"kind {entry.get('kind')} · owner {entry.get('owner')} · {fades(entry, t)}"]
    if entry.get("provenance"):
        lines.append(f"why: {entry['provenance']}")
    trigs = [x for x in load_triggers() if x.get("subject") == subj]
    lines.append("")
    lines.append("triggers:" if trigs else "triggers: (none)")
    for x in trigs:
        state = "armed" if x.get("armed", True) else f"tripped ×{len(x.get('fired') or [])}"
        lines.append(f"  {x['id']} · {describe(x)} · {x.get('owner')} · {state}")
    rows = read_observations(subj, since=t - 7 * 86400)
    lines.append("")
    lines.append(f"observations (7d): {len(rows)}")
    posts = [r for r in rows if r.get("kind") == "post"]
    if posts:
        # the social proposal's law: never a feed on a surface — counts, not text
        newest = max(posts, key=lambda r: float(r.get("posted_ts") or 0))
        laced = sum(1 for r in posts if int(r.get("credibility") or 0) > 0)
        lines.append(f"  posts (7d): {len(posts)} · newest {str(newest.get('posted_at') or '')[:16]} · "
                     f"{newest.get('channel', '')}" + (f" · {laced} laced" if laced else ""))
    for r in rows[-8:]:
        when = str(r.get("fetched_at") or "")[:16]
        if r.get("kind") == "quote":
            lines.append(f"  {when}  quote  {r.get('price')} {r.get('currency', '')}  prev {r.get('prev_close')}")
        elif r.get("kind") == "news":
            lines.append(f"  {when}  news   {r.get('title')}  — {r.get('publisher', '')}")
    return "\n".join(lines)


class RadarProvider:
    scheme = "radar"

    def resolve(self, address: Address) -> Resolution:
        subject = address.key.strip()
        if address.subpath:
            return Resolution(ok=False, address=address, kind="radar",
                              reason=f"radar://{address.target}: no such page")
        if not subject:
            return Resolution(ok=True, address=address, kind="radar")
        ok = _entry(subject) is not None
        return Resolution(ok=ok, address=address, kind="radar",
                          reason="" if ok else f"{subject.upper()} is not on the radar")

    def stat(self, address: Address) -> Node:
        subject = address.key.strip().upper()
        return Node(address=str(address), name=subject or "radar",
                    kind="container" if not subject else "leaf", extra={"type": "radar"})

    def list(self, address: Address) -> list[Node]:
        if address.key.strip():
            return []
        return [Node(address=radar_address(e["subject"]), name=str(e["subject"]), kind="leaf",
                     extra={"type": "radar", "kind": e.get("kind"), "owner": e.get("owner")})
                for e in _entries()]

    def read(self, address: Address) -> bytes:
        subject = address.key.strip()
        if address.subpath:
            raise FileNotFoundError(f"radar://{address.target}: no such page")
        if not subject:
            es = _entries()
            if not es:
                return b"radar: (empty)\n"
            return ("\n".join(f"{e['subject']}" + (f" · {e['label']}" if e.get("label") else "")
                              + f" · {e.get('kind')} · {e.get('owner')} · {fades(e)}" for e in es) + "\n").encode()
        e = _entry(subject)
        if e is None:
            raise FileNotFoundError(f"radar://{subject}: not on the radar")
        return (render_entry(e) + "\n").encode()

    def exists(self, address: Address) -> bool:
        subject = address.key.strip()
        if address.subpath:
            return False
        return True if not subject else _entry(subject) is not None

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")
