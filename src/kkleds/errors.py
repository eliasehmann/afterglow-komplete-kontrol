"""Errors the page and the command line show to the user as they are."""

from __future__ import annotations


class EngineError(ValueError):
    """Something the user asked for can't be done; the message says why."""
