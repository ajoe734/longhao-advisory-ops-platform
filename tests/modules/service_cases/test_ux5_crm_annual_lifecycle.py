"""BUS-20-01. Follow the original S06 receipt through the composed application."""
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

import pytest

from modules.service_cases.domain import ForbiddenError, NotFoundError, wire_time
from modules.service_cases.fulfillment import INVESTMENT, QualifiedHandler
from modules.service_cases.http import M13Controller
from tests.modules.service_cases.conftest import OTHER_TENANT
from tests.modules.service_cases.test_ux5_annual_review import Availability, completion
from tests.modules.service_cases.test_ux5_cost_composition import staff_context


@pytest.fixture(scope="module")
def diagnostic():
    # The standalone diagnostic prepends its import roots. Keep collection isolated.
    path = Path(__file__).resolve().parents[2] / "diagnostics/ux5-opportunity-source-order.py"
    with patch.object(sys, "path", sys.path.copy()):
        return runpy.run_path(str(path))


def effects(s):
    assert not s.world.failures and not s.world.status()["pending_retries"]
    crm, service, commission, finance = (
        s.world.modules[module].repository.snapshot() for module in ("M10", "M13", "M12", "M14")
    )
    # Reads and rejected commands may append audit records.
    return (
        replace(crm, audit_events=[]), replace(service, audit_events=[]),
        replace(commission, audit_events=[]), finance,
    )


def generate(diagnostic, s, subject, source):
    request, raw = diagnostic["command"](s, subject, source, f"annual-{source}")
    headers = {
        "Authorization": diagnostic["PERSONAS_BY_KEY"][request["actor"]].authorization,
        "Idempotency-Key": request["key"], "If-Match": request["if_match"],
        "Content-Type": "application/json",
    }

    def post(replay):
        result = s.client.post(request["path"], content=raw, headers=headers)
        assert result.status_code == 201, result.text
        assert result.headers["Idempotency-Replayed"] == str(replay).lower()
        assert result.headers["ETag"] == request["if_match"]
        return result.json()

    before = diagnostic["readback"](s, subject)
    crm, service, commission, finance = effects(s)
    receipt = post(False)
    after = diagnostic["readback"](s, subject)
    delta = {k: v - before["counts"][k] for k, v in after["counts"].items()}
    assert not diagnostic["check_effects"](request, receipt, before, after, delta)
    assert not diagnostic["check_subject"](subject, after)
    current, cases, *financial = effects(s)
    assert financial == [commission, finance]
    assert current.conversions == crm.conversions == {}
    assert current.ownership == crm.ownership
    if source == "S05":
        assert cases == service
        assert len(current.source_assignments) == len(crm.source_assignments) + 1
    else:
        assert current.opportunities == crm.opportunities
        assert current.source_assignments == crm.source_assignments
        assert current.marketing_attributions == crm.marketing_attributions
        assert len(cases.cases) == len(cases.annual_review_cases) == 1
        assert not cases.fulfillments and not cases.cost_snapshots

    def replay():
        baseline = effects(s)
        # POST middleware runs one worklist sweep. Only the existing renewal
        # version advances at this frozen instant (M10 _upsert_work_item).
        expected = {
            key: replace(item, version=item.version + 1) if item.worklist == "renewal" else item
            for key, item in baseline[0].work_items.items()
        }
        baseline = (replace(baseline[0], work_items=expected), *baseline[1:])
        assert post(True) == receipt
        assert effects(s) == baseline

    replay()
    return replay


