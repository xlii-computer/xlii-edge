"""Compatibility shim — the W2 event-protocol serialization moved kernel-side
to :mod:`xlii.ws_protocol` (godzilla-mothra B5). The names below are the same
objects; new code imports from ``xlii.ws_protocol``.
"""

from __future__ import annotations

from xlii.ws_protocol import (  # noqa: F401
    PROTOCOL_VERSION,
    event_type_name,
    handshake_payload,
    hello_message,
    serialize_event,
)

# The public surface, including the re-export façade (the godzilla split kept
# `from xlii.tui.ws_protocol import <name>` working for external callers and string-based
# test patches). A name listed here is exported on purpose even when this
# module never reads it — CodeQL reads __all__; a lint-suppression comment it does not.
__all__ = [
    "event_type_name",
    "handshake_payload",
    "hello_message",
    "PROTOCOL_VERSION",
    "serialize_event",
]
