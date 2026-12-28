"""Redact secrets from REPL lines before they hit the transcript/tape."""

from __future__ import annotations

import re

# `/admin unlock sekrit` and `/admin set-key sekrit` — never echo the tail.
_ADMIN_SECRET = re.compile(
    r"^(/admin\s+(?:unlock|set-key|setkey)\s+)(.+)$",
    re.IGNORECASE,
)

# `/admin 123456` — the phone's TOTP elevation, typed here by habit. Codes are
# short-lived but still shouldn't linger on tape. A tail that starts with a
# digit is a code; `/admin status`, `/admin lock` and the rest stay as typed.
_ADMIN_CODE = re.compile(r"^(/admin\s+)(\d.*)$", re.IGNORECASE)


def redact_repl_display(line: str) -> str:
    """Return a tape-safe version of a user-typed REPL line."""
    text = (line or "").rstrip("\n")
    if not text.strip():
        return text
    m = _ADMIN_SECRET.match(text.strip())
    if m:
        return f"{m.group(1)}[redacted]"
    m = _ADMIN_CODE.match(text.strip())
    if m:
        return f"{m.group(1)}[redacted]"
    return text
