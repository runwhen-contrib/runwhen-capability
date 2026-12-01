"""The opt-in SDK helpers (D163): sync, permissions, redact, errors; and `rwtask new`."""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path

import pytest
import yaml

from runwhen_capability import errors, permissions, redact
from runwhen_capability.cli import main
from runwhen_capability.contracts import permission_hash
from runwhen_capability.sync import SyncClient, fail_rejected, load_credential

CRED = {"apiBaseUrl": "https://papi.example.com/", "token": "tok-secret-1", "workspace": "ws one"}


class _Response:
    def __init__(self, body):
        self._body = json.dumps(body).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _opener(calls, answers):
    def opener(request, timeout=None):
        calls.append((request.full_url, json.loads(request.data), request.headers))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Response(answer)

    return opener


def _item(type_, name, parent=None):
    chain = ([{"type": "namespace", "name": parent}] if parent else []) + [
        {"type": type_, "name": name}
    ]
    return {"identity": {"chain": chain}}


DOC = {
    "open": {"scope": "x"},
    "batches": [{"items": [_item("pod", "a", "ns"), _item("pod", "b", "ns")]}],
    "commit": {
        "partitions": [
            {"type": "pod", "parentPath": "k/namespaces/ns", "status": "complete", "count": 2}
        ]
    },
}


def test_sync_push_and_rejected():
    calls = []
    answers = [
        {"syncId": "s1"},
        {"accepted": 1, "rejected": [{"index": 1, "code": "unknown_type"}]},
        {"committed": True},
    ]
    client = SyncClient(CRED, opener=_opener(calls, answers))
    result, rejected = client.push(DOC)
    assert result == {"committed": True} and rejected == [{"index": 1, "code": "unknown_type"}]
    assert calls[0][0] == "https://papi.example.com/api/v4/workspaces/ws%20one/resource-syncs"
    assert calls[0][2]["Authorization"] == "Bearer tok-secret-1"
    assert client.sent_partitions[0]["status"] == "failed"


def test_an_empty_discovery_is_a_valid_sync_with_no_batches():
    from runwhen_capability.contracts.models.rw_discovery_v1 import DiscoverySync

    empty = {
        "apiVersion": "rw.discovery.v1",
        "open": {"source": "x/discover", "scopePath": "kubernetes/clusters/c", "mode": "full"},
        "batches": [],
        "commit": {"partitions": []},
    }
    DiscoverySync.model_validate(empty)
    calls = []
    client = SyncClient(CRED, opener=_opener(calls, [{"syncId": "s1"}, {"committed": True}]))
    result, rejected = client.push(empty)
    assert result == {"committed": True} and rejected == []
    assert [c[0].rsplit("/", 1)[-1] for c in calls] == ["resource-syncs", "commit"]


def test_sync_aborts_on_failure_and_never_leaks_token():
    err = urllib.error.HTTPError("u", 403, "no", {}, None)
    err.read = lambda: b"denied"
    calls = []
    client = SyncClient(
        CRED, opener=_opener(calls, [{"syncId": "s1"}, err, {}]), sleep=lambda s: None
    )
    with pytest.raises(errors.RwError) as exc:
        client.push(DOC)
    assert exc.value.code == "permission_denied" and "tok-secret-1" not in str(exc.value)
    assert calls[-1][0].endswith("/resource-syncs/s1/abort")


def test_sync_credential_loading(tmp_path, monkeypatch):
    with pytest.raises(errors.RwError):
        SyncClient({**CRED, "apiBaseUrl": "http://x"})
    f = tmp_path / "c.json"
    f.write_text(json.dumps(CRED))
    assert load_credential(str(f))["workspace"] == "ws one"
    assert load_credential(json.dumps(CRED))["token"] == "tok-secret-1"
    with pytest.raises(errors.RwError):
        load_credential("{not json")
    assert SyncClient.from_env({"RW_SYNC_CREDENTIAL": str(f)}).base.endswith("/ws%20one")
    with pytest.raises(errors.RwError):
        SyncClient.from_env({})
    assert fail_rejected([], []) == []


def test_permissions_verdict():
    rule = {"access": "read", "extra": []}
    entry = permissions.verdict(rule, "granted", evidence="ok")
    assert entry == {
        "hash": permission_hash(rule),
        "rule": rule,
        "verdict": "granted",
        "evidence": "ok",
    }
    partial = permissions.verdict({"access": "read"}, "partial", scope=["ns1"])
    assert partial["scope"] == ["ns1"]
    with pytest.raises(ValueError):
        permissions.verdict(rule, "partial")
    with pytest.raises(ValueError):
        permissions.verdict(rule, "maybe")
    with pytest.raises(errors.RwError):
        permissions.verdict({"x": float("nan")}, "granted")


def test_redact():
    secret = "s3cr3t-value-123"
    assert redact.text(f"token={secret}!", [secret]) == f"token={redact.REDACTED}!"
    assert redact.value({"a": [f"x {secret}"]}, [secret]) == {"a": [f"x {redact.REDACTED}"]}
    assert redact.scrub(
        "Authorization: Bearer abcdefgh12345"
    ) == "Authorization: Bearer [REDACTED]" or (
        redact.REDACTED in redact.scrub("Authorization: Bearer abcdefgh12345")
    )
    clean, n = redact.scrub_counted("password=hunter2 AKIAABCDEFGHIJKLMNOP")
    assert n == 2 and "hunter2" not in clean


def test_errors_reexports():
    assert errors.RwError is __import__("runwhen_capability").RwError
    assert "internal" in errors.ERROR_CODES and errors.SkipTask


# -- rwtask new -----------------------------------------------------------------------------


def test_new_scaffolds_each_kind(tmp_path: Path, capsys):
    plug = str(tmp_path)
    assert main(["new", "connector", "acme", "--plugin-dir", plug]) == 0
    conn = yaml.safe_load((tmp_path / "connectors/acme/connector.yaml").read_text())
    assert conn["apiVersion"] == "runwhen.com/connector/v1" and conn["check"] == "check"
    (tmp_path / "connectors/acme/lib/acme/client.py").write_text("X = 1\n")
    for kind in ("discovery", "event", "skill"):
        assert main(["new", kind, "acme", "--from", "acme", "--plugin-dir", plug]) == 0
    for rel in (
        "discovery/acme/discovery.yaml",
        "discovery/acme/types.yaml",
        "events/acme/event.yaml",
        "skills/acme/SKILL.md",
    ):
        assert (tmp_path / rel).is_file()
    for folder in ("discovery", "events", "skills"):
        assert (tmp_path / folder / "acme/lib/acme/client.py").read_text() == "X = 1\n"
        tasks = yaml.safe_load((tmp_path / folder / "acme/tasks.yaml").read_text())
        assert tasks["tasks"]
    assert (
        yaml.safe_load((tmp_path / "discovery/acme/discovery.yaml").read_text())["connector"]
        == "acme"
    )
    capsys.readouterr()
    assert main(["new", "skill", "acme", "--plugin-dir", plug]) == 1  # exists
    assert main(["new", "skill", "Bad_Name", "--plugin-dir", plug]) == 1
    assert main(["new", "connector", "z", "--from", "acme", "--plugin-dir", plug]) == 1
    assert main(["new", "event", "e2", "--from", "missing", "--plugin-dir", plug]) == 1
