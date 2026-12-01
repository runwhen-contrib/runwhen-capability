# ruff: noqa: E501
"""Public redaction helpers for tasks (D163, opt-in): replaces the `redact.py` plugins copy.

    from runwhen_capability import redact
    clean = redact.text(stderr, secrets=[token])         # known secret values, in every encoding
    clean = redact.scrub(stdout)                         # credential-looking text, no values known
    clean = redact.value(output_dict, secrets=[token])   # every string in a JSON-like value

`text`/`value` are the runner's matcher (see _redaction.py): the value itself, its JSON, URL and
base64 forms, each line of a multi-line secret. `scrub` is a cheap pattern pass for text that
may hold credentials nobody told us about (bearer tokens, `password=...`, AKIA keys, PEM blocks).
Redaction guards against accidents by an honest task; the runner still redacts what it hands back.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from ._redaction import REDACTED, Redactor

__all__ = ["REDACTED", "Redactor", "scrub", "scrub_counted", "text", "value"]

_PATTERNS = [
    (
        re.compile(r"(?i)(authorization[ \t]*[:=][ \t]*(?:bearer|basic|token)[ \t]+)[^\s\"',;]+"),
        r"\1" + REDACTED,
    ),
    (re.compile(r"(?i)\b(bearer[ \t]+)[A-Za-z0-9._~+/=-]{8,}"), r"\1" + REDACTED),
    (
        re.compile(
            r"(?i)(?<![a-z])(password|passwd|secret|token|api[_-]?key)(\"?[ \t]*[:=][ \t]*\"?)[^\s\"',;&]+"
        ),
        r"\1\2" + REDACTED,
    ),
    (re.compile(r"AKIA[0-9A-Z]{16}"), REDACTED),
    (
        # the whole block; a block cut off before its END line goes to the end of the text
        re.compile(
            r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----.*?(?:-----END (?:[A-Z]+ )*PRIVATE KEY-----|\Z)",
            re.DOTALL,
        ),
        REDACTED,
    ),
]


def text(content: str, secrets: Iterable[str] = ()) -> str:
    """`content` with every secret value (and its encodings) replaced by REDACTED."""
    return Redactor([s for s in secrets if isinstance(s, str)]).text(content)


def value(content: Any, secrets: Iterable[str] = ()) -> Any:
    """`content` (nested dict/list/str) with every string redacted as in `text`."""
    return Redactor([s for s in secrets if isinstance(s, str)]).value(content)


def scrub_counted(content: str) -> tuple[str, int]:
    """(content with credential-looking text replaced, how many replacements)."""
    total = 0
    for rx, repl in _PATTERNS:
        content, n = rx.subn(repl, content)
        total += n
    return content, total


def scrub(content: str) -> str:
    """`content` with credential-looking text replaced; not complete, a cheap last guard."""
    return scrub_counted(content)[0]
