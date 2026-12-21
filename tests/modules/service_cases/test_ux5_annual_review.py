"""BUS-20-01 / UC-14-A. Synthetic M02 facts, real M13 commands and receipts."""
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from modules.service_cases.domain import ActorContext, wire_time
from modules.service_cases.fulfillment import ContractServiceReference
from modules.service_cases.http import M13Controller
from tests.modules.service_cases.conftest import CUSTOMER_ID, NOW, TENANT, case_body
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


from concurrent.futures import ThreadPoolExecutor
from modules.service_cases.annual_review import AnnualReviewObligation
from modules.service_cases.domain import ConflictError, DependencyUnavailableError, ForbiddenError, NotFoundError
from modules.service_cases.domain import PreconditionRequiredError, StaleVersionError, ValidationError
from tests.modules.service_cases.conftest import OTHER_TENANT, customer_context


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
