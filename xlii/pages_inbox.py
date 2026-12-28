"""Onion pages OP2 — the quarantined inbox (proposals/onion-pages.md).

Owner, 2026-11-03: "nothing in form is executable. its a quarantined inbox
is all. to get potential feedback from outside users." And 2026-11-04: "just
needs to be secure is all. and eventually be able to handle forms for
submission".

A client of a deal (OP1) answers one form — **comment**, **ask for
changes** or **accept**, with a text field — and :func:`receive` turns the
POST into one JSON record under ``<pages>/inbox/<slug>/``. That is all it
does: it never runs anything, never calls a model, never wakes a seat.

- The body is capped (:data:`MAX_BODY`), the text too (:data:`MAX_TEXT`), the
  fields are a closed set, the version is named by its fingerprint and must be
  one of the page's own.
- The text goes through the default strip pack (``text_hygiene.strip_text``):
  zero-width and bidi carriers are stripped and counted; text that carried
  :data:`QUARANTINE_CREDIBILITY` or more injection-class characters is marked
  ``quarantined``. The scan sees hidden characters only, not plain words
  aimed at an AI — so every answer is a stranger's text, and no seat is ever
  handed one.
- An answer about a version that is no longer current is recorded as such;
  an accept of one is flagged.
- :class:`RateLimit` holds each client link to a few posts an hour; a deal's
  inbox holds at most :data:`MAX_RECORDS` records.
- :func:`tape_notes` gives the owner's tape one line per new record — who,
  which choice, which version — never the client's text.

The import contract in ``pyproject.toml`` ("the pages receiver reaches no
tool, shell, model or seat") keeps this module and the server off every path
to the harness.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs

CHOICES = {"comment": "comment", "changes": "ask for changes", "accept": "accept"}
MAX_BODY = 16_384               # bytes of one POST
MAX_TEXT = 4_000                # characters of the text field
MAX_SIGNATURE = 4_000           # an armored SSH signature (OP3) is ~300–1,500
MAX_KEY = 1_500                 # one public-key line
NAMESPACE = "xlii-deal"         # ssh-keygen -Y's namespace: a signature made for anything else never counts
_SIG = re.compile(r"^-----BEGIN SSH SIGNATURE-----\r?\n[A-Za-z0-9+/=\r\n]+-----END SSH SIGNATURE-----$")
_PUB = re.compile(r"^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com|"
                  r"sk-ecdsa-sha2-nistp256@openssh\.com) [A-Za-z0-9+/]+={0,3}( [ -~]{0,200})?$")
MAX_RECORDS = 500               # per deal
RATE_MAX = 10                   # posts per client link per hour
RATE_GAP = 5.0                  # seconds between two posts of one link
QUARANTINE_CREDIBILITY = 3      # farm_market.HYGIENE_QUARANTINE_CREDIBILITY — the same line
_FP = re.compile(r"^[0-9a-f]{64}$")
_RECORD = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[A-Za-z0-9_-]{8}\.json$")


class Refused(Exception):
    """A post the receiver will not record: an HTTP status and one line."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class RateLimit:
    """Per client link: at most :data:`RATE_MAX` posts in an hour and one per
    :data:`RATE_GAP` seconds. In memory: a restart forgets, tor's PoW and the
    record cap still hold."""

    def __init__(self, max_per_hour: int = RATE_MAX, gap: float = RATE_GAP) -> None:
        self.max, self.gap = max_per_hour, gap
        self._seen: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str, now: Optional[float] = None) -> None:
        t = time.monotonic() if now is None else now
        with self._lock:
            recent = [s for s in self._seen.get(key, []) if t - s < 3600]
            if recent and t - recent[-1] < self.gap:
                raise Refused(429, "too fast — wait a few seconds and send it again")
            if len(recent) >= self.max:
                raise Refused(429, "too many answers from this link this hour")
            recent.append(t)
            self._seen[key] = recent


def inbox_dir(base: Optional[Path] = None) -> Path:
    from xlii.pages import store_dir

    return (base or store_dir()) / "inbox"


