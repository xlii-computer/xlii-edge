"""Shared finding type (proposals/supply-chain.md, "The shared Finding type").

The lock-diff reviewer and recon emit the same kernel ``Finding``:
subject, severity, message, source. Doctor's ``DoctorFinding`` adds the
two fix channels on top of this, so neither seat imports the other to
produce a finding.
"""

from __future__ import annotations

from dataclasses import dataclass

# Worst first. ``severity_key`` is the sort index.
SEVERITIES = ("bad", "warn", "note")


@dataclass(frozen=True)
class Finding:
    """One fact a reviewer found."""

    subject: str
    severity: str  # one of SEVERITIES
    message: str
    source: str

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise ValueError(f"unknown severity {self.severity!r}")


def severity_key(severity: str) -> int:
    """Index of ``severity`` in :data:`SEVERITIES` (worst first)."""
    return SEVERITIES.index(severity)
