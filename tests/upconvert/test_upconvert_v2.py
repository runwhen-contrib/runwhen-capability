"""`rwtask upconvert --layout v2`: integration/ and mixed skills split into the v2 layout."""

from __future__ import annotations

import importlib.util
import shutil
import sys
import types
from pathlib import Path

import pytest
import yaml

from runwhen_capability.cli import main
from runwhen_capability.upconvert.to_v2 import (
    RW_COMPAT_MARKER,
    drop_role,
    inject_rw_compat,
    upconvert_to_v2_dir,
)

SRC = Path(__file__).parent / "fixtures" / "v2_src"
REAL_PLUGINS = Path(__file__).resolve().parents[3] / "runwhen-plugins" / "plugins"


@pytest.fixture
def out(tmp_path: Path) -> Path:
    dest = tmp_path / "out"
    upconvert_to_v2_dir(SRC, dest)
    return dest


def load(path: Path):
    return yaml.safe_load(path.read_text())


def test_connector(out: Path) -> None:
    doc = load(out / "connectors/acme/connector.yaml")
    assert doc["apiVersion"] == "runwhen.com/connector/v1"
    assert doc["check"] == "check"
    assert "platform" not in doc and "entryPoints" not in doc and "triggers" not in doc
    assert doc["permissions"] == {"schema": "./schemas/acme-permission.json"}
    assert (out / "connectors/acme/auth/mint.py").is_file()
    assert (out / "connectors/acme/schemas/acme-permission.json").is_file()
    assert (out / "connectors/acme/schemas/viewer.v1.json").is_file()
    text = (out / "connectors/acme/connector.yaml").read_text()
    assert "# --- what tools read ---" in text  # comments survive


def test_connector_task_moved_with_tests_and_lib(out: Path) -> None:
    tasks = load(out / "connectors/acme/tasks.yaml")
    assert [t["name"] for t in tasks["tasks"]] == ["check"]
    assert tasks["defaults"]["credentials"] == "acme/api-key"
    assert (out / "connectors/acme/tests/check/ok.yaml").is_file()
    assert (out / "connectors/acme/lib/acme_base/client.py").is_file()
    assert (out / "connectors/acme/scripts/check.py").is_file()


def test_discovery(out: Path) -> None:
    d = out / "discovery/acme"
    assert load(d / "discovery.yaml") == {
        "apiVersion": "runwhen.com/discovery/v1",
        "connector": "acme",
        "task": "discover",
        "schedule": "*/15 * * * *",
    }
    # D160: the root type and its root keys are gone; its children have no parent
    assert load(d / "types.yaml") == {"types": {"thing": {"plural": "things"}}}
    assert (d / "relationships.yaml").is_file() and (d / "attributes.yaml").is_file()
    assert (d / "schemas/thing-summary.v1.json").is_file()
    assert (d / "scripts/discover.py").is_file() and (d / "lib/acme_base").is_dir()
    # the rollup task reference follows the moved task
    assert "task: discovery-acme/discover" in (d / "attributes.yaml").read_text()


def test_event_and_mixed_skill(out: Path) -> None:
    e = out / "events/acme-thing-changed"
    assert (e / "scripts/poll_things.py").is_file() and (e / "scripts/get_thing_event.py").is_file()
    assert (e / "tests/poll-things/ok.yaml").is_file()
    assert (e / "schemas/thing-event.v1.json").is_file() and (
        e / "schemas/cursor.v1.json"
    ).is_file()
    assert (e / "lib/acme_base/client.py").is_file()
    assert [t["name"] for t in load(e / "tasks.yaml")["tasks"]] == [
        "poll-things",
        "get-thing-event",
    ]
    # the skill keeps the writes and the CLI task, and nothing that moved
    skill = out / "skills/acme-base"
    left = load(skill / "tasks.yaml")["tasks"]
    assert [t["name"] for t in left] == ["acme-cli", "write-thing"]
    assert (skill / "lib/acme_base/client.py").is_file()  # lib is copied, not moved
    assert not (skill / "scripts/check.py").exists() and not (skill / "tests/check").exists()
    assert (skill / "scripts/write_thing.py").is_file() and (skill / "tests/write-thing").is_dir()
    assert not (skill / "schemas/viewer.v1.json").exists()
    assert not (out / "integration").exists()


def test_event_yaml_without_events_module(out: Path) -> None:
    doc = load(out / "events/acme-thing-changed/event.yaml")
    assert doc["name"] == "thing.changed" and doc["connector"] == "acme"
    assert doc["legacy"]["poll"] == "poll-things"  # refs made local
    assert "TODO" in (out / "events/acme-thing-changed/event.yaml").read_text()


