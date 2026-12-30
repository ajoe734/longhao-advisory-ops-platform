"""Contract/CAS/idempotency behavior, the HTTP boundary, and worker tasks.

Covers everything the UAT file does not: the generic command-envelope
contract (idempotency replay vs conflict, CAS 412/428), problem+json error
shapes through ``M10Controller``, the event consumer's sequence-gap/dead
inbox-payload-mismatch handling, and the outbox publisher's
timeout/unknown/dead-letter recovery drill (mirrors
``workers/tasks/legendflow_delivery``'s pattern for M09).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from envelope import make_envelope, on_file

from modules.crm.domain import (
    ConflictError,
    PreconditionRequiredError,
    StaleVersionError,
    ValidationError,
)
from modules.crm.http import M10Controller
from crm.tasks import LocalEventBus, OutboxPublisher, RetryableTaskError, UnknownExternalResult


def _uuid() -> str:
    return str(uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


# ---- idempotency / CAS contract ------------------------------------------


def test_idempotency_key_replay_returns_identical_response(service, actors):
    body = {
        "customer_id": on_file(service, actors), "type": "renewal", "service_code": "advisory-basic",
        "reason_code": "renewal_due", "owner_id": actors.sales_id, "due_at": _iso(_now() + timedelta(days=5)),
    }
    first = service.create_opportunity(actors.sales(), body, idempotency_key="contract-replay-00000001")
    second = service.create_opportunity(actors.sales(), body, idempotency_key="contract-replay-00000001")
    assert first.data == second.data
    assert first.idempotency_replayed is False
    assert second.idempotency_replayed is True


def test_idempotency_key_reused_with_different_payload_conflicts(service, actors):
    body_a = {
        "customer_id": on_file(service, actors), "type": "renewal", "service_code": "advisory-basic",
        "reason_code": "renewal_due", "owner_id": actors.sales_id, "due_at": _iso(_now() + timedelta(days=5)),
    }
    body_b = {**body_a, "service_code": "advisory-pro"}
    service.create_opportunity(actors.sales(), body_a, idempotency_key="contract-conflict-00000001")
    with pytest.raises(ConflictError) as excinfo:
        service.create_opportunity(actors.sales(), body_b, idempotency_key="contract-conflict-00000001")
    assert excinfo.value.code == "idempotency_conflict"


def test_missing_if_match_is_428(service, actors):
    opp = service.create_opportunity(
        actors.sales(), {
            "customer_id": on_file(service, actors), "type": "renewal", "service_code": "advisory-basic",
            "reason_code": "renewal_due", "owner_id": actors.sales_id, "due_at": _iso(_now() + timedelta(days=5)),
        }, idempotency_key="contract-428-00000001",
    )
    with pytest.raises(PreconditionRequiredError):
        service.set_next_action(
            actors.sales(), opp.data["id"], {
                "owner_id": actors.sales_id, "action_type": "call", "due_at": _iso(_now() + timedelta(days=1)), "reason_code": "x",
            }, expected_version=None, idempotency_key="contract-428-00000002",
        )


def test_stale_if_match_is_412(service, actors):
    opp = service.create_opportunity(
        actors.sales(), {
            "customer_id": on_file(service, actors), "type": "renewal", "service_code": "advisory-basic",
            "reason_code": "renewal_due", "owner_id": actors.sales_id, "due_at": _iso(_now() + timedelta(days=5)),
        }, idempotency_key="contract-412-00000001",
    )
    service.set_next_action(
        actors.sales(), opp.data["id"], {
            "owner_id": actors.sales_id, "action_type": "call", "due_at": _iso(_now() + timedelta(days=1)), "reason_code": "x",
        }, expected_version=1, idempotency_key="contract-412-00000002",
    )
    with pytest.raises(StaleVersionError) as excinfo:
        service.set_next_action(
            actors.sales(), opp.data["id"], {
                "owner_id": actors.sales_id, "action_type": "call", "due_at": _iso(_now() + timedelta(days=1)), "reason_code": "x",
            }, expected_version=1, idempotency_key="contract-412-00000003",
        )
    assert excinfo.value.current_version == 2


def test_unknown_opportunity_is_404(service, actors):
    from modules.crm.domain import NotFoundError

    with pytest.raises(NotFoundError):
        service.get_opportunity(actors.sales(), _uuid())


# ---- list_crm_worklists pagination (F3) -----------------------------------


def test_list_crm_worklists_cursor_pagination_walks_every_item_exactly_once(service, actors):
    """F3 regression: filtering by cursor *before* slicing to ``limit`` (not
    after) must produce a ``next_cursor`` only on an actual non-final page,
    and every item from a full cursor walk must be distinct and complete --
    the previous bug's spurious ``next_cursor`` on the last page crashed the
    following page's ``page[-1]["id"]`` with an uncaught ``IndexError``."""
    customer_ids = [_uuid(), _uuid(), _uuid()]
    for customer_id in customer_ids:
        service.repository.atomic(
            lambda state, cid=customer_id: service.record_kyc_refresh_required(
                state, actors.tenant_id, cid, _uuid(), _now() + timedelta(days=3), _now(),
            )
        )

    seen_ids: list[str] = []
    cursor = None
    pages = 0
    while True:
        page = service.list_crm_worklists(actors.supervisor(), state_filter=None, cursor=cursor, limit=2, as_of=None)
        items = [item for item in page.data["items"] if item["customer_id"] in customer_ids]
        seen_ids.extend(item["id"] for item in items)
        pages += 1
        assert pages <= 10, "pagination must terminate; a stuck next_cursor would loop forever"
        if page.data["next_cursor"] is None:
            break
        cursor = page.data["next_cursor"]

    assert len(seen_ids) == len(set(seen_ids)) == 3, "every item must be seen exactly once across the full cursor walk"
    assert pages >= 2, "limit=2 over 3 items must require at least two pages"


