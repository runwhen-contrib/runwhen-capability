"""Python task inputs cross the process boundary without environment size limits."""

import json
import logging
import stat
import subprocess
from pathlib import Path

import pytest

from runwhen_capability import _bundle_entrypoint, bundle
from runwhen_capability.custom.static_checks import python_input_used


def _execute(tmp_path, source, **overrides):
    scope = tmp_path / "scope"
    bundle._prepare_scope(scope)
    files = tmp_path / "files"
    files.mkdir()
    (files / "task.py").write_text(source)
    secrets = tmp_path / "secrets"
    secrets.mkdir(mode=0o700)
    return bundle._execute(
        files_dir=files,
        file_path="task.py",
        language="python",
        resolved_inputs={"payload": "x" * (1024 * 1024 + 1)},
        capability="test",
        operation="test",
        scope_dir=scope,
        rw_sdk_dir=tmp_path,
        secrets_dir=secrets,
        credentials={},
        deadline_seconds=overrides.get("deadline_seconds", 10),
        allow_anonymous=False,
        kubeconfig_path=None,
        tail_guard=0,
        log=logging.getLogger(__name__),
    )


def test_execute_transports_large_inputs_privately_and_cleans_up(tmp_path, monkeypatch):
    paths = []
    popen = subprocess.Popen

    def inspect_inputs(*args, **kwargs):
        env = kwargs["env"]
        path = Path(env["RW_INPUTS_FILE"])
        paths.append(path)
        assert path.parent == tmp_path / "scope" / bundle._TMP_DIR
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert "RW_INPUTS_JSON" not in env
        return popen(*args, **kwargs)

    monkeypatch.setattr(bundle.subprocess, "Popen", inspect_inputs)
    code, stream, log, timed_out = _execute(
        tmp_path,
        "import os\ndef main(ctx, payload):\n"
        "    assert 'RW_INPUTS_FILE' not in os.environ\n"
        "    return {'size': len(payload)}\n",
    )
    assert code == 0, log
    assert not timed_out
    assert stream.events == [{"op": "set", "name": "size", "value": 1024 * 1024 + 1}]
    assert paths and all(not path.exists() for path in paths)


def test_execute_cleans_inputs_when_launch_fails(tmp_path, monkeypatch):
    paths = []

    def fail_launch(*args, **kwargs):
        paths.append(Path(kwargs["env"]["RW_INPUTS_FILE"]))
        raise OSError("cannot launch task")

    monkeypatch.setattr(bundle.subprocess, "Popen", fail_launch)
    with pytest.raises(bundle._LaunchError, match="cannot launch task"):
        _execute(tmp_path, "def main(ctx, payload): return {}\n")
    assert paths and all(not path.exists() for path in paths)


def test_execute_cleans_inputs_after_timeout(tmp_path):
    code, _, _, timed_out = _execute(
        tmp_path,
        "import time\ndef main(ctx, payload): time.sleep(30)\n",
        deadline_seconds=0.1,
    )
    assert timed_out
    assert code != 0
    assert list((tmp_path / "scope" / bundle._TMP_DIR).iterdir()) == []


def test_reader_prefers_file_over_legacy_environment(tmp_path, monkeypatch):
    path = tmp_path / "inputs.json"
    path.write_text(json.dumps({"value": "from file"}))
    monkeypatch.setenv("RW_INPUTS_FILE", str(path))
    monkeypatch.setenv("RW_INPUTS_JSON", json.dumps({"value": "from env"}))
    assert _bundle_entrypoint._read_inputs() == {"value": "from file"}


def test_reader_accepts_legacy_environment(monkeypatch):
    monkeypatch.delenv("RW_INPUTS_FILE", raising=False)
    monkeypatch.setenv("RW_INPUTS_JSON", json.dumps({"value": "from env"}))
    assert _bundle_entrypoint._read_inputs() == {"value": "from env"}


def test_reader_does_not_fall_back_when_file_cannot_be_read(tmp_path, monkeypatch):
    monkeypatch.setenv("RW_INPUTS_FILE", str(tmp_path / "missing"))
    monkeypatch.setenv("RW_INPUTS_JSON", "{}")
    with pytest.raises(FileNotFoundError):
        _bundle_entrypoint._read_inputs()


def test_file_transport_counts_as_using_inputs():
    assert python_input_used("def main(ctx):\n    return os.environ['RW_INPUTS_FILE']\n", "payload")