def test_event_yaml_through_event_spec(tmp_path: Path, monkeypatch) -> None:
    seen = []

    class EventSpec:
        @staticmethod
        def from_legacy(block):
            seen.append(block)
            return {"subject": "thing", "sources": {"poll": {"task": block["poll"], "every": "2m"}}}

    fake = types.ModuleType("runwhen_capability.events")
    fake.EventSpec = EventSpec
    monkeypatch.setitem(sys.modules, "runwhen_capability.events", fake)
    result = upconvert_to_v2_dir(SRC, tmp_path / "o")
    doc = load(tmp_path / "o/events/acme-thing-changed/event.yaml")
    assert doc == {
        "apiVersion": "runwhen.com/event/v1",
        "connector": "acme",
        "name": "thing.changed",
        "subject": "thing",
        "sources": {"poll": {"task": "poll-things", "every": "2m"}},
    }
    assert seen[0]["refetch"] == "get-thing-event"
    assert not result.warnings


def test_explore_roles_agents_and_refs(out: Path) -> None:
    cli = next(
        t for t in load(out / "skills/acme-base/tasks.yaml")["tasks"] if t["name"] == "acme-cli"
    )
    assert cli["explore"] is True and cli["readOnly"] is True
    md = (out / "skills/acme-base/SKILL.md").read_text()
    assert "role:" not in md and "appliesTo" in md
    assert "discovery-acme/discover" in md and "connector-acme/check" in md
    assert "role" not in (out / "skills/acme-only-discovery/SKILL.md").read_text()
    assert not (out / "agents").exists()
    agent = (out / "templates/agents/ops/agent.md").read_text()
    assert "acme:connector-acme/check" in agent and "acme:acme-base/write-thing" in agent
    subs = (out / "templates/agents/ops/subscriptions.yaml").read_text()
    assert "task: acme:connector-acme/check" in subs
    assert "acme-base/check" in (out / "CHANGELOG.md").read_text()  # history untouched


def test_skill_with_no_task_left_is_removed(tmp_path: Path) -> None:
    src = tmp_path / "src"
    shutil.copytree(SRC, src)
    (src / "skills/acme-base/tasks.yaml").write_text(
        "apiVersion: runwhen.com/tasks/v1\ntasks:\n"
        "  - name: check\n    description: Checks the key.\n    script: scripts/check.py\n"
    )
    integ = src / "integration/integration.yaml"
    integ.write_text(
        integ.read_text().split("  discovery:")[0]
        + "  permissionCheck: { task: acme-base/check }\n"
    )
    upconvert_to_v2_dir(src, tmp_path / "o")
    assert not (tmp_path / "o/skills/acme-base").exists()


def test_idempotent(tmp_path: Path, capsys) -> None:
    work = tmp_path / "p"
    shutil.copytree(SRC, work)
    assert main(["upconvert", "--layout", "v2", str(work), "--in-place"]) == 0
    assert (work / "connectors/acme/connector.yaml").is_file()
    snapshot = sorted(p.relative_to(work).as_posix() for p in work.rglob("*"))
    capsys.readouterr()
    assert main(["upconvert", "--layout", "v2", str(work), "--in-place"]) == 0
    assert "already in the v2 layout" in capsys.readouterr().err
    assert snapshot == sorted(p.relative_to(work).as_posix() for p in work.rglob("*"))


def test_cli_prints_ref_mapping_and_checks_flags(tmp_path: Path, capsys) -> None:
    assert main(["upconvert", "--layout", "v2", str(SRC), "--out", str(tmp_path / "o")]) == 0
    printed = capsys.readouterr().out
    assert "acme-base/check -> connector-acme/check" in printed
    assert "acme-base/poll-things -> event-acme-thing-changed/poll-things" in printed
    assert main(["upconvert", "--layout", "v2", str(SRC)]) == 2  # needs --out or --in-place
    assert main(["upconvert", str(SRC)]) == 2  # classic needs --into
    assert main(["upconvert", "--layout", "v2", str(SRC), "--out", str(tmp_path / "o")]) == 1