# ---- HTTP boundary (framework-neutral controller) -------------------------


def test_http_controller_maps_domain_error_to_problem_json(service, actors):
    controller = M10Controller(service)
    response = controller.handle(
        "create_opportunity", actors.sales(),
        body={"customer_id": "not-a-uuid", "type": "renewal", "service_code": "x", "reason_code": "x", "owner_id": actors.sales_id, "due_at": _iso(_now())},
        headers={"idempotency-key": "http-400-000000001"},
    )
    assert response.status == 422
    assert response.body["code"] == "validation_failed"
    assert response.body["correlation_id"]
    assert response.headers["Content-Type"] == "application/problem+json"


def test_http_controller_echoes_idempotency_replayed_header(service, actors):
    controller = M10Controller(service)
    body = {"customer_id": on_file(service, actors), "type": "renewal", "service_code": "advisory-basic", "reason_code": "x", "owner_id": actors.sales_id, "due_at": _iso(_now() + timedelta(days=5))}
    headers = {"idempotency-key": "http-replay-000000001"}
    first = controller.handle("create_opportunity", actors.sales(), body=body, headers=headers)
    second = controller.handle("create_opportunity", actors.sales(), body=body, headers=headers)
    assert first.headers["Idempotency-Replayed"] == "false"
    assert second.headers["Idempotency-Replayed"] == "true"
    assert first.body == second.body


def test_http_controller_rejects_malformed_if_match(service, actors):
    controller = M10Controller(service)
    response = controller.handle(
        "set_next_action", actors.sales(), path={"opportunity_id": _uuid()},
        body={"owner_id": actors.sales_id, "action_type": "call", "due_at": _iso(_now()), "reason_code": "x"},
        headers={"idempotency-key": "http-ifmatch-00000001", "if-match": "not-an-etag"},
    )
    assert response.status == 422
    assert response.body["code"] == "validation_failed"


def test_http_controller_unknown_operation_id(service, actors):
    controller = M10Controller(service)
    response = controller.handle("not_a_real_operation", actors.sales())
    assert response.status == 422
    assert response.body["code"] == "operation_not_found"


# ---- event consumer contract ----------------------------------------------


