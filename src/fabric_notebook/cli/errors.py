"""User-facing CLI exception types."""

from __future__ import annotations


class CLIError(Exception):
    """Human-readable command failure to show directly to CLI users."""
