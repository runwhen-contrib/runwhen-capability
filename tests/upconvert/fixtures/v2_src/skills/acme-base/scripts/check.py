"""Check."""
from __future__ import annotations

from acme_base.client import who


def main(ctx):
    return {"viewer": who()}
