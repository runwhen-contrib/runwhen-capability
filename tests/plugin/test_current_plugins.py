"""Compile every unchanged plugin at the immutable public-content revision CI checks out.

The content checkout is real source, not a compiler fixture or a stub SDK. Local runs
may set RUNWHEN_PLUGINS_DIR to another pristine checkout of the same content revision.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from runwhen_capability.contracts import load_yaml
from runwhen_capability.plugin import PluginInvalid, compile_tree, load_dir, validate_tree

PLUGIN_NAMES = (
    "alertmanager",
    "aws",
    "azure",
    "bigpanda",
    "carbon-black-app-control",
    "core",
    "dynatrace",
    "f5-bnk",
    "gcp",
    "github",
    "harness",
    "jenkins",
    "kubernetes",
    "linear",
    "linux-ssh",
    "misc",
    "netcool",
    "nvidia-ufm",
    "plugin-tools",
    "postgres",
    "prometheus",
    "servicenow",
    "slack",
    "xmatters",
    "zabbix",
)


def content_root() -> Path:
    configured = os.environ.get("RUNWHEN_PLUGINS_DIR")
    root = (
        Path(configured)
        if configured
        else Path(__file__).parents[3] / ".current-plugins" / "plugins"
    )
    if not root.is_dir():
        pytest.fail(
            "The unchanged-plugin regression requires RUNWHEN_PLUGINS_DIR; CI checks out "
            "runwhen-contrib/runwhen-plugins at the immutable revision in .github/workflows/ci.yml"
        )
    return root


def test_public_plugin_inventory_is_complete():
    root = content_root()
    assert tuple(sorted(p.parent.name for p in root.glob("*/plugin.yaml"))) == PLUGIN_NAMES


@pytest.mark.parametrize("name", PLUGIN_NAMES)
def test_every_current_plugin_loads_unchanged(name):
    tree = load_dir(content_root() / name)
    problems = [d for d in validate_tree(tree) if d.severity == "error"]
    legacy_conversations = any(
        unit.kind == "conversation"
        and load_yaml(unit.files["conversation.yaml"].decode()).get("apiVersion")
        == "runwhen.com/conversation/v1"
        for unit in tree.units.values()
    )
    undeclared_subjects = any(
        unit.kind == "event"
        and (event := load_yaml(unit.files["event.yaml"].decode())).get("subject")
        and event.get("connector") in tree.connectors
        and event["subject"] not in (tree.connectors[event["connector"]].get("subjects") or {})
        for unit in tree.units.values()
    )
    if legacy_conversations or undeclared_subjects:
        # These immutable recordings predate the intentionally breaking messaging contract.
        assert problems
        assert all(problem.code in {"E_CONVERSATION", "E_SUBJECT"} for problem in problems)
        if legacy_conversations:
            assert any(
                "conversation/v2 with connector subjects" in problem.message for problem in problems
            )
        with pytest.raises(PluginInvalid):
            compile_tree(tree)
        return
    assert problems == [], "\n".join(f"{d.file}: {d.message}" for d in problems)
    compiled = compile_tree(tree)
    assert compiled["plugin"]["name"] == name
    assert "integration" not in compiled
    assert isinstance(compiled["connectors"], dict)
