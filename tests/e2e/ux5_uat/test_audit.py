"""Socket-free UC-20 commands and receipt regression tests. No browser credit."""
import os
import socket
from unittest.mock import patch

import pytest

import receipt
import run


@pytest.fixture(scope="module")
def audit_app(tmp_path_factory):
    from fastapi.testclient import TestClient

    directory = tmp_path_factory.mktemp("audit")
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        app = run.build_fixture()
        world = run.AuditWorld(app, directory)
        with TestClient(app) as client:
            yield client, world


def exercise(client, world, title):
    from qa.test_ux_v4_audit import REVIEWER, get, identity, post

    marker = world.directory / "audit-complete"
    marker.unlink(missing_ok=True)
    draft = dict(world.scope, title=title, kind="annual", objective="合成稽核", reviewer_id=identity(client, REVIEWER))
    created = post(client, "/plans", draft)
    assert created.status_code == 201
    path = "/plans/" + created.json()["id"]
    approval = post(client, path + "/approval", {"note": "合成核定"}, REVIEWER, version=1)
    assert approval.status_code == 200
    approved = get(client, path).json()
    short = get(client, path + "/source-events").json()["items"]
    assert [r["outcome"] for r in short] == ["success", "failed"]

    def sample(row, version):
        return post(client, path + "/samples", dict(source_event_id=row["id"], selection_reason="合成選樣",
                                                   collection_minutes=10), version=version)

    blocked = sample(short[0], 2)
    assert blocked.status_code == 409 and blocked.json()["code"] == "AUDIT_POPULATION_INSUFFICIENT"
    assert get(client, path).json() == approved
    marker.touch()
    full = get(client, path + "/source-events").json()["items"]
    assert full[:2] == short and [r["outcome"] for r in full] == ["success", "failed", "denied"]
    for i, row in enumerate(full):
        response = sample(row, 2 + i)
        assert response.status_code == 201
        assert ("seal_audit_evidence_pack" in response.json()["allowed_actions"]) == (i == 2)
    sealed = post(client, path + "/evidence-pack", {"note": "合成鎖樣"}, version=5)
    assert sealed.status_code == 200
    plan = get(client, path).json()
    assert plan == sealed.json() and plan["state"] == "evidence_ready"
    assert not {"population", "sample_lock"}.intersection(plan)
    snapshots = [get(client, path + f"/samples/{s['id']}/evidence").json() for s in plan["samples"]]
    assert [s["id"] for s in snapshots] == [r["id"] for r in full]
    return plan, snapshots


def test_same_fixture_gap_recovery_and_stored_lock(audit_app):
    client, world = audit_app
    plan, snapshots = exercise(client, world, "合成驗證")
    state = world.evidence({})["plans"][plan["id"]]
    assert state["sample_lock"]["lock_version"] == plan["version"] == 6
    assert state["population"]["source_version"] == "synthetic-controls-v2"
    for sample, original in zip(state["samples"], snapshots, strict=True):
        assert original == dict(sample["snapshot"], source_sha256=sample["source_sha256"],
                                captured_at=sample["captured_at"])
