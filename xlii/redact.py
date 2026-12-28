"""Paranoid mode P1 — code redaction, the map kept at home
(proposals/paranoid-mode.md P1).

On a brain marked ``redact = true`` (a gig provider row), the payload that
leaves is a copy of the turn with the identity strings xlii already knows —
the home path, the username, the host name, the owner's addresses and JIDs,
and the owner's ``redact_also`` list — swapped for stable placeholders
(``<home>``, ``<user>``, ``<host>``, ``<id:3>``). The map never leaves the
desk: the brain's tool calls and reply come back through :meth:`restore`
before anything runs or is shown, so a tool naming ``<home>/proj/notes.md``
reads the real file, and the history stays the owner's own words.

- Deterministic: the same strings give the same placeholders, so the cached
  system prefix stays byte-identical turn to turn.
- Fails closed: a map that cannot be built, or an identity string still in the
  payload after redaction (the final scan), refuses the turn by name.
- Never a model: the list comes from what the box already knows.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

MIN_LEN = 3                                 # shorter strings are never identities worth a placeholder
_PLACEHOLDER = re.compile(r"<(?:home|user|host|id:\d+)>")


class RedactionError(RuntimeError):
    """The turn is refused: nothing was sent."""


@dataclass
class Redactor:
    """``pairs``: (real, placeholder), longest real first."""

    pairs: list[tuple[str, str]] = field(default_factory=list)

    def redact(self, text: str) -> str:
        """Each identity string, in any case, becomes its placeholder — the
        final scan is case-blind, so the swap is too (``SampleUser`` in a commit
        author is the same name)."""
        out = str(text)
        for real, ph in self.pairs:
            out = re.sub(re.escape(real), ph, out, flags=re.IGNORECASE)
        return out

    def restore(self, text: str) -> str:
        out = str(text)
        for real, ph in sorted(self.pairs, key=lambda p: -len(p[1])):
            out = out.replace(ph, real)
        return out

    def leaks(self, text: str) -> list[str]:
        """The identity strings still present in *text* (the final scan)."""
        low = str(text).lower()
        return [ph for real, ph in self.pairs if real.lower() in low]

    def count(self, text: str) -> int:
        return len(_PLACEHOLDER.findall(str(text)))


def identity_strings(cfg: Any = None) -> list[tuple[str, str]]:
    """``(real, placeholder)`` for every identity string this box knows, in a
    deterministic order. Raises RedactionError when the home path cannot be
    read (the one string every payload carries)."""
    import getpass
    import os
    import socket

    from xlii.project_paths import user_home

    try:
        home = str(user_home()).rstrip("/")
    except Exception as e:  # noqa: BLE001
        raise RedactionError(f"redaction refused: the home path cannot be read ({e})") from None
    if len(home) < MIN_LEN:
        raise RedactionError("redaction refused: the home path is too short to redact safely")
    pairs: list[tuple[str, str]] = [(home, "<home>")]
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = os.environ.get("USER", "")
    if user and len(user) >= MIN_LEN:
        pairs.append((user, "<user>"))
    host = ""
    try:
        host = socket.gethostname()
    except OSError:
        pass
    if host and len(host) >= MIN_LEN and host.lower() not in ("localhost",):
        pairs.append((host, "<host>"))
    extra: list[str] = []
    for name in ("redact_also",):
        raw = getattr(cfg, name, None) if cfg is not None else None
        if isinstance(raw, (list, tuple)):
            extra += [str(x) for x in raw if str(x).strip()]
    extra += _known_addresses(cfg)
    seen = {p[0].lower() for p in pairs}
    n = 0
    for s in sorted(dict.fromkeys(x.strip() for x in extra), key=lambda x: (x.lower(), x)):
        if len(s) < MIN_LEN or s.lower() in seen:
            continue
        n += 1
        seen.add(s.lower())
        pairs.append((s, f"<id:{n}>"))
    return pairs


_ADDRESS = re.compile(r"[^@\s/]+@([^@\s/]+\.[^@\s/]+)")


def _addresses_in(obj: Any, out: list[str], domains: list[str]) -> None:
    if isinstance(obj, dict):
        for v in obj.values():
            _addresses_in(v, out, domains)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _addresses_in(v, out, domains)
    elif isinstance(obj, str):
        m = _ADDRESS.fullmatch(obj.strip())
        if m:
            out.append(obj.strip())
            domains.append(m.group(1))


def _known_addresses(cfg: Any) -> list[str]:
    """The owner's JIDs (the ``xmpp`` and ``jobs`` blocks: every account, the
    job room) with the house server's domain — it names the owner as surely as
    a JID does — and the mail addresses (``email_accounts``, the address only:
    a mail provider's domain is not the owner's). Never raises."""
    out: list[str] = []
    try:
        domains: list[str] = []
        for block in ("xmpp", "jobs"):
            _addresses_in(getattr(cfg, block, None) or {}, out, domains)
        for d in domains:
            host = d.split("/", 1)[0]
            if host.startswith("conference."):     # the MUC service names the same server
                host = host[len("conference."):]
            out.append(host)
    except Exception:  # noqa: BLE001
        pass
    try:
        accts = getattr(cfg, "email_accounts", None) or {}
        for key, acct in (accts.items() if isinstance(accts, dict) else ()):
            for val in (key, *((acct or {}).values() if isinstance(acct, dict) else ())):
                if isinstance(val, str) and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", val.strip()):
                    out.append(val.strip())
    except Exception:  # noqa: BLE001
        pass
    return out


def build(cfg: Any = None, extra: Iterable[str] = ()) -> Redactor:
    pairs = identity_strings(cfg)
    have = {p[0].lower() for p in pairs}
    n = sum(1 for _r, ph in pairs if ph.startswith("<id:"))
    for s in extra:
        s = str(s).strip()
        if len(s) >= MIN_LEN and s.lower() not in have:
            n += 1
            have.add(s.lower())
            pairs.append((s, f"<id:{n}>"))
    return Redactor(sorted(pairs, key=lambda p: (-len(p[0]), p[1])))


def describe(cfg: Any = None) -> list[tuple[str, str, str]]:
    """``(placeholder, real, where it comes from)`` for the owner's look
    (``/redact``, 2026-11-03), in the order the swap runs. Raises
    RedactionError as :func:`build` does."""
    also = {str(x).strip().lower() for x in (getattr(cfg, "redact_also", None) or []) if str(x).strip()}
    rows = []
    for real, ph in build(cfg).pairs:
        if ph in ("<home>", "<user>", "<host>"):
            src = "this box"
        elif real.lower() in also:
            src = "redact_also"
        else:
            src = "the house's addresses"
        rows.append((ph, real, src))
    return rows


def marked_brains(cfg: Any = None) -> list[str]:
    """The gig providers marked ``"redact": true``; [] when none or the block
    does not read."""
    try:
        from xlii.chat_backend import gig_providers

        return sorted(n for n, p in gig_providers(cfg).items() if getattr(p, "redact", False))
    except Exception:  # noqa: BLE001
        return []


def _walk(obj: Any, fn) -> Any:
    if isinstance(obj, str):
        return fn(obj)
    if isinstance(obj, list):
        return [_walk(x, fn) for x in obj]
    if isinstance(obj, tuple):
        return tuple(_walk(x, fn) for x in obj)
    if isinstance(obj, dict):
        return {k: _walk(v, fn) for k, v in obj.items()}
    return obj


def redact_payload(r: Redactor, messages: list, **extras: Any) -> tuple[list, dict[str, Any], str]:
    """A redacted COPY of *messages* (and each extra: the system rail, the
    tails), and the exact payload as JSON (P2's button). Raises
    RedactionError when the final scan still finds an identity string."""
    sent = _walk(copy.deepcopy(_plain(messages)), r.redact)
    more = {k: _walk(copy.deepcopy(v), r.redact) for k, v in extras.items() if v is not None}
    body = json.dumps({"messages": sent, **more}, ensure_ascii=False, sort_keys=True, default=str)
    left = r.leaks(body)
    if left:
        raise RedactionError(f"redaction refused: {', '.join(sorted(set(left)))} still in the payload — nothing was sent")
    return sent, more, body


def _plain(messages: list) -> list:
    """History messages as plain dicts (a TurnMessage carries its record as an
    attribute, never a key — the copy keeps keys only)."""
    out = []
    for m in messages:
        out.append(dict(m) if isinstance(m, dict) else m)
    return out


class StreamRestorer:
    """Restores placeholders in a streamed reply: holds back a trailing ``<…``
    that may be the start of a placeholder until it closes."""

    def __init__(self, r: Redactor) -> None:
        self.r = r
        self.buf = ""

    def feed(self, delta: str) -> str:
        self.buf += delta
        cut = self.buf.rfind("<")
        if cut != -1 and ">" not in self.buf[cut:] and len(self.buf) - cut <= 12:
            ready, self.buf = self.buf[:cut], self.buf[cut:]
        else:
            ready, self.buf = self.buf, ""
        return self.r.restore(ready)

    def flush(self) -> str:
        ready, self.buf = self.buf, ""
        return self.r.restore(ready)


def last_payload(agent: Any) -> Optional[dict]:
    """The last redacted turn's record on *agent*: ``{"body", "placeholders",
    "brain"}`` (P2's button), or ``None``."""
    rec = getattr(agent, "_redacted_last", None)
    return rec if isinstance(rec, dict) else None
