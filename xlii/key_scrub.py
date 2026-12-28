"""Scrub an API key out of text — every piece of it, in any case, and its
base64 (factored out of the gemini-sandbox card for the gemini brain,
google-ecosphere G4 review L5).

A key is letters, digits, ``-`` and ``_`` (Google's), so its URL-encoding is
itself; what an echo can carry beyond the key is a cut, a lower- or
upper-cased copy, a piece from the middle, or its base64 (standard or
URL-safe, at any of the three alignments). Every run of characters covered
by any :data:`SECRET_PIECE`-character window of any of those forms,
compared without case, becomes ``[secret]``.

Pure: no I/O, no imports from the rest of the kernel.
"""

from __future__ import annotations

import base64
import re
from typing import Iterable

SECRET_PIECE = 8
MARK = "[secret]"


def secret_forms(secret: str) -> list[str]:
    """The key and what it looks like inside an echo: its base64 (standard
    and URL-safe) at each of the three alignments, cut to the characters that
    do not depend on what stands beside it."""
    forms = [secret]
    raw = secret.encode("utf-8")
    for pad in range(3):
        for enc in (base64.b64encode, base64.urlsafe_b64encode):
            text = enc(b"\0" * pad + raw).decode("ascii").rstrip("=")
            core = text[4 if pad else 0: len(text) - 4]
            if len(core) >= SECRET_PIECE:
                forms.append(core)
    return forms


def windows(secrets: Iterable[str]) -> set[str]:
    """Every lower-cased :data:`SECRET_PIECE`-character window of every form
    of every secret (a form shorter than that, whole). Secrets under four
    characters are ignored."""
    out: set[str] = set()
    for s in secrets:
        if not s or len(s) < 4:
            continue
        for form in secret_forms(s):
            low = form.lower()
            if len(low) < SECRET_PIECE:
                out.add(low)
            for i in range(len(low) - SECRET_PIECE + 1):
                out.add(low[i:i + SECRET_PIECE])
    return out


def scrub(text: str, secrets: Iterable[str]) -> str:
    """``text`` with every secret gone (see the module doc)."""
    wins = windows(secrets)
    if not wins or not text:
        return text
    low = text.lower()
    marked = bytearray(len(text))
    short = [w for w in wins if len(w) < SECRET_PIECE]
    for i in range(len(text) - SECRET_PIECE + 1):
        if low[i:i + SECRET_PIECE] in wins:
            marked[i:i + SECRET_PIECE] = b"\x01" * SECRET_PIECE
    for w in short:
        for m in re.finditer(re.escape(w), low):
            marked[m.start():m.end()] = b"\x01" * (m.end() - m.start())
    out: list[str] = []
    i = 0
    while i < len(text):
        if marked[i]:
            while i < len(text) and marked[i]:
                i += 1
            out.append(MARK)
        else:
            out.append(text[i])
            i += 1
    return "".join(out)