def test_rw_compat_block_lets_a_moved_script_import_its_own_lib(out: Path) -> None:
    script = out / "connectors/acme/scripts/check.py"
    text = script.read_text()
    assert RW_COMPAT_MARKER in text
    # after the docstring and the __future__ import, before the first other import
    assert (
        text.index("from __future__") < text.index(RW_COMPAT_MARKER) < text.index("from acme_base")
    )
    assert not inject_rw_compat(script)  # idempotent
    assert script.read_text().count(RW_COMPAT_MARKER) == 1
    # a skill script that stays is untouched
    assert RW_COMPAT_MARKER not in (out / "skills/acme-base/scripts/write_thing.py").read_text()
    lib = str(script.parents[1] / "lib")
    before = list(sys.path)
    assert lib not in before
    sys.modules.pop("acme_base", None)
    sys.modules.pop("acme_base.client", None)
    try:
        spec = importlib.util.spec_from_file_location("moved_check", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        assert module.main(None) == {"viewer": "acme-lib"}
    finally:
        sys.path[:] = before
        sys.modules.pop("acme_base", None)
        sys.modules.pop("acme_base.client", None)


def test_inject_after_shebang(tmp_path: Path) -> None:
    script = tmp_path / "s.py"
    script.write_text("#!/usr/bin/env python3\nimport os\n")
    inject_rw_compat(script)
    lines = script.read_text().splitlines()
    assert lines[0].startswith("#!") and lines.index("import os") > lines.index("# end rw-compat")


def test_drop_role_variants() -> None:
    block = "---\nname: x\nrunwhen:\n  role:\n    - a\n    - b\n  tags: [t]\n---\nbody role: no\n"
    assert drop_role(block) == "---\nname: x\nrunwhen:\n  tags: [t]\n---\nbody role: no\n"
    only = "---\nname: x\nrunwhen:\n  role: [a]\n---\n"
    assert drop_role(only) == "---\nname: x\n---\n"
    assert drop_role("no front matter") == "no front matter"


@pytest.mark.skipif(not REAL_PLUGINS.is_dir(), reason="runwhen-plugins checkout not present")
@pytest.mark.parametrize("plugin", ["linear", "kubernetes", "servicenow"])
def test_real_plugins(tmp_path: Path, plugin: str) -> None:
    result = upconvert_to_v2_dir(REAL_PLUGINS / plugin, tmp_path / plugin)
    assert result.changed
    root = tmp_path / plugin
    assert not (root / "integration").exists() and not (root / "agents").exists()
    assert (root / f"connectors/{plugin}/connector.yaml").is_file()
    for md in root.glob("skills/*/SKILL.md"):
        assert "\n  role:" not in md.read_text()
    expected = {
        "linear": ["events/linear-issue-changed/tasks.yaml"],
        "kubernetes": ["discovery/kubernetes/tasks.yaml", "connectors/kubernetes/tasks.yaml"],
        "servicenow": ["events/servicenow-incident-assigned/tasks.yaml"],
    }[plugin]
    for rel in expected:
        assert (root / rel).is_file()
    assert upconvert_to_v2_dir(root, None).changed is False


def _no_discover(tmp_path: Path, types: str) -> tuple[Path, object]:
    src = tmp_path / "src"
    shutil.copytree(SRC, src)
    integ = src / "integration/integration.yaml"
    line = '  discovery: { task: acme-base/discover, schedule: "*/15 * * * *" }\n'
    assert line in integ.read_text()
    integ.write_text(integ.read_text().replace(line, ""))
    (src / "integration/types.yaml").write_text(types)
    (src / "integration/facets.yaml").unlink()
    (src / "integration/dependencies.yaml").unlink()
    result = upconvert_to_v2_dir(src, tmp_path / "o")
    return tmp_path / "o", result


def test_root_only_types_without_discover_task_emit_no_discovery_folder(tmp_path: Path) -> None:
    root = "types:\n  workspace: { root: true, plural: workspaces }\n"
    out, result = _no_discover(tmp_path, root)
    assert not (out / "discovery").exists()
    assert any("only the root type" in n for n in result.notes)


def test_non_root_types_without_discover_task_keep_discovery_folder(tmp_path: Path) -> None:
    types = (
        "types:\n  workspace: { root: true, plural: workspaces }\n"
        "  thing: { parent: workspace, plural: things }\n"
    )
    out, result = _no_discover(tmp_path, types)
    assert (out / "discovery/acme/types.yaml").is_file()
    assert any("no discover task" in w for w in result.warnings)


# -- D160 ------------------------------------------------------------------------------------


def test_root_type_and_keys_are_dropped(out: Path) -> None:
    text = (out / "discovery/acme/types.yaml").read_text()
    for gone in ("workspace", "root", "rootKey", "canonicalKey", "parent"):
        assert gone not in text


def test_applies_to_root_type_becomes_the_bare_connector(out: Path) -> None:
    assert "types: [acme]" in (out / "skills/acme-base/SKILL.md").read_text()


def test_root_references_in_facets_and_knowledge(tmp_path: Path) -> None:
    src = tmp_path / "src"
    shutil.copytree(SRC, src)
    (src / "integration/types.yaml").write_text(
        "types:\n  # canonicalKey: the id\n  workspace: { root: true, rootKey: id, "
        "canonicalKey: wid, plural: workspaces }\n"
        "  thing: { parent: workspace, plural: things, aliases: [t] }\n"
    )
    facets = src / "integration/facets.yaml"
    facets.write_text(facets.read_text() + "\n# x\n")
    (src / "knowledge").mkdir()
    (src / "knowledge/k.md").write_text(
        "---\nname: k\nappliesTo:\n  types: [acme/workspace, acme/thing]\n---\nroot.canonicalKey\n"
    )
    result = upconvert_to_v2_dir(src, tmp_path / "o")
    o = tmp_path / "o"
    assert (o / "discovery/acme/types.yaml").read_text() == (
        "types:\n  thing: { plural: things, aliases: [t] }\n"
    )
    assert "types: [acme, acme/thing]" in (o / "knowledge/k.md").read_text()
    assert any("dropped root type 'workspace'" in n for n in result.notes)
    assert any("knowledge/k.md" in w and "canonicalKey" in w for w in result.warnings)
