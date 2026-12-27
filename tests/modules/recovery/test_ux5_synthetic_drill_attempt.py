"""UC-21-G. Synthetic isolation, trusted batches, interrupted execution, retries, and real G17 probes."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
import json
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
from longhao_platform.types import PlatformError, utc_now
from modules.contracts_entitlements.domain import EntitlementDecision
from modules.finance_control.domain import DependencyUnavailableError
from modules.finance_control.ports import RefundProviderResult
from modules.recovery.composition import compose_recovery
from modules.recovery import drill, synthetic_drill
from modules.recovery.drill_ports import EXPECTED_CHECK_CODES, SIDE_EFFECT_AXES, Check, Report
from modules.recovery.synthetic_drill import SyntheticDrills
from qa.test_ux_v5_ops import HANDLER, SUPERVISOR, VERIFIER, Desk, Item, contract, desk, effects  # noqa: F401


@pytest.fixture
def approved(desk):  # noqa: F811
    source = compose_recovery(desk.runtime, existing_world(desk.runtime)).drills.source
    uid = uuid4()
    point = source.points(TENANT)[1]
    case = Item(desk, "recovery-drills", uid, "recovery_drill", HANDLER)
    request = case.act(HANDLER, "request", point_id=str(point.point_id))
    case.act(SUPERVISOR, "approve", attempt=1, digest=request["attempts"][0]["digest"])
    return case, source, uid, point


@pytest.fixture
def seeded_approved(monkeypatch, contract):  # noqa: F811
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        d = Desk(client, runtime, contract)
        world = existing_world(runtime)
        seed_world(client, world)
        source = compose_recovery(runtime, world).drills.source
        # The standard seed requests a refund but never calls submit.
        provider = world.service("M14", "refund_provider")
        provider.register("drill-payout", RefundProviderResult("confirmed", "synthetic", utc_now()))
        provider.submit("drill-payout", Decimal("1.00"), "TWD", "ref-seed")
        assert source.side_effect_counts()["payout"] == len(provider.submit_calls) > 0
        uid = uuid4()
        point = source.points(TENANT)[1]
        case = Item(d, "recovery-drills", uid, "recovery_drill", HANDLER)
        req = case.act(HANDLER, "request", point_id=str(point.point_id))
        case.act(SUPERVISOR, "approve", attempt=1, digest=req["attempts"][0]["digest"])
        yield case, source, world, uid, point


def test_an_interrupted_restore_is_never_launched_again(approved, monkeypatch):
    case, source, uid, point = approved
    before = effects(case.desk)
    before_snap = source.side_effect_snapshot()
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
    assert source.side_effect_snapshot() == before_snap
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


def test_untrusted_batch_backdoors_removed_and_incomplete_report_rejected(approved, tmp_path):
    case, source, uid, point = approved
    # No unauthenticated export_batch/load_batch API accepting arbitrary expected dicts.
    assert not hasattr(source, "export_batch")
    assert not hasattr(source, "load_batch")

    # drill._report rejects intact reports missing any of the 8 business checks or 4 G17 axes.
    now = utc_now()
    attempt_meta = {
        "attempt": 1,
        "point": {
            "point_id": str(point.point_id),
            "batch_sha256": point.batch_sha256,
            "taken_at": point.taken_at.isoformat().replace("+00:00", "Z"),
        },
        "approval": {"at": now.isoformat().replace("+00:00", "Z")},
    }
    axes_only = (
        Check("batch_integrity", True, point.batch_sha256, point.batch_sha256),
        *(Check(f"side_effects_{axis}", True, "0", "0") for axis in SIDE_EFFECT_AXES),
    )
    incomplete = Report(TENANT, uid, 1, point.point_id, point.batch_sha256, now, now, axes_only, 0, 0, True)
    with pytest.raises(PlatformError, match="DRILL_REPORT_INVALID"):
        drill._report(incomplete, TENANT, uid, attempt_meta)

    missing_one = (
        *axes_only,
        *(Check(code, True, "1", "1") for code in EXPECTED_CHECK_CODES[:-1]),
    )
    with pytest.raises(PlatformError, match="DRILL_REPORT_INVALID"):
        drill._report(
            Report(TENANT, uid, 1, point.point_id, point.batch_sha256, now, now, missing_one, 0, 0, True),
            TENANT, uid, attempt_meta,
        )

    # Tampered batch_dir file (including emptied expected) is rejected BEFORE claiming attempt.
    batch_dir = tmp_path / "batches"
    persistent = SyntheticDrills(source.world, batch_dir=batch_dir)
    damaged, sound = persistent.points(TENANT)
    target_file = batch_dir / f"{TENANT}_{sound.point_id}.json"
    original_raw = json.loads(target_file.read_text(encoding="utf-8"))
    assert original_raw["format"] == "uc21g-synthetic-batch-v1" and original_raw["synthetic"] is True
    assert set(original_raw["expected"].keys()) == set(EXPECTED_CHECK_CODES)
    original_raw["expected"] = {}
    target_file.write_text(json.dumps(original_raw), encoding="utf-8")
    tampered_id = uuid4()
    with pytest.raises(PlatformError, match="DRILL_PLAN_CHANGED"):
        persistent.run(TENANT, tampered_id, 1, sound)
    assert persistent.attempt(TENANT, tampered_id, 1) is None

    # Damaged batch in batch_dir still produces batch_integrity=False failure report.
    damaged_id = uuid4()
    persistent.run(TENANT, damaged_id, 1, damaged)
    rep = persistent.report(TENANT, damaged_id, 1)
    assert rep is not None
    assert [c.code for c in rep.checks if not c.passed] == ["batch_integrity"]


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


def test_g17_seeded_world_conserves_all_four_side_effect_axes(seeded_approved):
    case, source, world, _uid, _point = seeded_approved
    before_snap = source.side_effect_snapshot()
    before_axes = source.side_effect_counts()
    assert all(before_axes[axis] > 0 for axis in SIDE_EFFECT_AXES), before_axes
    before_effects = effects(case.desk)

    ran = case.act(HANDLER, "run")
    report = ran["attempts"][-1]["report"]
    assert ran["status"] == "verifying" and report["passed"] is True
    assert report["external_effects"] == 0
    checks = {item["code"]: item for item in report["checks"]}
    for axis in SIDE_EFFECT_AXES:
        assert checks[f"side_effects_{axis}"]["passed"] is True
        assert checks[f"side_effects_{axis}"]["actual"] == "0"
    assert source.side_effect_snapshot() == before_snap
    assert source.side_effect_counts() == before_axes
    assert effects(case.desk) == before_effects

    verified = case.act(VERIFIER, "verify", accepted=True)
    assert verified["status"] == "verified"
    assert verified["attempts"][-1]["target_result"] == "target_not_approved"


def test_g17_delivery_same_key_resend_increments_provider_call_count(seeded_approved):
    _case, source, world, _uid, _point = seeded_approved
    channel = world.service("M09", "channel_send")
    c0 = source.side_effect_counts()["delivery"]
    p0 = source.side_effect_snapshot()["delivery"].provider_calls
    out1 = channel.send("email", "fp-probe", "dup-key-probe", "a" * 64)
    c1 = source.side_effect_counts()["delivery"]
    p1 = source.side_effect_snapshot()["delivery"].provider_calls
    out2 = channel.send("email", "fp-probe", "dup-key-probe", "a" * 64)
    c2 = source.side_effect_counts()["delivery"]
    p2 = source.side_effect_snapshot()["delivery"].provider_calls
    assert (out1.outcome, out2.outcome) == ("accepted", "accepted")
    assert (p1 - p0, p2 - p1) == (1, 1)
    assert (c1 - c0, c2 - c1) == (1, 1)


@pytest.mark.parametrize("axis", ["signing_m07", "signing_m02", "payout", "delivery_resend", "entitlement"])
def test_g17_real_provider_calls_and_actions_fail_the_drill_without_mocking_counters(
    seeded_approved, monkeypatch, axis
):
    case, source, world, _uid, _point = seeded_approved
    orig_totals = synthetic_drill._totals
    expected_axis = "signing" if axis.startswith("signing") else ("delivery" if axis == "delivery_resend" else axis)

    def trigger_real_side_effect(snapshot):
        if axis == "signing_m07":
            world.service("M07", "signature_provider").create_session(
                report_version_id="rv-drill-probe",
                bundle_sha256="a" * 64,
                signer_subject_ref="signer-drill-probe",
            )
        elif axis == "signing_m02":
            world.service("M02", "service").signature_provider.create_session(
                str(TENANT), "app-drill-probe", "pkg-drill-probe"
            )
        elif axis == "payout":
            provider = world.service("M14", "refund_provider")
            existing_key = provider.submit_calls[0]
            with pytest.raises(DependencyUnavailableError, match="already submitted"):
                provider.submit(existing_key, Decimal("1.00"), "TWD", "ref-probe")
        elif axis == "delivery_resend":
            channel = world.service("M09", "channel_send")
            existing_key = next(iter(channel._results))
            outcome = channel.send("email", "fp-resend", existing_key, "a" * 64)
            assert outcome.outcome == "accepted"
        elif axis == "entitlement":
            now = utc_now()
            m02 = world.modules["M02"].repository
            def add_decision(state):
                sample = next(iter(state.entitlements.values()))
                decision = EntitlementDecision(
                    id=f"drill-probe-{uuid4()}",
                    tenant_id=sample.tenant_id,
                    contract_id=sample.contract_id,
                    decision="grant",
                    policy_version="SYNTHETIC-PROBE",
                    condition_snapshots={},
                    entitlement_ids=[sample.id],
                    decided_at=now,
                    created_at=now,
                )
                state.entitlement_decisions[(sample.tenant_id, decision.id)] = decision
            m02.atomic(add_decision)
        return orig_totals(snapshot)

    monkeypatch.setattr(synthetic_drill, "_totals", trigger_real_side_effect)
    ran = case.act(HANDLER, "run")
    report = ran["attempts"][-1]["report"]
    assert ran["status"] == "failed"
    assert report["passed"] is False
    assert report["external_effects"] >= 1
    checks = {item["code"]: item for item in report["checks"]}
    assert checks[f"side_effects_{expected_axis}"]["passed"] is False
    assert int(checks[f"side_effects_{expected_axis}"]["actual"]) >= 1
    assert checks["no_external_effect"]["passed"] is False


@pytest.mark.parametrize("axis", list(SIDE_EFFECT_AXES))
def test_g17_in_place_existing_row_mutation_fails_the_drill_without_mocking_counters(
    seeded_approved, monkeypatch, axis
):
    case, source, world, _uid, _point = seeded_approved
    orig_totals = synthetic_drill._totals

    def mutate_existing_row(snapshot):
        if axis == "signing":
            def mutate(state):
                row = next(iter(state.signature_requests.values()))
                row.status = "expired" if row.status != "expired" else "pending"
            world.modules["M07"].repository.atomic(mutate)
        elif axis == "payout":
            def mutate(state):
                row = next(iter(state.refunds.values()))
                row.status = "failed" if row.status != "failed" else "confirmed"
            world.modules["M14"].repository.atomic(mutate)
        elif axis == "delivery":
            def mutate(state):
                row = next(iter(state.deliveries.values()))
                row.status = "failed" if row.status != "failed" else "delivered"
            world.modules["M09"].repository.atomic(mutate)
        elif axis == "entitlement":
            def mutate(state):
                row = next(iter(state.entitlements.values()))
                row.status = "suspended" if row.status != "suspended" else "active"
                row.version += 1
            world.modules["M02"].repository.atomic(mutate)
        return orig_totals(snapshot)

    monkeypatch.setattr(synthetic_drill, "_totals", mutate_existing_row)
    ran = case.act(HANDLER, "run")
    report = ran["attempts"][-1]["report"]
    assert ran["status"] == "failed"
    assert report["passed"] is False
    assert report["external_effects"] >= 1
    checks = {item["code"]: item for item in report["checks"]}
    assert checks[f"side_effects_{axis}"]["passed"] is False
    assert int(checks[f"side_effects_{axis}"]["actual"]) >= 1
    assert checks["no_external_effect"]["passed"] is False
