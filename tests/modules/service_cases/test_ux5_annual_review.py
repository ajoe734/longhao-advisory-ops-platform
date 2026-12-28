"""BUS-20-01 / UC-14-A. Synthetic M02 facts, real M13 commands and receipts."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest

from modules.service_cases.annual_review import AnnualReviewObligation
from modules.service_cases.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, ForbiddenError, NotFoundError,
    PreconditionRequiredError, StaleVersionError, ValidationError, wire_time,
)
from modules.service_cases.fulfillment import INVESTMENT, ContractServiceReference, QualifiedHandler
from modules.service_cases.http import M13Controller
from modules.service_cases.service import ServiceCaseService
from modules.service_cases.synthetic_costs import SyntheticFinanceCosts
from modules.service_cases.synthetic_fulfillment import FakeServiceQualifications
from tests.modules.service_cases.conftest import (
    CONTEXT_EVIDENCE, CUSTOMER_ID, INTERACTION_CONTENT_ASSET, NOTICE_EVIDENCE, NOW, OTHER_TENANT,
    RECEIPT_EVIDENCE, TENANT, case_body, customer_context, log_outbound_notice,
)
from tests.modules.service_cases.test_ux5_closure_evidence import _reported
from tests.modules.service_cases.test_ux5_cost_composition import snapshot
from tests.modules.service_cases.test_ux5_service_costs import Contracts


class Obligations:
    is_fake = True

    def __init__(self):
        self.rows = {}

    def lookup(self, tenant_id, contract_id, obligation_id, cycle_id):
        return self.rows.get((tenant_id, contract_id, obligation_id, cycle_id))


def manual(contract_id, line_id):
    return case_body(category="contract", service_origin="annual_review", contract_id=contract_id,
                     contract_service_id=line_id, subject="合成年度回顧")


def test_active_service_is_not_an_annual_obligation(m13, agent):
    service = m13["service"]
    service.annual_review_source = Obligations()
    service.service_evidence = Contracts()
    contract, line = str(uuid4()), str(uuid4())
    service.service_evidence.services[TENANT, CUSTOMER_ID, contract, line] = ContractServiceReference(line, str(uuid4()))
    controller = M13Controller(service)
    attempts = [
        controller.handle("create_service_case", agent, body=manual(contract, line),
                          headers={"Idempotency-Key": key})
        for key in ("manual-one", "manual-two")
    ]
    state = service.repository.snapshot()
    assert ([r.status for r in attempts], len(state.cases), len(state.outbox)) == ([409, 409], 0, 0)
    assert not state.idempotency and not state.jobs


def test_legacy_manual_control_with_new_key_does_not_duplicate(m13, agent):
    service = m13["service"]
    service.service_evidence = Contracts()
    contract, line = str(uuid4()), str(uuid4())
    service.service_evidence.services[TENANT, CUSTOMER_ID, contract, line] = ContractServiceReference(line, str(uuid4()))
    first, second = [
        service.create_service_case(agent, manual(contract, line), idempotency_key=key)
        for key in ("control-one", "control-two")
    ]
    state = service.repository.snapshot()
    assert (len(state.cases), len(state.sla_events), len(state.outbox)) == (1, 1, 1)
    assert first.data["id"] == second.data["id"]


def test_unclassified_historical_intake_cannot_be_silently_adopted(source, agent):
    service, fact = source
    authority = service.annual_review_source
    service.annual_review_source = None
    original = service.create_service_case(
        agent, manual(fact.contract_id, fact.contract_service_id), idempotency_key="legacy-case",
    )
    before = service.repository.snapshot()
    service.annual_review_source = authority
    with pytest.raises(ConflictError) as error:
        receive(service, relay(), event(fact))
    assert error.value.code == "annual_review_unclassified"
    after = service.repository.snapshot()
    assert after == replace(before, audit_events=after.audit_events)
    with pytest.raises(NotFoundError):
        service.get_annual_review(agent, original.data["id"])


def new_fact(tenant=TENANT, customer=CUSTOMER_ID):
    return AnnualReviewObligation(
        tenant, str(uuid4()), str(uuid4()), str(uuid4()), 3, customer,
        str(uuid4()), str(uuid4()), NOW - timedelta(days=300), NOW + timedelta(days=30), NOW - timedelta(days=1),
    )


def register(service, fact):
    service.annual_review_source.rows[fact.key] = fact
    service.service_evidence.services[fact.tenant_id, fact.customer_id, fact.contract_id, fact.contract_service_id] = (
        ContractServiceReference(fact.contract_service_id, fact.entitlement_id)
    )


def event(fact):
    return {"contract_id": fact.contract_id, "obligation_id": fact.obligation_id, "cycle_id": fact.cycle_id,
            "due_at": wire_time(fact.due_at), "event_id": str(uuid4())}


def relay(tenant=TENANT):
    return ActorContext(tenant, str(uuid4()), frozenset(), frozenset({"annual_review:ingest"}), principal_type="service")


def receive(service, caller, body, key="review-origin", version=3):
    return service.receive_annual_review_due(caller, body, idempotency_key=key, expected_version=version)


@pytest.fixture
def source(m13):
    service = m13["service"]
    service.annual_review_source = Obligations()
    service.service_evidence = Contracts()
    fact = new_fact()
    register(service, fact)
    return service, fact


def test_event_identity_and_business_identity_are_separate(source, agent):
    service, fact = source
    caller, body = relay(), event(fact)
    first = receive(service, caller, body)
    assert first.status == 201 and not first.idempotency_replayed
    original = service.repository.snapshot()
    replay = receive(service, caller, body)
    assert replay.idempotency_replayed and replay.data == first.data and replay.etag == first.etag
    assert service.repository.snapshot() == original
    with pytest.raises(ConflictError, match="Idempotency-Key"):
        receive(service, caller, event(fact))
    with pytest.raises(ConflictError, match="event identity"):
        receive(service, relay(), dict(body, contract_id=str(uuid4())))
    with pytest.raises(ForbiddenError):
        receive(service, replace(caller, scopes=frozenset()), body)
    for actor in (agent, customer_context(), replace(caller, principal_type="staff")):
        with pytest.raises(ForbiddenError):
            receive(service, actor, body)
    second = receive(service, relay(), body)
    third = receive(service, caller, event(fact), "second-event")
    assert second.status == third.status == 200
    case_id = first.data["case_id"]
    assert case_id == second.data["case_id"] == third.data["case_id"]
    assert set(first.data) == {"case_id", "event_id", "obligation_id", "cycle_id", "source_version", "initial_due_at", "version"}
    case = service.get_service_case(agent, case_id).data
    assert case["service_origin"] == "annual_review" and case["linked_contract_id"] == fact.contract_id
    assert case["contract_service_id"] == fact.contract_service_id and case["customer_id"] == CUSTOMER_ID
    assert service.list_service_cases(agent, work_queue="advisory").data["items"][0]["id"] == case_id
    view = service.get_annual_review(agent, case_id).data
    assert view["status"] == "pending" and view["event_id"] == body["event_id"]
    assert view["initial_due_at"] == body["due_at"] and not view["history"]
    state = service.repository.snapshot()
    assert len(state.idempotency) == 3 and len(state.inbox) == 2
    assert len(state.cases) == len(state.sla_events) == len(state.annual_review_cases) == 1
    opened, = state.outbox.values()
    assert opened.event_type == "support.case_opened" and opened.causation_id == body["event_id"]
    assert not state.jobs and not state.fulfillments and not state.response_dispatches
    assert [a.aggregate_id for a in state.audit_events
            if a.action == "m13.receive_annual_review_due" and a.result == "succeeded"] == [case_id] * 3


def test_concurrent_relays_and_distinct_contracts_cycles_tenants(source, agent):
    service, fact = source
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: receive(service, relay(), event(fact)), range(8)))
    assert sum(r.status == 201 for r in responses) == 1
    ids = {r.data["case_id"] for r in responses}
    assert len(ids) == 1
    for other in (
        replace(fact, contract_id=str(uuid4()), contract_service_id=str(uuid4()), entitlement_id=str(uuid4())),
        replace(fact, cycle_id=str(uuid4())), replace(fact, obligation_id=str(uuid4())), replace(fact, tenant_id=OTHER_TENANT),
    ):
        register(service, other)
        result = receive(service, relay(other.tenant_id), event(other))
        assert result.status == 201
        ids.add(result.data["case_id"])
    state = service.repository.snapshot()
    assert len(ids) == len(state.cases) == len(state.outbox) == 5
    with pytest.raises(NotFoundError):
        service.get_annual_review(agent, result.data["case_id"])
    assert service.list_service_cases(agent).data["total_estimate"] == 4


def test_untrusted_or_missing_evidence_and_version_cannot_open(source):
    service, fact = source
    caller, body = relay(), event(fact)
    for version, error in ((None, PreconditionRequiredError), (True, ValidationError), (2, StaleVersionError)):
        with pytest.raises(error):
            receive(service, caller, body, version=version)
    for field in ("tenant_id", "customer_id", "offer", "assignee_id", "entitlement_id"):
        with pytest.raises(ValidationError):
            receive(service, caller, {**body, field: str(uuid4())})
    with pytest.raises(ConflictError) as missing:
        receive(service, relay(OTHER_TENANT), body)
    assert missing.value.code == "annual_obligation_missing"
    for change in (dict(tenant_id=OTHER_TENANT), dict(contract_id=str(uuid4())), dict(customer_id=str(uuid4())),
                   dict(contract_service_id=str(uuid4())), dict(entitlement_id=str(uuid4())), dict(version=True),
                   dict(obligation_id=str(uuid4())), dict(cycle_id=str(uuid4()))):
        service.annual_review_source.rows[fact.key] = replace(fact, **change)
        with pytest.raises(ConflictError):
            receive(service, caller, body)
    service.annual_review_source = None
    with pytest.raises(DependencyUnavailableError):
        receive(service, caller, body)
    state = service.repository.snapshot()
    assert not (state.cases or state.outbox or state.idempotency or state.inbox or state.annual_review_cases)


def test_clarify_dates_and_recover_the_original_command(source):
    service, fact = source
    caller, body = relay(), event(fact)
    authority = service.annual_review_source
    for wrong, code in (
        (None, "annual_obligation_missing"),
        (replace(fact, valid_from=NOW), "annual_dates_require_clarification"),
        (replace(fact, valid_until=fact.due_at), "annual_dates_require_clarification"),
        (replace(fact, due_at=NOW), "annual_dates_require_clarification"),
        (replace(fact, due_at=NOW + timedelta(days=1)), "annual_review_not_due"),
        (replace(fact, valid_until=NOW), "contract_service_unavailable"),
    ):
        authority.rows[fact.key] = wrong
        with pytest.raises(ConflictError) as error:
            receive(service, caller, body)
        assert error.value.code == code
    state = service.repository.snapshot()
    assert not state.cases and not state.idempotency and not state.outbox and not state.inbox
    authority.rows[fact.key] = fact
    first = receive(service, caller, body)
    assert first.status == 201
    changed = replace(fact, due_at=NOW)
    authority.rows[fact.key] = changed
    with pytest.raises(ConflictError) as error:
        receive(service, relay(), event(changed))
    assert error.value.code == "annual_obligation_changed"
    assert receive(service, caller, body).data == first.data
    assert len(service.repository.snapshot().outbox) == 1


def test_rollback_includes_case_index_inbox_and_receipt(source, monkeypatch):
    service, fact = source
    caller, body = relay(), event(fact)
    before = service.repository.snapshot()
    audit = service._audit

    def abort(state, *args):
        audit(state, *args)
        assert state.inbox and state.outbox and state.cases and state.annual_review_cases
        raise RuntimeError("synthetic audit fault")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_audit", abort)
        with pytest.raises(RuntimeError, match="synthetic audit fault"):
            receive(service, caller, body)
    assert service.repository.snapshot() == before
    assert receive(service, caller, body).status == 201


def test_authority_timeout_recovery_and_receipt_with_revoked_scope(source, monkeypatch):
    service, fact = source
    caller, body = relay(), event(fact)
    controller = M13Controller(service)
    headers = {"If-Match": '"3"', "Idempotency-Key": "original-unknown"}

    def submit(actor):
        return controller.handle("receive_annual_review_due", actor, raw_body=json.dumps(body).encode(), headers=headers)

    def unavailable(*_):
        raise TimeoutError()

    with monkeypatch.context() as patch:
        patch.setattr(service.annual_review_source, "lookup", unavailable)
        failure = submit(caller)
        assert failure.status == 503 and failure.body["retryable"]
        assert not service.repository.snapshot().cases
    first = submit(caller)
    assert first.status == 201
    before = service.repository.snapshot()
    monkeypatch.setattr(service.annual_review_source, "lookup", unavailable)
    denied = submit(replace(caller, scopes=frozenset()))
    assert denied.status == 403 and denied.body["code"] == "forbidden"
    after_denied = service.repository.snapshot()
    rejected = after_denied.audit_events[-1]
    assert rejected.action == "m13.receive_annual_review_due"
    assert rejected.actor_id == caller.actor_id
    assert rejected.aggregate_type == "service_case" and rejected.aggregate_id is None
    assert rejected.result == "rejected" and rejected.reason_code == "forbidden"
    assert after_denied == replace(before, audit_events=[*before.audit_events, rejected])
    replay = submit(caller)
    assert replay.body == first.body and replay.headers["Idempotency-Replayed"] == "true"
    assert service.repository.snapshot() == after_denied


class Availability:
    is_fake = True

    def __init__(self):
        self.slots = set()

    def available(self, tenant_id, case_id, assignee_id, at):
        return (tenant_id, case_id, assignee_id, at) in self.slots

    def open_slots(self, tenant_id, case_id, assignee_id, start, until):
        return tuple(at for tenant, case, actor, at in self.slots
                     if (tenant, case, actor) == (tenant_id, case_id, assignee_id) and start < at < until)


def handoff(service, agent, case_id, analyst):
    return service.escalate_service_case(agent, case_id, {
        "target_queue": "analyst", "target_actor_id": analyst.actor_id, "reason_code": "annual_review",
        "due_at": wire_time(NOW + timedelta(days=1)), "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=1, idempotency_key="review-handoff")


def change(service, actor, case, version, action, **fields):
    return service.update_annual_review(
        actor, case, {"action": action, **fields}, expected_version=version,
        idempotency_key=f"review-{action}-{version}",
    )


def completion(at):
    return {"occurred_at": wire_time(at), "minutes_spent": 30, "outcome": "review_completed",
            "outcome_summary": "合成年度回顧完成，沒有新交易需求。"}


def analyst_context():
    return ActorContext(TENANT, str(uuid4()), frozenset({"analyst"}))


@pytest.fixture
def assigned(source, agent):
    service, fact = source
    caller, body = relay(), event(fact)
    case = receive(service, caller, body).data["case_id"]
    analyst = analyst_context()
    service.qualifications = FakeServiceQualifications()
    service.qualifications.register(TENANT, QualifiedHandler(
        analyst.actor_id, "合成顧問", INVESTMENT, "synthetic-credential", NOW + timedelta(days=4),
    ))
    service.review_availability = Availability()
    for hour in (1, 2):
        service.review_availability.slots.add((TENANT, case, analyst.actor_id, NOW + timedelta(hours=hour)))
    assert handoff(service, agent, case, analyst).data["version"] == 2
    return service, fact, caller, body, case, analyst


def test_unanswered_reschedule_completion_and_cost_use_one_original(
    m13, assigned, agent, agent_two, messaging_adapter, supervisor,
):
    service, fact, caller, body, case, analyst = assigned
    first_due = service.get_service_case(agent, case).data["first_response_due_at"]
    first, second = (wire_time(NOW + timedelta(hours=h)) for h in (1, 2))
    scheduled = change(service, agent, case, 2, "scheduled", appointment_at=first)
    assert scheduled.data["assignee_id"] == analyst.actor_id
    with pytest.raises(ValidationError, match="unanswered"):
        change(service, agent, case, 3, "no_response", notice_id=RECEIPT_EVIDENCE)
    # The fake channel records an actual attempt and matching, delivered receipt.
    current, _ = _reported(m13, agent, agent_two, messaging_adapter, service.get_service_case(agent, case).data, "invite")
    service.no_response_after = timedelta(minutes=5)
    with pytest.raises(ValidationError, match="unanswered"):
        change(service, agent, case, current["version"], "no_response", notice_id=RECEIPT_EVIDENCE)
    m13["clock"].advance(300)
    unanswered = change(service, agent, case, current["version"], "no_response", notice_id=RECEIPT_EVIDENCE)
    assert unanswered.data["case_state"] == "waiting_customer"
    assert not service.list_service_fulfillments(agent, case).data["items"]
    assert "resolve_service_case" not in service.get_service_case(analyst, case).data["allowed_actions"]
    with pytest.raises(ConflictError, match="pending"):
        service.resolve_service_case(analyst, case, {
            "resolution_code": "fixed", "resolution_summary": "未完成", "customer_notice_evidence_id": RECEIPT_EVIDENCE,
        }, expected_version=unanswered.data["version"], idempotency_key="premature-resolution")
    version = unanswered.data["version"]
    with pytest.raises(ValidationError):
        change(service, agent, case, version, "rescheduled", appointment_at=second, reason=" ")
    revised = change(service, agent, case, version, "rescheduled", appointment_at=second, reason="改用備選時段")
    repeated = change(service, agent, case, version, "rescheduled", appointment_at=second, reason="改用備選時段")
    assert repeated.idempotency_replayed and repeated.data == revised.data
    with pytest.raises(ConflictError, match="already used"):
        change(service, agent, case, revised.data["version"], "no_response", notice_id=RECEIPT_EVIDENCE)
    assert receive(service, caller, body).idempotency_replayed
    assert receive(service, relay(), event(fact)).data["case_id"] == case
    assert service.get_annual_review(analyst, case).data == revised.data
    m13["clock"].advance(6900)
    work = completion(m13["clock"]())
    params = {"expected_version": revised.data["version"], "idempotency_key": "review-actual"}
    with pytest.raises(ForbiddenError):
        service.record_service_fulfillment(agent, case, work, **params)
    done = service.record_service_fulfillment(analyst, case, work, **params)
    replay = service.record_service_fulfillment(analyst, case, work, **params)
    assert replay.idempotency_replayed and replay.data == done.data
    finished = service.get_annual_review(agent, case).data
    with pytest.raises(ConflictError):
        service.resolve_service_case(analyst, case, {
            "resolution_code": "fixed", "resolution_summary": "不能重用先前邀約通知",
            "customer_notice_evidence_id": RECEIPT_EVIDENCE,
        }, expected_version=finished["version"], idempotency_key="reuse-earlier-notice")
    assert finished["initial_due_at"] == body["due_at"] and finished["status"] == "completed"
    assert [h["action"] for h in finished["history"]] == ["scheduled", "no_response", "rescheduled", "completed"]
    assert [h["appointment_at"] for h in finished["history"]] == [first, first, second, second]
    assert finished["history"][1]["notice_id"] == RECEIPT_EVIDENCE
    assert finished["history"][2]["reason"] == "改用備選時段"
    assert finished["history"][-1]["fulfillment_id"] == done.data["id"]
    assert service.get_service_case(agent, case).data["first_response_due_at"] == first_due
    with pytest.raises(ConflictError):
        service.record_service_fulfillment(analyst, case, work, expected_version=finished["version"],
                                           idempotency_key="review-extra")
    with pytest.raises(ConflictError):
        change(service, agent, case, finished["version"], "rescheduled", appointment_at=second, reason="重送")
    service.finance_costs = SyntheticFinanceCosts(environment="test")
    reader = replace(supervisor, scopes=frozenset({"service_cost:read"}))
    assert service.get_service_costs(reader, case).data["status"] == "unknown"
    record, = service.repository.snapshot().fulfillments.values()
    service.finance_costs.register(snapshot(record))
    cost = service.get_service_costs(reader, case).data
    assert cost["status"] == "actual" and cost["total"] == "77.51"
    assert cost["items"][0]["fulfillment_id"] == done.data["id"]
    assert cost["items"][0]["contract_id"] == fact.contract_id
    state = service.repository.snapshot()
    assert len(state.cases) == len(state.annual_review_cases) == len(state.fulfillments) == len(state.cost_snapshots) == 1
    assert sum(e.event_type == "support.service_fulfilled" for e in state.outbox.values()) == 1
    assert len(state.response_dispatches) == len(state.response_receipts) == 1
    assert not state.jobs and not state.case_resolutions


def test_slot_authorization_capacity_and_revocation(assigned, agent, supervisor):
    service, fact, _, _, case, analyst = assigned
    slot = wire_time(NOW + timedelta(hours=1))
    with pytest.raises(StaleVersionError):
        change(service, agent, case, 1, "scheduled", appointment_at=slot)
    for actor in (analyst, customer_context(), relay(), replace(agent, roles=frozenset({"sales_supervisor"}))):
        with pytest.raises(ForbiddenError):
            change(service, actor, case, 2, "scheduled", appointment_at=slot)
    for actor in (replace(agent, tenant_id=OTHER_TENANT), analyst_context()):
        with pytest.raises(NotFoundError):
            service.get_annual_review(actor, case)
    with pytest.raises(ForbiddenError):
        change(service, supervisor, case, 2, "scheduled", appointment_at=wire_time(NOW + timedelta(days=5)))
    with pytest.raises(ConflictError, match="slot unavailable"):
        change(service, supervisor, case, 2, "scheduled", appointment_at=wire_time(NOW + timedelta(hours=3)))
    with pytest.raises(ValidationError):
        change(service, agent, case, 2, "scheduled", appointment_at=slot, due_at=slot)
    service.annual_review_source.rows.clear()
    with pytest.raises(ConflictError, match="no annual obligation"):
        change(service, supervisor, case, 2, "scheduled", appointment_at=slot)
    register(service, fact)
    assert change(service, supervisor, case, 2, "scheduled", appointment_at=slot).status == 200
    with pytest.raises(ConflictError, match="appointment"):
        service.record_service_fulfillment(analyst, case, completion(NOW), expected_version=3, idempotency_key="premature")
    service.qualifications.register(TENANT, QualifiedHandler(analyst.actor_id, "資格失效", INVESTMENT, "expired", NOW))
    with pytest.raises(ForbiddenError):
        service.record_service_fulfillment(analyst, case, completion(NOW), expected_version=3, idempotency_key="revoked-key")
    assert not service.repository.snapshot().fulfillments


def test_explicit_decline_reopen_and_new_service_instance(assigned, m13, agent):
    service, fact, caller, body, case, analyst = assigned
    reply = service.add_case_interaction(agent, case, {
        "channel": "web", "direction": "inbound", "occurred_at": wire_time(NOW),
        "content_asset_id": INTERACTION_CONTENT_ASSET, "summary": "合成客戶明確拒絕",
    }, expected_version=2, idempotency_key="customer-reply")
    service.contact_evidence.attest(TENANT, case, reply.data["id"], INTERACTION_CONTENT_ASSET, "customer_rejected")
    version = log_outbound_notice(m13, agent, case, 3, "declined")
    closed = service.resolve_service_case(analyst, case, {
        "resolution_code": "customer_rejected", "resolution_summary": "合成拒絕",
        "customer_notice_evidence_id": NOTICE_EVIDENCE,
    }, expected_version=version, idempotency_key="record-decline")
    assert service.get_annual_review(agent, case).data["status"] == "declined"
    other = ServiceCaseService(
        service.repository, m13["assets"], m13["knowledge_base"], m13["channel_bindings"], m13["suppression"],
        m13["assistant"], m13["integration_keys"], service_evidence=service.service_evidence,
        annual_review_source=service.annual_review_source, review_availability=service.review_availability,
        qualifications=service.qualifications, clock=m13["clock"],
    )
    assert receive(other, caller, body).idempotency_replayed
    assert receive(other, relay(), event(fact)).data["case_id"] == case
    assert other.get_service_case(agent, case).data["state"] == "resolved"
    reopened = other.reopen_service_case(agent, case, {"reason_code": "customer_reconsidered", "note": "客戶再次同意安排"},
                                         expected_version=closed.data["version"], idempotency_key="review-reopen")
    again = change(other, agent, case, reopened.data["version"], "rescheduled",
                   appointment_at=wire_time(NOW + timedelta(hours=2)), reason="客戶更新意願")
    assert [step["action"] for step in again.data["history"]] == ["declined", "rescheduled"]
    state = service.repository.snapshot()
    assert len(state.cases) == len(state.case_resolutions) == 1 and not state.fulfillments


def test_composed_m13_without_sales_inputs_and_zero_sales_effects(monkeypatch):
    from datetime import datetime

    from fastapi.testclient import TestClient
    from longhao_platform import synthetic_seed as seed
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_world import existing_world
    from modules.service_cases.domain import utc_now
    from tests.modules.service_cases.test_ux5_cost_composition import staff_context

    monkeypatch.setenv("LONGHAO_M10_STATE_PATH", "")
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    runtime.annual_review_source = Obligations()
    runtime.review_availability = Availability()
    runtime.discover_modules()
    world = existing_world(runtime)
    with TestClient(create_app(runtime)) as client:
        s = seed.Seeder(client, world)
        monkeypatch.setattr(seed, "SERVICE_CODE", "STANDARD_ADVISORY")
        profile = seed.onboard_customer(s, seed.seed_configuration(s), "member-a", "合成回顧會員", "+886900000101")
        customer, tenant = profile["customer_id"], world.tenant_id
        entitlement, = s.call("contract-operator", "GET", f"/customers/{customer}/entitlements").body["items"]
        assert entitlement["state"] == "active" and entitlement["contract_id"] == profile["contract_id"]
        fact = replace(new_fact(tenant, customer), contract_id=profile["contract_id"],
                       contract_service_id=profile["contract_service_id"], entitlement_id=entitlement["id"],
                       valid_from=datetime.fromisoformat(entitlement["valid_from"]),
                       valid_until=datetime.fromisoformat(entitlement["valid_until"]), due_at=utc_now())
        service = s.service("M13", "service")
        agent = staff_context(runtime, "service-agent")
        controller = M13Controller(service)
        sales = s.service("M10", "service")
        sales.source_inputs = None  # No offer or assignment roster.
        before = sales.repository.snapshot()
        financial = {module: world.modules[module].repository.snapshot() for module in ("M12", "M14")}
        caller, body = relay(tenant), event(fact)
        headers = {"If-Match": '"3"', "Idempotency-Key": "original-due-event"}
        operation = "receive_annual_review_due"
        rejected = controller.handle(operation, caller, body=body, headers=headers)
        assert rejected.status == 409 and rejected.body["code"] == "annual_obligation_missing"
        assert controller.handle(operation, agent, body=body, headers=headers).status == 403
        assert controller.handle(operation, None, body=body, headers=headers).status == 401
        manual_body = dict(manual(fact.contract_id, fact.contract_service_id), customer_id=customer)
        s.call("service-agent", "POST", "/service-cases", manual_body, expect=(409,))
        assert not service.repository.snapshot().cases
        runtime.annual_review_source.rows[fact.key] = fact
        opened = controller.handle(operation, caller, body=body, headers=headers)
        assert opened.status == 201, opened.body
        case = opened.body["case_id"]
        path = {"case_id": case}
        world.tick()
        page = s.call("service-agent", "GET", "/service-cases?queue=advisory")
        item, = page.body["items"]
        assert item["id"] == case and item["linked_contract_id"] == fact.contract_id
        assert item["service_origin"] == "annual_review" and item["state"] == "new"
        assert not item["maintenance_owner_id"] and not item["assignee_id"]
        s.call("service-agent", "POST", "/service-cases", manual_body, expect=(409,))
        analyst_id = s.actor("analyst-signer")
        assigned = s.call("service-agent", "POST", f"/service-cases/{case}/escalations", {
            "target_queue": "analyst", "target_actor_id": analyst_id, "reason_code": "annual_review",
            "due_at": wire_time(fact.due_at + timedelta(days=1)),
            "minimum_necessary_context_asset_id": s.asset("合成年度回顧交接").asset_id,
        }, etag=opened.headers["ETag"])
        slot = fact.due_at + timedelta(hours=1)
        runtime.review_availability.slots.add((tenant, case, analyst_id, slot))
        schedule = controller.handle("update_annual_review", agent, path=path,
                                     body={"action": "scheduled", "appointment_at": wire_time(slot)},
                                     headers={"If-Match": assigned.etag, "Idempotency-Key": "slot-command"})
        assert schedule.status == 200
        service._clock = lambda: slot
        url = f"/service-cases/{case}/fulfillments"
        for _ in range(2):
            work = s.call("analyst-signer", "POST", url, completion(slot), etag=schedule.headers["ETag"],
                          headers={"Idempotency-Key": "work-command"})
        assert s.call("service-agent", "GET", url).body["items"] == [{**work.body, "allowed_actions": []}]
        finished = controller.handle("get_annual_review", agent, path=path)
        assert finished.body["status"] == "completed"
        replay = controller.handle(operation, caller, body=body, headers=headers)
        assert replay.body == opened.body and replay.headers["Idempotency-Replayed"] == "true"
        assert receive(service, relay(tenant), event(fact)).data["case_id"] == case
        world.tick()
        assert not world.failures and not world.status()["pending_retries"]
        after = sales.repository.snapshot()
        assert (tenant, case) in after.support_cases
        for field in ("opportunities", "source_assignments", "source_generations", "source_decisions",
                      "source_signal_receipts", "conversions", "outbox"):
            assert getattr(after, field) == getattr(before, field), field
        for module, original in financial.items():
            assert world.modules[module].repository.snapshot() == original
        state = service.repository.snapshot()
        assert len(state.cases) == len(state.fulfillments) == 1
        assert not state.jobs and not state.response_dispatches
        assert [e.event_type for e in state.outbox.values()] == [
            "support.case_opened", "support.case_escalated", "support.service_fulfilled",
        ]
        for emitted in state.outbox.values():
            path = Path(__file__).resolve().parents[3] / "events" / "schemas" / f"{emitted.event_type}.v1.schema.json"
            Draft202012Validator(json.loads(path.read_text()), format_checker=FormatChecker()).validate(emitted.envelope())


def test_authoritative_date_correction_keeps_original_slot_and_cost_line(assigned, agent):
    service, fact, caller, body, case, analyst = assigned
    slot = wire_time(NOW + timedelta(hours=1))
    scheduled = change(service, agent, case, 2, "scheduled", appointment_at=slot)
    revised = replace(fact, due_at=NOW, version=4)
    register(service, revised)
    with pytest.raises(ConflictError, match="reconcile"):
        change(service, agent, case, 3, "rescheduled", appointment_at=wire_time(NOW + timedelta(hours=2)), reason="改期")
    with pytest.raises(ConflictError):
        receive(service, caller, event(revised), "corrected-event", 4)
    corrected = replace(revised, correction_reason="契約營運核對原約")
    register(service, corrected)
    notification = event(corrected)
    receipt = receive(service, caller, notification, "corrected-event", 4)
    assert receipt.status == 200 and receipt.data["case_id"] == case
    assert receipt.data["initial_due_at"] == body["due_at"]
    assert receive(service, caller, notification, "corrected-event", 4).idempotency_replayed
    view = service.get_annual_review(analyst, case).data
    assert view["version"] == 4 and view["initial_due_at"] == body["due_at"]
    assert view["history"] == scheduled.data["history"]
    assert view["corrections"] == [{"event_id": notification["event_id"], "source_version": 4,
                                    "due_at": wire_time(NOW), "reason": "契約營運核對原約"}]
    assert receive(service, caller, body).idempotency_replayed
    register(service, fact)
    with pytest.raises(ConflictError):
        receive(service, relay(), event(fact))
    wrong = replace(corrected, version=5, entitlement_id=str(uuid4()))
    register(service, wrong)
    with pytest.raises(ConflictError):
        receive(service, relay(), event(wrong), version=5)
    register(service, corrected)
    again = change(service, agent, case, 4, "rescheduled", appointment_at=wire_time(NOW + timedelta(hours=2)), reason="改期")
    assert again.data["corrections"] == view["corrections"]
    state = service.repository.snapshot()
    assert len(state.cases) == 1 and len(state.outbox) == 2 and not state.fulfillments
