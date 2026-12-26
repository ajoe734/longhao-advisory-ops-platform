"""UC-21-G. Synthetic isolation, interrupted execution, retries, and G17 side-effect conservation."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_seed import run as seed_world
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.recovery import synthetic_drill
from qa.test_ux_v5_ops import HANDLER, SUPERVISOR, VERIFIER, Desk, Item, contract, desk, effects  # noqa: F401


@pytest.fixture
def approved(desk):  # noqa: F811
    source = desk.runtime._recovery_services.drills.source
    uid = uuid4()
    point = source.points(TENANT)[1]
    case = Item(desk, "recovery-drills", uid, "recovery_drill", HANDLER)
    request = case.act(HANDLER, "request", point_id=str(point.point_id))
    case.act(SUPERVISOR, "approve", attempt=1, digest=request["attempts"][0]["digest"])
    return case, source, uid, point


def test_an_interrupted_restore_is_never_launched_again(approved, monkeypatch):
    case, source, uid, point = approved
    before = effects(case.desk)
    before_axes = source.side_effect_counts()
    totals = Mock(side_effect=PlatformError(409, "DRILL_REPORT_MISSING"))
    with monkeypatch.context() as patch:
        patch.setattr(synthetic_drill, "_totals", totals)
        case.refuse(HANDLER, "run", 409, "DRILL_REPORT_MISSING", key="interrupted-run")
    assert totals.call_count == 1
    for key in ("interrupted-run", "different-run-key"):
        case.refuse(HANDLER, "run", 409, "DRILL_REPORT_MISSING", key=key)
    assert totals.call_count == 1
    claimed = source.attempt(TENANT, uid, 1)
    assert claimed is not None and claimed.outcome_known is False
    assert source.report(TENANT, uid, 1) is None
    assert not hasattr(source, "_reports")
    assert case.view()["status"] == "approved"
    assert effects(case.desk) == before
    assert source.side_effect_counts() == before_axes
    # A different drill with the same batch can still run.
    second = uuid4()
    source.run(TENANT, second, 1, point)
    assert source.report(TENANT, second, 1).point_id == point.point_id


def test_only_the_original_synthetic_point_can_claim_an_attempt(approved):
    case, source, uid, point = approved
    other = uuid4()
    source.run(other, uid, 1, point)
    assert source.attempt(TENANT, uid, 1) is None
    assert source.report(TENANT, uid, 1) is None
    for invalid in (True, 0, -1, 1.0):
        with pytest.raises(PlatformError, match="DRILL_INPUT_INVALID"):
            source.run(TENANT, uid, invalid, point)
        assert source.attempt(TENANT, uid, 1) is None
    for stale in (replace(point, synthetic=False), replace(point, tenant_id=other),
                  replace(point, point_id=uuid4()), replace(point, batch_sha256="0" * 64)):
        with pytest.raises(PlatformError, match="DRILL_PLAN_CHANGED"):
            source.run(TENANT, uid, 1, stale)
        assert source.attempt(TENANT, uid, 1) is None
        assert source.report(TENANT, uid, 1) is None
    assert case.act(HANDLER, "run")["status"] == "verifying"
    assert source.report(other, uid, 1) is None
    assert source.report(TENANT, uid, True) is None
    assert source.attempt(other, uid, 1) is None
    assert source.attempt(TENANT, uid, True) is None


def test_parallel_calls_and_a_commit_retry_reuse_the_original_report(approved, monkeypatch):
    case, source, uid, point = approved
    totals = Mock(wraps=synthetic_drill._totals)
    monkeypatch.setattr(synthetic_drill, "_totals", totals)
    barrier = Barrier(2)

    def compete():
        barrier.wait(timeout=10)
        source.run(TENANT, uid, 1, point)
        return source.report(TENANT, uid, 1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(compete) for _ in range(2)]
        first, second = (future.result(timeout=15) for future in futures)
    assert first is second and first.external_effects == 0
    # Fail the command after the independent result exists but before the store commits.
    with monkeypatch.context() as patch:
        patch.setattr(case.desk.runtime.catalog, "validate",
                      Mock(side_effect=PlatformError(500, "EVENT_SCHEMA_VALIDATION_FAILED")))
        case.refuse(HANDLER, "run", 500, "EVENT_SCHEMA_VALIDATION_FAILED", key="commit-retry")
    assert case.act(HANDLER, "run", key="commit-retry")["status"] == "verifying"
    assert source.report(TENANT, uid, 1) is first
    assert totals.call_count == 1


def test_g17_seeded_world_conserves_all_four_side_effect_axes(monkeypatch, contract):  # noqa: F811
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        d = Desk(client, runtime, contract)
        seed_world(client, existing_world(runtime))
        source = runtime._recovery_services.drills.source
        point = source.points(TENANT)[1]
        before_axes = source.side_effect_counts()
        assert all(before_axes[axis] > 0 for axis in ("signing", "payout", "delivery", "entitlement")), before_axes
        before_effects = effects(d)

        case = Item(d, "recovery-drills", uuid4(), "recovery_drill", HANDLER)
        req = case.act(HANDLER, "request", point_id=str(point.point_id))
        case.act(SUPERVISOR, "approve", attempt=1, digest=req["attempts"][0]["digest"])
        ran = case.act(HANDLER, "run")
        report = ran["attempts"][-1]["report"]
        assert ran["status"] == "verifying" and report["passed"] is True
        assert report["external_effects"] == 0
        checks = {item["code"]: item for item in report["checks"]}
        for axis in ("signing", "payout", "delivery", "entitlement"):
            assert checks[f"side_effects_{axis}"]["passed"] is True
            assert checks[f"side_effects_{axis}"]["actual"] == "0"
        assert source.side_effect_counts() == before_axes
        assert effects(d) == before_effects

        verified = case.act(VERIFIER, "verify", accepted=True)
        assert verified["status"] == "verified"
        assert verified["attempts"][-1]["target_result"] == "target_not_approved"


@pytest.mark.parametrize("axis", ["signing", "payout", "delivery", "entitlement"])
def test_g17_side_effect_increase_on_any_axis_fails_the_drill(approved, monkeypatch, axis):
    case, source, uid, point = approved
    baseline = source.side_effect_counts()
    calls = 0

    def mutated():
        nonlocal calls
        calls += 1
        counts = dict(baseline)
        if calls >= 2:
            counts[axis] += 1
        return counts

    monkeypatch.setattr(source, "side_effect_counts", mutated)
    ran = case.act(HANDLER, "run")
    report = ran["attempts"][-1]["report"]
    assert ran["status"] == "failed"
    assert report["passed"] is False
    assert report["external_effects"] == 1
    checks = {item["code"]: item for item in report["checks"]}
    assert checks[f"side_effects_{axis}"]["passed"] is False
    assert checks[f"side_effects_{axis}"]["actual"] == "1"
    assert checks["no_external_effect"]["passed"] is False