def _version_of(slug: str, fingerprint: str, base: Optional[Path]) -> Optional[int]:
    from xlii.pages import _versions, manifest, store_dir

    root = base or store_dir()
    for v in _versions(root / slug):
        if (manifest(slug, v, root) or {}).get("fingerprint") == fingerprint:
            return v
    return None


def deal_id(slug: str) -> str:
    """The deal's name inside a signed line (OP3): a hash of the slug, so a
    signature passed around as evidence never carries anything that opens
    the page."""
    import hashlib

    return hashlib.sha256(f"{NAMESPACE}:{slug}".encode("ascii")).hexdigest()[:16]


def signed_line(slug: str, version: int, fingerprint: str) -> str:
    """The exact text a client signs to accept *version* (OP3)."""
    return f"{NAMESPACE}:{deal_id(slug)}:v{version}:{fingerprint}"


_FIELDS = {"choice", "text", "fingerprint", "signature", "key"}
_CARDISH = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def card_number_in(text: str) -> bool:
    """Whether *text* holds a payment-card number: 13–19 digits (spaces or
    dashes between allowed) that pass the Luhn check (OP4: no field takes
    payment details). Pure."""
    for m in _CARDISH.finditer(text or ""):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return True
    return False


def key_blob(line: str) -> Optional[bytes]:
    """The key blob of a public-key line when it is one — its base64 decodes
    and opens with its own type name — else ``None``. Pure."""
    import base64
    import binascii

    text = (line or "").strip()
    if len(text) > MAX_KEY or not _PUB.match(text):
        return None
    kind, b64 = text.split()[:2]
    try:
        blob = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        return None
    n = int.from_bytes(blob[:4], "big") if len(blob) >= 4 else -1
    return blob if 0 < n <= len(blob) - 4 and blob[4:4 + n] == kind.encode("ascii") else None


def parse(body: bytes) -> dict[str, str]:
    """The form's fields, or :class:`Refused`. A urlencoded body is ASCII;
    anything else, a repeated field or an unknown one is refused. A signature
    and a public key (OP3) go with an accept only, each in its own shape; a
    private key anywhere is refused and nothing is kept."""
    if len(body) > MAX_BODY:
        raise Refused(413, f"an answer is at most {MAX_BODY} bytes")
    try:
        raw = body.decode("ascii")
        fields = parse_qs(raw, keep_blank_values=True, strict_parsing=bool(raw), max_num_fields=len(_FIELDS),
                          encoding="utf-8", errors="strict")
    except (UnicodeDecodeError, ValueError):
        raise Refused(400, "not a form this page sends") from None
    if set(fields) - _FIELDS or any(len(v) != 1 for v in fields.values()):
        raise Refused(400, "not a form this page sends")
    out = {k: v[0] for k, v in fields.items()}
    if any("PRIVATE KEY" in v for v in out.values()):
        raise Refused(400, "that is a private key — keep it to yourself; nothing here ever needs it")
    if card_number_in(out.get("text", "")):
        raise Refused(400, "that looks like a card number — never send one here; this page takes no payment details")
    if out.get("choice") not in CHOICES:
        raise Refused(400, "choose comment, ask for changes or accept")
    if not _FP.match(out.get("fingerprint", "")):
        raise Refused(400, "the form names no version")
    if len(out.get("text", "")) > MAX_TEXT:
        raise Refused(413, f"the text is at most {MAX_TEXT} characters")
    sig = out.get("signature", "").strip().replace("\r\n", "\n")
    key = out.get("key", "").strip()
    if (sig or key) and out["choice"] != "accept":
        raise Refused(400, "a signature goes with an accept")
    if sig and (len(sig) > MAX_SIGNATURE or not _SIG.match(sig)):
        raise Refused(400, "the signature is not what ssh-keygen -Y sign prints (paste all of it)")
    if key and key_blob(key) is None:
        raise Refused(400, "the key is not an SSH public key (the one line in your .pub file)")
    out.update(text=out.get("text", ""), signature=sig, key=key)
    return out