@pytest.fixture(params=[("S05", "S06"), ("S06", "S05")], ids=["renewal-first", "review-first"])
def original(diagnostic, request):
    with diagnostic["scenario"]() as (s, subject):
        now = datetime.fromisoformat(subject["as_of"])
        service = s.service("M13", "service")
        service._clock = lambda: now
        replays = [generate(diagnostic, s, subject, source) for source in request.param]
        crm, cases, *original_financial = effects(s)
        tenant = s.world.tenant_id
        signal = subject["signals"]["S06"]
        decision = crm.source_decisions[tenant, signal["id"]]
        assert decision.reason == "annual_review_received"
        receipt = decision.annual_receipt
        case = receipt["case_id"]
        assert receipt["event_id"] == signal["id"]
        assert datetime.fromisoformat(receipt["initial_due_at"]) == datetime.fromisoformat(signal["occurred_at"])
        assert cases.annual_review_cases == {
            (tenant, subject["contract_id"], receipt["obligation_id"], receipt["cycle_id"]): case
        }
        assert (tenant, case) in crm.support_cases
        agent = staff_context(s.client.app.state.runtime, "service-agent")
        review = service.get_annual_review(agent, case).data
        assert receipt.items() <= review.items()
        assert review["contract_service_id"] == subject["contract_service_id"]
        assert review["status"] == "pending" and not review["history"]

        analyst = staff_context(s.client.app.state.runtime, "analyst-signer")
        # The default synthetic qualification expires before this contract's annual window.
        service.qualifications.register(tenant, QualifiedHandler(
            analyst.actor_id, "合成顧問", INVESTMENT, "annual-test", now + timedelta(days=5),
        ))
        assigned = s.call("service-agent", "POST", f"/service-cases/{case}/escalations", {
            "target_queue": "analyst", "target_actor_id": analyst.actor_id, "reason_code": "annual_review",
            "due_at": wire_time(now + timedelta(days=3)),
            "minimum_necessary_context_asset_id": s.asset("合成年度回顧交接").asset_id,
        }, etag=f'"{receipt["version"]}"')
        updated, state, *financial = effects(s)
        assert updated.opportunities == crm.opportunities and updated.source_assignments == crm.source_assignments
        assert updated.conversions == crm.conversions
        assert updated.ownership == crm.ownership
        assert updated.source_decisions == crm.source_decisions
        assert updated.source_signal_receipts == crm.source_signal_receipts
        assert financial == original_financial
        assert state.annual_review_cases == cases.annual_review_cases and len(state.cases) == 1
        assert not state.fulfillments and not state.cost_snapshots
        current = service.get_annual_review(analyst, case).data
        assert current["assignee_id"] == analyst.actor_id and current["version"] == receipt["version"] + 1
        assert current["initial_due_at"] == receipt["initial_due_at"]
        for replay in replays:
            replay()
        yield s, service, agent, analyst, case, now, assigned.etag


def test_original_authorization_and_replay(original):
    s, service, agent, analyst, case, now, etag = original
    version = int(etag.strip('"'))
    baseline = effects(s)
    with pytest.raises(NotFoundError):
        service.get_annual_review(replace(agent, tenant_id=OTHER_TENANT), case)
    assert effects(s) == baseline
    for actor, error in (
        (replace(agent, tenant_id=OTHER_TENANT), NotFoundError),
        (replace(agent, roles=frozenset({"sales_supervisor"})), ForbiddenError),
    ):
        with pytest.raises(error):
            service.update_annual_review(
                actor, case, {"action": "scheduled", "appointment_at": wire_time(now + timedelta(days=2))},
                expected_version=version, idempotency_key="unauthorized-slot",
            )
        assert effects(s) == baseline
    service.qualifications.register(agent.tenant_id, QualifiedHandler(
        analyst.actor_id, "已撤權", INVESTMENT, "expired", now,
    ))
    with pytest.raises(ForbiddenError):
        service.record_service_fulfillment(
            analyst, case, completion(now), expected_version=version, idempotency_key="revoked-work",
        )
    assert effects(s) == baseline


class MissingAnnualAuthority(AssertionError):
    """The composed M13 cannot revalidate the original S06 obligation."""


@pytest.mark.xfail(
    strict=True, raises=MissingAnnualAuthority,
    reason="BUS-20-01: S06 attaches authority only to its intake copy of M13",
)
def test_original_schedule(original):
    s, service, agent, analyst, case, now, etag = original
    slot = now + timedelta(days=2)
    service.review_availability = Availability()
    service.review_availability.slots.add((agent.tenant_id, case, analyst.actor_id, slot))
    baseline = effects(s)
    result = M13Controller(service).handle(
        "update_annual_review", agent, path={"case_id": case},
        body={"action": "scheduled", "appointment_at": wire_time(slot)},
        headers={"If-Match": etag, "Idempotency-Key": "annual-slot"},
    )
    if result.status != 200:
        assert effects(s) == baseline
    if result.status == 503 and result.body["detail"] == "annual review authority is unavailable":
        assert result.body["code"] == "dependency_unavailable"
        assert service.annual_review_source is None and service.service_evidence is not None
        raise MissingAnnualAuthority(f"update_annual_review returned 503: {result.body['detail']}")
    assert result.status == 200, result.body
    assert result.body["case_id"] == case and result.body["status"] == "scheduled"
