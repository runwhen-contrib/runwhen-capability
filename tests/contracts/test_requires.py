"""Tests for `requires:` in tasks.schema.json, compiled plugins, and leases."""

from __future__ import annotations

import pytest

from runwhen_capability import contracts, plugin


def _base_tasks_doc(**overrides: object) -> dict:
    doc: dict = {
        "apiVersion": "runwhen.com/tasks/v1",
        "tasks": [
            {
                "name": "check-version",
                "title": "Check version",
                "description": "Prints kubectl version",
                "script": "scripts/check.sh",
                "readOnly": True,
            }
        ],
    }
    doc.update(overrides)
    return doc


def test_requires_valid_top_level_and_per_task() -> None:
    doc = _base_tasks_doc(requires=["kubectl>=1.29", "jq"])
    doc["tasks"][0]["requires"] = ["helm>=4.3.2", "curl>=8"]
    violations = contracts.validate("tasks", doc)
    assert violations == []

    from runwhen_capability.contracts.models.tasks import TasksFile

    model = TasksFile.model_validate(doc)
    dumped = model.model_dump(mode="json")
    assert dumped["requires"] == ["kubectl>=1.29", "jq"]
    assert dumped["tasks"][0]["requires"] == ["helm>=4.3.2", "curl>=8"]


@pytest.mark.parametrize(
    "bad_req",
    [
        "Kube ctl",
        "KUBECTL",
        "-kubectl",
        "kubectl==1.29",
        "kubectl>=1.29.0.1",
        "kubectl>=",
        "",
    ],
)
def test_requires_invalid_entries_rejected(bad_req: str) -> None:
    top = _base_tasks_doc(requires=[bad_req])
    assert contracts.validate("tasks", top), f"expected top-level {bad_req!r} to be rejected"

    per_task = _base_tasks_doc()
    per_task["tasks"][0]["requires"] = [bad_req]
    assert contracts.validate("tasks", per_task), f"expected per-task {bad_req!r} to be rejected"


def test_compile_entries_merges_requires() -> None:
    skill_md = "---\nname: demo-skill\ndescription: Demo skill\n---\nDemo instructions.\n"
    tasks_yaml = (
        "apiVersion: runwhen.com/tasks/v1\n"
        "runtime: universal@1\n"
        "requires:\n"
        "  - kubectl>=1.29\n"
        "  - jq\n"
        "tasks:\n"
        "  - name: check-version\n"
        "    title: Check version\n"
        "    description: Prints kubectl version\n"
        "    script: scripts/check.sh\n"
        "    readOnly: true\n"
        "    requires:\n"
        "      - jq\n"
        "      - helm>=4.3\n"
    )
    entries = [
        contracts.TreeEntry("skills/demo-skill/SKILL.md", skill_md.encode()),
        contracts.TreeEntry("skills/demo-skill/tasks.yaml", tasks_yaml.encode()),
        contracts.TreeEntry("skills/demo-skill/scripts/check.sh", b"#!/bin/sh\necho ok\n", True),
    ]
    diags = [d for d in plugin.validate_entries(entries) if d.severity == "error"]
    assert diags == []
    compiled = plugin.compile_entries(entries, workspace_revision=1)
    assert compiled["skills"][0]["requires"] == ["kubectl>=1.29", "jq"]
    assert compiled["tasks"][0]["requires"] == ["kubectl>=1.29", "jq", "helm>=4.3"]


def test_lease_schema_accepts_requires() -> None:
    from pathlib import Path

    sample = (
        Path(__file__).resolve().parents[2]
        / "contracts"
        / "examples"
        / "lease"
        / "synthetic-rollout-status.yaml"
    )
    doc = contracts.load_yaml(sample.read_text())
    doc["requires"] = ["kubectl>=1.29", "jq"]
    assert contracts.validate("lease", doc) == []

    bad = dict(doc, requires=["Kube ctl"])
    assert contracts.validate("lease", bad)