def test_consumer_rejects_payload_hash_mismatch_on_replay(consumer, actors):
    from modules.crm.domain import canonical_hash

    envelope = make_envelope(
        event_type="customer.created", tenant_id=actors.tenant_id, producer="M01", aggregate_type="customer",
        aggregate_id=_uuid(), payload={"customer_id": _uuid(), "marketing_attribution_id": None},
    )
    assert consumer.consume(envelope).status == "applied"
    # Same event_id, internally-consistent hash, but a genuinely different
    # payload -- the redelivery itself was tampered with (or corrupted),
    # not merely a hash/content mismatch within one envelope.
    retampered_payload = {**envelope["payload"], "marketing_attribution_id": _uuid()}
    tampered = {**envelope, "payload": retampered_payload, "payload_sha256": canonical_hash(retampered_payload)}
    with pytest.raises(ConflictError) as excinfo:
        consumer.consume(tampered)
    assert excinfo.value.code == "inbox_payload_mismatch"


def test_consumer_holds_sequence_gap_for_retry(consumer, actors):
    application_id = _uuid()
    gap_envelope = make_envelope(
        event_type="application.company_decided", tenant_id=actors.tenant_id, producer="M02", aggregate_type="application",
        aggregate_id=application_id, sequence_no=2,
        payload={"application_id": application_id, "acceptance_id": _uuid(), "decision": "accept", "contract_id": _uuid()},
    )
    result = consumer.consume(gap_envelope)
    assert result.status == "retry"
    assert result.result_code == "sequence_gap"

    predecessor = make_envelope(
        event_type="application.company_decided", tenant_id=actors.tenant_id, producer="M02", aggregate_type="application",
        aggregate_id=application_id, sequence_no=1,
        payload={"application_id": application_id, "acceptance_id": _uuid(), "decision": "request_changes", "contract_id": None},
    )
    assert consumer.consume(predecessor).status == "applied"
    assert consumer.consume(gap_envelope).status == "applied"


def test_consumer_rejects_unsupported_event_type(consumer, actors):
    envelope = {
        "event_id": _uuid(), "event_type": "not.a.real.event", "schema_version": "1.0.0", "tenant_id": actors.tenant_id,
        "producer": "M99", "aggregate_type": "thing", "aggregate_id": _uuid(), "aggregate_version": 1, "sequence_no": 1,
        "occurred_at": _iso(_now()), "emitted_at": _iso(_now()), "correlation_id": _uuid(), "causation_id": None,
        "idempotency_key": "whatever", "classification": "customer_confidential", "payload_sha256": "0" * 64, "payload": {},
    }
    with pytest.raises(ValidationError) as excinfo:
        consumer.consume(envelope)
    assert excinfo.value.code == "unsupported_event_type"


def test_consumer_applies_every_officially_registered_m10_subscribed_event(evidence):
    """Exercise every published example, including ones that reuse a sequence."""
    import json
    from pathlib import Path

    from crm.consumer import M10EventConsumer
    from modules.crm.repository import InMemoryRepository
    from modules.crm.service import CrmService

    root = Path(__file__).resolve().parents[3]
    registry = json.loads((root / "events" / "registry.json").read_text(encoding="utf-8"))
    subscriptions = [row for row in registry if "M10" in (row.get("consumers") or [])]
    assert len(subscriptions) == len({row["event_type"] for row in subscriptions}) == 23

    for row in subscriptions:
        repository = InMemoryRepository()
        consumer = M10EventConsumer(repository, CrmService(repository, evidence, environment="test"))
        example = json.loads((root / "events" / row["example"]).read_text(encoding="utf-8"))
        assert example["event_type"] == row["event_type"]
        result = consumer.consume(example)
        assert result.status == "applied" and result.result_code != "stale_sequence_ignored", row["event_type"]
        assert consumer.consume(example).status == "duplicate", row["event_type"]


def test_outbox_publisher_resolves_unknown_result_via_lookup(repository, service, actors):
    service.create_opportunity(
        actors.sales(), {
            "customer_id": on_file(service, actors), "type": "renewal", "service_code": "advisory-basic",
            "reason_code": "x", "owner_id": actors.sales_id, "due_at": _iso(_now() + timedelta(days=5)),
        }, idempotency_key="outbox-unknown-00000001",
    )

    class FlakyBus(LocalEventBus):
        def __init__(self) -> None:
            super().__init__()
            self._first_call = True

        def publish(self, envelope):
            if self._first_call:
                self._first_call = False
                self.envelopes[envelope["event_id"]] = envelope  # provider actually received it
                raise UnknownExternalResult(envelope["event_id"])
            return super().publish(envelope)

    bus = FlakyBus()
    publisher = OutboxPublisher(repository, bus)
    result = publisher.run_once("drill-worker")
    assert result.processed == 1
    assert result.retried == 0
    assert result.dead_lettered == 0


