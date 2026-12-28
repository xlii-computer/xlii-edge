"""Onion pages OP3 — the signed fingerprint, checked on the owner's side
(proposals/onion-pages.md). Owner, 2026-11-03: "i like the signing
fingerprint".

A client who accepts a version can sign its line,
``xlii-deal:<deal id>:v<N>:<fingerprint>`` (:func:`xlii.pages_inbox.signed_line`),
with their own SSH key — ``ssh-keygen -Y sign -n xlii-deal`` — and paste the
signature into the form. The receiver only stores it. This module checks it,
when the owner reads the inbox, never inside the pages server:

- :func:`pin_key` records a client's **public** key for a deal once (from a
  file, a pasted line, or the key an answer offered). Trust on first use: the
  owner confirms its ``SHA256:…`` fingerprint with the client over another
  channel. Pins live in ``<slug>/keys.json`` and outlive a revoked link, so an
  old accept can still be checked.
- :func:`verify` reads the signature's own envelope (its namespace and the
  key that made it) and runs ``ssh-keygen -Y verify`` against the pinned key
  and the expected line. A failure is named: another namespace, another key,
  another version's line, another deal's line, or text that was altered.

xlii never generates, holds or asks for a key on the client's behalf; the
only ``ssh-keygen`` it runs is ``-Y verify``. A good signature is evidence
that whoever holds that key accepted that exact version — not a legal
signature.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from xlii.pages_inbox import NAMESPACE, key_blob, signed_line


class SignError(Exception):
    """A refusal, said in one line."""


@dataclass(frozen=True)
class Verdict:
    ok: bool
    line: str                 # one line for the owner


def _blob(pub: str) -> tuple[str, bytes]:
    """``(type, key blob)`` of a public-key line, checked: the base64 decodes
    and the blob opens with its own type name."""
    blob = key_blob(pub)
    if blob is None:
        raise SignError("not an SSH public key line (ssh-ed25519 AAAA… comment)")
    return pub.split()[0], blob


def fingerprint_of_blob(blob: bytes) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")


def key_fingerprint(pub: str) -> str:
    """``SHA256:…`` as ``ssh-keygen -l`` prints it."""
    return fingerprint_of_blob(_blob(pub)[1])


def _string(buf: bytes, off: int) -> tuple[bytes, int]:
    if off + 4 > len(buf):
        raise ValueError("short")
    n = int.from_bytes(buf[off:off + 4], "big")
    if off + 4 + n > len(buf):
        raise ValueError("short")
    return buf[off + 4:off + 4 + n], off + 4 + n


def envelope(armored: str) -> tuple[bytes, str]:
    """``(signer's key blob, namespace)`` from an armored SSH signature
    (PROTOCOL.sshsig: "SSHSIG", version, publickey, namespace, …)."""
    lines = [ln.strip() for ln in (armored or "").strip().splitlines()]
    if len(lines) < 3 or lines[0] != "-----BEGIN SSH SIGNATURE-----" or lines[-1] != "-----END SSH SIGNATURE-----":
        raise SignError("not an armored SSH signature")
    try:
        raw = base64.b64decode("".join(lines[1:-1]), validate=True)
        if raw[:6] != b"SSHSIG":
            raise ValueError("magic")
        key, off = _string(raw, 10)                    # 6 magic + 4 version
        ns, _off = _string(raw, off)
    except (binascii.Error, ValueError):
        raise SignError("the signature does not decode") from None
    return key, ns.decode("utf-8", "replace")


# --- pinned keys --------------------------------------------------------------

def _keys_path(slug: str, base: Optional[Path]) -> Path:
    from xlii.pages import store_dir

    return (base or store_dir()) / slug / "keys.json"


def pinned(slug: str, base: Optional[Path] = None) -> dict[str, str]:
    """``{client: public-key line}`` for a deal."""
    try:
        data = json.loads(_keys_path(slug, base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def pin_key(slug: str, client: str, pub: str, *, base: Optional[Path] = None, replace: bool = False) -> str:
    """Pin *client*'s public key on deal *slug*; its ``SHA256:…``. Refuses an
    unknown deal or client, a bad key and (without *replace*) a second pin."""
    from xlii.atomicio import write_text_atomic
    from xlii.pages import clients

    found = clients(slug, base)
    name = (client or "").strip().lower()
    if found is None:
        raise SignError(f"{slug!r} is not a deal (xlii page deal {slug} --client <name>)")
    keys = pinned(slug, base)
    if name not in found and name not in keys:
        raise SignError(f"{name!r} holds no link to this deal")
    if name in keys and not replace:
        raise SignError(f"{name} already has a pinned key ({key_fingerprint(keys[name])}) — --replace to change it")
    line = " ".join(pub.strip().split()[:3])
    fp = key_fingerprint(line)
    keys[name] = line
    write_text_atomic(_keys_path(slug, base), json.dumps(keys, indent=1, sort_keys=True), mode=0o600)
    return fp


# --- verifying ----------------------------------------------------------------

def _verifies(pub: str, armored: str, message: str, identity: str) -> bool:
    """``ssh-keygen -Y verify`` of *message* (exactly, or with the newline
    ``echo`` adds) against one allowed signer. Files in a private temp dir."""
    kind, b64 = pub.split()[:2]
    with tempfile.TemporaryDirectory(prefix="xlii-sig-") as tmp:
        allowed, sig = Path(tmp) / "allowed_signers", Path(tmp) / "sig"
        allowed.write_text(f'{identity} namespaces="{NAMESPACE}" {kind} {b64}\n', encoding="ascii")
        sig.write_text(armored.strip() + "\n", encoding="ascii")
        for data in (message.encode("ascii"), (message + "\n").encode("ascii")):
            r = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(allowed), "-I", identity,
                                "-n", NAMESPACE, "-s", str(sig)],
                               input=data, capture_output=True, timeout=15)
            if r.returncode == 0:
                return True
    return False


def verify(record: dict, base: Optional[Path] = None) -> Verdict:
    """The verdict on one inbox record's signature."""
    from xlii.pages import _versions, list_pages, manifest, store_dir

    armored = record.get("signature") or ""
    if not armored:
        return Verdict(False, "not signed")
    slug, client, version, fp = record["slug"], record["client"], record["version"], record["fingerprint"]
    try:
        signer, ns = envelope(armored)
    except SignError as e:
        return Verdict(False, f"signature unreadable: {e}")
    if ns != NAMESPACE:
        return Verdict(False, f"signed for the namespace {ns!r}, not {NAMESPACE!r} — it does not count here")
    key = pinned(slug, base).get(client)
    if key is None:
        offered = record.get("key_offered") or ""
        try:
            hint = (f"; the answer offered {key_fingerprint(offered)} — confirm it with {client} over another "
                    f"channel, then: xlii page key {slug} {client} --from-answer {record['id']}") if offered else ""
        except SignError:
            hint = "; the key the answer offered does not read"
        return Verdict(False, f"no key pinned for {client} — the signature is by {fingerprint_of_blob(signer)}{hint}")
    if _blob(key)[1] != signer:
        return Verdict(False, f"signed by another key ({fingerprint_of_blob(signer)}), "
                              f"not {client}'s ({key_fingerprint(key)})")
    if shutil.which("ssh-keygen") is None:
        return Verdict(False, "cannot check: ssh-keygen is not installed")
    who = key_fingerprint(key)
    if _verifies(key, armored, signed_line(slug, version, fp), client):
        return Verdict(True, f"signed by {who} on v{version} ({fp[:16]}…)")
    root = base or store_dir()
    for v in _versions(root / slug):
        other = (manifest(slug, v, root) or {}).get("fingerprint", "")
        if v != version and other and _verifies(key, armored, signed_line(slug, v, other), client):
            return Verdict(False, f"{who} signed v{v}'s line, not v{version}'s — it does not accept v{version}")
    for page in list_pages(root):
        if page["slug"] == slug:
            continue
        for v in page["versions"]:
            other = (manifest(page["slug"], v, root) or {}).get("fingerprint", "")
            if other and _verifies(key, armored, signed_line(page["slug"], v, other), client):
                return Verdict(False, f"{who} signed another deal's line, not this one's")
    return Verdict(False, f"{who}'s signature is not over this version's line — the signed text was altered")
