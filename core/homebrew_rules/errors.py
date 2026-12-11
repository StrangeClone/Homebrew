"""Errors raised by the rules library.

Every error carries a short machine-readable ``code`` and, where useful, suggestions, so a
caller (an MCP server, a character sheet app...) can turn it into an actionable message.
"""
from __future__ import annotations

import difflib


class RulesError(Exception):
    """Base class for every error the library raises on purpose."""

    code = "rules_error"

    def __init__(self, message: str, **details):
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict:
        return {"ok": False, "error": self.message, "code": self.code, **self.details}


class NotFound(RulesError):
    """An id or name that does not exist in the loaded data."""

    code = "not_found"

    def __init__(self, kind: str, query: str, candidates=()):
        suggestions = suggest(query, candidates)
        message = f"unknown {kind} '{query}'"
        if suggestions:
            message += f", did you mean {', '.join(repr(s) for s in suggestions)}?"
        super().__init__(message, kind=kind, query=query, did_you_mean=suggestions)


class NeedsRuling(RulesError):
    """A rule whose status is ``conflict`` or ``undefined``: the library refuses to guess."""

    code = "needs_ruling"

    def __init__(self, rule: str, open_question: str = ""):
        message = f"rule '{rule}' is not defined yet"
        if open_question:
            message += f": {open_question}"
        super().__init__(message, needs_ruling=rule, open_question=open_question)


class InvalidAction(RulesError):
    """The action breaks a rule (not enough MP, spell not known, XP too low...)."""

    code = "invalid_action"


def suggest(query: str, candidates, n: int = 3) -> list[str]:
    """Closest matches for ``query`` among ``candidates`` (case-insensitive)."""
    candidates = list(candidates)
    lowered = {c.lower(): c for c in candidates}
    hits = difflib.get_close_matches(query.lower(), list(lowered), n=n, cutoff=0.6)
    return [lowered[h] for h in hits]