def confirmed_transaction(service, actors, customer_id, *, at=None):
    """Synthetic confirmed payment for one customer, application and contract service."""
    from types import SimpleNamespace

    refs = {"application_id": _uuid(), "contract_id": _uuid(), "finance_transaction_ref": _uuid()}
    confirmed = (actors.tenant_id, customer_id, refs["application_id"], refs["contract_id"], refs["finance_transaction_ref"])
    at = at or _now()

    def transaction_at(tenant, conversion, code, now):
        actual = (tenant, conversion.customer_id, conversion.application_id, conversion.contract_service_id,
                  conversion.finance_transaction_ref)
        return at if actual == confirmed and code == "advisory-basic" and at <= now else None

    service.source_inputs = SimpleNamespace(transaction_at=transaction_at, departed=lambda tenant, actor, at: False)
    return refs


def test_refund_confirmed_reverses_an_approved_conversion(consumer, service, actors, evidence):
    opp = service.create_opportunity(
        actors.sales(), {
            "customer_id": on_file(service, actors), "type": "renewal", "service_code": "advisory-basic",
            "reason_code": "x", "owner_id": actors.sales_id, "due_at": _iso(_now() + timedelta(days=5)),
        }, idempotency_key="refund-opp-00000001",
    )
    ev = _uuid()
    evidence.register(actors.tenant_id, ev)
    activity = service.record_sales_activity(
        actors.sales(), opp.data["id"], {
            "activity_type": "completed_call", "occurred_at": _iso(_now()), "customer_response_evidence_id": ev,
            "activity_evidence_asset_id": ev, "needs_summary": "x", "next_action": "y",
            "next_action_due_at": _iso(_now() + timedelta(days=1)), "outcome": "converted",
        }, expected_version=1, idempotency_key="refund-activity-00000001",
    )
    refs = confirmed_transaction(service, actors, opp.data["customer_id"])
    contract_service_id = refs["contract_id"]
    claim = service.claim_conversion(
        actors.sales(), opp.data["id"], {
            **refs,
            "sales_activity_ids": [activity.data["id"]], "conversion_type": "renewal",
            "claimed_salesperson_id": actors.sales_id, "reason_code": "x",
        }, expected_version=2, idempotency_key="refund-claim-00000001",
    )
    decision = service.decide_conversion(
        actors.supervisor(), claim.data["id"], {
            "decision": "approve", "reason_code": "x", "approved_salesperson_id": actors.sales_id,
            "causality_evidence_asset_id": ev,
        }, expected_version=1, idempotency_key="refund-decide-00000001",
    )
    assert decision.data["state"] == "approved"
    outbox_before = len(service.repository.snapshot().outbox)

    refund_envelope = make_envelope(
        event_type="finance.refund_confirmed", tenant_id=actors.tenant_id, producer="M14", aggregate_type="refund",
        aggregate_id=_uuid(),
        payload={"refund_id": _uuid(), "contract_id": contract_service_id, "original_payment_id": refs["finance_transaction_ref"], "allocation_snapshot_id": _uuid(), "confirmed_at": _iso(_now())},
    )
    result = consumer.consume(refund_envelope)
    assert result.status == "applied"
    assert result.result_code == "conversions_reversed:1"

    snapshot = service.repository.snapshot()
    stored = snapshot.conversions[(actors.tenant_id, claim.data["id"])]
    assert stored.decision_status == "reversed"
    assert stored.sales_actor_id == actors.sales_id, "reversal preserves who the clawback applies to"

    outbox_after = snapshot.outbox
    assert len(outbox_after) == outbox_before + 1
    reversed_events = [event for event in outbox_after.values() if event.event_type == "crm.conversion_decided" and event.payload["decision"] == "reversed"]
    assert len(reversed_events) == 1
    assert reversed_events[0].payload["contract_id"] == contract_service_id

    # Replaying the same refund event must not reverse it a second time or
    # emit a second crm.conversion_decided(reversed) event.
    assert consumer.consume(refund_envelope).status == "duplicate"
    assert len(service.repository.snapshot().outbox) == outbox_before + 1


