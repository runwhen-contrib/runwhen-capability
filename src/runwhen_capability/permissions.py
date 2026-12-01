"""Permission-check helper (D163, opt-in): one `rw.access.v1` entry per rule.

    from runwhen_capability import permissions
    entries = [permissions.verdict(rule, "granted", evidence="viewer query succeeded")
               for rule in rules]
    return {"access": {"checkedAt": ..., "rules": entries}}

The hash is `permission_hash(rule)` (contracts/hashing.py), the one papi recomputes, so a check
task never hashes by hand. `state` is a verdict name (`granted`, `denied`, `partial`,
`unverified`); a `partial` verdict needs `scope` (the contract requires it).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .contracts.hashing import permission_hash
from .rwerrors import RwError

VERDICTS: tuple[str, ...] = ("granted", "denied", "partial", "unverified")
MAX_EVIDENCE = 4096

__all__ = ["VERDICTS", "permission_hash", "verdict"]


def verdict(
    rule: Mapping[str, Any],
    state: str,
    *,
    evidence: str | None = None,
    scope: Sequence[str] | None = None,
) -> dict[str, Any]:
    """The access entry for `rule`: `{hash, rule, verdict, scope?, evidence?}`. `rule` is echoed
    as given (papi matches by hash). Raises RwError(invalid_input) for a rule that cannot be
    hashed, ValueError for an unknown `state` or a `partial` without `scope`."""
    if state not in VERDICTS:
        raise ValueError(f"unknown verdict {state!r}: expected one of {', '.join(VERDICTS)}")
    if state == "partial" and not scope:
        raise ValueError("a partial verdict needs a scope")
    try:
        digest = permission_hash(rule)
    except (ValueError, TypeError) as exc:
        raise RwError("invalid_input", f"a rule cannot be hashed: {exc}") from None
    entry: dict[str, Any] = {"hash": digest, "rule": dict(rule), "verdict": state}
    if scope:
        entry["scope"] = list(scope)
    if evidence:
        entry["evidence"] = evidence[:MAX_EVIDENCE]
    return entry