def receive(slug: str, client: str, body: bytes, *, base: Optional[Path] = None) -> dict:
    """Record one answer from *client* on deal *slug*; the record, or
    :class:`Refused`. Writes one file and nothing else."""
    from xlii.atomicio import write_text_atomic
    from xlii.pages import current_version
    from xlii.text_hygiene import credibility_of, strip_text

    form = parse(body)
    version = _version_of(slug, form["fingerprint"], base)
    if version is None:
        raise Refused(400, "that is not a version of this page")
    current = current_version(slug, base)
    folder = inbox_dir(base) / slug
    if folder.is_dir() and sum(1 for p in folder.iterdir() if _RECORD.match(p.name)) >= MAX_RECORDS:
        raise Refused(429, "this page's inbox is full — the owner has to read it first")
    text, labels = strip_text(form["text"])
    credibility = credibility_of(form["text"])
    flags = []
    if version != current:
        flags.append(f"about v{version}, not the current v{current}")
        if form["choice"] == "accept":
            flags.append("accepts a superseded version")
    now = datetime.now(timezone.utc)
    rid = f"{now.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_urlsafe(6)}"
    record = {
        "id": rid, "slug": slug, "client": client, "choice": form["choice"],
        "version": version, "fingerprint": form["fingerprint"], "current_version": current,
        "superseded": version != current, "flags": flags, "text": text,
        "signature": form["signature"], "key_offered": form["key"],
        "signed_line": signed_line(slug, version, form["fingerprint"]),
        "stripped": labels, "credibility": credibility,
        "quarantined": credibility >= QUARANTINE_CREDIBILITY,
        "received": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    folder.mkdir(parents=True, exist_ok=True)
    for d in (folder.parent, folder):
        d.chmod(0o700)
    write_text_atomic(folder / f"{rid}.json", json.dumps(record, indent=1, ensure_ascii=True), mode=0o600)
    return record


def records(slug: Optional[str] = None, base: Optional[Path] = None) -> list[dict]:
    """Every record (of *slug*, or of all deals), oldest first."""
    root = inbox_dir(base)
    folders = [root / slug] if slug else (sorted(root.iterdir()) if root.is_dir() else [])
    out = []
    for folder in folders:
        for p in sorted(folder.iterdir()) if folder.is_dir() else ():
            if not _RECORD.match(p.name):
                continue
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
    return sorted(out, key=lambda r: str(r.get("id", "")))


def find(rid: str, base: Optional[Path] = None) -> Optional[dict]:
    return next((r for r in records(base=base) if r.get("id") == rid), None)


def clear(slug: str, base: Optional[Path] = None) -> int:
    """Delete a deal's records (the owner has read them). How many."""
    folder = inbox_dir(base) / slug
    n = 0
    for p in folder.iterdir() if folder.is_dir() else ():
        if _RECORD.match(p.name):
            p.unlink()
            n += 1
    return n


def summary(r: dict) -> str:
    """One line about a record — never the client's text."""
    marks = "".join(f" · {f}" for f in r.get("flags", []))
    if r.get("signature"):
        marks += " · signature attached"
    if r.get("quarantined"):
        marks += " · quarantined (it carried hidden characters)"
    return (f"{r.get('client', '?')} — {CHOICES.get(r.get('choice', ''), '?')} on v{r.get('version', '?')}"
            f"{marks} (xlii page inbox --show {r.get('id', '?')})")


def tape_notes(base: Optional[Path] = None) -> list[str]:
    """``page inbox: …`` for each record not yet put on the tape, marking them
    put. Never raises: no inbox, no notes."""
    try:
        root = inbox_dir(base)
        if not root.is_dir():
            return []
        seen_file = root / "noticed.json"
        try:
            seen = set(json.loads(seen_file.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            seen = set()
        fresh = [r for r in records(base=base) if r.get("id") not in seen]
        if not fresh:
            return []
        from xlii.atomicio import write_text_atomic

        ids = sorted(seen | {r["id"] for r in fresh})
        write_text_atomic(seen_file, json.dumps(ids[-5000:]), mode=0o600)
        return [f"page inbox: {summary(r)}" for r in fresh]
    except Exception:  # noqa: BLE001 — a note that cannot be read is no note
        return []