def test_refund_confirmed_for_unknown_contract_is_a_no_op(consumer, actors):
    refund_envelope = make_envelope(
        event_type="finance.refund_confirmed", tenant_id=actors.tenant_id, producer="M14", aggregate_type="refund",
        aggregate_id=_uuid(),
        payload={"refund_id": _uuid(), "contract_id": _uuid(), "original_payment_id": _uuid(), "allocation_snapshot_id": _uuid(), "confirmed_at": _iso(_now())},
    )
    result = consumer.consume(refund_envelope)
    assert result.status == "applied"
    assert result.result_code == "no_approved_conversion_for_contract"


def test_outbox_publisher_dead_letters_after_max_attempts(repository, service, actors):
    service.create_opportunity(
        actors.sales(), {
            "customer_id": on_file(service, actors), "type": "renewal", "service_code": "advisory-basic",
            "reason_code": "x", "owner_id": actors.sales_id, "due_at": _iso(_now() + timedelta(days=5)),
        }, idempotency_key="outbox-deadletter-00000001",
    )

    class AlwaysTimeout(LocalEventBus):
        def publish(self, envelope):
            raise RetryableTaskError("synthetic_timeout")

    publisher = OutboxPublisher(repository, AlwaysTimeout(), max_attempts=3)
    for attempt in range(3):
        result = publisher.run_once("drill-worker")
        if attempt < 2:
            assert result.retried == 1
            assert result.dead_lettered == 0
            # The real backoff delay (2**attempt_count seconds) has not
            # elapsed between these two immediately-successive calls; clear
            # it to simulate the scheduler's next tick actually arriving,
            # rather than sleeping in a unit test.
            _clear_next_attempt(repository)
        else:
            assert result.dead_lettered == 1

    outbox = repository.snapshot().outbox
    assert any(event.status == "dead_letter" for event in outbox.values())


def _clear_next_attempt(repository) -> None:
    def clear(state):
        for event in state.outbox.values():
            event.next_attempt_at = None

    repository.atomic(lambda state: (clear(state), None)[1])


def _resolved_items(service, actors, customer_id):
    page = service.list_crm_worklists(actors.supervisor(), state_filter=None, cursor=None, limit=50, as_of=None)
    return {item["worklist"]: item["state"] for item in page.data["items"] if item["customer_id"] == customer_id}


def test_pending_review_item_completes_once_the_company_decides(consumer, service, sweep_worker, actors):
    from envelope import make_envelope

    customer_id, application_id = str(uuid4()), str(uuid4())
    common = {"tenant_id": actors.tenant_id, "aggregate_type": "application", "aggregate_id": application_id}
    assert consumer.consume(make_envelope(event_type="application.created", producer="M01", **common, payload={
        "application_id": application_id, "customer_id": customer_id, "package_version_id": str(uuid4()), "intent": "new"})).status == "applied"
    assert consumer.consume(make_envelope(event_type="application.customer_signed", producer="M02", **common, payload={
        "application_id": application_id, "customer_signature_id": str(uuid4()), "package_version_id": str(uuid4()),
        "document_sha256": "d" * 64, "customer_signed_at": "2026-11-20T00:00:00.000000Z"})).status == "applied"
    service.sweep_worklists(actors.tenant_id)
    assert _resolved_items(service, actors, customer_id) == {"pending_review": "open"}

    assert consumer.consume(make_envelope(event_type="application.company_decided", producer="M02", sequence_no=2, aggregate_version=2, **common, payload={
        "application_id": application_id, "acceptance_id": str(uuid4()), "decision": "accept", "contract_id": str(uuid4())})).status == "applied"
    assert _resolved_items(service, actors, customer_id) == {"pending_review": "completed"}
    # a later sweep must not reopen it
    service.sweep_worklists(actors.tenant_id)
    assert _resolved_items(service, actors, customer_id) == {"pending_review": "completed"}


