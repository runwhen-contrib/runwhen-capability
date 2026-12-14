"""The lease contract accepts every task output kind the compiled plugin allows.

A lease whose task declares an `rw.events.v1` output was rejected by papi's lease
check while `compiled-plugin` allowed it; these tests keep the two enums together.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from runwhen_capability.contracts import ContractViolation, check, load_yaml, validate

REPO = Path(__file__).resolve().parents[2]
LEASE_EXAMPLE = REPO / "contracts" / "examples" / "lease" / "synthetic-rollout-status.yaml"
COMPILED_SCHEMA = REPO / "contracts" / "schemas" / "compiled-plugin.schema.json"
LEASE_SCHEMA = REPO / "contracts" / "schemas" / "lease.schema.json"


def _lease(outputs: dict) -> dict:
    doc = copy.deepcopy(load_yaml(LEASE_EXAMPLE.read_text(encoding="utf-8")))
    doc["outputs"] = outputs
    return doc


def _kind_enums(node) -> list[tuple[str, ...]]:
    """Every `kind: {enum: [rw.*.v1, ...]}` in a schema, as tuples."""
    found: list[tuple[str, ...]] = []
    if isinstance(node, dict):
        kind = node.get("kind")
        if isinstance(kind, dict) and isinstance(kind.get("enum"), list):
            values = kind["enum"]
            if values and all(isinstance(v, str) and v.startswith("rw.") for v in values):
                found.append(tuple(values))
        for value in node.values():
            found.extend(_kind_enums(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_kind_enums(value))
    return found


def test_lease_accepts_events_output_kind():
    check("lease", _lease({"events": {"kind": "rw.events.v1"}}))


def test_lease_rejects_unknown_output_kind():
    violations = validate("lease", _lease({"events": {"kind": "rw.nope.v1"}}))
    assert violations
    assert all(isinstance(v, ContractViolation) for v in violations)


def test_lease_output_kinds_equal_compiled_plugin_output_kinds():
    compiled = set(_kind_enums(json.loads(COMPILED_SCHEMA.read_text(encoding="utf-8"))))
    lease = _kind_enums(json.loads(LEASE_SCHEMA.read_text(encoding="utf-8")))
    assert len(compiled) == 1, "compiled-plugin output kind enums disagree with each other"
    assert lease, "no output kind enum found in lease.schema.json"
    assert set(lease) == compiled


def test_snake_case_output_names_survive_lease_and_result_contracts_and_models():
    from runwhen_capability.contracts.models.lease import Lease
    from runwhen_capability.contracts.models.result_envelope import ResultEnvelope

    lease = _lease(
        {
            "root_ts": {"jsonSchema": {"type": "string"}},
            "rootTs": {"jsonSchema": {"type": "string"}},
        }
    )
    check("lease", lease)
    Lease.model_validate(lease)
    result = {
        "status": "ok",
        "startedAt": "2026-01-01T00:00:00Z",
        "finishedAt": "2026-01-01T00:00:01Z",
        "outputs": {"root_ts": "123.456", "rootTs": "123.456"},
        "errors": [],
    }
    check("result-envelope", result)
    ResultEnvelope.model_validate(result)
    for bad_name in ("root-ts", "_root_ts"):
        invalid_lease = _lease({bad_name: {"jsonSchema": {"type": "string"}}})
        assert validate("lease", invalid_lease)
        result["outputs"] = {bad_name: "123.456"}
        assert validate("result-envelope", result)


def test_result_output_names_keep_the_existing_length_limit():
    result = {
        "status": "ok",
        "startedAt": "2026-01-01T00:00:00Z",
        "finishedAt": "2026-01-01T00:00:01Z",
        "outputs": {"r" * 65: "value"},
        "errors": [],
    }
    assert validate("result-envelope", result)
