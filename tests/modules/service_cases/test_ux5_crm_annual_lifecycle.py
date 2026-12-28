"""BUS-20-01. Follow the original S06 receipt through the composed application."""
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import runpy
import sys
from unittest.mock import patch
from uuid import uuid4

import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_seed import sha256_text
from modules.service_cases import plugin
from modules.service_cases.domain import ForbiddenError, NotFoundError, ValidationError, wire_time
from modules.service_cases.fulfillment import INVESTMENT, QualifiedHandler
from modules.service_cases.http import M13Controller
from tests.modules.service_cases.conftest import OTHER_TENANT, WEBHOOK_PROVIDER, WEBHOOK_SECRET, receive_receipt
from tests.modules.service_cases.test_ux5_annual_review import Availability, change, completion
from tests.modules.service_cases.test_ux5_cost_composition import snapshot, staff_context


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
        # A sweep refreshes an open reminder. Once S05 has been dispatched,
        # replaying either signal must leave the completed reminder untouched.
        crm_before = baseline[0]
        dispatched = (s.world.tenant_id, subject["signals"]["S05"]["id"]) in crm_before.source_decisions
        renewal, = [item for item in crm_before.work_items.values() if item.worklist == "renewal"]
        assert renewal.status == ("done" if dispatched else "open")
        expected = {
            key: replace(item, version=item.version + 1) if item is renewal and not dispatched else item
            for key, item in crm_before.work_items.items()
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
        yield s, service, agent, analyst, case, now, assigned.etag, replays


def test_manual_annual_intake_cannot_replace_s06(diagnostic):
    with diagnostic["scenario"]() as (s, subject):
        request, raw = diagnostic["command"](s, subject, "M13", "manual-annual")
        service = s.service("M13", "service")
        agent = staff_context(s.client.app.state.runtime, request["actor"])
        before = effects(s)
        denied = M13Controller(service).handle(
            "create_service_case", agent, raw_body=raw,
            headers={"Idempotency-Key": request["key"]},
        )
        assert denied.status == 409 and denied.body["code"] == "annual_obligation_required"
        assert effects(s) == before


def test_original_authorization_and_replay(original):
    s, service, agent, analyst, case, now, etag, _ = original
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


def delivered_invitation(s, service, agent, case, now, version):
    runtime = s.client.app.state.runtime
    source = s.asset("合成年度回顧安排流程").asset_id
    s.service("M13", "knowledge_base").approve(agent.tenant_id, "kb-v1", source)
    draft = service.draft_service_response(agent, case, {
        "knowledge_version": "kb-v1", "approved_source_refs": [source], "intent": "procedure",
        "requested_tone": "professional", "model_policy_version": "policy-v1",
    }, expected_version=version, idempotency_key="annual-draft").data
    text = service.get_service_response_draft(agent, draft["id"]).data
    common = {
        "draft_content_sha256": sha256_text(text["text"]), "approval_mode": "human_reviewed",
        "template_version": "manual", "publication_reference_ids": [], "valid_until": wire_time(now + timedelta(days=4)),
    }
    approval = service.approve_service_response_draft(staff_context(runtime, "service-agent-2"), draft["id"], {
        **common, "decision": "approve", "policy_version": "policy-v1", "reason_code": "facts_checked",
    }, expected_version=text["version"], idempotency_key="annual-approve").data
    binding = str(uuid4())
    current = service.get_service_case(agent, case).data
    s.service("M13", "channel_bindings").add(agent.tenant_id, binding, current["customer_id"], "email")
    sent = service.send_service_response(agent, case, {
        **common, "draft_id": draft["id"], "approval_id": approval["id"], "channel_binding_id": binding,
        "channel": "email",
    }, expected_version=current["version"], idempotency_key="annual-invite").data
    with patch("workers.tasks.service_cases.tasks.utc_now", return_value=now):
        s.world.tick()
    dispatch = service.get_service_response(agent, sent["id"]).data
    assert dispatch["state"] == "accepted" and dispatch["provider_message_ref"]
    proof = s.asset("合成通路送達回執").asset_id
    s.service("M13", "integration_keys").add(agent.tenant_id, WEBHOOK_PROVIDER, WEBHOOK_SECRET)
    receipt = receive_receipt(
        {"service": service, "clock": service._clock}, staff_context(runtime, "service-messaging-adapter"),
        {"event_id": str(uuid4()), "response_id": sent["id"], "provider_message_ref": dispatch["provider_message_ref"],
         "provider_status": "delivered", "provider_occurred_at": wire_time(now), "provider_receipt_asset_id": proof},
        idempotency_key="annual-receipt",
    )
    assert receipt.data["status"] == "accepted"
    assert service.get_service_response(agent, sent["id"]).data["state"] == "delivered"
    return proof


def test_original_schedule(original):
    s, service, agent, analyst, case, now, etag, replays = original
    first, second = (now + timedelta(days=n) for n in (2, 3))
    service.review_availability = Availability()
    for slot in (first, second):
        service.review_availability.slots.add((agent.tenant_id, case, analyst.actor_id, slot))
    initial = service.get_annual_review(agent, case).data
    sla = service.get_service_case(agent, case).data["first_response_due_at"]

    def schedule():
        return M13Controller(service).handle(
            "update_annual_review", agent, path={"case_id": case},
            body={"action": "scheduled", "appointment_at": wire_time(first)},
            headers={"If-Match": etag, "Idempotency-Key": "annual-slot"},
        )

    baseline = effects(s)
    # An available authority with no matching cycle is distinct from an outage.
    inputs = s.service("M10", "service").source_inputs
    with patch.object(inputs, "lookup", return_value=None) as lookup:
        denied = schedule()
        lookup.assert_called_once_with(*next(iter(baseline[1].annual_review_cases)))
        assert denied.status == 409 and denied.body["code"] == "annual_obligation_missing"
        assert effects(s) == baseline
    with patch.object(s.service("M10", "service"), "source_inputs", None):
        denied = schedule()
        assert denied.status == 503 and denied.body["code"] == "dependency_unavailable"
        assert effects(s) == baseline
    with patch.dict(s.world.modules):
        del s.world.modules["M02"]
        denied = schedule()
        assert denied.status == 503 and denied.body["code"] == "dependency_unavailable"
        assert effects(s) == baseline
    result = schedule()
    assert result.status == 200, result.body
    assert result.body["case_id"] == case and result.body["status"] == "scheduled"
    proof = delivered_invitation(s, service, agent, case, now, result.body["version"])
    version = service.get_annual_review(agent, case).data["version"]
    before = effects(s)
    with pytest.raises(ValidationError, match="unanswered"):
        change(service, agent, case, version, "no_response", notice_id=proof)
    assert effects(s) == before
    service._clock = lambda: now + timedelta(days=1)
    unanswered = change(service, agent, case, version, "no_response", notice_id=proof).data
    assert unanswered["case_state"] == "waiting_customer"
    assert not effects(s)[1].fulfillments and not effects(s)[1].cost_snapshots
    revision = {"appointment_at": wire_time(second), "reason": "改用備選時段"}
    revised = change(service, agent, case, unanswered["version"], "rescheduled", **revision).data
    service._clock = lambda: second
    params = {"expected_version": revised["version"], "idempotency_key": "annual-actual"}
    done = service.record_service_fulfillment(analyst, case, completion(second), **params).data
    finished = service.get_annual_review(analyst, case).data
    assert finished["status"] == "completed"
    for step in (result.body, unanswered, revised, finished):
        for key in ("case_id", "event_id", "obligation_id", "cycle_id", "initial_due_at", "contract_service_id"):
            assert step[key] == initial[key]
    history = finished["history"]
    assert [h["action"] for h in history] == ["scheduled", "no_response", "rescheduled", "completed"]
    assert [h["appointment_at"] for h in history] == [wire_time(first)] * 2 + [wire_time(second)] * 2
    assert history[1]["notice_id"] == proof and history[2]["reason"] == revision["reason"]
    assert history[-1]["fulfillment_id"] == done["id"]
    assert service.get_service_case(agent, case).data["first_response_due_at"] == sla
    reader = replace(staff_context(s.client.app.state.runtime, "service-supervisor"),
                     scopes=frozenset({"service_cost:read"}))
    missing = service.get_service_costs(reader, case).data
    assert missing["status"] == "unknown" and missing["total"] is None and missing["revision"] is None
    assert not effects(s)[1].cost_snapshots
    record, = effects(s)[1].fulfillments.values()
    assert record.id == done["id"] and record.minutes_spent == 30
    service.finance_costs.register(snapshot(record))
    cost = service.get_service_costs(reader, case).data
    assert cost["status"] == "actual" and cost["total"] == "77.51"
    assert cost["items"][0]["fulfillment_id"] == done["id"]
    assert cost["items"][0]["contract_id"] == initial["contract_id"]
    s.world.tick()  # Relay the original completion before measuring HTTP replay effects.
    final = effects(s)
    state = final[1]
    assert len(state.cases) == len(state.annual_review_cases) == len(state.fulfillments) == len(state.cost_snapshots) == 1
    assert sum(e.event_type == "support.service_fulfilled" for e in state.outbox.values()) == 1
    assert final[0].opportunities == baseline[0].opportunities
    assert final[0].source_assignments == baseline[0].source_assignments
    assert final[0].conversions == baseline[0].conversions
    assert final[2:] == baseline[2:]
    assert schedule().body == result.body
    assert change(service, agent, case, version, "no_response", notice_id=proof).idempotency_replayed
    assert change(service, agent, case, unanswered["version"], "rescheduled", **revision).idempotency_replayed
    replay = service.record_service_fulfillment(analyst, case, completion(second), **params)
    assert replay.idempotency_replayed and replay.data == done
    assert service.get_service_costs(reader, case).data == cost
    assert effects(s) == final
    for repeat in replays:
        repeat()


@pytest.mark.parametrize("synthetic,explicit", [(False, False), (False, True), (True, True)])
def test_registration_preserves_source_boundary(synthetic, explicit):
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test", synthetic_providers=synthetic), discover_modules=False,
    )
    supplied = object() if explicit else None
    runtime.annual_review_source = supplied
    with patch.object(plugin, "create_fastapi_router", wraps=plugin.create_fastapi_router) as router:
        plugin.register(runtime)
    assert router.call_args.args[0].annual_review_source is supplied