def test_converted_opportunity_completes_its_follow_up_item(service, actors, evidence):
    from datetime import datetime, timedelta, timezone

    def at(delta):
        return (datetime.now(timezone.utc) + delta).isoformat(timespec="microseconds").replace("+00:00", "Z")

    customer_id = str(uuid4())
    opportunity = service.create_opportunity(actors.sales(), {
        "customer_id": on_file(service, actors, customer_id), "type": "new_subscription", "service_code": "advisory-basic",
        "reason_code": "signup_followup", "owner_id": actors.sales_id, "due_at": at(timedelta(days=5)),
    }, idempotency_key=f"conv-item-opp-{uuid4()}").data
    notes, reply, causality = str(uuid4()), str(uuid4()), str(uuid4())
    for asset in (notes, reply, causality):
        evidence.register(actors.tenant_id, asset)
    activity = service.record_sales_activity(actors.sales(), opportunity["id"], {
        "activity_type": "meeting", "occurred_at": at(timedelta()), "customer_response_evidence_id": reply,
        "activity_evidence_asset_id": notes, "needs_summary": "wants the annual plan", "next_action": "help apply",
        "next_action_due_at": at(timedelta(days=1)), "outcome": "proposal_requested",
    }, expected_version=1, idempotency_key=f"conv-item-act-{uuid4()}").data
    assert _resolved_items(service, actors, customer_id) == {"incomplete_application": "open"}

    version = service.get_opportunity(actors.sales(), opportunity["id"]).data["version"]
    claim = service.claim_conversion(actors.sales(), opportunity["id"], {
        **confirmed_transaction(service, actors, customer_id),
        "sales_activity_ids": [activity["id"]], "conversion_type": "new_subscription",
        "claimed_salesperson_id": actors.sales_id, "reason_code": "closed",
    }, expected_version=version, idempotency_key=f"conv-item-claim-{uuid4()}").data
    service.decide_conversion(actors.supervisor(), claim["id"], {
        "decision": "approve", "reason_code": "evidence_sufficient", "approved_salesperson_id": actors.sales_id,
        "qualifying_activity_ids": [activity["id"]], "causality_evidence_asset_id": causality,
    }, expected_version=1, idempotency_key=f"conv-item-decide-{uuid4()}")
    assert _resolved_items(service, actors, customer_id) == {"incomplete_application": "completed"}


def test_assigned_owner_completes_the_company_pool_item(consumer, service, actors):
    from envelope import make_envelope

    customer_id, entry_id, assignment_id = str(uuid4()), str(uuid4()), str(uuid4())
    assert consumer.consume(make_envelope(
        event_type="ownership.pool_entered", tenant_id=actors.tenant_id, producer="M11", aggregate_type="pool_entry",
        aggregate_id=entry_id,
        payload={"pool_entry_id": entry_id, "customer_id": customer_id, "entry_reason": "unassigned_web", "policy_version": "pool-v1"},
    )).status == "applied"
    assert _resolved_items(service, actors, customer_id) == {"company_pool": "open"}
    assert consumer.consume(make_envelope(
        event_type="ownership.assignment_changed", tenant_id=actors.tenant_id, producer="M11",
        aggregate_type="maintenance_assignment", aggregate_id=assignment_id,
        payload={"assignment_id": assignment_id, "customer_id": customer_id, "salesperson_id": actors.sales_id,
                 "effective_at": "2026-11-20T00:00:00.000000Z", "state": "active"},
    )).status == "applied"
    assert _resolved_items(service, actors, customer_id) == {"company_pool": "completed"}


def test_assignment_close_after_successor_and_redelivery(consumer, repository, actors):
    old, new, customer, successor = _uuid(), _uuid(), _uuid(), _uuid()

    def event(identifier, owner, status, version, day):
        return make_envelope(
            event_type="ownership.assignment_changed", tenant_id=actors.tenant_id, producer="M11",
            aggregate_type="maintenance_assignment", aggregate_id=identifier, aggregate_version=version, sequence_no=version,
            payload={"assignment_id": identifier, "customer_id": customer, "salesperson_id": owner,
                     "effective_at": f"2026-11-{day}T00:00:00.000000Z", "state": status},
        )

    close = event(old, actors.sales_id, "released", 2, 21)
    for message in (event(old, actors.sales_id, "active", 1, 20), event(new, successor, "active", 1, 21), close, close):
        assert consumer.consume(message).status in {"applied", "duplicate"}
    current = repository.read(lambda state: state.ownership[actors.tenant_id, customer])
    assert (current.state, current.salesperson_id) == ("active", successor)
